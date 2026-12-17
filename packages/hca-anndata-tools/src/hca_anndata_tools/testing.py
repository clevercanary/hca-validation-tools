"""Test utilities for hca-anndata-tools and downstream packages."""

from collections.abc import Sequence
from pathlib import Path
from typing import cast

import anndata as ad
import h5py
import numpy as np
import pandas as pd
import scipy.sparse as sp
from anndata.io import write_elem


def create_sample_h5ad(path: Path) -> Path:
    """Create a small but realistic h5ad file for testing.

    Contains:
    - 50 cells, 20 genes
    - obs columns: sex, tissue, cell_type, n_counts (numeric)
    - var columns: gene_name, highly_variable (bool)
    - obsm: X_umap (2D), X_pca (10D)
    - layers: raw_counts
    - uns: title, schema_version, batch_condition

    Args:
        path: Where to write the .h5ad file.

    Returns:
        The path to the written file.
    """
    n_obs, n_vars = 50, 20

    # Sparse count matrix
    rng = np.random.default_rng(42)
    X = sp.random(n_obs, n_vars, density=0.3, format="csr", dtype=np.float32, random_state=rng)  # pyright: ignore[reportCallIssue]

    obs = pd.DataFrame(
        {
            "sex": pd.Categorical(rng.choice(["male", "female", "unknown"], n_obs)),
            "tissue": pd.Categorical(rng.choice(["brain", "lung", "heart"], n_obs)),
            "cell_type": pd.Categorical(rng.choice(["T cell", "B cell", "macrophage", "neuron", "epithelial"], n_obs)),
            "n_counts": rng.integers(500, 5000, n_obs).astype(np.float32),
        },
        index=[f"cell_{i}" for i in range(n_obs)],  # pyright: ignore[reportArgumentType]
    )

    var = pd.DataFrame(
        {
            "gene_name": [f"GENE{i}" for i in range(n_vars)],
            "highly_variable": rng.choice([True, False], n_vars),
        },
        index=[f"ENSG{i:011d}" for i in range(n_vars)],  # pyright: ignore[reportArgumentType]
    )

    adata = ad.AnnData(X=X, obs=obs, var=var)
    adata.obsm["X_umap"] = rng.standard_normal((n_obs, 2)).astype(np.float32)
    adata.obsm["X_pca"] = rng.standard_normal((n_obs, 10)).astype(np.float32)
    adata.layers["raw_counts"] = X.copy()
    adata.uns["title"] = "Test Dataset"
    adata.uns["schema_version"] = "5.1.0"
    adata.uns["batch_condition"] = np.array(["batch1", "batch2"])

    adata.write_h5ad(path)
    return path


def create_cellxgene_h5ad(path: Path) -> Path:
    """Create a small h5ad file mimicking CellxGENE Discover output.

    Contains:
    - 30 cells, 15 genes
    - uns: title, schema_version, schema_reference, citation,
           organism_ontology_term_id, organism
    - obs: cellxgene columns + label columns (cell_type, assay, etc.)
           + observation_joinid
    - var: feature_is_filtered + label columns (feature_name, etc.)
    - obsm: X_umap
    - raw: copy of X

    Args:
        path: Where to write the .h5ad file.

    Returns:
        The path to the written file.
    """
    n_obs, n_vars = 30, 15
    rng = np.random.default_rng(99)

    X = sp.random(n_obs, n_vars, density=0.3, format="csr", dtype=np.float32, random_state=rng)  # pyright: ignore[reportCallIssue]

    obs = pd.DataFrame(
        {
            "cell_type_ontology_term_id": pd.Categorical(rng.choice(["CL:0000540", "CL:0000235"], n_obs)),
            "assay_ontology_term_id": pd.Categorical(["EFO:0009922"] * n_obs),
            "disease_ontology_term_id": pd.Categorical(["PATO:0000461"] * n_obs),
            "sex_ontology_term_id": pd.Categorical(rng.choice(["PATO:0000383", "PATO:0000384"], n_obs)),
            "tissue_ontology_term_id": pd.Categorical(["UBERON:0000966"] * n_obs),
            "self_reported_ethnicity_ontology_term_id": pd.Categorical(["unknown"] * n_obs),
            "development_stage_ontology_term_id": pd.Categorical(["HsapDv:0000087"] * n_obs),
            "donor_id": pd.Categorical(rng.choice(["donor_1", "donor_2"], n_obs)),
            "suspension_type": pd.Categorical(["nucleus"] * n_obs),
            "tissue_type": pd.Categorical(["tissue"] * n_obs),
            "is_primary_data": [True] * n_obs,
            "sample_id": pd.Categorical(rng.choice(["sample_1", "sample_2"], n_obs)),
            "library_id": pd.Categorical(rng.choice(["lib_1", "lib_2"], n_obs)),
            "institute": pd.Categorical(["Test Institute"] * n_obs),
            # CellxGENE label columns (human-readable, added by cellxgene)
            "cell_type": pd.Categorical(rng.choice(["neuron", "macrophage"], n_obs)),
            "assay": pd.Categorical(["10x 3' v3"] * n_obs),
            "disease": pd.Categorical(["normal"] * n_obs),
            "sex": pd.Categorical(rng.choice(["female", "male"], n_obs)),
            "tissue": pd.Categorical(["retina"] * n_obs),
            "self_reported_ethnicity": pd.Categorical(["unknown"] * n_obs),
            "development_stage": pd.Categorical(["human adult stage"] * n_obs),
            "observation_joinid": [f"joinid_{i}" for i in range(n_obs)],
        },
        index=[f"AACG{i:08d}-1" for i in range(n_obs)],  # pyright: ignore[reportArgumentType]
    )

    var = pd.DataFrame(
        {
            "feature_is_filtered": [False] * n_vars,
            "feature_name": [f"GENE{i}" for i in range(n_vars)],
            "feature_reference": ["NCBITaxon:9606"] * n_vars,
            "feature_biotype": ["gene"] * n_vars,
            "feature_length": [1000] * n_vars,
            "feature_type": ["gene"] * n_vars,
        },
        index=[f"ENSG{i:011d}" for i in range(n_vars)],  # pyright: ignore[reportArgumentType]
    )

    adata = ad.AnnData(X=X, obs=obs, var=var)
    adata.obsm["X_umap"] = rng.standard_normal((n_obs, 2)).astype(np.float32)
    adata.raw = adata.copy()

    # CellxGENE uns fields
    adata.uns["title"] = "snRNA-seq of Human Retina - Test Subset"
    adata.uns["schema_version"] = "7.1.0"
    adata.uns["schema_reference"] = (
        "https://github.com/chanzuckerberg/single-cell-curation/blob/main/schema/7.1.0/schema.md"
    )
    adata.uns["citation"] = (
        "Publication: https://doi.org/10.1234/test Dataset Version: https://datasets.cellxgene.cziscience.com/test-uuid.h5ad"
    )
    adata.uns["organism_ontology_term_id"] = "NCBITaxon:9606"
    adata.uns["organism"] = "Homo sapiens"

    adata.write_h5ad(path)
    return path


# The two-family ID shape from the breast-v1 pal2021 collapse (#533): three
# "B1_0023" cells wearing the "N_0123" family's prefix, interleaved so a
# correct row selection must go by column value, not by position, plus two
# N cells under an unrelated prefix so a selector/prefix disagreement is
# observable.
HCA_TEST_ROWS = [
    ("MH_mix_AAA", "B1_0023"),
    ("MH_mix_TTT", "N_0123"),
    ("MH_mix_CCC", "B1_0023"),
    ("MH_mix_ACG", "N_0123"),
    ("MH_mix_GGG", "B1_0023"),
    ("N1105_epi_AAA", "N_0123"),
    ("N1105_epi_CCC", "N_0123"),
]


def create_hca_h5ad(
    path: Path,
    index_name: str | None = "cellID",
    extra_rows: list[tuple[str, str]] | None = None,
    categorical_sample: bool = True,
    obsm_dataframe: bool = False,
) -> Path:
    """Create a small HCA-layout h5ad file (no ``uns['schema_version']``).

    The other factories here both declare a CellxGENE ``schema_version``, so
    tools gated to HCA-layout files refuse them; this is the HCA counterpart.
    Rows are ``HCA_TEST_ROWS`` — cell IDs and their ``sample_id`` values —
    with the index named ``cellID`` by default, matching the breast-v1
    integrated object rather than anndata's ``_index`` default.

    Args:
        path: Where to write the .h5ad file.
        index_name: Name for the obs index (None for anndata's default).
        extra_rows: Extra ``(cell_id, sample_id)`` rows to append — lets a
            test plant a pre-existing ID that a rename would collide with.
        categorical_sample: Write ``sample_id`` as categorical (True) or as a
            plain string column (False).
        obsm_dataframe: Also store a per-cell-scores DataFrame in obsm (a
            common scanpy output) — anndata then writes a duplicate copy of
            the cell IDs as the frame's own index.

    Returns:
        The path to the written file.
    """
    rows = HCA_TEST_ROWS + (extra_rows or [])
    ids = [cell_id for cell_id, _ in rows]
    samples = [sample for _, sample in rows]

    n_obs = len(rows)
    rng = np.random.default_rng(7)
    obs = pd.DataFrame(
        {"sample_id": pd.Categorical(samples) if categorical_sample else samples},
        index=pd.Index(ids, name=index_name),
    )
    var = pd.DataFrame(index=pd.Index([f"ENSG{i:011d}" for i in range(5)]))
    adata = ad.AnnData(X=rng.standard_normal((n_obs, 5)).astype(np.float32), obs=obs, var=var)
    adata.obsm["X_umap"] = rng.standard_normal((n_obs, 2)).astype(np.float32)
    if obsm_dataframe:
        adata.obsm["per_cell_scores"] = pd.DataFrame(
            {"score": rng.standard_normal(n_obs).astype(np.float32)}, index=adata.obs_names
        )
    adata.uns["title"] = "Test HCA file"
    adata.write_h5ad(path)
    return path


def write_h5ad_with_nullable_strings(adata, path) -> None:
    """anndata's own writer with ``allow_write_nullable_strings`` on.

    This is how the producer pipelines that made the liver files write —
    anndata itself, flag flipped — so fixtures written through here carry
    the authentic on-disk encodings, not this module's reconstructions.
    ``settings.override`` restores the flag on exit, so no process-global
    state leaks into other tests.
    """
    with ad.settings.override(allow_write_nullable_strings=True):
        adata.write_h5ad(path)


def make_plain_string_column(parent: h5py.Group, name: str, values: list[str]) -> None:
    """Create (or replace) ``name`` as a plain ``string-array`` Dataset.

    anndata's write converts string obs columns to categoricals
    (``strings_to_categoricals``), so a genuine plain string column cannot be
    produced through ``write_h5ad`` — it has to be built directly. Composes
    with :func:`make_nullable_string_array` to build a nullable column.
    """
    if name in parent:
        del parent[name]
    ds = parent.create_dataset(name, data=np.array(values, dtype=object), dtype=h5py.string_dtype())
    ds.attrs["encoding-type"] = "string-array"
    ds.attrs["encoding-version"] = "0.2.0"


def create_truncated_h5ad(path: Path, source: Path | None = None) -> Path:
    """A half-written h5ad — the ordinary way a file fails to open (#661).

    Half the bytes rather than a fixed count, so growing the source fixture
    cannot quietly produce a still-valid file. Guarded on the way out.

    Args:
        path: Where to write the truncated file.
        source: An existing h5ad to truncate. Defaults to a fresh sample,
            written beside ``path`` and removed once copied.

    Returns:
        ``path``, holding a file ``ad.read_h5ad`` raises ``OSError`` on.
    """
    temporary = source is None
    if source is None:
        source = create_sample_h5ad(path.parent / "_truncation-source.h5ad")
    payload = source.read_bytes()
    path.write_bytes(payload[: len(payload) // 2])
    if temporary:
        source.unlink()

    try:
        adata = ad.read_h5ad(str(path), backed="r")
    except Exception:
        # Any failure means unopenable, which is all this guard asks. A
        # truncated file usually raises OSError, but a cut landing mid-element
        # surfaces as KeyError or IORegistryError instead.
        return path
    if adata.file is not None:
        adata.file.close()
    raise AssertionError(f"{path} still opens — it was not truncated")


def assert_no_snapshot_written(path) -> None:
    """No ``-edit-<timestamp>`` snapshot exists beside ``path``.

    The no-partial-artifact half of every refusal test: a tool that refuses
    must leave nothing wearing the snapshot name ``resolve_latest`` keys on.
    Judged by ``write._is_timestamped`` — the naming's one owner — so a
    rename of the snapshot pattern cannot turn this assert vacuously green.
    """
    from .write import _is_timestamped

    assert not [p for p in Path(path).parent.iterdir() if _is_timestamped(str(p))]


def add_layers(path) -> None:
    """Add an int64 CSR layer, a float32 CSC layer and a float64 dense layer to the h5ad at ``path``."""
    rng = np.random.default_rng(0)
    adata = ad.read_h5ad(path, backed="r")
    shape = adata.shape
    adata.file.close()
    counts = rng.integers(0, 5, size=shape)
    with h5py.File(path, "a") as f:
        layers = cast(h5py.Group, f["layers"])
        write_elem(layers, "counts_csr", sp.csr_matrix(counts.astype(np.int64)))
        write_elem(layers, "counts_csc", sp.csc_matrix(counts.astype(np.float32)))
        write_elem(layers, "dense", rng.random(shape))


def _stored_arrays(item: h5py.Group | h5py.Dataset) -> dict[str, h5py.Dataset]:
    if isinstance(item, h5py.Dataset):
        return {"": item}
    return {key: cast(h5py.Dataset, stored) for key, stored in item.items()}


def assert_layers_kept(before, after) -> None:
    """Each layer stored in ``before`` is stored in ``after`` with the same encoding, shape, dtypes and values."""
    with h5py.File(before) as f_before, h5py.File(after) as f_after:
        layers, kept_layers = cast(h5py.Group, f_before["layers"]), cast(h5py.Group, f_after["layers"])
        assert len(layers) > 0
        assert set(kept_layers) == set(layers)
        for name in layers:
            item = cast("h5py.Group | h5py.Dataset", layers[name])
            kept = cast("h5py.Group | h5py.Dataset", kept_layers[name])
            assert set(kept.attrs) == set(item.attrs), name
            for attr, value in item.attrs.items():
                assert np.array_equal(kept.attrs[attr], value), f"{name} {attr}"  # pyright: ignore[reportArgumentType]
            stored, kept_stored = _stored_arrays(item), _stored_arrays(kept)
            assert kept_stored.keys() == stored.keys(), name
            for key, dataset in stored.items():
                assert kept_stored[key].dtype == dataset.dtype, f"{name}/{key}"
                assert np.array_equal(kept_stored[key][()], dataset[()]), f"{name}/{key}"


def make_nullable_string_array(parent: h5py.Group, name: str, *, masked: int = 0) -> None:
    """Rewrite an existing string dataset as a ``nullable-string-array`` group.

    AnnData 0.11.4 — the version ``cellxgene-schema`` pins — refuses to
    *write* nullable strings (``allow_write_nullable_strings`` is False), so
    fixtures carrying this encoding cannot be produced through
    ``write_h5ad``. Toggling that setting would mutate global process state
    and couple tests to an AnnData internal; building the group directly is
    deterministic and mirrors what real files contain.

    Args:
        parent: The group holding ``name`` (e.g. an ``obs`` group).
        name: An existing string dataset to convert in place.
        masked: How many leading entries to mark as null.
    """
    source = parent[name]
    if not isinstance(source, h5py.Dataset):
        raise TypeError(f"{name!r} is not a dataset — nothing to convert")
    values = source[:]
    attrs = dict(source.attrs)
    del parent[name]

    group = parent.create_group(name)
    # Stamp the children as AnnData does: a real nullable-string-array marks
    # values as string-array and mask as array. Leaving them bare makes the
    # fixture read as an *unstamped* element, which anndata warns about — a
    # different defect from the one these fixtures exist to reproduce.
    written = group.create_dataset("values", data=values)
    written.attrs["encoding-type"] = "string-array"
    written.attrs["encoding-version"] = "0.2.0"
    mask_values = np.zeros(len(values), dtype=bool)
    mask_values[:masked] = True
    mask = group.create_dataset("mask", data=mask_values)
    mask.attrs["encoding-type"] = "array"
    mask.attrs["encoding-version"] = "0.2.0"
    for key, value in attrs.items():
        group.attrs[key] = value
    group.attrs["encoding-type"] = "nullable-string-array"
    group.attrs["encoding-version"] = "0.1.0"


def make_fixed_width_byte_array(parent: h5py.Group, name: str) -> None:
    """Rewrite an existing string dataset as a fixed-width byte array.

    AnnData stamps a numpy ``S``-kind array ``encoding-type: array``, not
    ``string-array`` — so this is a *writable* encoding (a plain Dataset)
    that a guard keyed on the encoding *name* would wrongly refuse. Files in
    the wild carry it; ``read_elem`` hands the values back as raw ``bytes``.

    Args:
        parent: The group holding ``name`` (e.g. an ``obs`` group).
        name: An existing string dataset to convert in place.
    """
    source = parent[name]
    if not isinstance(source, h5py.Dataset):
        raise TypeError(f"{name!r} is not a dataset — nothing to convert")
    encoded = [v.encode("utf-8") for v in source.asstr()[:]]
    # Sized from the data, never a fixed 64: a hard-coded width would truncate
    # longer IDs silently, and a fixture that quietly corrupts its own values
    # is worse than no fixture.
    values = np.array(encoded, dtype=f"S{max((len(v) for v in encoded), default=1)}")
    attrs = dict(source.attrs)
    del parent[name]

    written = parent.create_dataset(name, data=values)
    for key, value in attrs.items():
        written.attrs[key] = value
    written.attrs["encoding-type"] = "array"
    written.attrs["encoding-version"] = "0.2.0"


def make_nullable_index(path, frame: str = "obs", *, masked: int = 0) -> None:
    """Rewrite a dataframe's index in place as a ``nullable-string-array``.

    The open-file-and-convert that every test of this encoding was writing by
    hand, three lines at a time, across six modules. ``frame`` is the group's
    name — ``obs`` or ``var``.

    The index name is read from the attribute directly rather than through
    ``_io.obs_index_name``: a fixture that leans on the code under test cannot
    be trusted to expose that code's bugs.
    """
    with h5py.File(path, "r+") as f:
        group = f[frame]
        assert isinstance(group, h5py.Group), f"{frame!r} is not a dataframe group"
        name = group.attrs.get("_index", "_index")
        make_nullable_string_array(group, name.decode("utf-8") if isinstance(name, bytes) else name, masked=masked)


MATRIX_FORMATS = ("csr", "csc", "dense")


def write_matrix_h5ad(
    path,
    X,
    fmt: str,
    *,
    raw=None,
    var_extra: dict | None = None,
    obs: pd.DataFrame | None = None,
    var_index: Sequence[str] | None = None,
    raw_var_index: Sequence[str] | None = None,
):
    """Write dense ``X`` (and optionally ``raw``) as ``fmt`` — ``csr``, ``csc``, or ``dense``.

    Cell IDs are ``c<i>`` and genes ``g<j>`` unless ``obs`` (a frame whose
    index is the cell IDs), ``var_index``, or ``raw_var_index`` is given.
    ``raw`` names its genes from ``raw_var_index`` when given, else
    ``var_index`` when that is as wide as ``raw``, else ``g<j>``. The
    matrix-check tests build every fixture from dense numpy through
    anndata's own writer, never through the readers under test, so a
    reader's bug cannot hide in its own fixture.
    """
    as_format = {"csr": sp.csr_matrix, "csc": sp.csc_matrix, "dense": np.asarray}
    n_obs, n_var = X.shape
    genes = list(var_index) if var_index is not None else [f"g{j}" for j in range(n_var)]
    adata = ad.AnnData(
        X=as_format[fmt](X),
        obs=obs if obs is not None else pd.DataFrame(index=[f"c{i}" for i in range(n_obs)]),  # pyright: ignore[reportArgumentType]
        var=pd.DataFrame(var_extra or {}, index=genes),  # pyright: ignore[reportArgumentType]
    )
    if raw is not None:
        if raw_var_index is not None:
            raw_genes = list(raw_var_index)
        elif var_index is not None and raw.shape[1] == n_var:
            raw_genes = genes
        else:
            raw_genes = [f"g{j}" for j in range(raw.shape[1])]
        if len(raw_genes) != raw.shape[1]:
            raise ValueError(f"raw has {raw.shape[1]} columns but its var index has {len(raw_genes)} names")
        adata.raw = ad.AnnData(
            X=as_format[fmt](raw),
            var=pd.DataFrame(index=raw_genes),  # pyright: ignore[reportArgumentType]
        )
    adata.write_h5ad(path)
    return path
