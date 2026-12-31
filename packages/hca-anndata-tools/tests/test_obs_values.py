"""Tests for set_obs (#841)."""

from __future__ import annotations

import json
from pathlib import Path

import anndata as ad
import h5py
import numpy as np
import pandas as pd
import pytest
import scipy.sparse as sp

from hca_anndata_tools import _obs_column, compare_h5ad, set_obs
from hca_anndata_tools._io import _has_old_layout, read_obs_column_names
from hca_anndata_tools.testing import make_fixed_width_byte_array
from hca_anndata_tools.write import EDIT_LOG_KEY

COLUMN = "ambient_count_correction"
SOURCES = ["a", "a", "b", "b", "c"]
CURRENT = ["decontX", "decontX", None, None, "none"]


@pytest.fixture
def write(tmp_path):
    """Write a five-cell file with an ``X``, a ``raw.X`` and a layer, and the obs columns given."""

    def _write(obs: dict, uns: dict | None = None) -> Path:
        frame = pd.DataFrame(obs, index=pd.Index([f"cell_{i}" for i in range(5)]))
        counts = sp.random(5, 4, density=0.6, format="csr", dtype=np.float32, random_state=1)
        adata = ad.AnnData(X=counts, obs=frame, uns=uns or {}, layers={"counts": counts.copy()})
        adata.raw = adata.copy()
        path = tmp_path / "file.h5ad"
        adata.write_h5ad(path)
        return path

    return _write


def _make_old_categorical(f: h5py.File, name: str) -> None:
    """Store an obs column as anndata did before 0.8: codes, with a reference to ``__categories``."""
    obs = f["obs"]
    codes, categories = obs[name]["codes"][:], obs[name]["categories"][:]
    del obs[name]
    stored = obs.require_group("__categories").create_dataset(name, data=categories, dtype=h5py.string_dtype())
    stored.attrs["ordered"] = False
    obs[name] = codes
    obs[name].attrs["categories"] = stored.ref
    obs.attrs["encoding-version"] = "0.1.0"


def _values(result: dict) -> list:
    assert "error" not in result, result
    column = ad.read_h5ad(result["output_path"]).obs[COLUMN]
    assert isinstance(column.dtype, pd.CategoricalDtype)
    return [None if pd.isna(v) else v for v in column]


# --- Writing ---------------------------------------------------------------


def test_one_value_replaces_every_cell(write):
    result = set_obs(str(write({COLUMN: CURRENT})), COLUMN, value="none")
    assert _values(result) == ["none"] * 5
    assert result["created"] is False
    assert result["changes"] == [
        {"from": "decontX", "to": "none", "cells": 2},
        {"from": None, "to": "none", "cells": 2},
    ]
    assert result["kept"] == {"none": 1}


def test_one_value_creates_a_missing_column(write):
    result = set_obs(str(write({"source_dataset": SOURCES})), COLUMN, value="unknown")
    assert _values(result) == ["unknown"] * 5
    assert result["created"] is True
    assert result["changes"] == [{"from": None, "to": "unknown", "cells": 5}] and result["kept"] == {}
    assert read_obs_column_names(result["output_path"]) == ["source_dataset", COLUMN]


def test_a_mapping_changes_the_mapped_cells_and_keeps_the_others(write):
    path = write({"source_dataset": SOURCES, COLUMN: CURRENT})
    mapping = {"a": "decontx", "b": "unknown"}
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping=mapping)
    assert _values(result) == ["decontx", "decontx", "unknown", "unknown", "none"]

    recorded = {
        "column": COLUMN,
        "value": None,
        "by": "source_dataset",
        "mapping": mapping,
        "created": False,
        "changes": [{"from": "decontX", "to": "decontx", "cells": 2}, {"from": None, "to": "unknown", "cells": 2}],
        "kept": {"none": 1},
    }
    assert {k: v for k, v in result.items() if k != "output_path"} == recorded
    entry = json.loads(ad.read_h5ad(result["output_path"]).uns["provenance"][EDIT_LOG_KEY])[-1]
    assert entry["operation"] == "set_obs" and entry["details"] == recorded
    assert entry["description"] == f"Set obs['{COLUMN}'] in 4 cells, mapped by obs['source_dataset']"


def test_a_mapping_that_covers_every_cell_creates_a_missing_column(write):
    path = write({"source_dataset": SOURCES})
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "soupx", "b": "other", "c": "none"})
    assert _values(result) == ["soupx", "soupx", "other", "other", "none"]


def test_mapping_the_column_by_itself_corrects_a_spelling(write):
    path = write({COLUMN: ["soupX", "soupX", "none", "none", "none"]})
    result = set_obs(str(path), COLUMN, by=COLUMN, mapping={"soupX": "soupx"})
    assert _values(result) == ["soupx", "soupx", "none", "none", "none"]


@pytest.mark.parametrize(
    ("groups", "key"),
    [
        ([1, 1, 2, 2, 3], "2"),
        ([1, None, 2, 2, 3], "2.0"),
        ([False, False, True, True, False], "True"),
    ],
    ids=["whole-number", "whole-number-with-a-blank", "boolean"],
)
def test_a_key_matches_a_number_or_boolean_by_its_text(write, groups, key):
    path = write({"group": groups, COLUMN: ["none"] * 5})
    result = set_obs(str(path), COLUMN, by="group", mapping={key: "soupx"})
    assert _values(result) == ["none", "none", "soupx", "soupx", "none"]


def test_values_stored_as_bytes_are_read_as_text(write):
    path = write({"source_dataset": SOURCES, COLUMN: ["none"] * 5})
    with h5py.File(path, "r+") as f:
        for name in ("source_dataset", COLUMN):
            make_fixed_width_byte_array(f["obs"][name], "categories")
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "soupx"})
    assert _values(result) == ["soupx", "soupx", "none", "none", "none"]
    assert result["kept"] == {"none": 3}


def test_a_cell_with_no_group_keeps_its_value(write):
    path = write({"source_dataset": ["a", None, "a", None, "a"], COLUMN: ["none"] * 5})
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "soupx"})
    assert _values(result) == ["soupx", "none", "soupx", "none", "soupx"]


def test_only_the_column_its_colors_and_the_edit_log_change(write):
    colors = {f"{COLUMN}_colors": np.array(["#000000", "#ffffff"], dtype=object), "title": "t"}
    path = write({"first": SOURCES, COLUMN: CURRENT, "last": SOURCES}, uns=colors)
    output = set_obs(str(path), COLUMN, value="none")["output_path"]

    assert read_obs_column_names(output) == ["first", COLUMN, "last"]
    assert f"{COLUMN}_colors" not in ad.read_h5ad(output).uns
    ignore = [f"obs/{COLUMN}", f"uns/{COLUMN}_colors", "uns/provenance"]
    compared = compare_h5ad(str(path), output, ignore=ignore)
    assert compared["equal"] is True, compared


@pytest.mark.filterwarnings("ignore::anndata.OldFormatWarning")
def test_a_file_in_a_layout_older_than_anndata_08(write):
    path = write({"source_dataset": SOURCES, COLUMN: CURRENT})
    with h5py.File(path, "r+") as f:
        _make_old_categorical(f, "source_dataset")
        _make_old_categorical(f, COLUMN)
        for stamp in ("encoding-type", "encoding-version"):
            del f.attrs[stamp]
        assert _has_old_layout(f)
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "decontx", "b": "unknown"})
    assert _values(result) == ["decontx", "decontx", "unknown", "unknown", "none"]
    assert result["changes"][0]["from"] == "decontX"


def test_a_second_edit_starts_from_the_latest_snapshot_and_retires_it(write):
    path = write({"source_dataset": SOURCES, COLUMN: CURRENT})
    first = set_obs(str(path), COLUMN, value="none")["output_path"]
    second = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "soupx"})
    assert _values(second) == ["soupx", "soupx", "none", "none", "none"]
    assert path.exists() and not Path(first).exists()


def test_no_matrix_is_read(write, h5_reads):
    path = write({"source_dataset": SOURCES, COLUMN: CURRENT})
    h5_reads.clear()
    result = set_obs(str(path), COLUMN, value="none")
    assert "output_path" in result
    names = {read.name for read in h5_reads}
    assert any(name.startswith("obs/") for name in names)
    assert [name for name in names if name.startswith(("X", "raw/X", "layers/"))] == []


# --- When no value would change ---------------------------------------------

SAME_VALUES = pytest.mark.parametrize(
    "request_",
    [{"value": "none"}, {"by": "source_dataset", "mapping": {"a": "none"}}],
    ids=["value", "mapping"],
)


@SAME_VALUES
def test_a_column_stored_as_plain_text_becomes_a_categorical(write, request_):
    path = write({"source_dataset": SOURCES, COLUMN: ["none"] * 5})
    with h5py.File(path, "r+") as f:
        del f["obs"][COLUMN]
        ad.io.write_elem(f["obs"], COLUMN, np.array(["none"] * 5, dtype=object))
    result = set_obs(str(path), COLUMN, **request_)
    assert _values(result) == ["none"] * 5
    assert (result["created"], result["changes"], result["kept"]) == (False, [], {"none": 5})
    log = json.loads(ad.read_h5ad(result["output_path"]).uns["provenance"][EDIT_LOG_KEY])
    assert log[-1]["description"] == f"Stored obs['{COLUMN}'] as a categorical, with no value changed"


@SAME_VALUES
def test_no_file_is_written_when_no_cell_would_change(write, no_snapshot, request_):
    path = write({"source_dataset": SOURCES, COLUMN: ["none"] * 5})
    result = set_obs(str(path), COLUMN, **request_)
    assert result == {"skipped": True, "reason": f"No cell of obs['{COLUMN}'] would change"}
    assert no_snapshot(path)


UNSET = "Give either value, or both by and a mapping"


@pytest.mark.parametrize(
    ("request_", "says"),
    [
        ({"column": "title", "value": "none"}, f"set_obs does not set obs['title']. It sets only: {COLUMN}"),
        ({}, UNSET),
        ({"value": "none", "by": "source_dataset", "mapping": {"a": "none"}}, UNSET),
        ({"value": "none", "by": "source_dataset"}, UNSET),
        ({"value": "none", "mapping": {"a": "none"}}, UNSET),
        ({"mapping": {"a": "none"}}, UNSET),
        ({"by": "source_dataset"}, UNSET),
        ({"by": "source_dataset", "mapping": {}}, UNSET),
        ({"value": "SoupX"}, f"Not allowed in obs['{COLUMN}']: 'SoupX'. Allowed values: none, soupx, cellbender,"),
        ({"by": "source_dataset", "mapping": {"a": "none", "b": ""}}, f"Not allowed in obs['{COLUMN}']: ''."),
        ({"by": "absent", "mapping": {"a": "none"}}, "no obs column 'absent' to map by"),
        ({"by": "/obs/source_dataset", "mapping": {"a": "none"}}, "no obs column '/obs/source_dataset' to map by"),
        ({"by": "source_dataset", "mapping": {"A": "none"}}, "No cell has these values in obs['source_dataset']: 'A'"),
    ],
)
def test_a_wrong_request_is_refused(write, no_snapshot, request_, says):
    path = write({"source_dataset": SOURCES, COLUMN: ["none"] * 5})
    result = set_obs(str(path), **{"column": COLUMN, **request_})
    assert set(result) == {"error"} and says in result["error"]
    assert no_snapshot(path)


def test_a_key_naming_a_category_no_cell_holds_is_refused(write, no_snapshot):
    path = write({"source_dataset": pd.Categorical(SOURCES, categories=["a", "b", "c", "unused"])})
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"unused": "none"})
    assert result == {"error": "No cell has these values in obs['source_dataset']: 'unused'"}
    assert no_snapshot(path)


def test_cells_left_with_a_value_that_is_not_allowed_are_refused(write, no_snapshot):
    path = write({"source_dataset": ["a", "a", "b", None, "c"], COLUMN: ["decontX", "decontX", None, None, "none"]})
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"c": "soupx"})
    assert set(result) == {"error"}
    assert "'decontX' in 2 cells (source_dataset 'a': 2)" in result["error"]
    assert "blank in 2 cells (source_dataset 'b': 1, blank: 1)" in result["error"]
    assert "by another column if their 'source_dataset' is blank" in result["error"]
    assert no_snapshot(path)


def test_a_mapping_that_misses_cells_cannot_create_the_column(write, no_snapshot):
    path = write({"source_dataset": SOURCES})
    result = set_obs(str(path), COLUMN, by="source_dataset", mapping={"a": "none"})
    assert "blank in 3 cells (source_dataset 'b': 2, 'c': 1)" in result["error"]
    assert no_snapshot(path)


def test_a_long_list_of_values_is_cut_short(write):
    path = write({"sample": ["s"] * 5, COLUMN: list("vwxyz")})
    adata = ad.read_h5ad(path)
    adata = ad.concat([adata, adata[:2]], index_unique="-", keys=["1", "2"])
    adata.obs[COLUMN] = list("tuvwxyz")
    adata.write_h5ad(path)
    result = set_obs(str(path), COLUMN, by=COLUMN, mapping={"z": "none"})
    assert "'x' in 1 cell (" in result["error"] and "'y'" not in result["error"]
    assert " and 1 more. Allowed" in result["error"]


def test_a_long_list_of_groups_is_cut_short(write):
    path = write({"sample": [f"s{i}" for i in range(5)]})
    result = set_obs(str(path), COLUMN, by="sample", mapping={f"t{i}": "none" for i in range(7)})
    assert "'t0', 't1', 't2', 't3', 't4' and 2 more" in result["error"]


@pytest.mark.parametrize(
    ("uns", "says"),
    [
        ({"schema_version": "5.2.0"}, "declares CellxGENE schema 5.2.0"),
        ({"cellannotation_schema_version": "1.0.0"}, "deprecated top-level CAP layout"),
    ],
    ids=["schema-version", "legacy-cap-layout"],
)
def test_an_export_is_refused(write, no_snapshot, uns, says):
    path = write({COLUMN: CURRENT}, uns=uns)
    result = set_obs(str(path), COLUMN, value="none")
    assert set(result) == {"error"} and says in result["error"]
    assert no_snapshot(path)


def test_an_obs_table_stored_as_one_dataset_is_refused(write, no_snapshot):
    path = write({"source_dataset": SOURCES})
    with h5py.File(path, "r+") as f:
        del f["obs"]
        f["obs"] = np.array([(f"cell_{i}".encode(),) for i in range(5)], dtype=[("index", "S6")])
        del f.attrs["encoding-type"], f.attrs["encoding-version"]
    result = set_obs(str(path), COLUMN, value="none")
    assert result == {"error": "obs is not a group — the file predates the modern h5ad layout"}
    assert no_snapshot(path)


def test_a_missing_file_is_refused(tmp_path):
    assert "File not found" in set_obs(str(tmp_path / "absent.h5ad"), COLUMN, value="none")["error"]


def test_a_column_that_reads_back_differently_discards_the_snapshot(write, no_snapshot, monkeypatch):
    path = write({COLUMN: CURRENT})
    write_elem = _obs_column.write_elem

    def write_then_tamper(obs, column, values):
        write_elem(obs, column, values)
        obs[column]["codes"][0] = -1

    monkeypatch.setattr(_obs_column, "write_elem", write_then_tamper)
    result = set_obs(str(path), COLUMN, value="none")
    assert f"obs['{COLUMN}'] read back differently" in result["error"]
    assert no_snapshot(path)
