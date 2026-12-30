"""Write h5ad files with timestamped naming and edit log tracking."""

from __future__ import annotations

import contextlib
import functools
import glob
import hashlib
import json
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import hca_metadata_schema

from . import __version__
from ._errors import Refusal
from ._keys import EDIT_LOG_KEY, MASKED_STRING_REMEDY, PROVENANCE_KEY
from ._pieces import piece_slices

if TYPE_CHECKING:
    from anndata import AnnData

# hca_tracker_client.verify._EDITED copies this pattern (that package cannot import this one); change both together.
_TIMESTAMP_PATTERN = re.compile(r"-edit-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}(?=\.h5ad$)")
_TIMESTAMP_FORMAT = "%Y-%m-%d-%H-%M-%S"

_HASH_CHUNK_SIZE = 1 << 20  # 1 MB — keeps syscall count low on multi-GB files
_REQUIRED_ENTRY_KEYS = {"timestamp", "tool", "tool_version", "operation", "description"}

# The message every tool returns when a snapshot name collides with its own
# source. Shared so the wording cannot drift between call sites — it contains
# a non-ASCII em dash, which is exactly what drifts on a re-type.
SAME_SECOND_SNAPSHOT_ERROR = "An edit snapshot for this second already exists — retry in a moment."


class MissingLineageRootError(Refusal):
    """The source is an edit snapshot whose original is not beside it.

    Editing it anyway would end with :func:`cleanup_previous_version`
    deleting the directory's only copy — refusing up front is what keeps
    the recoverability premise (#614/#619) true: the original always
    survives, and the chain never runs where there is no original.
    """


class SameSecondSnapshotError(Refusal):
    """A snapshot could not be named distinctly from the file it copies.

    Carries :data:`SAME_SECOND_SNAPSHOT_ERROR` as its message, so a handler
    routing through :func:`_errors.failure_result` reports it unchanged. The
    message is a retry instruction; dressed in a traceback it would read as a
    crash.
    """


def _compute_sha256(path: str) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(_HASH_CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_with_sha256(source_path: str, dest_path: str) -> str:
    """Copy source to dest and return the source's SHA-256 hex digest.

    One streaming pass instead of a hash read followed by a copy read —
    on a multi-GB h5ad that halves the read I/O of a copy-and-patch tool.

    Refuses same-file calls: opening dest with 'wb' would truncate the
    source to zero bytes before reading it, so this must fail the way
    shutil.copy2 does rather than trust every caller's same-second guard.
    samefile() compares filesystem identity (inode), catching hard links
    that a resolved-path comparison would miss; it raises on a missing
    path, so it only runs when dest already exists.
    """
    if Path(dest_path).exists() and Path(source_path).samefile(dest_path):
        raise shutil.SameFileError(f"{source_path!r} and {dest_path!r} are the same file")
    h = hashlib.sha256()
    with Path(source_path).open("rb") as src, Path(dest_path).open("wb") as dst:
        for chunk in iter(lambda: src.read(_HASH_CHUNK_SIZE), b""):
            h.update(chunk)
            dst.write(chunk)
    shutil.copystat(source_path, dest_path)
    return h.hexdigest()


def _try_claim(path: str) -> bool:
    """Atomically create an empty file at ``path``; False if the name is taken.

    ``O_CREAT | O_EXCL`` is the whole point: testing occupancy and then copying
    leaves a window in which another writer can take the name, and ``copy2``
    would then silently overwrite their file. Creating the file *is* the claim,
    so there is no window to lose.

    It also settles the symlink case without a separate check — ``O_EXCL``
    refuses a symlink at the path, including a broken one that
    ``Path.exists()`` reports as absent.
    """
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    os.close(fd)
    return True


def _claim_snapshot_path(path: str) -> str:
    """Claim, and return, a snapshot path that no other file holds.

    ``generate_output_path`` timestamps to the second, so a name can already be
    taken — by the source itself (a snapshot edited within that same second),
    by an alias of it, or by a sibling tool's snapshot from the same second.
    All three are the same problem: the name is not ours to write. Waiting out
    the boundary and regenerating resolves every one of them, which is cheaper
    than failing a run the caller must then notice and retry.

    Returns with an empty file already created at the claimed path — that is
    what makes the caller's cleanup unambiguous. The name was ours to take, so
    whatever sits there afterwards is ours to remove.

    Raises:
        SameSecondSnapshotError: Still taken after waiting out the boundary.
    """
    output_path = generate_output_path(path)
    if _try_claim(output_path):
        return output_path
    time.sleep(1)
    output_path = generate_output_path(path)
    if _try_claim(output_path):
        return output_path
    raise SameSecondSnapshotError(SAME_SECOND_SNAPSHOT_ERROR)


@contextlib.contextmanager
def _claimed(output_path: str) -> Iterator[None]:
    """Remove the file at ``output_path`` if the body fails.

    The one spelling of the claim model's cleanup half: the caller claimed
    the name (``_try_claim`` / :func:`_claim_snapshot_path`), so the file is
    ours by construction and removing it can never delete pre-existing data —
    and no partial file survives wearing the ``-edit-<timestamp>`` name
    ``resolve_latest`` selects by.
    """
    try:
        yield
    except BaseException:
        with contextlib.suppress(OSError):
            Path(output_path).unlink()
        raise


@contextlib.contextmanager
def snapshot_copy(path: str) -> Iterator[str]:
    """Yield the path of a fresh snapshot copy of ``path``, cleaning it up on error.

    Wraps ``shutil.copy2`` with the three things every copy-and-patch tool
    needs around it, each of which is a way to lose data if omitted:

    * a destination name no file already occupies — see
      :func:`_claim_snapshot_path`;
    * a refusal, rather than a silent overwrite, when that cannot be arranged;
    * removal of the snapshot if the copy or the caller's body then fails.
      ``shutil.copyfile`` opens the destination ``'wb'`` and leaves a partial
      file behind on error, and a leftover partial is worse than an error: it
      carries the newest ``-edit-`` timestamp, so :func:`resolve_latest` would
      hand that truncated file to every later call on the dataset.

    Body exceptions propagate after the snapshot is removed, so a caller's own
    ``except`` still sees them. A caller that returns normally keeps the
    snapshot.

    Args:
        path: Path to the source file. Callers should pass a
            :func:`resolve_latest`-resolved path.
    Yields:
        Path to the newly created snapshot copy. Use
        :func:`snapshot_copy_hashed` when the caller also needs the source
        digest for the edit log.

    Raises:
        SameSecondSnapshotError: No free snapshot name was available, even
            after waiting out the second boundary.
    """
    output_path = _claim_snapshot_path(path)

    with _claimed(output_path):
        try:
            shutil.copy2(path, output_path)
        except shutil.SameFileError as e:
            # Nothing was written — the copy compares inodes before opening
            # the destination — but the claimed file must still go, which
            # _claimed does on this re-raise (#597).
            raise SameSecondSnapshotError(SAME_SECOND_SNAPSHOT_ERROR) from e
        yield output_path


@contextlib.contextmanager
def snapshot_copy_hashed(path: str) -> Iterator[tuple[str, str]]:
    """:func:`snapshot_copy`, yielding the source's SHA-256 alongside the path.

    The digest is computed *during* the copy, so a caller that needs it for
    the edit log does not read the whole file a second time —
    :func:`build_edit_log` hashes the source itself when not given one.
    Separate from :func:`snapshot_copy` rather than a flag on it because the
    streaming copy this requires is slower than ``shutil.copy2`` when the
    digest goes unused: measured on a 6.7 GB file, copy2 2.7 s, copy2 plus a
    separate hash 6.0 s, one streaming pass 4.3 s.

    Yields:
        ``(output_path, sha256)`` for the newly created snapshot copy.

    Raises:
        SameSecondSnapshotError: No free snapshot name was available, even
            after waiting out the second boundary.
    """
    output_path = _claim_snapshot_path(path)

    with _claimed(output_path):
        try:
            sha256 = _copy_with_sha256(path, output_path)
        except shutil.SameFileError as e:
            # See snapshot_copy: nothing written, claimed file removed on
            # this re-raise.
            raise SameSecondSnapshotError(SAME_SECOND_SNAPSHOT_ERROR) from e
        yield output_path, sha256


def strip_timestamp(filename: str) -> str:
    """Strip an existing UTC timestamp suffix from an h5ad filename.

    Args:
        filename: A filename (not a full path), e.g. 'foo-edit-2026-03-27-13-54-26.h5ad'.

    Returns:
        The filename without the timestamp suffix, e.g. 'foo.h5ad'.
    """
    return _TIMESTAMP_PATTERN.sub("", filename)


def _base_stem(path: str) -> str:
    """Extract the base stem (no timestamp, no extension) from an h5ad path."""
    return strip_timestamp(Path(path).name).removesuffix(".h5ad")


def generate_timestamp() -> str:
    """Generate a UTC timestamp string for output filenames."""
    return datetime.now(UTC).strftime(_TIMESTAMP_FORMAT)


def generate_output_path(source_path: str) -> str:
    """Generate a timestamped output path from a source h5ad path.

    Refuses (:class:`MissingLineageRootError`) when ``source_path`` is itself
    an edit snapshot and its original — the timestamp-stripped name — is not
    beside it. Such a snapshot is the directory's only copy of the lineage:
    the next edit's :func:`cleanup_previous_version` would delete it, which
    is exactly the loss the snapshot chain exists to prevent. Every mutating
    tool names its output through this function, so the refusal holds
    chain-wide.

    Args:
        source_path: Path to the source .h5ad file.

    Returns:
        Path string in the same directory as source_path.
    """
    source = Path(source_path)
    if _is_timestamped(source_path):
        root = source.with_name(strip_timestamp(source.name))
        if not root.is_file():
            raise MissingLineageRootError(
                f"Refusing to edit: {source.name} is an edit snapshot but its "
                f"original ({root.name}) is not beside it, so this is the "
                f"directory's only copy of the lineage and the next cleanup "
                f"would delete it. Copy the original into the directory, or "
                f"rename this file to {root.name} to start a new lineage."
            )
    stem = _base_stem(source_path)
    return str(source.parent / f"{stem}-edit-{generate_timestamp()}.h5ad")


def resolve_latest(path: str) -> str:
    """Find the latest timestamped version of an h5ad file.

    Given any version of a file (original or timestamped), scans the
    directory for timestamped variants and returns the newest one.
    If no timestamped versions exist, returns the original path.

    Args:
        path: Path to any version of an h5ad file.

    Returns:
        Path to the latest timestamped version, or the original if none exist.
    """
    directory = Path(path).parent
    stem = _base_stem(path)

    # Glob for timestamped variants, then strict regex filter on full basename
    full_re = re.compile(rf"^{re.escape(stem)}-edit-\d{{4}}-\d{{2}}-\d{{2}}-\d{{2}}-\d{{2}}-\d{{2}}\.h5ad$")
    candidates = [f for f in directory.glob(f"{glob.escape(stem)}-edit-*-*-*-*-*-*.h5ad") if full_re.match(f.name)]

    if not candidates:
        return path

    # Timestamps are lexicographically ordered
    return str(max(candidates))


def _is_timestamped(path: str) -> bool:
    """Check if a path has a timestamp suffix (i.e. it's an edit, not the original)."""
    return bool(_TIMESTAMP_PATTERN.search(Path(path).name))


def has_edit_log_operation(adata, operation: str) -> bool:
    """Return True if ``uns['provenance']['edit_history']`` contains an
    entry with the given ``operation`` value.

    Accepts both shapes the edit log can take, mirroring
    :func:`build_edit_log`'s input handling:

    * JSON string — the on-disk shape (what
      :func:`read_edit_log_h5py` returns and what AnnData round-trips
      through HDF5).
    * Python ``list`` of dicts — the in-flight shape during write
      transformations, before the log is serialized.

    Returns False if the log is missing, malformed, or contains no
    matching entry. Each entry's ``operation`` is the machine-readable
    name set by :func:`make_edit_entry` (e.g. ``"import_cellxgene"``,
    ``"strip_forbidden_obs_columns"``).

    Use this to gate tools on file origin / prior edits without having
    to parse the edit-log JSON yourself. Common case: refusing to run a
    redundant operation that an earlier tool already performed.

    Args:
        adata: An AnnData (or anything with a ``.uns`` mapping).
        operation: The operation name to look for.

    Returns:
        ``True`` if any matching entry exists, ``False`` otherwise.
    """
    provenance = adata.uns.get(PROVENANCE_KEY)
    if not isinstance(provenance, dict):
        return False
    log_raw = provenance.get(EDIT_LOG_KEY)
    if isinstance(log_raw, str):
        try:
            log = json.loads(log_raw)
        except json.JSONDecodeError:
            return False
    elif isinstance(log_raw, list):
        log = log_raw
    else:
        return False
    if not isinstance(log, list):
        return False
    return any(isinstance(entry, dict) and entry.get("operation") == operation for entry in log)


def make_edit_entry(
    operation: str,
    description: str,
    details: dict | None = None,
) -> dict:
    """Build an edit-log entry with timestamp, tool, tool_version and hca_metadata_schema_version populated.

    Args:
        operation: Short machine-readable operation name (e.g. 'set_uns').
        description: Human-readable description of the change.
        details: Optional operation-specific structured data.

    Returns:
        A dict with the standard edit-log entry shape, ready to pass to
        write_h5ad() or build_edit_log().
    """
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "tool": "hca-anndata-tools",
        "tool_version": __version__,
        # The installed LinkML schema the tool used, not one the file is claimed to satisfy (#802)
        "hca_metadata_schema_version": hca_metadata_schema.__version__,
        "operation": operation,
        "description": description,
        "details": details if details is not None else {},
    }


def parse_edit_log(existing_log_raw: str | list) -> dict:
    """The existing edit log as a list, or the reason it cannot be used.

    Split out of :func:`build_edit_log` because it needs no digest: a caller
    holding the raw log can refuse a corrupt one *before* copying a multi-GB
    file, rather than after the copy and the mutations (#597).

    Returns:
        Dict with 'log' (the entries) on success, or 'error'.
    """
    if isinstance(existing_log_raw, list):
        return {"log": existing_log_raw}
    if not isinstance(existing_log_raw, str):
        return {
            "error": (
                f"Existing {EDIT_LOG_KEY} has unsupported type "
                f"{type(existing_log_raw).__name__}; refusing to overwrite edit log"
            )
        }
    try:
        existing_log = json.loads(existing_log_raw)
    except json.JSONDecodeError:
        return {"error": f"Existing {EDIT_LOG_KEY} contains invalid JSON"}
    if not isinstance(existing_log, list):
        return {"error": f"Existing {EDIT_LOG_KEY} decoded to {type(existing_log).__name__}, expected list"}
    return {"log": existing_log}


def build_edit_log(
    existing_log_raw: str | list,
    edit_entries: list[dict],
    source_path: str,
    source_sha256: str | None = None,
) -> dict:
    """Build an updated edit log JSON string.

    Validates entries, computes SHA-256 of the source file, stamps each
    entry with source_file and source_sha256, and appends to the existing log.

    Args:
        existing_log_raw: Current edit log value (JSON string or list).
            Use "[]" if no log exists.
        edit_entries: New entries to append. Required keys:
            timestamp, tool, tool_version, operation, description.
        source_path: Path to the source .h5ad file on disk.
        source_sha256: Pre-computed SHA-256 hex digest. If None, computed
            from source_path.

    Returns:
        Dict with 'json' (updated JSON string) on success, or 'error'.
    """
    if not edit_entries:
        return {"error": "edit_entries must not be empty — every write should document what changed"}

    for i, entry in enumerate(edit_entries):
        missing = _REQUIRED_ENTRY_KEYS - entry.keys()
        if missing:
            return {"error": f"edit_entries[{i}] missing required keys: {sorted(missing)}"}

    sha256 = source_sha256 if source_sha256 is not None else _compute_sha256(source_path)
    source_filename = Path(source_path).name

    stamped_entries = [{**entry, "source_file": source_filename, "source_sha256": sha256} for entry in edit_entries]

    parsed = parse_edit_log(existing_log_raw)
    if "error" in parsed:
        return parsed

    return {"json": json.dumps(parsed["log"] + stamped_entries)}


def cleanup_previous_version(source_path: str, output_path: str) -> None:
    """Delete previous timestamped version if applicable.

    Never deletes the original (non-timestamped) file. Skips if output
    overwrote source in place (same-second write).
    """
    if _is_timestamped(source_path) and source_path != output_path and Path(source_path).is_file():
        with contextlib.suppress(OSError):
            Path(source_path).unlink()  # write succeeded; stale file is harmless


def _convert_column(df, col: str) -> None:
    df[col] = df[col].astype(object)


def _convert_index(df) -> None:
    df.index = df.index.astype(object)


def _convert_index_categories(df) -> None:
    df.index = df.index.rename_categories(df.index.categories.astype(object))


def _convert_categories(df, col: str) -> None:
    # Categories cannot hold pd.NA (pandas refuses), so this conversion is
    # always safe; the codes are untouched.
    df[col] = df[col].cat.rename_categories(df[col].cat.categories.astype(object))


def _convert_uns_array(mapping, key: str) -> None:
    mapping[key] = mapping[key].astype(object)


def _convert_uns_categories(mapping, key: str) -> None:
    cat = mapping[key]
    mapping[key] = cat.rename_categories(cat.categories.astype(object))


def normalize_nullable_strings(adata: AnnData) -> tuple[list[str], list[str]]:
    """Convert pandas nullable strings to plain ``str``, in place; name what cannot be.

    The write funnel's half of the write profile (contract principle 5):
    anndata 0.11.4 raises on a ``StringArray`` — only *after* it has already
    streamed X into the output — and the profile is plain ``string-array``
    anyway, so the funnel normalizes instead of writing the nullable
    encoding. Covers the value a column holds, the categories behind a
    categorical, and every dataframe anndata serializes: obs, var, raw.var,
    the obsm/varm/raw.varm frames, and uns — including DataFrames and bare
    pandas arrays nested in uns dicts.

    Returns ``(normalized, masked)`` — locations converted, and locations
    holding masked (pd.NA) values. A masked string has **no** plain
    representation: flattening would fabricate text for missing data and no
    validator would object, so the caller refuses those by name. The walk
    collects first and converts after, so when anything is masked *nothing*
    has been touched — a refusal leaves ``adata`` exactly as passed.

    The conversion itself is dtype-only: values are identical afterwards
    (``StringDtype`` → ``object``-backed ``str``; a categorical keeps its
    codes and gets its categories' dtype converted), and re-running it is a
    no-op. A caller whose write later fails keeps the normalized dtypes —
    lossless, and the retry writes the same bytes.
    """
    import pandas as pd

    def is_nullable_string(dtype) -> bool:
        return isinstance(dtype, pd.StringDtype)

    frames = [("obs", adata.obs), ("var", adata.var)]
    if adata.raw is not None:
        frames.append(("raw.var", adata.raw.var))
        frames += [(f"raw.varm['{k}']", v) for k, v in adata.raw.varm.items() if isinstance(v, pd.DataFrame)]
    frames += [(f"obsm['{k}']", v) for k, v in adata.obsm.items() if isinstance(v, pd.DataFrame)]
    frames += [(f"varm['{k}']", v) for k, v in adata.varm.items() if isinstance(v, pd.DataFrame)]

    # (loc, apply) pairs, collected before anything is converted.
    actions: list[tuple[str, Callable[[], None]]] = []
    masked: list[str] = []

    def collect_uns(prefix: str, mapping) -> None:
        for k, v in mapping.items():
            loc = f"{prefix}['{k}']"
            if isinstance(v, pd.DataFrame):
                frames.append((loc, v))
            elif isinstance(v, dict):
                collect_uns(loc, v)
            elif isinstance(getattr(v, "dtype", None), pd.CategoricalDtype):
                # A bare Categorical in uns (read back from a #638-shaped
                # file) carries the nullable dtype in its categories.
                if isinstance(v, pd.Categorical) and is_nullable_string(v.dtype.categories.dtype):
                    actions.append((loc, functools.partial(_convert_uns_categories, mapping, k)))
            elif is_nullable_string(getattr(v, "dtype", None)):
                if pd.isna(v).any():
                    masked.append(loc)
                else:
                    actions.append((loc, functools.partial(_convert_uns_array, mapping, k)))

    collect_uns("uns", adata.uns)
    for name, df in frames:
        index_dtype = df.index.dtype
        # The index policy, per case (fresh-verifier round on #649 — the
        # earlier flatten-any-string-categorical arm refused and rewrote
        # in-profile files stock anndata writes):
        # - StringDtype index: the #638 read-back. Masked → refuse (stock
        #   cannot write it either way); else flatten to plain values.
        # - Categorical index whose *categories* are StringDtype: the
        #   nullable dtype hides a level down. Convert the categories'
        #   dtype only — the container stays categorical (in-profile), and
        #   NaN entries are code -1, also in-profile: nothing to refuse.
        # - Every other categorical index (plain-string, numeric,
        #   object-numeric): in-profile as it stands; untouched.
        if isinstance(index_dtype, pd.CategoricalDtype):
            if is_nullable_string(index_dtype.categories.dtype):
                actions.append((f"{name} index", functools.partial(_convert_index_categories, df)))
        elif is_nullable_string(index_dtype):
            if df.index.isna().any():
                masked.append(f"{name} index")
            else:
                actions.append((f"{name} index", functools.partial(_convert_index, df)))
        for col in df.columns:
            loc = f"{name}['{col}']"
            dtype = df[col].dtype
            if isinstance(dtype, pd.CategoricalDtype):
                if is_nullable_string(dtype.categories.dtype):
                    actions.append((loc, functools.partial(_convert_categories, df, col)))
            elif is_nullable_string(dtype):
                if df[col].isna().any():
                    masked.append(loc)
                else:
                    actions.append((loc, functools.partial(_convert_column, df, col)))

    if masked:
        return [], masked
    for _, apply in actions:
        apply()
    return [loc for loc, _ in actions], []


def forward_encodings_normalized(write_result: dict, out: dict) -> dict:
    """Copy ``encodings_normalized`` from a write_h5ad result into ``out``.

    One spelling for every tool that rebuilds its result dict, so the skills'
    claim that write_h5ad-based tools report what they normalized cannot
    silently go false for one of them.
    """
    if "encodings_normalized" in write_result:
        out["encodings_normalized"] = write_result["encodings_normalized"]
    return out


def _copy_sparse_in_pieces(write_func, store, elem_name: str, elem, *, dataset_kwargs, iospec) -> None:
    """``write_dispatched`` callback that copies an on-disk sparse matrix's arrays piece by piece."""
    from anndata.abc import CSCDataset, CSRDataset

    if not isinstance(elem, CSRDataset | CSCDataset):
        write_func(store, elem_name, elem, dataset_kwargs=dataset_kwargs)
        return
    group = store.require_group(elem_name)
    group.attrs["encoding-type"] = f"{elem.format}_matrix"
    group.attrs["encoding-version"] = "0.1.0"
    group.attrs["shape"] = elem.shape
    for name in ("data", "indices", "indptr"):
        source = elem.group[name]
        target = group.create_dataset(name, shape=source.shape, dtype=source.dtype, maxshape=(None,), **dataset_kwargs)
        for piece in piece_slices(source.shape):
            target[piece] = source[piece]


def _write_backed(
    adata: AnnData, output_path: str, compression: Literal["gzip", "lzf"] | None, compression_opts: int | None
) -> None:
    """Write a backed AnnData as ``adata.write_h5ad`` does, without loading an on-disk sparse matrix."""
    import h5py
    from anndata.experimental import write_dispatched

    # anndata 0.11 writes each array of an on-disk sparse matrix with
    # create_dataset(data=<h5py dataset>), which loads the array whole.
    adata.strings_to_categoricals()
    if adata.raw is not None:
        adata.strings_to_categoricals(adata.raw.var)
    dataset_kwargs = {"compression": compression, "compression_opts": compression_opts}
    with h5py.File(output_path, "w") as f:
        if "X" in adata.file:
            write_dispatched(f, "/", adata, _copy_sparse_in_pieces, dataset_kwargs=dataset_kwargs)
            return
        # anndata's writer reads adata.X, which raises on a backed file without one, so write the rest here.
        f.attrs.update({"encoding-type": "anndata", "encoding-version": "0.1.0"})
        for key in ("obs", "var", "raw"):
            if (elem := getattr(adata, key)) is not None:
                write_dispatched(f, key, elem, _copy_sparse_in_pieces, dataset_kwargs=dataset_kwargs)
        for key in ("obsm", "varm", "obsp", "varp", "layers", "uns"):
            write_dispatched(f, key, dict(getattr(adata, key)), _copy_sparse_in_pieces, dataset_kwargs=dataset_kwargs)


def write_h5ad(
    adata: AnnData,
    source_path: str,
    edit_entries: list[dict],
    output_path: str | None = None,
    compression: Literal["gzip", "lzf"] | None = "gzip",
    compression_opts: int | None = None,
) -> dict:
    """Write adata to a new timestamped file with edit log entries.

    Computes SHA-256 of the source file, appends edit_entries to
    adata.uns['provenance']['edit_history'], normalizes pandas nullable
    strings to the plain write profile (see :func:`normalize_nullable_strings`
    — masked values refuse by name instead), and writes to a new timestamped
    path. When elements were normalized the result carries their locations
    under ``encodings_normalized``.
    The original (non-timestamped) file is never modified. If source_path
    is a previous timestamped edit, it is deleted after the new file is
    successfully written — keeping only the original + latest edit on disk.

    Args:
        adata: An AnnData object (already modified by the caller). In-memory
            and backed-mode (backed='r') instances are both supported; in
            backed mode a matrix left on disk is copied piece by piece.
        source_path: Path to the source .h5ad file on disk.
        edit_entries: List of edit log entry dicts to append. Required keys:
            timestamp, tool, tool_version, operation, description. Optional:
            details (dict of operation-specific structured data).
            The source_file and source_sha256 fields are set automatically.
        output_path: Override the generated output path; must not already
            exist — an occupied name is refused rather than overwritten. If
            None, a timestamped path is claimed from the source filename.
        compression: HDF5 filter for chunked datasets. Defaults to 'gzip'.
            Passed through to anndata's writer.
        compression_opts: Filter options (e.g. gzip level 0-9). None uses
            the filter's default.

    Returns:
        A dict with 'output_path' on success, or 'error' on failure.
    """
    try:
        if not source_path.endswith(".h5ad"):
            return {"error": f"Source path must be a .h5ad file, got: {source_path}"}

        if not Path(source_path).is_file():
            return {"error": f"Source file not found: {source_path}"}

        # The masked-string refusal runs FIRST — before adata is touched
        # (normalize_nullable_strings collects before converting) and before
        # build_edit_log streams the whole source for its SHA-256: a doomed
        # write on a multi-gigabyte file must not pay for the hash
        # (principle 7). An entries-validation error after normalization
        # leaves the dtypes converted — value-identical and idempotent, so
        # benign — and later failures (occupied name, failed write) restore
        # the log via _unstamp so a retry never re-reads just-stamped
        # entries as the existing log.
        normalized, masked = normalize_nullable_strings(adata)
        if masked:
            return {"error": f"Refusing to write: {', '.join(masked)} hold(s) {MASKED_STRING_REMEDY}"}

        provenance = adata.uns.get(PROVENANCE_KEY, {})
        had_log = isinstance(provenance, dict) and EDIT_LOG_KEY in provenance
        existing_log_raw = provenance[EDIT_LOG_KEY] if had_log else "[]"

        log_result = build_edit_log(existing_log_raw, edit_entries, source_path)
        if "error" in log_result:
            return log_result

        adata.uns.setdefault(PROVENANCE_KEY, {})[EDIT_LOG_KEY] = log_result["json"]

        def _unstamp() -> None:
            # Any failure after the stamp must put adata back the way the
            # caller passed it: a retried write would otherwise parse the
            # just-stamped entries as the existing log and append them twice.
            if had_log:
                adata.uns[PROVENANCE_KEY][EDIT_LOG_KEY] = existing_log_raw
            else:
                prov = adata.uns.get(PROVENANCE_KEY)
                if isinstance(prov, dict):
                    prov.pop(EDIT_LOG_KEY, None)
                    if not prov:
                        adata.uns.pop(PROVENANCE_KEY, None)

        # The same claim machinery every copy-and-patch tool uses
        # (snapshot_copy): O_EXCL creates the output name, waiting out a
        # same-second collision. The claim is what makes the failure unlink
        # safe — the file at output_path is ours by construction, so removing
        # it can never delete pre-existing data, and no partial file is left
        # wearing the -edit-<timestamp> name resolve_latest keys on.
        try:
            if output_path is None:
                output_path = _claim_snapshot_path(source_path)
            elif not _try_claim(output_path):
                _unstamp()
                return {"error": f"Refusing to write: a file already exists at {output_path}"}
            with _claimed(output_path):
                if adata.isbacked:
                    _write_backed(adata, output_path, compression, compression_opts)
                else:
                    adata.write_h5ad(output_path, compression=compression, compression_opts=compression_opts)
        except BaseException:
            _unstamp()
            raise

        cleanup_previous_version(source_path, output_path)

        result: dict = {"output_path": output_path}
        if normalized:
            # The write changed these elements' on-disk encoding (nullable →
            # plain string-array); surfaced so tools and the edit trail can
            # say so.
            result["encodings_normalized"] = normalized
        return result

    except Exception as e:
        return {"error": str(e)}
