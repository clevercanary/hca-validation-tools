"""Tests for the plot_embedding function."""

import base64
import io
from collections import defaultdict

import anndata as ad
import h5py
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
import scanpy as sc
from anndata.io import write_elem

from hca_anndata_tools import plot
from hca_anndata_tools._io import open_h5ad
from hca_anndata_tools.plot import plot_embedding
from hca_anndata_tools.testing import add_layers, write_matrix_h5ad


def test_plot_returns_png(sample_h5ad):
    result = plot_embedding(
        str(sample_h5ad),
        color="cell_type",
        embedding="X_umap",
    )
    assert "error" not in result
    assert result["mime_type"] == "image/png"
    # Verify data is valid base64
    raw = base64.standard_b64decode(result["data"])
    # PNG magic bytes
    assert raw[:4] == b"\x89PNG"


def test_plot_with_pca(sample_h5ad):
    result = plot_embedding(
        str(sample_h5ad),
        color="tissue",
        embedding="X_pca",
    )
    assert "error" not in result
    assert result["mime_type"] == "image/png"


def test_plot_custom_title(sample_h5ad):
    result = plot_embedding(
        str(sample_h5ad),
        color="sex",
        embedding="X_umap",
        title="Custom Title",
    )
    assert "error" not in result


def test_plot_missing_embedding(sample_h5ad):
    result = plot_embedding(
        str(sample_h5ad),
        color="cell_type",
        embedding="X_nonexistent",
    )
    assert "error" in result


def test_plot_missing_color(sample_h5ad):
    result = plot_embedding(
        str(sample_h5ad),
        color="nonexistent_column",
        embedding="X_umap",
    )
    assert "error" in result


def test_plot_missing_file():
    result = plot_embedding("/nonexistent/file.h5ad")
    assert "error" in result


COUNTS = np.random.default_rng(5).integers(0, 4, size=(23, 9)).astype(np.float32)
GENE = "g4"
COLUMN = 4
# Below the stored values of COUNTS, above those of any one row.
CHUNK = 20


def _file(tmp_path, fmt: str, *, raw=None, genes=None, raw_genes=None, **obs_columns) -> str:
    """A file of ``COUNTS`` stored as ``fmt``, with layers, a UMAP, a category and a number."""
    n = len(COUNTS)
    columns = {"group": pd.Categorical(["a", "b", "c"] * 7 + ["a", "b"]), "score": np.linspace(0, 1, n)}
    obs = pd.DataFrame(columns | obs_columns, index=[f"c{i}" for i in range(n)])
    path = tmp_path / f"{fmt}.h5ad"
    write_matrix_h5ad(path, COUNTS, fmt, raw=raw, obs=obs, var_index=genes, raw_var_index=raw_genes)
    add_layers(path)
    with h5py.File(path, "a") as f:
        write_elem(f, "obsm/X_umap", np.random.default_rng(6).random((n, 2)))
    return str(path)


def _matrix_reads(h5_reads, path: str, **plot_args) -> tuple[dict, dict[str, list[int]]]:
    """What ``plot_embedding`` returns, and how many values each of its reads of a matrix took."""
    h5_reads.clear()
    result = plot_embedding(path, **plot_args)
    assert h5_reads != []
    sizes = defaultdict(list)
    for read in h5_reads:
        if read.name.startswith(("X", "raw/X", "layers/")):
            sizes[read.name].append(read.values)
    return result, sizes


def _plot_of_the_file_loaded_whole(path: str, color: str) -> bytes:
    fig, ax = plt.subplots(figsize=(8, 6))
    title = f"{color} — X_umap"
    sc.pl.embedding(ad.read_h5ad(path), ax=ax, basis="umap", color=color, title=title, frameon=False, show=False)
    with io.BytesIO() as png:
        fig.savefig(png, format="png", dpi=150, bbox_inches="tight")
        plt.close(fig)
        return png.getvalue()


@pytest.mark.parametrize("raw", [None, COUNTS * 2], ids=["no raw", "raw"])
@pytest.mark.parametrize("color", ["group", "score", GENE])
def test_the_plot_is_the_one_scanpy_draws_of_the_file_loaded_whole(tmp_path, color, raw):
    path = _file(tmp_path, "csr", raw=raw)

    result = plot_embedding(path, color=color)

    assert "error" not in result, result
    assert base64.standard_b64decode(result["data"]) == _plot_of_the_file_loaded_whole(path, color)


@pytest.mark.parametrize("fmt", ["csr", "csc", "dense"])
@pytest.mark.parametrize("raw", [None, COUNTS * 2 + 1], ids=["X", "raw/X"])
def test_a_genes_values_come_from_raw_when_the_file_has_it(tmp_path, monkeypatch, fmt, raw):
    monkeypatch.setattr(plot, "DEFAULT_CHUNK_NNZ", CHUNK)

    with open_h5ad(_file(tmp_path, fmt, raw=raw)) as adata:
        values = plot._drawn_from(adata, GENE, "umap").obs[GENE]

    assert np.array_equal(values, (COUNTS if raw is None else raw)[:, COLUMN])


@pytest.mark.parametrize("color", ["group", "score"])
def test_coloring_by_an_obs_column_reads_no_matrix(tmp_path, h5_reads, color):
    result, sizes = _matrix_reads(h5_reads, _file(tmp_path, "csr", raw=COUNTS), color=color)

    assert "error" not in result, result
    assert sizes == {}


def test_coloring_by_a_gene_reads_a_csr_matrix_in_pieces(tmp_path, monkeypatch, h5_reads):
    monkeypatch.setattr(plot, "DEFAULT_CHUNK_NNZ", CHUNK)

    result, sizes = _matrix_reads(h5_reads, _file(tmp_path, "csr"), color=GENE)

    assert "error" not in result, result
    assert set(sizes) == {"X/data", "X/indices", "X/indptr"}
    for name in ("X/data", "X/indices"):
        assert sum(sizes[name]) == np.count_nonzero(COUNTS)
        assert max(sizes[name]) <= CHUNK


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("csc", {"X/data": np.count_nonzero(COUNTS[:, COLUMN]), "X/indices": np.count_nonzero(COUNTS[:, COLUMN])}),
        ("dense", {"X": len(COUNTS)}),
    ],
)
def test_coloring_by_a_gene_reads_only_its_column(tmp_path, h5_reads, fmt, expected):
    result, sizes = _matrix_reads(h5_reads, _file(tmp_path, fmt), color=GENE)

    assert "error" not in result, result
    sizes.pop("X/indptr", None)
    assert sizes == {name: [values] for name, values in expected.items()}


@pytest.mark.parametrize(
    ("names", "listed_in"),
    [({"genes": [GENE, GENE, *"abcdefg"]}, "var"), ({"raw": COUNTS, "raw_genes": [GENE, GENE, *"abcdefg"]}, "raw.var")],
    ids=["var", "raw.var"],
)
def test_a_gene_listed_twice_is_refused_by_name(tmp_path, names, listed_in):
    path = _file(tmp_path, "csr", **names)

    result = plot_embedding(path, color=GENE)

    assert result == {"error": f"gene 'g4' is listed more than once in {listed_in}, so its values are ambiguous"}


def test_a_name_in_both_obs_and_var_is_refused(tmp_path):
    path = _file(tmp_path, "csr", **{GENE: np.zeros(len(COUNTS))})

    result = plot_embedding(path, color=GENE)

    assert result == {"error": "Key g4 could be found in both .var_names and .obs.columns"}


def test_an_unknown_embedding_fails_before_the_gene_is_read(tmp_path, h5_reads):
    result, sizes = _matrix_reads(h5_reads, _file(tmp_path, "csr"), color=GENE, embedding="X_nope")

    assert "Could not find 'nope' or 'X_nope' in .obsm" in result["error"]
    assert sizes == {}
