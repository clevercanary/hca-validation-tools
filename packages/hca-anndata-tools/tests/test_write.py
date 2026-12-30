"""Tests for write_h5ad, strip_timestamp, and generate_output_path."""

import contextlib
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import anndata as ad
import h5py
import hca_metadata_schema
import numpy as np
import pandas as pd
import pytest
import scipy.sparse as sp
from anndata.io import read_elem, sparse_dataset

from hca_anndata_tools import _pieces, write
from hca_anndata_tools._io import open_h5ad
from hca_anndata_tools.compare import compare_h5ad
from hca_anndata_tools.edit import set_uns
from hca_anndata_tools.testing import (
    add_layers,
    assert_no_snapshot_written,
    make_plain_string_column,
    write_matrix_h5ad,
)
from hca_anndata_tools.write import (
    EDIT_LOG_KEY,
    MissingLineageRootError,
    SameSecondSnapshotError,
    _compute_sha256,
    _copy_with_sha256,
    forward_encodings_normalized,
    generate_output_path,
    make_edit_entry,
    resolve_latest,
    snapshot_copy,
    snapshot_copy_hashed,
    strip_timestamp,
    write_h5ad,
)

TIMESTAMP_RE = re.compile(r"-edit-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}\.h5ad$")


def _make_entry(**overrides):
    """Build a minimal edit log entry for testing."""
    entry = {
        "timestamp": "2026-03-27T13:54:26Z",
        "tool": "test",
        "tool_version": "0.0.1",
        "operation": "test_op",
        "description": "test edit",
    }
    entry.update(overrides)
    return entry


# --- strip_timestamp ---


def test_strip_timestamp_removes_suffix():
    assert strip_timestamp("foo-edit-2026-03-27-13-54-26.h5ad") == "foo.h5ad"


def test_strip_timestamp_no_suffix():
    assert strip_timestamp("foo.h5ad") == "foo.h5ad"


def test_strip_timestamp_preserves_complex_basename():
    result = strip_timestamp("AlZaim_2024_reprocessed-r1-wip-5-edit-2026-03-27-13-54-26.h5ad")
    assert result == "AlZaim_2024_reprocessed-r1-wip-5.h5ad"


def test_strip_timestamp_ignores_non_h5ad():
    name = "foo-edit-2026-03-27-13-54-26.csv"
    assert strip_timestamp(name) == name


# --- generate_output_path ---


def test_generate_output_path_default_dir(sample_h5ad_for_write):
    result = generate_output_path(str(sample_h5ad_for_write))
    assert result.startswith(str(sample_h5ad_for_write.parent))
    assert TIMESTAMP_RE.search(result)


def test_generate_output_path_strips_existing_timestamp(tmp_path):
    # Simulate a file with an existing timestamp in the name. The lineage
    # root must sit beside it or naming the output refuses (#619).
    (tmp_path / "data.h5ad").touch()
    source = tmp_path / "data-edit-2026-03-27-13-54-26.h5ad"
    source.touch()
    result = generate_output_path(str(source))
    # Should have base "data" with a NEW timestamp, not double-stamped
    basename = Path(result).name
    assert basename.startswith("data-")
    # Exactly one timestamp (no double-stamping) — use unanchored pattern
    ts_pattern = r"\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}"
    assert len(re.findall(ts_pattern, basename)) == 1


def test_generate_output_path_format(sample_h5ad_for_write):
    result = generate_output_path(str(sample_h5ad_for_write))
    basename = Path(result).name
    assert TIMESTAMP_RE.search(basename)
    assert basename.startswith("test-dataset-")


# --- write_h5ad ---


def test_write_h5ad_basic(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" not in result
    assert "output_path" in result

    assert Path(result["output_path"]).is_file()
    assert TIMESTAMP_RE.search(result["output_path"])


def test_write_h5ad_edit_log_populated(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    entry = _make_entry(operation="update_obs_column", description="fix tissue values")
    result = write_h5ad(adata, str(sample_h5ad_for_write), [entry])

    written = ad.read_h5ad(result["output_path"])
    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    assert isinstance(log, list)
    assert len(log) == 1
    assert log[0]["operation"] == "update_obs_column"
    assert log[0]["description"] == "fix tissue values"
    assert "source_file" in log[0]
    assert "source_sha256" in log[0]


def test_make_edit_entry_records_the_schema_version():
    """Every entry names the LinkML schema version the tool was built against (#802)."""
    entry = make_edit_entry(operation="test_op", description="test edit")
    assert entry["hca_metadata_schema_version"] == hca_metadata_schema.__version__


def test_write_h5ad_preserves_existing_log(sample_h5ad_for_write):
    # First write
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result1 = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry(description="edit 1")])

    # Second write from the first output
    adata2 = ad.read_h5ad(result1["output_path"])
    result2 = write_h5ad(adata2, result1["output_path"], [_make_entry(description="edit 2")])

    written = ad.read_h5ad(result2["output_path"])
    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    assert len(log) == 2
    assert log[0]["description"] == "edit 1"
    assert log[1]["description"] == "edit 2"


def test_write_h5ad_sha256_correct(sample_h5ad_for_write):
    # Compute expected hash independently
    h = hashlib.sha256()
    with Path(sample_h5ad_for_write).open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    expected_sha = h.hexdigest()

    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    written = ad.read_h5ad(result["output_path"])
    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    assert log[0]["source_sha256"] == expected_sha


def test_write_h5ad_source_file_is_basename(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    written = ad.read_h5ad(result["output_path"])
    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    source_file = log[0]["source_file"]
    assert source_file == Path(source_file).name
    assert source_file == "test-dataset.h5ad"


def test_write_h5ad_missing_source(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result = write_h5ad(adata, "/nonexistent/file.h5ad", [_make_entry()])

    assert "error" in result
    assert "not found" in result["error"].lower()


def test_write_h5ad_empty_entries(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    result = write_h5ad(adata, str(sample_h5ad_for_write), [])

    assert "error" in result


def test_write_h5ad_data_integrity(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    original_shape = adata.X.shape
    original_obs_cols = list(adata.obs.columns)
    original_var_cols = list(adata.var.columns)

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    written = ad.read_h5ad(result["output_path"])
    assert written.X.shape == original_shape
    assert list(written.obs.columns) == original_obs_cols
    assert list(written.var.columns) == original_var_cols
    assert written.n_obs == 50
    assert written.n_vars == 20


def test_write_h5ad_roundtrip_edit_log(sample_h5ad_for_write):
    """Write -> read -> write -> read, verify full log chain."""
    # First write
    adata1 = ad.read_h5ad(str(sample_h5ad_for_write))
    r1 = write_h5ad(adata1, str(sample_h5ad_for_write), [_make_entry(description="first")])
    assert "error" not in r1

    # Second write from first output
    adata2 = ad.read_h5ad(r1["output_path"])
    r2 = write_h5ad(adata2, r1["output_path"], [_make_entry(description="second")])
    assert "error" not in r2

    # Third write from second output
    adata3 = ad.read_h5ad(r2["output_path"])
    r3 = write_h5ad(adata3, r2["output_path"], [_make_entry(description="third")])
    assert "error" not in r3

    # Verify full chain
    final = ad.read_h5ad(r3["output_path"])
    log = json.loads(final.uns["provenance"][EDIT_LOG_KEY])
    assert len(log) == 3
    assert [e["description"] for e in log] == ["first", "second", "third"]


# --- validation edge cases ---


def test_write_h5ad_missing_required_keys(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    bad_entry = {"timestamp": "2026-03-27T00:00:00Z", "tool": "test"}
    result = write_h5ad(adata, str(sample_h5ad_for_write), [bad_entry])

    assert "error" in result
    assert "missing required keys" in result["error"]


def test_write_h5ad_corrupt_json_log(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = "not valid json {{"
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "invalid JSON" in result["error"]


def test_write_h5ad_non_list_json_log(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = json.dumps({"not": "a list"})
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "expected list" in result["error"]


def test_write_h5ad_unsupported_log_type(sample_h5ad_for_write):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = 42
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "unsupported type" in result["error"]


# --- output_path override ---


def test_write_h5ad_custom_output_path(sample_h5ad_for_write, tmp_path):
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    custom = str(tmp_path / "custom-name-edit-2026-03-29-00-00-00.h5ad")
    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()], output_path=custom)

    assert "error" not in result
    assert result["output_path"] == custom
    assert Path(custom).is_file()


# --- resolve_latest ---


def test_resolve_latest_no_timestamps(sample_h5ad_for_write):
    """Returns original when no timestamped versions exist."""
    result = resolve_latest(str(sample_h5ad_for_write))
    assert result == str(sample_h5ad_for_write)


def test_resolve_latest_finds_newest(sample_h5ad_for_write):
    """Returns the latest timestamped version."""
    d = sample_h5ad_for_write.parent
    stem = sample_h5ad_for_write.stem  # "test-dataset"
    # Create fake timestamped files
    (d / f"{stem}-edit-2026-03-27-10-00-00.h5ad").touch()
    (d / f"{stem}-edit-2026-03-28-15-30-00.h5ad").touch()
    (d / f"{stem}-edit-2026-03-27-12-00-00.h5ad").touch()

    result = resolve_latest(str(sample_h5ad_for_write))
    assert result.endswith(f"{stem}-edit-2026-03-28-15-30-00.h5ad")


def test_resolve_latest_from_timestamped_path(sample_h5ad_for_write):
    """Given a timestamped path, still finds the latest (not self)."""
    d = sample_h5ad_for_write.parent
    stem = sample_h5ad_for_write.stem
    old = d / f"{stem}-edit-2026-03-27-10-00-00.h5ad"
    new = d / f"{stem}-edit-2026-03-28-15-30-00.h5ad"
    old.touch()
    new.touch()

    result = resolve_latest(str(old))
    assert result.endswith(f"{stem}-edit-2026-03-28-15-30-00.h5ad")


# --- write_h5ad overwrite ---


def test_write_h5ad_deletes_previous_timestamped(sample_h5ad_for_write):
    """After writes, only original + one timestamped version remain."""
    adata = ad.read_h5ad(str(sample_h5ad_for_write))

    # First write: original → timestamped
    r1 = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry(description="first")])
    assert "error" not in r1
    assert Path(sample_h5ad_for_write).is_file()  # original still there

    # Second write: timestamped → new timestamped
    adata2 = ad.read_h5ad(r1["output_path"])
    r2 = write_h5ad(adata2, r1["output_path"], [_make_entry(description="second")])
    assert "error" not in r2
    assert Path(sample_h5ad_for_write).is_file()  # original still there
    assert Path(r2["output_path"]).is_file()  # latest version exists

    # Count h5ad files in directory — should be original + one timestamped
    d = sample_h5ad_for_write.parent
    h5ad_files = list(d.glob("*.h5ad"))
    assert len(h5ad_files) == 2  # original + latest edit


def test_write_h5ad_never_deletes_original(sample_h5ad_for_write):
    """Writing from the original never deletes it."""
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    r1 = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])
    assert "error" not in r1
    assert Path(sample_h5ad_for_write).is_file()

    # Write again from original
    adata2 = ad.read_h5ad(str(sample_h5ad_for_write))
    r2 = write_h5ad(adata2, str(sample_h5ad_for_write), [_make_entry()])
    assert "error" not in r2
    assert Path(sample_h5ad_for_write).is_file()


# --- has_edit_log_operation ---


def test_has_edit_log_operation_finds_matching_entry(sample_h5ad_for_write):
    """Seed an edit log entry, then assert the operation is detected."""
    from hca_anndata_tools.write import has_edit_log_operation

    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    entry = _make_entry(operation="import_cellxgene", description="Imported from CXG")
    seed = json.dumps(
        [
            {
                **entry,
                "source_file": "fake.h5ad",
                "source_sha256": "0" * 64,
            }
        ]
    )
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = seed

    assert has_edit_log_operation(adata, "import_cellxgene") is True
    assert has_edit_log_operation(adata, "normalize_raw") is False


def test_has_edit_log_operation_missing_log(sample_h5ad_for_write):
    """No provenance / no edit_history → False, not an error."""
    from hca_anndata_tools.write import has_edit_log_operation

    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    # No provenance set on this fixture
    assert has_edit_log_operation(adata, "import_cellxgene") is False


def test_has_edit_log_operation_malformed_log_returns_false(sample_h5ad_for_write):
    """Garbage JSON in the log → False rather than raising."""
    from hca_anndata_tools.write import has_edit_log_operation

    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = "this is not json"

    assert has_edit_log_operation(adata, "import_cellxgene") is False


def test_has_edit_log_operation_accepts_list_shape(sample_h5ad_for_write):
    """Edit log can be a Python list in-memory during write transforms
    (mirroring build_edit_log's input handling). The helper should
    handle that shape too, not just the on-disk JSON string."""
    from hca_anndata_tools.write import has_edit_log_operation

    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    entry = _make_entry(operation="import_cellxgene", description="Imported from CXG")
    log_list = [{**entry, "source_file": "fake.h5ad", "source_sha256": "0" * 64}]
    # Assign as a Python list (not a JSON string).
    adata.uns.setdefault("provenance", {})[EDIT_LOG_KEY] = log_list

    assert has_edit_log_operation(adata, "import_cellxgene") is True
    assert has_edit_log_operation(adata, "normalize_raw") is False


# --- _copy_with_sha256 ---


def test_copy_with_sha256_copies_and_hashes_in_one_pass(tmp_path):
    src = tmp_path / "src.bin"
    src.write_bytes(b"hello h5ad")
    dst = tmp_path / "dst.bin"

    digest = _copy_with_sha256(str(src), str(dst))

    assert dst.read_bytes() == b"hello h5ad"
    assert digest == hashlib.sha256(b"hello h5ad").hexdigest()


def test_copy_with_sha256_refuses_same_path(tmp_path):
    """Opening dest with 'wb' would truncate the source before reading it —
    a same-path call must fail like shutil.copy2, not zero out the file."""
    src = tmp_path / "src.bin"
    src.write_bytes(b"do not truncate")

    with pytest.raises(shutil.SameFileError):
        _copy_with_sha256(str(src), str(src))

    assert src.read_bytes() == b"do not truncate"


def test_copy_with_sha256_refuses_hard_link(tmp_path):
    """Two hard links share an inode but not a resolved path — the guard
    must compare filesystem identity, not path strings."""
    src = tmp_path / "src.bin"
    src.write_bytes(b"do not truncate")
    link = tmp_path / "link.bin"
    os.link(src, link)

    with pytest.raises(shutil.SameFileError):
        _copy_with_sha256(str(src), str(link))

    assert src.read_bytes() == b"do not truncate"


# --- snapshot_copy: the shared create-and-clean-up contract (#598) ------------


def test_snapshot_copy_yields_a_distinct_copy(tmp_path):
    """The happy path: a real copy under a fresh name, source untouched."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")

    with snapshot_copy(str(src)) as out:
        assert Path(out) != src
        assert Path(out).read_bytes() == b"payload"

    assert Path(out).is_file()  # a clean exit keeps the snapshot
    assert src.read_bytes() == b"payload"


def test_snapshot_copy_waits_out_a_collision(tmp_path, monkeypatch):
    """A name equal to the source is retried after the second boundary rather
    than failing the run — these tools collide routinely when chained."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")
    fresh = tmp_path / "d-edit-2026-08-22-00-00-01.h5ad"
    names = iter([str(src), str(fresh)])
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: next(names))
    slept = []
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", slept.append)

    with snapshot_copy(str(src)) as out:
        assert Path(out) == fresh

    assert slept == [1]


def test_snapshot_copy_refuses_an_unresolvable_collision(tmp_path, monkeypatch):
    """A collision that survives the wait raises, and the source is untouched."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: p)
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda _: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert src.read_bytes() == b"payload"


def test_snapshot_copy_claim_beats_a_concurrent_writer(tmp_path, monkeypatch):
    """Testing occupancy and then copying leaves a window: another writer can
    take the name in between, and copy2 would overwrite their file. The claim
    is the creation, so there is no window to lose."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"source")
    rival = tmp_path / "d-edit-2026-08-22-00-00-01.h5ad"
    raced = {"done": False}

    def generate_then_race(_):
        if not raced["done"]:
            raced["done"] = True
            rival.write_bytes(b"rival process snapshot")  # lands post-generation
        return str(rival)

    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", generate_then_race)
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda _: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert rival.read_bytes() == b"rival process snapshot"


def test_snapshot_copy_never_removes_a_file_it_did_not_create(tmp_path, monkeypatch):
    """A destination that is already occupied — by a sibling tool's snapshot
    from this same second, not by the source — is refused before the copy, so
    the cleanup can never reach a file we did not write."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"source")
    occupied = tmp_path / "d-edit-2026-08-22-00-00-01.h5ad"
    occupied.write_bytes(b"a sibling's snapshot")
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: str(occupied))
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda _: None)

    def must_not_run(*args, **kwargs):  # pragma: no cover - asserts unreachable
        raise AssertionError("copy2 must not run against an occupied destination")

    monkeypatch.setattr("hca_anndata_tools.write.shutil.copy2", must_not_run)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert occupied.read_bytes() == b"a sibling's snapshot"


def test_snapshot_copy_refuses_a_broken_symlink_destination(tmp_path, monkeypatch):
    """A broken symlink occupies the name even though Path.exists() reports it
    absent — exists() follows the link. Claiming that name would write through
    the symlink and then unlink a symlink we did not create."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"source")
    dangling = tmp_path / "d-edit-2026-08-22-00-00-01.h5ad"
    dangling.symlink_to(tmp_path / "gone.h5ad")
    assert not dangling.exists() and dangling.is_symlink()  # the trap
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: str(dangling))
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda _: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert dangling.is_symlink()  # not ours to remove


def test_snapshot_copy_refuses_an_alias_without_unlinking_it(tmp_path, monkeypatch):
    """A hard link to the source occupies the generated name, so the claim step
    refuses it before any copy is attempted. The destination is left alone: it
    predates the call, and an alias naming the source's own directory entry
    (a './'-prefixed path) would take the source with it."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")
    alias = tmp_path / "d-edit-2026-08-22-00-00-01.h5ad"
    os.link(src, alias)
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: str(alias))
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda _: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert alias.is_file()
    assert src.read_bytes() == b"payload"


def test_snapshot_copy_removes_a_partially_written_snapshot(tmp_path, monkeypatch):
    """copyfile opens the destination 'wb' and leaves it behind if the copy
    dies partway. A leftover would win resolve_latest on the next call."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")
    written = {}

    def die_partway(s, dst, *args, **kwargs):
        Path(dst).write_bytes(b"partial")
        written["dst"] = dst
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("hca_anndata_tools.write.shutil.copy2", die_partway)

    with pytest.raises(OSError, match="No space left"), snapshot_copy(str(src)):
        pass  # pragma: no cover - the context manager raises on entry

    assert not Path(written["dst"]).exists()


def test_snapshot_copy_removes_the_snapshot_when_the_body_fails(tmp_path):
    """A body that raises leaves no half-edited snapshot behind, and the
    exception still reaches the caller's own handler."""
    src = tmp_path / "d.h5ad"
    src.write_bytes(b"payload")
    seen = {}

    with pytest.raises(ValueError, match="boom"), snapshot_copy(str(src)) as out:
        seen["out"] = out
        raise ValueError("boom")

    assert not Path(seen["out"]).exists()
    assert src.read_bytes() == b"payload"


def test_generate_output_path_refuses_a_rootless_snapshot(tmp_path):
    """An edit snapshot with no original beside it is the directory's only
    copy of its lineage — the next cleanup would delete it, so the chain
    refuses to start (#619)."""
    source = tmp_path / "data-edit-2026-03-27-13-54-26.h5ad"
    source.touch()

    with pytest.raises(MissingLineageRootError, match="data.h5ad"):
        generate_output_path(str(source))


# --- snapshot_copy_hashed ----------------------------------------------------
#
# The hashed variant is a separate code path — _copy_with_sha256 rather than
# shutil.copy2 — and it is the one all five converted tools use (#597). The
# properties below are the ones their tool-level tests delegate here rather
# than re-asserting five times over.


def test_snapshot_copy_hashed_yields_the_source_digest(tmp_path):
    source = tmp_path / "data.h5ad"
    source.write_bytes(b"payload")

    with snapshot_copy_hashed(str(source)) as (output_path, sha256):
        assert Path(output_path).read_bytes() == b"payload"
        assert sha256 == _compute_sha256(str(source))


def test_snapshot_copy_hashed_waits_out_a_collision(tmp_path, monkeypatch):
    """A name taken this second is waited out and regenerated, not refused."""
    source = tmp_path / "data.h5ad"
    source.write_bytes(b"x")
    taken = tmp_path / "data-edit-2026-08-24-00-00-01.h5ad"
    taken.write_bytes(b"someone else")
    fresh = tmp_path / "data-edit-2026-08-24-00-00-02.h5ad"
    names = iter([str(taken), str(fresh)])
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: next(names))
    slept = []
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", slept.append)

    with snapshot_copy_hashed(str(source)) as (output_path, _):
        assert output_path == str(fresh)

    assert slept == [1]
    assert taken.read_bytes() == b"someone else", "the occupied name was never written over"


def test_snapshot_copy_hashed_refuses_an_unresolvable_collision(tmp_path, monkeypatch):
    source = tmp_path / "data.h5ad"
    source.write_bytes(b"x")
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: str(source))
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda s: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy_hashed(str(source)):
        pytest.fail("the body must not run")

    assert source.read_bytes() == b"x", "the source was neither written nor unlinked"


def test_snapshot_copy_hashed_removes_the_snapshot_when_the_body_fails(tmp_path):
    """What retired the deferred-unlink dance in all five tools: the snapshot
    is removed on any exception raised inside the body."""
    source = tmp_path / "data.h5ad"
    source.write_bytes(b"x")

    claimed = None
    with contextlib.suppress(RuntimeError), snapshot_copy_hashed(str(source)) as (output_path, _):
        claimed = output_path
        raise RuntimeError("boom")

    assert claimed is not None
    assert not Path(claimed).exists()
    assert source.is_file()


def test_snapshot_copy_hashed_never_removes_a_file_it_did_not_create(tmp_path, monkeypatch):
    """The property the converted tools' bespoke samefile guards used to make
    by hand: only a claimed path is ever unlinked."""
    source = tmp_path / "data.h5ad"
    source.write_bytes(b"x")
    bystander = tmp_path / "data-edit-2026-08-24-00-00-01.h5ad"
    bystander.write_bytes(b"not mine")
    monkeypatch.setattr("hca_anndata_tools.write.generate_output_path", lambda p: str(bystander))
    monkeypatch.setattr("hca_anndata_tools.write.time.sleep", lambda s: None)

    with pytest.raises(SameSecondSnapshotError), snapshot_copy_hashed(str(source)):
        pass

    assert bystander.read_bytes() == b"not mine"


def test_write_h5ad_normalizes_nullable_strings(sample_h5ad_for_write):
    """The write funnel's half of the write profile (#641): a mask-0
    StringDtype column is flattened to plain str — value-identical — and the
    output carries the plain string-array encoding; the result names what
    was normalized."""
    adata = ad.read_h5ad(sample_h5ad_for_write)
    adata.obs["lineage"] = pd.array(["a"] * adata.n_obs, dtype="string")

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" not in result, result.get("error")
    assert result["encodings_normalized"] == ["obs['lineage']"]
    out = ad.read_h5ad(result["output_path"])
    assert not isinstance(out.obs["lineage"].dtype, pd.StringDtype)
    assert list(out.obs["lineage"].astype(str)) == ["a"] * adata.n_obs


def test_write_h5ad_refuses_masked_strings_untouched(sample_h5ad_for_write):
    """A masked string has no plain representation — flattening would
    fabricate text for missing data. Refused by name, before any bytes, and
    adata comes back exactly as passed: dtype unconverted, log unstamped."""
    adata = ad.read_h5ad(sample_h5ad_for_write)
    adata.obs["lineage"] = pd.array(["a", pd.NA] * (adata.n_obs // 2), dtype="string")

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "obs['lineage']" in result["error"]
    assert "masked (null) string" in result["error"]
    assert_no_snapshot_written(sample_h5ad_for_write)
    assert isinstance(adata.obs["lineage"].dtype, pd.StringDtype)  # not converted
    assert "provenance" not in adata.uns  # not stamped


def test_write_h5ad_removes_partial_output_on_failure(sample_h5ad_for_write):
    """A failed write must not leave a truncated file wearing the
    -edit-<timestamp> snapshot name — resolve_latest would pick it up as a
    good snapshot."""
    adata = ad.read_h5ad(sample_h5ad_for_write)
    adata.uns["unserializable"] = object()

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "edit_entries" not in result["error"]  # the write itself must be what failed
    assert_no_snapshot_written(sample_h5ad_for_write)
    # Unstamped: a retry must not double-append the edit log.
    assert "provenance" not in adata.uns


def test_write_h5ad_funnel_normalizes_varm_and_uns(sample_h5ad_for_write):
    """Normalization reaches wherever anndata serializes a dataframe or
    pandas array — not just obs/var."""
    adata = ad.read_h5ad(sample_h5ad_for_write)
    adata.varm["annotations"] = pd.DataFrame(
        {"family": pd.array(["x"] * adata.n_vars, dtype="string")}, index=adata.var_names
    )
    adata.uns["meta"] = {"table": pd.DataFrame({"name": pd.array(["y"], dtype="string")})}

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" not in result, result.get("error")
    assert "varm['annotations']['family']" in result["encodings_normalized"]
    assert "uns['meta']['table']['name']" in result["encodings_normalized"]
    out = ad.read_h5ad(result["output_path"])
    assert not isinstance(out.varm["annotations"]["family"].dtype, pd.StringDtype)


def test_write_h5ad_refuses_a_taken_output_path(tmp_path, sample_h5ad_for_write):
    """The output name is claimed with O_EXCL before anything is written —
    an occupied name is refused outright, so a failed write can never have
    truncated (mode 'w') or deleted a pre-existing file."""
    decoy = tmp_path / "decoy.h5ad"
    decoy.write_bytes(b"pre-existing bytes")
    adata = ad.read_h5ad(sample_h5ad_for_write)

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()], output_path=str(decoy))

    assert "error" in result
    assert "already exists" in result["error"]
    assert decoy.read_bytes() == b"pre-existing bytes"
    # Unstamped: a retry must not double-append the edit log.
    assert "provenance" not in adata.uns


def test_forward_encodings_normalized_is_the_one_spelling():
    """Every tool that rebuilds its result dict forwards through this helper,
    so the skills' claim that write_h5ad-based tools report what they
    normalized cannot silently go false for one of them."""
    assert forward_encodings_normalized({"encodings_normalized": ["x"]}, {"a": 1}) == {
        "a": 1,
        "encodings_normalized": ["x"],
    }
    assert forward_encodings_normalized({"output_path": "p"}, {"a": 1}) == {"a": 1}


def test_write_h5ad_masked_refusal_never_hashes_the_source(sample_h5ad_for_write, monkeypatch):
    """A doomed write on a multi-gigabyte file must not stream the whole
    source for its SHA-256 first — the masked refusal runs before
    build_edit_log's hash (fresh-verifier finding)."""
    import hca_anndata_tools.write as write_module

    def _boom(path):
        raise AssertionError("source was hashed on a refused write")

    monkeypatch.setattr(write_module, "_compute_sha256", _boom)
    adata = ad.read_h5ad(sample_h5ad_for_write)
    adata.obs["lineage"] = pd.array(["a", pd.NA] * (adata.n_obs // 2), dtype="string")

    result = write_h5ad(adata, str(sample_h5ad_for_write), [_make_entry()])

    assert "error" in result
    assert "masked (null) string" in result["error"]


SPARSE_MATRICES = ("X", "raw/X", "layers/counts_csr", "layers/counts_csc")
MATRIX_ARRAYS = ("data", "indices", "indptr")
PIECE = 11


def _widen(path, dataset: str) -> None:
    """Store ``dataset`` as 64-bit integers."""
    with h5py.File(path, "a") as f:
        values = f[dataset][()].astype(np.int64)  # pyright: ignore[reportIndexIssue, reportAttributeAccessIssue]
        del f[dataset]
        f.create_dataset(dataset, data=values)


@pytest.fixture
def matrices_h5ad(tmp_path, monkeypatch) -> Path:
    """A file with sparse ``X`` (64-bit indices), ``raw/X`` and two sparse layers, copied ``PIECE`` values at a time."""
    monkeypatch.setattr(_pieces, "PIECE_VALUES", PIECE)
    rng = np.random.default_rng(3)
    counts = rng.integers(0, 4, size=(23, 9)).astype(np.float32)
    path = write_matrix_h5ad(tmp_path / "matrices.h5ad", counts, "csr", raw=counts * 2)
    add_layers(path)
    _widen(path, "X/indices")
    return path


def _write_backed(path) -> str:
    with open_h5ad(str(path), backed="r") as adata:
        result = write_h5ad(adata, str(path), [_make_entry()], compression="gzip", compression_opts=4)
    assert "error" not in result, result
    return result["output_path"]


def _recording_writer(calls: list):
    def write_func(store, elem_name, elem, *, dataset_kwargs):
        calls.append((store.name, elem_name, elem, dict(dataset_kwargs)))

    return write_func


@pytest.mark.parametrize("fmt", ["csr", "csc"])
def test_the_hook_copies_an_on_disk_sparse_matrix_itself(tmp_path, monkeypatch, fmt):
    monkeypatch.setattr(_pieces, "PIECE_VALUES", PIECE)
    counts = np.random.default_rng(7).integers(0, 4, size=(23, 9)).astype(np.float32)
    path = write_matrix_h5ad(tmp_path / "source.h5ad", counts, fmt)
    calls = []

    with h5py.File(path) as source, h5py.File(tmp_path / "out.h5", "w") as out:
        stored = source["X"]
        assert len(stored["data"]) > PIECE and len(stored["data"]) % PIECE  # pyright: ignore[reportArgumentType, reportIndexIssue]
        write._copy_sparse_in_pieces(
            _recording_writer(calls),
            out,
            "copied",
            sparse_dataset(stored),  # pyright: ignore[reportArgumentType]
            dataset_kwargs={"compression": "gzip", "compression_opts": 4},
            iospec=None,
        )

        assert calls == []
        attrs = out["copied"].attrs
        assert set(attrs) == set(stored.attrs) == {"encoding-type", "encoding-version", "shape"}
        assert (attrs["encoding-type"], attrs["encoding-version"]) == (f"{fmt}_matrix", "0.1.0")
        assert tuple(attrs["shape"]) == (23, 9)  # pyright: ignore[reportArgumentType]
        for array in MATRIX_ARRAYS:
            kept, original = out[f"copied/{array}"], stored[array]  # pyright: ignore[reportIndexIssue]
            assert kept.dtype == original.dtype, array  # pyright: ignore[reportAttributeAccessIssue]
            assert np.array_equal(kept[()], original[()]), array  # pyright: ignore[reportIndexIssue]
            assert (kept.compression, kept.compression_opts) == ("gzip", 4), array  # pyright: ignore[reportAttributeAccessIssue]
        assert np.array_equal(read_elem(out["copied"]).toarray(), counts)  # pyright: ignore[reportArgumentType, reportAttributeAccessIssue]


@pytest.mark.parametrize(
    "elem",
    [
        sp.csr_matrix(np.eye(3, dtype=np.float32)),
        np.eye(3, dtype=np.float32),
        pd.DataFrame({"a": [1, 2]}, index=["x", "y"]),
        "a string",
    ],
    ids=["in-memory sparse matrix", "dense array", "dataframe", "string"],
)
def test_the_hook_hands_anything_else_to_anndatas_writer(tmp_path, elem):
    calls = []

    with h5py.File(tmp_path / "out.h5", "w") as out:
        write._copy_sparse_in_pieces(
            _recording_writer(calls), out, "elem", elem, dataset_kwargs={"compression": "gzip"}, iospec=None
        )

        assert list(out) == []
    assert len(calls) == 1
    store_name, elem_name, passed, dataset_kwargs = calls[0]
    assert (store_name, elem_name, dataset_kwargs) == ("/", "elem", {"compression": "gzip"})
    assert passed is elem


def _set_title(path) -> str:
    result = set_uns(str(path), "title", "New title")
    assert "error" not in result, result
    return result["output_path"]


@pytest.mark.parametrize("write_copy", [_write_backed, _set_title], ids=["write_h5ad backed", "set_uns"])
def test_a_sparse_array_is_never_read_whole(matrices_h5ad, h5_reads, write_copy):
    write_copy(matrices_h5ad)

    arrays = {f"{matrix}/{array}" for matrix in SPARSE_MATRICES for array in MATRIX_ARRAYS}
    matrix_reads = [read for read in h5_reads if read.file == str(matrices_h5ad) and read.name in arrays]
    assert {read.name for read in matrix_reads} == arrays
    assert [read for read in matrix_reads if read.method != "__getitem__" or read.values > PIECE] == []


def test_set_uns_writes_what_a_write_of_the_file_loaded_whole_does(matrices_h5ad, tmp_path):
    loaded = ad.read_h5ad(matrices_h5ad)
    loaded.uns["title"] = "New title"
    expected = write_h5ad(loaded, str(matrices_h5ad), [_make_entry()], output_path=str(tmp_path / "expected.h5ad"))

    result = compare_h5ad(expected["output_path"], _set_title(matrices_h5ad), ignore=["uns/provenance"])

    assert result["equal"] is True, result


def _storage(f: h5py.File) -> dict[str, tuple]:
    """Each dataset's compression, its level and its chunks, without our provenance."""
    stored = {}

    def add(name: str, item) -> None:
        if isinstance(item, h5py.Dataset) and not name.startswith("uns/provenance"):
            stored[name] = (item.compression, item.compression_opts, item.chunks)

    f.visititems(add)
    return stored


@pytest.mark.parametrize("has_raw", [True, False], ids=["raw", "no raw"])
@pytest.mark.parametrize("write_copy", [_write_backed, _set_title], ids=["write_h5ad backed", "set_uns"])
def test_a_file_without_x_is_written_as_when_loaded_whole(matrices_h5ad, tmp_path, h5_reads, write_copy, has_raw):
    path, expected = tmp_path / "no-x.h5ad", tmp_path / "expected.h5ad"
    adata = ad.read_h5ad(matrices_h5ad)
    adata.X = None
    adata.uns["title"] = "New title"
    adata.obs["batch"] = ["a", "b"] * 11 + ["a"]
    adata.obsm["X_umap"], adata.varm["PCs"] = np.ones((23, 2)), np.ones((9, 3))
    adata.obsp["near"], adata.varp["near"] = sp.eye(23, format="csr"), sp.eye(9, format="csr")
    if not has_raw:
        del adata.raw
    adata.write_h5ad(path)
    ad.read_h5ad(path).write_h5ad(expected, compression="gzip", compression_opts=4)
    h5_reads.clear()

    output = write_copy(path)

    matrices = ("raw/X/", "layers/counts_csr/", "layers/counts_csc/")
    copied = [read for read in h5_reads if read.file == str(path) and read.name.startswith(matrices)]
    assert copied != []
    assert max(read.values for read in copied) <= PIECE
    result = compare_h5ad(str(expected), output, ignore=["uns/provenance"])
    assert result["equal"] is True, result
    with h5py.File(expected) as wanted, h5py.File(output) as written:
        assert "X" not in written
        assert set(written) == set(wanted)
        assert dict(written.attrs) == dict(wanted.attrs)
        storage = _storage(written)
        assert storage == _storage(wanted)
        assert {storage[f"layers/counts_{fmt}/data"][0] for fmt in ("csr", "csc")} == {"gzip"}


def test_write_h5ad_backed_keeps_each_sparse_array(matrices_h5ad):
    output = _write_backed(matrices_h5ad)

    with h5py.File(matrices_h5ad) as before, h5py.File(output) as after:
        assert before["X/indices"].dtype == np.int64  # pyright: ignore[reportAttributeAccessIssue]
        for matrix in SPARSE_MATRICES:
            for attr in ("encoding-type", "encoding-version", "shape"):
                assert np.array_equal(after[matrix].attrs[attr], before[matrix].attrs[attr]), f"{matrix} {attr}"  # pyright: ignore[reportArgumentType]
            for array in MATRIX_ARRAYS:
                kept, stored = after[f"{matrix}/{array}"], before[f"{matrix}/{array}"]
                assert kept.dtype == stored.dtype, f"{matrix}/{array}"  # pyright: ignore[reportAttributeAccessIssue]
                assert np.array_equal(kept[()], stored[()]), f"{matrix}/{array}"  # pyright: ignore[reportIndexIssue]
                assert (kept.compression, kept.compression_opts) == ("gzip", 4), f"{matrix}/{array}"  # pyright: ignore[reportAttributeAccessIssue]
                # A last piece shorter than the rest, in every array.
                assert stored.size % PIECE, f"{matrix}/{array}"  # pyright: ignore[reportAttributeAccessIssue]


def test_write_h5ad_backed_writes_a_matrix_with_no_stored_values(tmp_path):
    path = write_matrix_h5ad(tmp_path / "empty.h5ad", np.zeros((6, 4), dtype=np.float32), "csr")

    written = ad.read_h5ad(_write_backed(path))

    assert written.shape == (6, 4)
    assert written.X.nnz == 0  # pyright: ignore[reportAttributeAccessIssue, reportOptionalMemberAccess]


def test_write_h5ad_backed_writes_a_repeated_string_column_as_a_categorical(tmp_path):
    path = write_matrix_h5ad(tmp_path / "strings.h5ad", np.ones((4, 3), dtype=np.float32), "csr")
    with h5py.File(path, "a") as f:
        obs = f["obs"]
        make_plain_string_column(obs, "note", ["a", "b", "a", "b"])  # pyright: ignore[reportArgumentType]
        obs.attrs["column-order"] = np.array(["note"], dtype=object)

    with h5py.File(_write_backed(path)) as f:
        assert f["obs/note"].attrs["encoding-type"] == "categorical"


def test_write_h5ad_backed_writes_what_an_in_memory_write_does(matrices_h5ad, tmp_path):
    with h5py.File(matrices_h5ad, "a") as f:
        make_plain_string_column(f["obs"], "note", ["a", "b"] * 11 + ["a"])  # pyright: ignore[reportArgumentType]
        f["obs"].attrs["column-order"] = np.array(["note"], dtype=object)
        make_plain_string_column(f["raw/var"], "symbol", ["g", "h"] * 4 + ["g"])  # pyright: ignore[reportArgumentType]
        f["raw/var"].attrs["column-order"] = np.array(["symbol"], dtype=object)
    in_memory = str(tmp_path / "in-memory.h5ad")
    result = write_h5ad(ad.read_h5ad(matrices_h5ad), str(matrices_h5ad), [_make_entry()], output_path=in_memory)
    assert "error" not in result, result

    backed = _write_backed(matrices_h5ad)
    compared = compare_h5ad(backed, in_memory, ignore=["uns/provenance"])

    with h5py.File(backed) as f:
        assert f["raw/var/symbol"].attrs["encoding-type"] == "categorical"
    assert compared["equal"] is True, compared
    assert compared["encoding_differences"] == []
    assert compared["elements_compared"] == 10


def test_write_h5ad_in_memory_goes_through_anndata_alone(sample_h5ad_for_write, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("an in-memory AnnData reached the piecewise writer")

    monkeypatch.setattr(write, "_copy_sparse_in_pieces", fail)

    result = write_h5ad(ad.read_h5ad(sample_h5ad_for_write), str(sample_h5ad_for_write), [_make_entry()])

    assert "error" not in result
