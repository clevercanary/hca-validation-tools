"""Tests for the view_data function."""

import anndata as ad
import h5py
import numpy as np
import pytest

from hca_anndata_tools.testing import add_layers, create_sample_h5ad
from hca_anndata_tools.view import view_data


def test_view_obs(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="obs", row_start=0, row_end=5)
    assert result["type"] == "dataframe"
    assert result["slice_shape"] == [5, 4]
    assert result["full_shape"] == [50, 4]
    assert len(result["index"]) == 5


def test_view_obs_columns(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="obs", columns=["sex", "tissue"], row_end=3)
    assert result["type"] == "dataframe"
    assert result["columns"] == ["sex", "tissue"]
    assert result["slice_shape"][0] == 3


def test_view_var(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="var", row_end=5)
    assert result["type"] == "dataframe"
    assert "gene_name" in result["columns"]


def test_view_X(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="X", row_end=3, col_end=5)
    assert result["type"] == "array"
    assert result["slice_shape"] == [3, 5]
    assert result["full_shape"] == [50, 20]


def test_view_obsm(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="obsm", key="X_umap", row_end=5)
    assert result["type"] == "array"
    assert result["full_shape"] == [50, 2]


def test_view_layer(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="layers", key="raw_counts", row_end=3, col_end=5)
    assert result["type"] == "array"
    assert result["slice_shape"] == [3, 5]
    assert result["full_shape"] == [50, 20]
    assert result["dtype"] == "float32"
    stored = ad.read_h5ad(sample_h5ad).layers["raw_counts"]
    np.testing.assert_array_equal(result["data"], stored[:3, :5].toarray())  # pyright: ignore[reportIndexIssue, reportAttributeAccessIssue]


def test_view_dense_layer(sample_h5ad_for_write):
    add_layers(sample_h5ad_for_write)

    result = view_data(
        str(sample_h5ad_for_write), attribute="layers", key="dense", row_start=1, row_end=4, col_start=2, col_end=6
    )

    assert result["full_shape"] == [50, 20]
    assert result["dtype"] == "float64"
    with h5py.File(sample_h5ad_for_write) as f:
        np.testing.assert_array_equal(result["data"], f["layers/dense"][1:4, 2:6])  # pyright: ignore[reportIndexIssue]


_MATRICES: dict[str, tuple[str, str | None]] = {
    "X": ("X", None),
    "counts_csr": ("layers", "counts_csr"),
    "counts_csc": ("layers", "counts_csc"),
    "dense": ("layers", "dense"),
}

# Each pair is read against both axes of the 50 x 20 sample file.
_SLICES = [
    pytest.param(2, 6, id="ordinary"),
    pytest.param(-5, -2, id="both-negative"),
    pytest.param(-5, 1000, id="negative-start-to-the-end"),
    pytest.param(0, -15, id="negative-end"),
    pytest.param(8, 3, id="reversed"),
    pytest.param(-2, -5, id="reversed-negative"),
    pytest.param(15, 1000, id="end-past-the-axis"),
    pytest.param(-1000, 3, id="start-before-the-axis"),
    pytest.param(1000, 2000, id="both-past-the-axis"),
]


@pytest.fixture(scope="module")
def layered_h5ad(tmp_path_factory):
    path = create_sample_h5ad(tmp_path_factory.mktemp("view") / "layered.h5ad")
    add_layers(path)
    return path


@pytest.fixture(scope="module")
def stored(layered_h5ad) -> dict[str, np.ndarray]:
    adata = ad.read_h5ad(layered_h5ad)
    return {
        "X": adata.X.toarray(),  # pyright: ignore[reportOptionalMemberAccess, reportAttributeAccessIssue]
        "counts_csr": adata.layers["counts_csr"].toarray(),
        "counts_csc": adata.layers["counts_csc"].toarray(),
        "dense": np.asarray(adata.layers["dense"]),
    }


def _assert_views(result: dict, expected: np.ndarray) -> None:
    assert "error" not in result, result
    assert result["slice_shape"] == list(expected.shape)
    np.testing.assert_array_equal(np.asarray(result["data"]).reshape(expected.shape), expected)


@pytest.mark.parametrize("name", _MATRICES)
@pytest.mark.parametrize(("start", "end"), _SLICES)
def test_view_slices_rows_as_numpy_does(layered_h5ad, stored, name, start, end):
    attribute, key = _MATRICES[name]

    result = view_data(str(layered_h5ad), attribute, key, row_start=start, row_end=end, col_start=1, col_end=4)

    _assert_views(result, stored[name][start:end, 1:4])


@pytest.mark.parametrize("name", _MATRICES)
@pytest.mark.parametrize(("start", "end"), _SLICES)
def test_view_slices_columns_as_numpy_does(layered_h5ad, stored, name, start, end):
    attribute, key = _MATRICES[name]

    result = view_data(str(layered_h5ad), attribute, key, row_start=1, row_end=4, col_start=start, col_end=end)

    _assert_views(result, stored[name][1:4, start:end])


def test_view_slices_one_dimensional_array_as_numpy_does(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="uns", key="batch_condition", row_start=-1, row_end=5)

    assert result["full_shape"] == [2]
    assert result["data"] == ["batch2"]


def test_view_uns(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="uns")
    assert result["type"] == "dict"
    assert result["data"]["title"] == "Test Dataset"
    assert result["data"]["schema_version"] == "5.1.0"


def test_view_bad_attribute(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="nonexistent")
    assert "error" in result


def test_view_bad_key(sample_h5ad):
    result = view_data(str(sample_h5ad), attribute="obsm", key="nonexistent")
    assert "error" in result


def test_view_missing_file():
    result = view_data("/nonexistent/file.h5ad", attribute="obs")
    assert "error" in result
