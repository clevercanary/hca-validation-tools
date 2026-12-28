"""Tests for compare_h5ad."""

import shutil
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import pytest
from anndata.io import write_elem

from hca_anndata_tools import _pieces, compare
from hca_anndata_tools.compare import compare_h5ad
from hca_anndata_tools.testing import create_sample_h5ad, create_truncated_h5ad, make_nullable_string_array

PIECE = 11


@pytest.fixture
def source(tmp_path, monkeypatch) -> str:
    """The sample file, compared ``PIECE`` values at a time."""
    monkeypatch.setattr(_pieces, "PIECE_VALUES", PIECE)
    return str(create_sample_h5ad(tmp_path / "source.h5ad"))


@pytest.fixture
def target(source, tmp_path) -> str:
    """A byte copy of ``source`` for a test to change."""
    return str(shutil.copy(source, tmp_path / "target.h5ad"))


def _write(path: str, key: str, value) -> None:
    """Write ``value`` at ``key``, in place of what is there."""
    parent, _, name = key.rpartition("/")
    with h5py.File(path, "a") as f:
        write_elem(f[parent], name, value)  # pyright: ignore[reportArgumentType]


def _add_column(path: str, name: str, values) -> None:
    _write(path, f"obs/{name}", values)
    with h5py.File(path, "a") as f:
        order = [*f["obs"].attrs["column-order"], name]  # pyright: ignore[reportGeneralTypeIssues]
        f["obs"].attrs["column-order"] = np.array(order, dtype=object)


def _differences(source: str, target: str, **kwargs) -> list[dict]:
    result = compare_h5ad(source, target, **kwargs)
    assert result["equal"] is False, result
    return result["differences"]


def test_equal_files_compare_equal(source, target):
    result = compare_h5ad(source, target)

    assert result == {
        "source": source,
        "target": target,
        "equal": True,
        # X and the layer: 300 values, 300 indices and 51 row pointers each. obs: 5 x 50.
        # var: 3 x 20. obsm: 100 + 500. uns: 1 + 1 + 2.
        "elements_compared": 15,
        "values_compared": 2216,
        "differences": [],
        "encoding_differences": [],
        "only_in_source": [],
        "only_in_target": [],
        "counts": {"differences": 0, "encoding_differences": 0, "only_in_source": 0, "only_in_target": 0},
        "ignored": [],
    }


def test_compression_and_chunks_are_not_compared(source, target):
    with h5py.File(target, "a") as f:
        values = f["X/data"][()]  # pyright: ignore[reportIndexIssue]
        del f["X/data"]
        f.create_dataset("X/data", data=values, compression="gzip", chunks=(7,))

    assert compare_h5ad(source, target)["equal"] is True


def test_a_changed_value_in_the_last_piece_of_a_sparse_matrix(source, target):
    with h5py.File(target, "a") as f:
        last = len(f["X/data"]) - 1  # pyright: ignore[reportArgumentType]
        assert last % PIECE
        f["X/data"][last] += 1  # pyright: ignore[reportIndexIssue]

    assert _differences(source, target) == [{"path": "X", "reason": f"data: values differ, first at index ({last},)"}]


def test_a_changed_value_in_the_last_row_of_a_dense_array(source, target):
    with h5py.File(target, "a") as f:
        f["obsm/X_pca"][49, 9] += 1  # pyright: ignore[reportIndexIssue]

    assert _differences(source, target) == [{"path": "obsm/X_pca", "reason": "values differ, first at index (49, 9)"}]


def test_a_changed_obs_value(source, target):
    with h5py.File(target, "a") as f:
        codes = f["obs/sex/codes"]
        codes[4] = (codes[4] + 1) % 3  # pyright: ignore[reportIndexIssue, reportOperatorIssue]

    assert _differences(source, target) == [{"path": "obs/sex", "reason": "values differ, first at index (4,)"}]


def test_nan_equals_nan_and_nothing_else(source, target):
    for path in (source, target):
        with h5py.File(path, "a") as f:
            f["X/data"][3] = np.nan  # pyright: ignore[reportIndexIssue]
            f["obs/sex/codes"][2] = -1  # pyright: ignore[reportIndexIssue]
    assert compare_h5ad(source, target)["equal"] is True

    with h5py.File(target, "a") as f:
        f["X/data"][3] = 0  # pyright: ignore[reportIndexIssue]
        f["obs/sex/codes"][2] = 0  # pyright: ignore[reportIndexIssue]
    assert _differences(source, target) == [
        {"path": "X", "reason": "data: values differ, first at index (3,)"},
        {"path": "obs/sex", "reason": "values differ, first at index (2,)"},
    ]


def test_an_element_in_one_file_only(source, target):
    with h5py.File(target, "a") as f:
        del f["obs/n_counts"]
        f["obs"].attrs["column-order"] = np.array(["sex", "tissue", "cell_type"], dtype=object)
    _write(target, "uns/extra", 1)
    _write(target, "uns/nested", {"a": 1})

    result = compare_h5ad(source, target)

    assert result["equal"] is False
    assert result["only_in_source"] == ["obs/n_counts"]
    assert result["only_in_target"] == ["uns/extra", "uns/nested"]
    assert result["differences"] == []
    assert result["counts"] == {"differences": 0, "encoding_differences": 0, "only_in_source": 1, "only_in_target": 2}


def test_a_column_of_another_type_or_in_the_target_only(source, target):
    with h5py.File(source) as f:
        counts = f["obs/n_counts"][()]  # pyright: ignore[reportIndexIssue]
    _write(target, "obs/n_counts", counts.astype(np.float64))  # pyright: ignore[reportAttributeAccessIssue]
    _add_column(target, "note", pd.Categorical(["a", "b"] * 25))

    result = compare_h5ad(source, target)

    assert result["differences"] == [{"path": "obs/n_counts", "reason": "type float32 in source, float64 in target"}]
    assert result["only_in_target"] == ["obs/note"]

    result = compare_h5ad(source, target, ignore=["obs/n_counts", "obs/note"])

    assert result["equal"] is True, result
    assert result["ignored"] == ["obs/n_counts", "obs/note"]


def test_ignored_columns_take_no_part_in_the_column_order(source, target):
    with h5py.File(target, "a") as f:
        f["obs"].attrs["column-order"] = np.array(["n_counts", "sex", "tissue", "cell_type"], dtype=object)
    assert compare_h5ad(source, target, ignore=["obs/n_counts"])["equal"] is True

    _add_column(target, "note", pd.Categorical(["a", "b"] * 25))
    with h5py.File(target, "a") as f:
        f["obs"].attrs["column-order"] = np.array(["tissue", "sex", "cell_type", "n_counts", "note"], dtype=object)
    assert _differences(source, target, ignore=["obs/note"]) == [{"path": "obs", "reason": "column order differs"}]


def _table(index) -> pd.DataFrame:
    return pd.DataFrame({"a": [1, 2]}, index=index)


def test_a_categorical_index(source, target):
    _write(source, "uns/table", _table(["x", "y"]))
    _write(target, "uns/table", _table(pd.CategoricalIndex(["x", "y"], categories=["x", "y"])))

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert result["encoding_differences"] == [
        {"path": "uns/table", "reason": "index: string-array in source, categorical in target"}
    ]

    _write(source, "uns/table", _table(pd.CategoricalIndex(["x", "y"], categories=["y", "x"])))

    assert _differences(source, target) == [{"path": "uns/table", "reason": "index: categories differ"}]


def test_a_nullable_string_column_against_the_same_values_as_a_categorical(source, target):
    notes = ["a", "b"] * 25
    _add_column(source, "note", np.array(notes, dtype=object))
    with h5py.File(source, "a") as f:
        make_nullable_string_array(f["obs"], "note")  # pyright: ignore[reportArgumentType]
    _add_column(target, "note", pd.Categorical(notes))

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert result["encoding_differences"] == [
        {"path": "obs/note", "reason": "nullable-string-array in source, categorical in target"}
    ]


def test_nullable_numbers_of_another_type(source, target):
    _write(source, "uns/ages", pd.array([1, None, 3], dtype="Int32"))
    _write(target, "uns/ages", pd.array([1, None, 3], dtype="Int64"))
    _add_column(source, "age", pd.array([1, None] * 25, dtype="Int32"))
    _add_column(target, "age", pd.array([1, None] * 25, dtype="Int64"))

    assert _differences(source, target) == [
        {"path": "obs/age", "reason": "type Int32 in source, Int64 in target"},
        {"path": "uns/ages", "reason": "type Int32 in source, Int64 in target"},
    ]


def test_an_ignored_index_is_not_compared(source, target):
    with h5py.File(target, "a") as f:
        f["obs/_index"][7] = "another cell"  # pyright: ignore[reportIndexIssue]

    result = compare_h5ad(source, target, ignore=["obs/_index"])

    assert result["equal"] is True, result
    assert (result["ignored"], result["elements_compared"]) == (["obs/_index"], 14)


def test_a_single_value_is_not_a_one_element_array(source, target):
    _write(source, "uns/threshold", 1.0)
    _write(target, "uns/threshold", np.array([1.0]))

    assert _differences(source, target) == [{"path": "uns/threshold", "reason": "shape () in source, (1,) in target"}]


def test_a_group_that_holds_only_ignored_elements_equals_an_absent_one(source, target):
    _write(target, "uns/log", {"entries": [1, 2], "nested": {"more": 3}})

    result = compare_h5ad(source, target, ignore=["uns/log/entries", "uns/log/nested/more"])

    assert result["equal"] is True, result
    assert result["only_in_target"] == []
    assert result["encoding_differences"] == [
        {"path": "uns/log", "reason": "a group that holds only ignored elements in target, absent in source"}
    ]

    result = compare_h5ad(source, target, ignore=["uns/log/entries"])

    assert (result["equal"], result["only_in_target"]) == (False, ["uns/log"])


def test_the_same_columns_in_another_order(source, target):
    with h5py.File(target, "a") as f:
        f["obs"].attrs["column-order"] = np.array(["n_counts", "sex", "tissue", "cell_type"], dtype=object)

    assert _differences(source, target) == [{"path": "obs", "reason": "column order differs"}]


def test_another_index(source, target):
    with h5py.File(target, "a") as f:
        f["obs/_index"][7] = "another cell"  # pyright: ignore[reportIndexIssue]
        f["var"].move("_index", "gene_ids")  # pyright: ignore[reportAttributeAccessIssue]
        f["var"].attrs["_index"] = "gene_ids"

    assert _differences(source, target) == [
        {"path": "obs", "reason": "index: values differ, first at index (7,)"},
        {"path": "var", "reason": "index: named None in source, 'gene_ids' in target"},
    ]


def test_dataframe_attributes_stored_as_bytes_equal_the_same_text(source, target):
    with h5py.File(source, "a") as f:
        for frame in ("obs", "var"):
            attrs = f[frame].attrs
            attrs["column-order"] = np.array(attrs["column-order"], dtype="S")
            attrs["_index"] = np.bytes_(b"_index")

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert result["elements_compared"] == 15


def test_an_empty_group_equals_an_absent_one(source, target):
    with h5py.File(source, "a") as f:
        assert [len(f[name]) for name in ("obsp", "varm", "varp")] == [0, 0, 0]  # pyright: ignore[reportArgumentType]
        del f["obsp"], f["varm"]
    with h5py.File(target, "a") as f:
        del f["varp"]

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert result["encoding_differences"] == [
        {"path": "obsp", "reason": "an empty group in target, absent in source"},
        {"path": "varm", "reason": "an empty group in target, absent in source"},
        {"path": "varp", "reason": "an empty group in source, absent in target"},
    ]
    assert (result["only_in_source"], result["only_in_target"]) == ([], [])


def _to_the_dataframe_layout_before_anndata_0_8(path: str) -> None:
    """Rewrite ``obs`` so that each categorical is a codes dataset that points into ``obs/__categories``."""
    with h5py.File(path, "a") as f:
        obs = f["obs"]
        categories = obs.create_group("__categories")  # pyright: ignore[reportAttributeAccessIssue]
        for name in ("sex", "tissue", "cell_type"):
            codes, labels = obs[f"{name}/codes"][()], obs[f"{name}/categories"].asstr()[()]  # pyright: ignore[reportIndexIssue, reportAttributeAccessIssue]
            del obs[name]  # pyright: ignore[reportIndexIssue]
            stored = categories.create_dataset(name, data=np.array(labels, dtype=object), dtype=h5py.string_dtype())
            stored.attrs["ordered"] = False
            obs.create_dataset(name, data=codes).attrs["categories"] = stored.ref  # pyright: ignore[reportAttributeAccessIssue]
        obs.attrs["encoding-version"] = "0.1.0"
        for name in ("_index", "n_counts"):
            for stamp in ("encoding-type", "encoding-version"):
                del obs[name].attrs[stamp]  # pyright: ignore[reportIndexIssue]


@pytest.mark.filterwarnings("ignore::anndata.OldFormatWarning")
def test_a_dataframe_in_the_layout_before_anndata_0_8(source, target):
    _to_the_dataframe_layout_before_anndata_0_8(source)

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert (result["only_in_source"], result["elements_compared"]) == ([], 15)
    assert result["encoding_differences"] == [
        {"path": "obs", "reason": "index: None in source, string-array in target"},
        {"path": "obs/cell_type", "reason": "None in source, categorical in target"},
        {"path": "obs/n_counts", "reason": "None in source, array in target"},
        {"path": "obs/sex", "reason": "None in source, categorical in target"},
        {"path": "obs/tissue", "reason": "None in source, categorical in target"},
    ]

    with h5py.File(target, "a") as f:
        codes = f["obs/sex/codes"]
        codes[4] = (codes[4] + 1) % 3  # pyright: ignore[reportIndexIssue, reportOperatorIssue]

    assert _differences(source, target) == [{"path": "obs/sex", "reason": "values differ, first at index (4,)"}]


def test_a_different_shape(source, target):
    _write(target, "obsm/X_umap", np.zeros((50, 3), dtype=np.float32))
    with h5py.File(target, "a") as f:
        f["X"].attrs["shape"] = (50, 21)

    assert _differences(source, target) == [
        {"path": "X", "reason": "shape (50, 20) in source, (50, 21) in target"},
        {"path": "obsm/X_umap", "reason": "shape (50, 2) in source, (50, 3) in target"},
    ]


def test_a_different_type(source, target):
    with h5py.File(source) as f:
        values = f["obsm/X_umap"][()]  # pyright: ignore[reportIndexIssue]
    _write(target, "obsm/X_umap", values.astype(np.float64))  # pyright: ignore[reportAttributeAccessIssue]

    assert _differences(source, target) == [
        {"path": "obsm/X_umap", "reason": "type float32 in source, float64 in target"}
    ]


def test_the_same_values_in_another_encoding_are_equal_and_listed(source, target):
    notes = ["a", "b"] * 25
    _add_column(source, "note", np.array(notes, dtype=object))
    _add_column(target, "note", pd.Categorical(notes))

    result = compare_h5ad(source, target)

    assert result["equal"] is True
    assert result["encoding_differences"] == [
        {"path": "obs/note", "reason": "string-array in source, categorical in target"}
    ]
    assert result["counts"]["encoding_differences"] == 1


def test_another_encoding_with_another_value_is_a_difference(source, target):
    notes = ["a", "b"] * 25
    _add_column(source, "note", np.array(notes, dtype=object))
    _add_column(target, "note", pd.Categorical(["a", *notes[1:-1], "a"]))

    assert _differences(source, target) == [{"path": "obs/note", "reason": "values differ, first at index (49,)"}]


def test_the_same_values_with_other_categories_are_a_difference(source, target):
    for path, categories in ((source, ["a", "b"]), (target, ["b", "a"])):
        _add_column(path, "note", pd.Categorical(["a", "b"] * 25, categories=categories))

    assert _differences(source, target) == [{"path": "obs/note", "reason": "categories differ"}]


def test_a_nullable_column_compares_a_missing_value_as_equal_to_a_missing_value(source, target):
    _write(source, "uns/ages", pd.array([1, None, 3], dtype="Int64"))
    _write(target, "uns/ages", pd.array([1, None, 3], dtype="Int64"))
    assert compare_h5ad(source, target)["equal"] is True

    _write(target, "uns/ages", pd.array([1, 2, 3], dtype="Int64"))
    assert _differences(source, target) == [{"path": "uns/ages", "reason": "values differ, first at index (1,)"}]


def _ranked(score: float, fields: tuple[str, str] = ("names", "scores")) -> np.ndarray:
    return np.array([("g1", 1.5), ("g2", score)], dtype=[(fields[0], "O"), (fields[1], "f4")])


def test_a_table_of_named_fields_is_compared_field_by_field(source, target):
    _write(source, "uns/ranked", _ranked(np.nan))
    _write(target, "uns/ranked", _ranked(np.nan))
    assert compare_h5ad(source, target)["equal"] is True

    _write(target, "uns/ranked", _ranked(2.5))
    assert _differences(source, target) == [
        {"path": "uns/ranked", "reason": "scores: values differ, first at index (1,)"}
    ]

    _write(target, "uns/ranked", _ranked(np.nan, fields=("names", "pvals")))
    assert _differences(source, target) == [
        {"path": "uns/ranked", "reason": "fields ('names', 'scores') in source, ('names', 'pvals') in target"}
    ]


def test_a_failure_nobody_decided_is_returned_with_its_traceback(source, target, monkeypatch):
    def fail(*args):
        raise OSError("disk went away")

    monkeypatch.setattr(compare, "_compare", fail)

    result = compare_h5ad(source, target)

    assert result["error"] == "OSError: disk went away"
    assert "disk went away" in result["traceback"]


def test_a_string_array_of_another_length(source, target):
    _write(target, "uns/batch_condition", np.array(["batch1"], dtype=object))

    assert _differences(source, target) == [
        {"path": "uns/batch_condition", "reason": "shape (2,) in source, (1,) in target"}
    ]


def test_a_matrix_stored_another_way(source, target):
    with h5py.File(target, "a") as f:
        f["X"].attrs["encoding-type"] = "csc_matrix"
    _write(target, "layers/raw_counts", np.zeros((50, 20), dtype=np.float32))
    _write(target, "uns/title", {"nested": "Test Dataset"})

    assert _differences(source, target) == [
        {"path": "X", "reason": "csr in source, csc in target"},
        {"path": "layers/raw_counts", "reason": "csr_matrix in source, array in target"},
        {"path": "uns/title", "reason": "string in source, dict in target"},
    ]


def _to_the_layout_before_anndata_0_8(path: str, matrix: str) -> None:
    with h5py.File(path, "a") as f:
        attrs = f[matrix].attrs
        attrs["h5sparse_format"] = "csr"
        attrs["h5sparse_shape"] = attrs["shape"]
        for stamp in ("encoding-type", "encoding-version", "shape"):
            del attrs[stamp]


@pytest.mark.filterwarnings("ignore::anndata.OldFormatWarning")
def test_a_sparse_matrix_in_the_layout_before_anndata_0_8(source, target):
    _to_the_layout_before_anndata_0_8(source, "layers/raw_counts")

    result = compare_h5ad(source, target)

    assert result["equal"] is True, result
    assert result["encoding_differences"] == [
        {"path": "layers/raw_counts", "reason": "None in source, csr_matrix in target"}
    ]

    _to_the_layout_before_anndata_0_8(target, "layers/raw_counts")
    with h5py.File(target, "a") as f:
        f["layers/raw_counts/data"][0] += 1  # pyright: ignore[reportIndexIssue]

    assert _differences(source, target) == [
        {"path": "layers/raw_counts", "reason": "data: values differ, first at index (0,)"}
    ]


def test_ignore_skips_an_element_and_everything_beneath_it(source, target):
    _write(target, "uns/title", "Another title")

    assert _differences(source, target) == [{"path": "uns/title", "reason": "values differ, first at index (0,)"}]

    result = compare_h5ad(source, target, ignore=["/uns/"])

    assert result["equal"] is True
    assert result["ignored"] == ["uns"]
    assert result["elements_compared"] == 12


def test_lists_are_capped_and_counts_are_not(source, target, monkeypatch):
    monkeypatch.setattr(compare, "_MAX_LISTED", 1)
    with h5py.File(target, "a") as f:
        f["obsm/X_umap"][0, 0] += 1  # pyright: ignore[reportIndexIssue]
        f["obsm/X_pca"][0, 0] += 1  # pyright: ignore[reportIndexIssue]
    for name in ("a", "b"):
        _write(target, f"uns/{name}", 1)

    result = compare_h5ad(source, target)

    assert [d["path"] for d in result["differences"]] == ["obsm/X_pca"]
    assert result["only_in_target"] == ["uns/a"]
    assert result["counts"] == {"differences": 2, "encoding_differences": 0, "only_in_source": 0, "only_in_target": 2}


def test_reads_the_file_named_not_its_latest_snapshot(source, target):
    snapshot = str(Path(source).with_name("source-edit-2026-01-02-03-04-05.h5ad"))
    shutil.copy(source, snapshot)
    with h5py.File(snapshot, "a") as f:
        f["X/data"][0] += 1  # pyright: ignore[reportIndexIssue]

    assert compare_h5ad(source, target)["equal"] is True
    assert _differences(source, snapshot) == [{"path": "X", "reason": "data: values differ, first at index (0,)"}]


def test_an_unopenable_snapshot_does_not_refuse_the_file_named(source, target):
    create_truncated_h5ad(Path(source).with_name("source-edit-2026-01-02-03-04-05.h5ad"), Path(source))

    assert compare_h5ad(source, target)["equal"] is True


@pytest.mark.parametrize("missing", ["source", "target"])
def test_a_missing_file(source, target, tmp_path, missing):
    absent = str(tmp_path / "absent.h5ad")
    paths = {"source_path": source, "target_path": target, f"{missing}_path": absent}

    assert compare_h5ad(**paths) == {"error": f"File not found: {absent}"}


def test_a_path_that_is_not_an_h5ad(source, tmp_path):
    assert compare_h5ad(source, str(tmp_path / "store.zarr")) == {"error": "Only .h5ad files supported (not zarr)"}
