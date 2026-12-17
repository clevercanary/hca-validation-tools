"""Tests for backfill_obs_from_source."""

import json
from pathlib import Path

import anndata as ad
import h5py
import numpy as np
import pandas as pd
import pytest

from hca_anndata_tools import backfill
from hca_anndata_tools._io import _codes_dtype
from hca_anndata_tools.backfill import backfill_obs_from_source
from hca_anndata_tools.testing import (
    assert_no_snapshot_written,
    create_sample_h5ad,
    make_nullable_index,
    make_nullable_string_array,
    make_plain_string_column,
)

# The canonical scenario, one row per case the tool must handle:
#
#   cell  target lib   source lib   expectation
#   c1    NaN          L1           filled (from NaN)
#   c2    "unknown"    L2           filled (from placeholder)
#   c3    L9           ""           already_set (source missing — no conflict)
#   c4    L1           L2           already_set + conflict (reported, not written)
#   c5    NaN          (absent)     unmatched
#   c6    ""           (absent)     unmatched (empty string counts as missing)
#   c7    NaN          ""           source_missing (both sides empty)
#   x1    (absent)     L5           source cell skipped silently
TARGET_IDS = ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]
TARGET_LIB = [None, "unknown", "L9", "L1", None, "", None]
SOURCE_IDS = ["c1", "c2", "c3", "c4", "c7", "x1"]
SOURCE_LIB = ["L1", "L2", "", "L2", "", "L5"]


def _make_h5ad(path, ids, columns, categorical=True, uns=None):
    """Write a minimal h5ad with the given obs columns (index named cellID).

    Categorical columns represent NaN as None; string columns cannot hold
    NaN, so string variants substitute "" (which the tool treats as missing).
    """
    obs = pd.DataFrame(index=pd.Index(ids, name="cellID"))
    for name, values in columns.items():
        if categorical:
            obs[name] = pd.Categorical(values)
        else:
            obs[name] = ["" if v is None else v for v in values]
    adata = ad.AnnData(X=np.zeros((len(ids), 2), dtype=np.float32), obs=obs)
    if uns:
        adata.uns.update(uns)
    adata.write_h5ad(path)
    return str(path)


@pytest.fixture
def target_source(tmp_path):
    target = _make_h5ad(tmp_path / "target.h5ad", TARGET_IDS, {"library_id": TARGET_LIB})
    source = _make_h5ad(tmp_path / "source.h5ad", SOURCE_IDS, {"library_id": SOURCE_LIB})
    return target, source


def test_backfill_categorical(target_source):
    target, source = target_source
    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result
    assert result["n_source_cells"] == 6
    assert result["n_target_cells"] == 7
    assert result["n_matched"] == 5
    assert result["total_filled"] == 2

    stats = result["per_column"]["library_id"]
    assert stats["filled"] == 2
    assert stats["already_set"] == 2
    assert stats["conflicts"] == 1
    assert stats["conflict_examples"] == [["c4", "L1", "L2"]]
    assert stats["source_missing"] == 1
    assert stats["unmatched"] == 2
    assert stats["missing_before"] == 4  # "unknown" is fillable, but not blank
    assert stats["missing_after"] == 3
    assert stats["pct_full_after"] == round(100 * 4 / 7, 1)

    out = ad.read_h5ad(result["output_path"])
    lib = out.obs["library_id"]
    assert lib["c1"] == "L1"  # filled from NaN
    assert lib["c2"] == "L2"  # filled over placeholder
    assert lib["c3"] == "L9"  # source missing — left alone
    assert lib["c4"] == "L1"  # conflict — left alone, not overwritten
    assert pd.isna(lib["c5"])  # unmatched — still NaN
    assert lib["c6"] == ""  # unmatched — untouched
    assert pd.isna(lib["c7"])  # source was blank
    # c2 was the only "unknown"; the fill left the category unused
    assert "unknown" not in lib.cat.categories
    assert set(lib.cat.categories) == {"L1", "L2", "L9", ""}


def test_backfill_records_edit_log(target_source):
    target, source = target_source
    result = backfill_obs_from_source(target, source, columns=["library_id"])

    out = ad.read_h5ad(result["output_path"])
    entries = json.loads(out.uns["provenance"]["edit_history"])
    assert len(entries) == 1
    entry = entries[0]
    assert entry["operation"] == "backfill_obs_from_source"
    assert entry["details"]["backfill_source_file"] == "source.h5ad"
    assert entry["details"]["per_column"]["library_id"]["filled"] == 2
    assert entry["source_file"] == "target.h5ad"


def test_backfill_string_columns(tmp_path):
    target = _make_h5ad(tmp_path / "target.h5ad", TARGET_IDS, {"library_id": TARGET_LIB}, categorical=False)
    source = _make_h5ad(tmp_path / "source.h5ad", SOURCE_IDS, {"library_id": SOURCE_LIB}, categorical=False)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result
    stats = result["per_column"]["library_id"]
    assert stats["filled"] == 2
    assert stats["conflicts"] == 1
    assert stats["missing_after"] == 3

    out = ad.read_h5ad(result["output_path"])
    lib = out.obs["library_id"]
    assert lib["c1"] == "L1"
    assert lib["c2"] == "L2"
    assert lib["c4"] == "L1"
    assert lib["c7"] == ""  # source was blank — untouched


def test_backfill_multiple_columns_reported_separately(tmp_path):
    # run_id has nothing to fill (all set); library_id fills — per-column
    # stats must keep the two apart (the issue's library_preparation_batch case).
    target = _make_h5ad(
        tmp_path / "target.h5ad",
        TARGET_IDS,
        {"library_id": TARGET_LIB, "run_id": ["R1", "R2", "R3", "R4", "R5", "R6", "R7"]},
    )
    source = _make_h5ad(
        tmp_path / "source.h5ad",
        SOURCE_IDS,
        {"library_id": SOURCE_LIB, "run_id": ["R1", "R2", "R3", "R4", "R5", "R9"]},
    )

    result = backfill_obs_from_source(target, source, columns=["library_id", "run_id"])

    assert "error" not in result
    assert result["per_column"]["library_id"]["filled"] == 2
    assert result["per_column"]["run_id"]["filled"] == 0
    assert result["per_column"]["run_id"]["already_set"] == 5
    assert result["per_column"]["run_id"]["pct_full_after"] == 100.0
    assert result["total_filled"] == 2


def test_backfill_nothing_to_fill_writes_nothing(tmp_path):
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], {"library_id": ["L1", "L2"]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c2"], {"library_id": ["L1", "L9"]})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "Nothing to backfill" in result["error"]
    # The stats still surface what was found — including the conflict
    assert result["per_column"]["library_id"]["already_set"] == 2
    assert result["per_column"]["library_id"]["conflicts"] == 1
    assert not list(tmp_path.glob("*-edit-*.h5ad"))


def test_backfill_zero_overlap_is_error(tmp_path):
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], {"library_id": [None, None]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["z1", "z2"], {"library_id": ["L1", "L2"]})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "0 shared" in result["error"]
    assert not list(tmp_path.glob("*-edit-*.h5ad"))


def test_backfill_partial_overlap_is_not_an_error(tmp_path):
    # Source cells absent from the target are skipped silently — the target
    # may simply have filtered them out.
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1"], {"library_id": [None]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "z1", "z2", "z3"], {"library_id": ["L1"] * 4})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result
    assert result["n_matched"] == 1
    assert result["per_column"]["library_id"]["filled"] == 1


def test_backfill_column_missing_from_source(target_source, tmp_path):
    target, _ = target_source
    source = _make_h5ad(tmp_path / "other-source.h5ad", SOURCE_IDS, {"other_col": SOURCE_LIB})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "Source file has no obs column 'library_id'" in result["error"]


def test_backfill_column_missing_from_target(target_source):
    target, source = target_source
    result = backfill_obs_from_source(target, source, columns=["nope"])
    assert result == {"error": "Target file has no obs column 'nope'"}
    assert_no_snapshot_written(target)


def test_backfill_numeric_column_refused(tmp_path):
    def make_numeric(path):
        obs = pd.DataFrame(
            {"n_counts": np.array([1.0, 2.0], dtype=np.float32)}, index=pd.Index(["c1", "c2"], name="cellID")
        )
        ad.AnnData(X=np.zeros((2, 2), dtype=np.float32), obs=obs).write_h5ad(path)
        return str(path)

    target = make_numeric(tmp_path / "target.h5ad")
    source = make_numeric(tmp_path / "source.h5ad")

    result = backfill_obs_from_source(target, source, columns=["n_counts"])

    assert "error" in result
    assert "not categorical or string" in result["error"]


def test_backfill_non_string_categorical_refused(tmp_path):
    """A numeric pandas Categorical is stored as a categories-group too; it
    must get the clear unsupported-column refusal, not a .strip() crash."""

    def make_numeric_categorical(path):
        obs = pd.DataFrame({"n_reads": pd.Categorical([1, 2])}, index=pd.Index(["c1", "c2"], name="cellID"))
        ad.AnnData(X=np.zeros((2, 2), dtype=np.float32), obs=obs).write_h5ad(path)
        return str(path)

    target = make_numeric_categorical(tmp_path / "target.h5ad")
    source = make_numeric_categorical(tmp_path / "source.h5ad")

    result = backfill_obs_from_source(target, source, columns=["n_reads"])

    assert "error" in result
    assert "categorical of non-string values" in result["error"]


def test_backfill_index_is_not_a_column(target_source):
    target, source = target_source
    result = backfill_obs_from_source(target, source, columns=["cellID"])
    assert "error" in result
    assert "join key" in result["error"]


# Duplicate source IDs are the subject, so anndata's non-unique obs names
# warning is expected — and since #661 it also fires from the gate's open,
# outside the pytest.warns block below.
@pytest.mark.filterwarnings("ignore:Observation names are not unique")
def test_backfill_duplicate_source_ids_refused(target_source, tmp_path):
    target, _ = target_source
    with pytest.warns(UserWarning, match="Observation names are not unique"):
        source = _make_h5ad(tmp_path / "dupes.h5ad", ["c1", "c1", "c2"], {"library_id": ["L1", "L2", "L3"]})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "Source cells have duplicate IDs" in result["error"]


def test_backfill_argument_validation(target_source):
    target, source = target_source
    for bad_columns, expected in [
        ([], "non-empty list"),
        (["library_id", "library_id"], "duplicates"),
        (["obs/library_id"], "without '/'"),
        ([42], "not a valid obs column name"),
    ]:
        result = backfill_obs_from_source(target, source, columns=bad_columns)
        assert "error" in result
        assert expected in result["error"]


def test_backfill_same_file_refused(target_source):
    target, _ = target_source
    result = backfill_obs_from_source(target, target, columns=["library_id"])
    assert "error" in result
    assert "same file" in result["error"]


def test_backfill_missing_files(target_source):
    target, source = target_source
    assert "Target file not found" in backfill_obs_from_source("/nonexistent/t.h5ad", source, ["library_id"])["error"]
    assert "Source file not found" in backfill_obs_from_source(target, "/nonexistent/s.h5ad", ["library_id"])["error"]


def test_backfill_legacy_cap_target_refused(target_source, tmp_path):
    _, source = target_source
    target = _make_h5ad(
        tmp_path / "legacy.h5ad",
        TARGET_IDS,
        {"library_id": TARGET_LIB},
        uns={"cellannotation_metadata": {"some_set": {}}},
    )

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "deprecated top-level CAP layout" in result["error"]


def test_backfill_runs_chain(tmp_path, monkeypatch):
    """Per-source runs chain: each resolves the newest snapshot and replaces
    the previous one, never touching the original."""
    # Distinct timestamps per run — two real runs can land in the same second,
    # which the same-second guard refuses.
    ticks = iter(["2026-08-19-00-00-01", "2026-08-19-00-00-02"])
    monkeypatch.setattr("hca_anndata_tools.write.generate_timestamp", lambda: next(ticks))
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], {"library_id": [None, None]})
    source_a = _make_h5ad(tmp_path / "source-a.h5ad", ["c1"], {"library_id": ["L1"]})
    source_b = _make_h5ad(tmp_path / "source-b.h5ad", ["c2"], {"library_id": ["L2"]})

    first = backfill_obs_from_source(target, source_a, columns=["library_id"])
    assert "error" not in first
    # Passing the ORIGINAL path again: resolve_latest must pick up the snapshot
    second = backfill_obs_from_source(target, source_b, columns=["library_id"])
    assert "error" not in second

    assert (tmp_path / "target.h5ad").is_file()  # original never deleted
    snapshots = list(tmp_path.glob("target-edit-*.h5ad"))
    assert [str(p) for p in snapshots] == [second["output_path"]]  # previous snapshot cleaned up

    out = ad.read_h5ad(second["output_path"])
    assert list(out.obs["library_id"]) == ["L1", "L2"]
    entries = json.loads(out.uns["provenance"]["edit_history"])
    assert [e["operation"] for e in entries] == ["backfill_obs_from_source"] * 2
    assert second["per_column"]["library_id"]["pct_full_after"] == 100.0


def test_backfill_same_second_collision_resolves_after_waiting(target_source, tmp_path, pin_snapshot_names):
    """The common case since #597: waited out, not refused."""
    target, source = target_source
    fresh = str(Path(target).parent / "target-edit-2026-08-24-00-00-01.h5ad")
    pin_snapshot_names(str(target), fresh)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result
    assert result["output_path"] == fresh


def test_backfill_same_second_snapshot_refused(target_source, pin_snapshot_names):
    """A collision surviving the wait is refused, target untouched."""
    pin_snapshot_names()
    target, source = target_source

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "already exists" in result["error"]
    assert ad.read_h5ad(target).n_obs == 7  # target untouched


def test_backfill_extends_categories_without_disturbing_existing(tmp_path):
    """New fill values extend the categories; existing values keep their
    meaning (read-back equality is the check, not code equality)."""
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2", "c3"], {"library_id": ["unknown", "L_existing", None]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c3"], {"library_id": ["L_new_1", "L_new_2"]})

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result
    out = ad.read_h5ad(result["output_path"])
    assert list(out.obs["library_id"]) == ["L_new_1", "L_existing", "L_new_2"]
    assert set(out.obs["library_id"].cat.categories) == {"L_existing", "L_new_1", "L_new_2"}


def test_backfill_keeps_preexisting_unused_categories(tmp_path):
    """The declared category vocabulary is set data: only categories the fill
    itself left unused (the replaced placeholder) are dropped."""
    obs = pd.DataFrame(
        {"library_id": pd.Categorical(["unknown", None], categories=["unknown", "L_unused"])},
        index=pd.Index(["c1", "c2"], name="cellID"),
    )
    ad.AnnData(X=np.zeros((2, 2), dtype=np.float32), obs=obs).write_h5ad(tmp_path / "target.h5ad")
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c2"], {"library_id": ["L1", "L2"]})

    result = backfill_obs_from_source(str(tmp_path / "target.h5ad"), source, columns=["library_id"])

    assert "error" not in result
    out = ad.read_h5ad(result["output_path"])
    assert list(out.obs["library_id"]) == ["L1", "L2"]
    # "unknown" became unused through the fill — dropped; "L_unused" was
    # already unused before the fill — kept.
    assert set(out.obs["library_id"].cat.categories) == {"L_unused", "L1", "L2"}


def test_backfill_refuses_new_categories_on_ordered_categorical(tmp_path):
    """Appending to an ordered vocabulary would corrupt its ordering; a fill
    that stays inside the existing vocabulary is fine."""
    obs = pd.DataFrame(
        {"stage": pd.Categorical([None, "E10", "E12"], categories=["E10", "E12"], ordered=True)},
        index=pd.Index(["c1", "c2", "c3"], name="cellID"),
    )
    ad.AnnData(X=np.zeros((3, 2), dtype=np.float32), obs=obs).write_h5ad(tmp_path / "target.h5ad")
    target = str(tmp_path / "target.h5ad")

    new_cat_source = _make_h5ad(tmp_path / "source-new.h5ad", ["c1"], {"stage": ["E09"]})
    result = backfill_obs_from_source(target, new_cat_source, columns=["stage"])
    assert "error" in result
    assert "ordered categorical" in result["error"]
    assert not list(tmp_path.glob("*-edit-*.h5ad"))

    in_vocab_source = _make_h5ad(tmp_path / "source-ok.h5ad", ["c1"], {"stage": ["E10"]})
    result = backfill_obs_from_source(target, in_vocab_source, columns=["stage"])
    assert "error" not in result
    out = ad.read_h5ad(result["output_path"])
    assert out.obs["stage"]["c1"] == "E10"
    assert out.obs["stage"].cat.ordered
    assert list(out.obs["stage"].cat.categories) == ["E10", "E12"]


def test_codes_dtype_upcasts_when_categories_outgrow_int8():
    assert _codes_dtype(100, np.dtype(np.int8)) == np.dtype(np.int8)
    assert _codes_dtype(200, np.dtype(np.int8)) == np.dtype(np.int16)
    assert _codes_dtype(200, np.dtype(np.int32)) == np.dtype(np.int32)
    assert _codes_dtype(2**20, np.dtype(np.int16)) == np.dtype(np.int32)


def test_backfill_refuses_a_masked_index_rather_than_joining_na_to_na(tmp_path):
    """A masked join key must not silently match another file's masked key.

    pandas joins pd.NA to pd.NA, so without this refusal a masked cell matches
    the *other* file's masked cell and is counted as a legitimate match — no
    error, no warning, a wrong number in the report. check_duplicate_ids
    catches it only for two or more masked rows; one sails through
    (hca-validation-tools#637).
    """
    target = create_sample_h5ad(tmp_path / "target.h5ad")
    source = create_sample_h5ad(tmp_path / "source.h5ad")
    make_nullable_index(source, masked=1)

    result = backfill_obs_from_source(str(target), str(source), columns=["cell_type"])

    assert "error" in result
    assert "missing value" in result["error"]


def test_backfill_reads_an_unmasked_nullable_index(target_source, tmp_path):
    """A nullable index the tool only reads is no obstacle.

    backfill transplants columns into a copy; it never rewrites either index,
    so the encoding that blocks the write tools (hca-validation-tools#641) does
    not block this one. Asserting the join, not just the absence of an error —
    an index read as bytes compares unequal to its str counterparts and would
    report 0 matched cells while claiming success.
    """
    target, source = target_source
    make_nullable_index(source)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result, result.get("error")
    assert result["n_matched"] == 5
    assert result["total_filled"] == 2


def test_backfill_reads_nullable_source_categories(target_source, tmp_path):
    """The liver shape (#638): a source categorical whose categories are a
    nullable-string-array group. The source is only ever read, so this must
    backfill exactly like a plain categorical — not leak
    "'Group' object has no attribute 'dtype'"."""
    target, source = target_source
    with h5py.File(source, "r+") as f:
        make_nullable_string_array(f["obs/library_id"], "categories")

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result, result.get("error")
    assert result["n_matched"] == 5
    assert result["total_filled"] == 2


def test_backfill_treats_a_masked_source_value_as_missing(tmp_path):
    """A masked (pd.NA) source value is absent data: the row must not fill,
    and must not become the literal string "<NA>" in the target."""
    target = _make_h5ad(tmp_path / "target.h5ad", TARGET_IDS, {"library_id": TARGET_LIB})
    source = _make_h5ad(tmp_path / "source.h5ad", SOURCE_IDS, {"library_id": SOURCE_LIB})
    with h5py.File(source, "r+") as f:
        make_plain_string_column(f["obs"], "library_id", SOURCE_LIB)
        # Masks the first entry — c1's "L1" — so only c2 can still fill.
        make_nullable_string_array(f["obs"], "library_id", masked=1)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result, result.get("error")
    assert result["total_filled"] == 1
    out = ad.read_h5ad(result["output_path"])
    assert pd.isna(out.obs["library_id"]["c1"])
    assert out.obs["library_id"]["c2"] == "L2"
    assert "<NA>" not in set(out.obs["library_id"].cat.categories)


def test_backfill_recreates_nullable_target_categories_as_plain(target_source):
    """A target categorical with nullable (unmasked) categories is writable:
    replace_categorical_column recreates the categories from scratch, so the
    output carries a plain string-array — normalized on write."""
    target, source = target_source
    with h5py.File(target, "r+") as f:
        make_nullable_string_array(f["obs/library_id"], "categories")

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result, result.get("error")
    assert result["total_filled"] == 2
    with h5py.File(result["output_path"], "r") as f:
        assert isinstance(f["obs/library_id/categories"], h5py.Dataset)


def test_backfill_refuses_masked_target_categories(target_source):
    """A masked target category has no value a rewrite could keep — refused
    by name, before any snapshot is taken."""
    target, source = target_source
    with h5py.File(target, "r+") as f:
        make_nullable_string_array(f["obs/library_id"], "categories", masked=1)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "masked (null) categories" in result["error"]
    assert_no_snapshot_written(target)


def test_backfill_normalizes_a_nullable_target_string_column(tmp_path):
    """Every write fixes the format in its own path (#641): an unmasked
    nullable target column is filled AND normalized to a plain string-array
    in the same write — no refusal, no other tool."""
    target = _make_h5ad(tmp_path / "target.h5ad", TARGET_IDS, {"library_id": TARGET_LIB})
    source = _make_h5ad(tmp_path / "source.h5ad", SOURCE_IDS, {"library_id": SOURCE_LIB})
    with h5py.File(target, "r+") as f:
        # Unmasked: the "missing" rows are in-band placeholders/empties, so
        # the filled array is NA-free and has a plain representation.
        make_plain_string_column(f["obs"], "library_id", ["" if v is None else v for v in TARGET_LIB])
        make_nullable_string_array(f["obs"], "library_id")

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" not in result, result.get("error")
    assert result["total_filled"] == 2
    with h5py.File(result["output_path"], "r") as f:
        col = f["obs/library_id"]
        assert isinstance(col, h5py.Dataset)  # normalized, not a values+mask group
        values = list(col.asstr()[:])
    assert "L1" in values and "L2" in values


def test_backfill_refuses_a_masked_residue_the_fill_does_not_reach(tmp_path):
    """A masked value the fill leaves behind has no plain representation —
    refused by name in the plan phase, before the snapshot."""
    target = _make_h5ad(tmp_path / "target.h5ad", TARGET_IDS, {"library_id": TARGET_LIB})
    source = _make_h5ad(tmp_path / "source.h5ad", SOURCE_IDS, {"library_id": SOURCE_LIB})
    with h5py.File(target, "r+") as f:
        make_plain_string_column(f["obs"], "library_id", ["" if v is None else v for v in TARGET_LIB])
        # Masks c5 and c6 — c5 has no source row and c6 is absent from the
        # source, so neither mask is filled.
        make_nullable_string_array(f["obs"], "library_id", masked=6)

    result = backfill_obs_from_source(target, source, columns=["library_id"])

    assert "error" in result
    assert "masked (null) string value" in result["error"]
    assert_no_snapshot_written(target)


def test_backfill_leaves_an_unfilled_masked_column_alone(tmp_path):
    """A masked column with nothing to fill is never rewritten, so its
    masked values must not block the run — other columns' fills proceed and
    the untouched column keeps its encoding byte-for-byte (caught by review
    on the first cut, which refused the whole run)."""
    target = _make_h5ad(
        tmp_path / "target.h5ad",
        TARGET_IDS,
        {"library_id": TARGET_LIB, "run_id": ["R"] * len(TARGET_IDS)},
    )
    source = _make_h5ad(
        tmp_path / "source.h5ad",
        SOURCE_IDS,
        {"library_id": SOURCE_LIB, "run_id": ["R"] * len(SOURCE_IDS)},
    )
    with h5py.File(target, "r+") as f:
        make_plain_string_column(f["obs"], "run_id", ["R"] * len(TARGET_IDS))
        make_nullable_string_array(f["obs"], "run_id")
        # Mask c5 — a cell with no source row, so the mask cannot be filled
        # and the column has zero fills overall.
        f["obs/run_id/mask"][4] = True

    result = backfill_obs_from_source(target, source, columns=["library_id", "run_id"])

    assert "error" not in result, result.get("error")
    assert result["per_column"]["library_id"]["filled"] == 2
    assert result["per_column"]["run_id"]["filled"] == 0
    with h5py.File(result["output_path"]) as f:
        # untouched: still the nullable group it arrived as
        assert isinstance(f["obs/run_id"], h5py.Group)


# --- legacy producer shapes reach the fill sites as str (#668) --------------


# Unstamped on purpose: an S-kind array with no encoding metadata is a real
# producer shape, and anndata warns on every read of one. The warning is about
# the fixture, not the behaviour under test.
@pytest.mark.filterwarnings("ignore::anndata._warnings.OldFormatWarning")
def test_backfill_categorical_target_from_a_fixed_width_source(tmp_path):
    """A categorical target filled from an unstamped fixed-width source.

    anndata's legacy fallback hands that shape back as ``<U``, whose elements
    iterate as ``np.str_``. h5py's dtype inference for a vlen string only
    recognizes exact ``str``, so a reader that passed the ``<U`` through failed
    the category write with "Object dtype has no native HDF5 equivalent".
    Normalizing string output at the reader is what keeps that shape writable.
    """
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], {"library_id": [None, "L9"]}, categorical=True)
    long_value = "BRAND_NEW_LIBRARY_VALUE_LONGER_THAN_ANY_EXISTING_ONE"
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"library_id": [long_value]}, categorical=False)

    with h5py.File(source, "r+") as f:
        obs = f["obs"]
        del obs["library_id"]
        obs.create_dataset("library_id", data=np.array([long_value.encode()], dtype="S"))

    result = backfill_obs_from_source(target, source, columns=["library_id"])
    assert "error" not in result, result.get("error")

    written = ad.read_h5ad(result["output_path"])
    assert written.obs["library_id"].tolist() == [long_value, "L9"]


# --- Creating a column the target lacks (#985) ---


def _target_without(tmp_path, ids):
    return _make_h5ad(tmp_path / "target.h5ad", ids, {"library_id": ["L1"] * len(ids)})


def test_create_adds_a_categorical_column(tmp_path):
    target = _target_without(tmp_path, ["c1", "c2", "c3"])
    source = _make_h5ad(
        tmp_path / "source.h5ad", ["c3", "c1", "x1"], {"sample_source": ["surgical", "postmortem", "x"]}
    )

    result = backfill_obs_from_source(target, source, ["sample_source"], create_missing_columns=True)

    assert "error" not in result, result.get("error")
    assert result["columns_created"] == ["sample_source"]
    assert result["per_column"]["sample_source"] == {
        "filled": 2,
        "already_set": 0,
        "conflicts": 0,
        "conflict_examples": [],
        "source_missing": 0,
        "unmatched": 1,
        "missing_before": 3,
        "missing_after": 1,
        "pct_full_after": 66.7,
    }
    out = ad.read_h5ad(result["output_path"]).obs
    assert list(out.columns) == ["library_id", "sample_source"]  # read from column-order
    col = out["sample_source"]
    assert (col["c1"], col["c3"]) == ("postmortem", "surgical")
    assert pd.isna(col["c2"])
    assert list(col.cat.categories) == ["postmortem", "surgical"]
    assert not col.cat.ordered


def test_create_then_fill_from_a_second_source(tmp_path):
    target = _target_without(tmp_path, ["c1", "c2", "c3"])
    source_a = _make_h5ad(tmp_path / "a.h5ad", ["c1", "c2"], {"sample_source": ["surgical", "surgical"]})
    source_b = _make_h5ad(tmp_path / "b.h5ad", ["c2", "c3"], {"sample_source": ["postmortem", "postmortem"]})

    first = backfill_obs_from_source(target, source_a, ["sample_source"], create_missing_columns=True)
    second = backfill_obs_from_source(target, source_b, ["sample_source"], create_missing_columns=True)

    assert first["columns_created"] == ["sample_source"]
    assert second["columns_created"] == []
    stats = second["per_column"]["sample_source"]
    assert (stats["filled"], stats["conflicts"], stats["missing_after"]) == (1, 1, 0)
    assert stats["conflict_examples"] == [["c2", "surgical", "postmortem"]]
    out = ad.read_h5ad(second["output_path"])
    assert list(out.obs["sample_source"]) == ["surgical", "surgical", "postmortem"]


def test_create_is_reported_apart_from_fill(tmp_path):
    """One call that creates one column and fills another names only the first as created."""
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1"], {"library_id": ["unknown"]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"library_id": ["L1"], "sample_source": ["surgical"]})

    result = backfill_obs_from_source(target, source, ["library_id", "sample_source"], create_missing_columns=True)

    assert result["columns_created"] == ["sample_source"]
    assert {col: s["filled"] for col, s in result["per_column"].items()} == {"library_id": 1, "sample_source": 1}
    (entry,) = json.loads(ad.read_h5ad(result["output_path"]).uns["provenance"]["edit_history"])
    assert entry["details"]["columns_created"] == ["sample_source"]
    assert entry["details"]["per_column"]["library_id"]["filled"] == 1
    assert entry["description"].endswith("2 of 2 columns from source.h5ad (created: sample_source)")


@pytest.mark.parametrize("kind", ["plain text", "ordered"])
def test_create_is_always_an_unordered_categorical(tmp_path, kind):
    target = _target_without(tmp_path, ["c1", "c2"])
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"stage": ["E10"]})
    with h5py.File(source, "r+") as f:
        if kind == "ordered":
            f["obs/stage"].attrs["ordered"] = True
        else:
            make_plain_string_column(f["obs"], "stage", ["E10"])

    result = backfill_obs_from_source(target, source, ["stage"], create_missing_columns=True)

    col = ad.read_h5ad(result["output_path"]).obs["stage"]
    assert col.cat.categories.tolist() == ["E10"]
    assert not col.cat.ordered
    assert col["c1"] == "E10" and pd.isna(col["c2"])


@pytest.mark.parametrize("col", ["self_reported_ethnicity", "self_reported_ethnicity_ontology_term_id"])
def test_create_refuses_a_forbidden_column(tmp_path, col):
    target = _target_without(tmp_path, ["c1"])
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {col: ["x"]})

    result = backfill_obs_from_source(target, source, [col], create_missing_columns=True)

    assert result == {"error": f"Refusing to create obs column '{col}': the HCA schema forbids it"}
    assert_no_snapshot_written(target)


def test_create_refuses_a_column_missing_from_both(target_source):
    target, source = target_source
    result = backfill_obs_from_source(target, source, ["nope"], create_missing_columns=True)
    assert result == {"error": "Source file has no obs column 'nope'"}
    assert_no_snapshot_written(target)


def test_create_refuses_a_numeric_source_column(tmp_path):
    target = _target_without(tmp_path, ["c1", "c2"])
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c2"], {"n_counts": [1.0, 2.0]}, categorical=False)

    result = backfill_obs_from_source(target, source, ["n_counts"], create_missing_columns=True)

    assert "Source column 'n_counts' is not categorical or string" in result["error"]
    assert_no_snapshot_written(target)


def test_create_skips_a_column_with_nothing_to_fill(tmp_path):
    """x1 holds the column's only value, and it is not in the target."""
    target = _target_without(tmp_path, ["c1"])
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "x1"], {"empty": [None, "v"], "sample_source": ["s", "s"]})

    result = backfill_obs_from_source(target, source, ["empty", "sample_source"], create_missing_columns=True)

    assert result["columns_created"] == ["sample_source"]
    assert result["per_column"]["empty"]["source_missing"] == 1
    assert list(ad.read_h5ad(result["output_path"]).obs.columns) == ["library_id", "sample_source"]


def test_create_deletes_a_leftover_palette(tmp_path):
    palettes = {"stage_colors": ["#aaaaaa", "#bbbbbb"], "library_id_colors": ["#cccccc"]}
    uns = {key: np.array(colors, dtype=object) for key, colors in palettes.items()}
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1"], {"library_id": ["L1"]}, uns=uns)
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"stage": ["E10"]})

    result = backfill_obs_from_source(target, source, ["stage"], create_missing_columns=True)

    out = ad.read_h5ad(result["output_path"])
    assert "stage_colors" not in out.uns
    assert list(out.uns["library_id_colors"]) == ["#cccccc"]


def test_create_is_covered_by_the_check_after_writing(tmp_path, monkeypatch):
    target = _target_without(tmp_path, ["c1", "c2"])
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c2"], {"sample_source": ["a", "b"]})
    before = Path(target).read_bytes()
    create = backfill._create_categorical
    # Write c1's and c2's values swapped.
    monkeypatch.setattr(
        backfill, "_create_categorical", lambda f, col, n, rows, values: create(f, col, n, rows, values[::-1])
    )

    result = backfill_obs_from_source(target, source, ["sample_source"], create_missing_columns=True)

    assert result == {"error": "Verification failed: column 'sample_source' does not hold the filled values"}
    assert Path(target).read_bytes() == before
    assert_no_snapshot_written(target)


# --- The source's placeholders are values (#985) ---


@pytest.mark.parametrize("create", [True, False])
def test_source_placeholders_are_copied_into_blank_cells(tmp_path, create):
    """The schema accepts both values, and a column full of them is full."""
    columns = {"cell_enrichment": ["na", "na"], "manner_of_death": ["unknown", "unknown"]}
    blank = {} if create else {col: [None, ""] for col in columns}
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], blank)
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1", "c2"], columns)

    result = backfill_obs_from_source(target, source, list(columns), create_missing_columns=create)

    assert "error" not in result, result.get("error")
    out = ad.read_h5ad(result["output_path"]).obs
    for col, values in columns.items():
        assert list(out[col]) == values
        stats = result["per_column"][col]
        assert (stats["filled"], stats["missing_before"], stats["missing_after"]) == (2, 2, 0)
        assert stats["pct_full_after"] == 100.0


def test_target_placeholder_takes_only_a_real_value(tmp_path):
    """c1 takes a real value; c2's other placeholder and c4's real value stay; c3 agrees; c5's source is blank."""
    cells = ["c1", "c2", "c3", "c4", "c5"]
    target = _make_h5ad(
        tmp_path / "target.h5ad", cells, {"m": ["unknown", "not applicable", "unknown", "1", "unknown"]}
    )
    source = _make_h5ad(tmp_path / "source.h5ad", cells, {"m": ["2", "unknown", "unknown", "unknown", None]})

    result = backfill_obs_from_source(target, source, ["m"])

    assert list(ad.read_h5ad(result["output_path"]).obs["m"]) == ["2", "not applicable", "unknown", "1", "unknown"]
    stats = result["per_column"]["m"]
    assert (stats["filled"], stats["already_set"], stats["source_missing"]) == (1, 3, 1)
    assert stats["conflicts"] == 2
    assert stats["conflict_examples"] == [["c2", "not applicable", "unknown"], ["c4", "1", "unknown"]]
    assert (stats["missing_before"], stats["missing_after"]) == (0, 0)


def test_same_placeholder_on_both_sides_writes_nothing(tmp_path):
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1"], {"m": ["unknown"]})
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"m": ["unknown"]})

    result = backfill_obs_from_source(target, source, ["m"])

    assert "Nothing to backfill" in result["error"]
    assert result["per_column"]["m"]["already_set"] == 1
    assert_no_snapshot_written(target)


def test_second_source_replaces_the_firsts_placeholder(tmp_path):
    target = _target_without(tmp_path, ["c1"])
    source_a = _make_h5ad(tmp_path / "a.h5ad", ["c1"], {"m": ["unknown"]})
    source_b = _make_h5ad(tmp_path / "b.h5ad", ["c1"], {"m": ["2"]})

    first = backfill_obs_from_source(target, source_a, ["m"], create_missing_columns=True)
    assert list(ad.read_h5ad(first["output_path"]).obs["m"]) == ["unknown"]
    second = backfill_obs_from_source(target, source_b, ["m"])

    assert list(ad.read_h5ad(second["output_path"]).obs["m"]) == ["2"]


def test_source_placeholder_is_refused_on_an_ordered_target(tmp_path):
    """The placeholder would be a new category, which an ordered column never gains."""
    target = _make_h5ad(tmp_path / "target.h5ad", ["c1", "c2"], {"stage": [None, "E10"]})
    with h5py.File(target, "r+") as f:
        f["obs/stage"].attrs["ordered"] = True
    source = _make_h5ad(tmp_path / "source.h5ad", ["c1"], {"stage": ["unknown"]})

    result = backfill_obs_from_source(target, source, ["stage"])

    assert "new categories ['unknown']" in result["error"]
    assert_no_snapshot_written(target)
