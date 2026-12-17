"""Backfill missing obs values in a target h5ad from a source h5ad, joined on cell ID.

Built for metadata lost in integration (#534): cells in an integrated object
carry placeholders ("unknown", NaN) for columns whose true values survive in
the source dataset the cells came from, or lack the column (#985). The join key
is the obs index, and the never-overwrite rule is the core contract — a value
is written only where the target is blank (NaN or empty) or holds a recognized
placeholder. The source is taken at its word, "unknown" included, but its
placeholders fill only blank cells. Any other disagreement is left alone and
reported as a conflict.

Partial overlap is the normal case, not an oddity: an integrated object
filters cells and draws from several sources, so source cells absent from the
target are skipped silently and target cells absent from the source simply
stay as they are. Run once per source; each run resolves the newest edit
snapshot of the target and replaces the previous snapshot on success, so
repeated runs chain without accumulating file copies.
"""

from __future__ import annotations

from pathlib import Path

import h5py
import numpy as np
import pandas as pd
from anndata.io import write_elem

from ._io import (
    DEFAULT_PLACEHOLDERS,
    check_duplicate_ids,
    direct_members,
    gate_h5ad_paths,
    holds_string_values,
    is_missing_value,
    masked_categories_reason,
    obs_index_name,
    read_categories,
    read_edit_log_h5py,
    read_element,
    read_group,
    read_index,
    read_uns,
    replace_categorical_column,
    replace_string_dataset,
    update_column_order,
    verify_categorical_integrity,
    write_edit_log_h5py,
)
from ._keys import MASKED_STRING_REMEDY
from .guards import is_malformed_name, legacy_layout_problems
from .strip import _OBS_COLUMNS_TO_STRIP
from .write import (
    _compute_sha256,
    build_edit_log,
    cleanup_previous_version,
    make_edit_entry,
    parse_edit_log,
    resolve_latest,
    snapshot_copy_hashed,
)

# Cap on the conflict examples quoted per column, and on the duplicate IDs
# quoted in error messages, so a large disagreement stays readable.
_N_EXAMPLES = 5


def _check_arguments(columns) -> list[str]:
    """Collect every problem with the call's arguments.

    Shape-checks before any file is opened. This is an MCP-exposed tool, so
    the arguments arrive as decoded JSON and may hold numbers or nulls;
    everything downstream assumes strings.
    """
    if not isinstance(columns, list) or not columns:
        return ["columns must be a non-empty list of obs column names"]
    problems: list[str] = []
    for col in columns:
        # h5py resolves a name containing '/' as an HDF5 link path, not a
        # dict key (see drop.py for the full trap) — reject before any lookup.
        if not isinstance(col, str) or is_malformed_name(col):
            problems.append(f"not a valid obs column name (must be a non-blank string without '/'): {col!r}")
    if len(set(columns)) != len(columns):
        problems.append("columns contains duplicates")
    return problems


def _masks(distinct, codes: np.ndarray, placeholders: set[str]) -> dict[str, np.ndarray]:
    """Per-row ``blank`` (null or empty text) and ``fillable`` (blank or a placeholder) masks.

    Judged once per distinct value, never per row: a metadata column on a
    2M-cell file has few distinct values. Codes below 0 are null.
    """
    valid = codes >= 0
    masks = {}
    for name, vocabulary in (("blank", set()), ("fillable", placeholders)):
        by_value = np.array([is_missing_value(v, vocabulary) for v in distinct], dtype=bool)
        mask = ~valid
        mask[valid] = by_value[codes[valid]]
        masks[name] = mask
    return masks


def _categorical_data(cats: list[str], codes: np.ndarray, ordered: bool, placeholders: set[str]) -> dict:
    """The column dict :func:`_read_column` returns for a categorical; a null row's value is None."""
    values = np.full(len(codes), None, dtype=object)
    valid = codes >= 0
    values[valid] = np.array(cats, dtype=object)[codes[valid]]
    return {
        "kind": "categorical",
        "cats": cats,
        "codes": codes,
        "ordered": ordered,
        "values": values,
        **_masks(cats, codes, placeholders),
    }


def _read_column(
    obs: h5py.Group, col: str, placeholders: set[str], side: str, is_target: bool = False
) -> tuple[dict | None, str | None]:
    """Read one obs column into a uniform shape: (column dict, error).

    The dict holds ``kind`` ('categorical' or 'string'), per-row ``values``
    (None or pd.NA where null) and the masks of :func:`_masks`. Categorical
    columns also carry ``cats``, ``codes`` and ``ordered``. Numeric and
    boolean values, plain or nullable, are refused.

    ``is_target`` marks the side whose columns get rewritten. It changes the
    verdict on one shape: a categorical with masked *categories* (a void
    category has no value a rewrite could keep) refuses on the target side.
    Nullable-string targets read and rewrite fine — replace_string_dataset
    normalizes them (#641); only masked values surviving the fill refuse,
    checked in the plan phase. The read-only source side just reads.
    """
    item = obs[col]
    if isinstance(item, h5py.Group) and "categories" in item:
        # A numeric/boolean pandas Categorical is stored the same way; its
        # values have no missing vocabulary here either, so refuse it with
        # the clear error rather than tripping over .strip() on a non-string.
        # An EMPTY categories array (an all-NaN column) is fine — anndata
        # writes it with a non-string dtype, but there is nothing to compare.
        # The categories may themselves be a nullable-string-array *group*
        # (the liver shape, hca-validation-tools#638) — still string values,
        # and probing .dtype on the group would leak an h5py internal.
        cats_item = item["categories"]
        if len(cats_item) and not holds_string_values(cats_item):  # pyright: ignore[reportArgumentType]
            return None, (
                f"{side} column '{col}' is a categorical of non-string values — "
                "only string-valued categorical and string obs columns can be backfilled"
            )
        cats = read_categories(item)  # pyright: ignore[reportArgumentType]
        if is_target and (reason := masked_categories_reason(cats, f"Target column '{col}'")):
            return None, reason
        codes: np.ndarray = item["codes"][:]  # pyright: ignore[reportIndexIssue, reportAssignmentType]
        return _categorical_data(list(cats), codes, bool(item.attrs["ordered"]), placeholders), None
    # Numeric, boolean, and their nullable group counterparts all land here:
    # no string values to compare, one verdict.
    if not holds_string_values(item):
        return None, (
            f"{side} column '{col}' is not categorical or string — only those obs column types can be backfilled"
        )
    # A nullable-string target is no longer refused: replace_string_dataset
    # normalizes it as it rewrites it (#641). The one thing a plain rewrite
    # cannot represent — masked values that survive the fill — is checked in
    # the plan phase, before the snapshot.
    values = read_element(item)
    # factorize sends pd.NA (a masked entry) to code -1 — missing, which is
    # exactly what a masked source value means here.
    codes, uniques = pd.factorize(values)
    return {"kind": "string", "values": values, **_masks(uniques, codes, placeholders)}, None


def _read_obs_for_backfill(
    path: str,
    columns: list[str],
    placeholders: set[str],
    side: str,
    is_target: bool = False,
    create_missing_columns: bool = False,
) -> tuple[dict | None, dict | None]:
    """Read the obs index and the requested columns from one file.

    Returns (data, error_result); exactly one is set. ``data`` holds ``index``
    (a pandas Index of cell IDs), ``columns`` (column name → the dict from
    :func:`_read_column`) and ``absent`` (the requested columns the file
    lacks, read as all-null categoricals; refused unless
    ``create_missing_columns``). ``is_target`` marks the mutation candidate:
    it adds the legacy-CAP-layout refusal and the edit-log read (``raw_log``);
    ``side`` is display text for messages only.
    """
    with h5py.File(path, "r") as f:
        obs = read_group(f, "obs")
        if obs is None:
            return None, {"error": f"{side} file has no obs group: {path}"}
        if is_target:
            uns = read_uns(f)
            # Parity with drop.py / rename.py (#552): mutating tools refuse
            # the deprecated top-level CAP layout.
            if legacy_problems := legacy_layout_problems(uns):
                return None, {"error": f"Refusing to backfill: the {side.lower()} file — {legacy_problems[0]}"}
        index_name = obs_index_name(obs)
        obs_keys = direct_members(obs)
        absent = [col for col in columns if col not in obs_keys]
        for col in columns:
            if col == index_name:
                return None, {
                    "error": f"'{index_name}' is the {side.lower()} obs index (the join key), not a backfillable column"
                }
            if col in absent and not create_missing_columns:
                return None, {"error": f"{side} file has no obs column '{col}'"}
            if col in absent and col in _OBS_COLUMNS_TO_STRIP:
                return None, {"error": f"Refusing to create obs column '{col}': the HCA schema forbids it"}
        # read_index refuses a masked index — the join key cannot contain
        # nulls. Duplicates stay a caller concern; see read_index.
        index = pd.Index(read_index(obs, index_name, side))
        dupe_err = check_duplicate_ids(index, f"{side} cells")
        if dupe_err:
            return None, {"error": dupe_err}
        col_data = {}
        for col in columns:
            if col in absent:
                null_codes = np.full(len(index), -1, dtype=np.int8)
                col_data[col] = _categorical_data([], null_codes, False, placeholders)
                continue
            data, err = _read_column(obs, col, placeholders, side, is_target=is_target)
            if err:
                return None, {"error": err}
            col_data[col] = data
        result = {"index": index, "columns": col_data, "absent": absent}
        if is_target:
            result["raw_log"] = read_edit_log_h5py(f)
        return result, None


def _create_categorical(f: h5py.File, col: str, n_obs: int, fill_rows: np.ndarray, fill_values: np.ndarray) -> None:
    """Add an unordered categorical obs column holding the fills, null everywhere else.

    Deletes a leftover ``uns['<col>_colors']``, whose colors belong to other values.
    """
    values = np.full(n_obs, None, dtype=object)
    values[fill_rows] = fill_values
    write_elem(f["obs"], col, pd.Categorical(values))  # pyright: ignore[reportArgumentType]
    update_column_order(f, [col])
    uns = read_uns(f)
    palette = f"{col}_colors"
    if uns is not None and palette in uns:
        del uns[palette]


def _fill_categorical(obs: h5py.Group, col: str, data: dict, fill_rows: np.ndarray, fill_values: np.ndarray) -> None:
    """Rewrite a categorical column with the fills applied.

    Extends the categories with any new fill values, then drops exactly the
    categories the fills left unused (the placeholder being replaced,
    typically). A category that was already unused before the fill is kept —
    the declared vocabulary is set data this tool must not touch.
    """
    cats: list[str] = data["cats"]
    codes: np.ndarray = data["codes"]
    new_cats = cats + sorted(set(fill_values) - set(cats))
    # Work in int64: the new category positions can overflow the original
    # codes dtype before the unused-category drop shrinks the range.
    work = codes.astype(np.int64)
    work[fill_rows] = pd.Index(new_cats).get_indexer(fill_values)

    used_before = np.zeros(len(new_cats), dtype=bool)
    used_before[codes[codes >= 0]] = True
    used_after = np.zeros(len(new_cats), dtype=bool)
    used_after[work[work >= 0]] = True
    keep = np.flatnonzero(used_after | ~used_before)

    final_cats = [new_cats[i] for i in keep]
    lookup = np.full(len(new_cats), -1, dtype=np.int64)
    lookup[keep] = np.arange(len(keep))
    valid = work >= 0
    final_codes = np.full(work.shape, -1, dtype=np.int64)
    final_codes[valid] = lookup[work[valid]]
    replace_categorical_column(obs, col, final_cats, final_codes)


def _verify_backfill(f: h5py.File, per_column: dict, fills: dict, placeholders: set[str]) -> str | None:
    """Re-read every filled column from the output and check the result.

    Two independent checks per column: the filled rows hold exactly the
    values the source supplied, and the blank count landed on the predicted
    ``missing_after``. Returns an error message, or None if all pass.
    """
    obs = f["obs"]
    for col, (fill_rows, fill_values) in fills.items():
        data, err = _read_column(obs, col, placeholders, "Output")  # pyright: ignore[reportArgumentType]
        if err is not None:
            return err
        assert data is not None
        if not (data["values"][fill_rows] == fill_values).all():
            return f"Verification failed: column '{col}' does not hold the filled values"
        actual_missing = int(data["blank"].sum())
        expected_missing = per_column[col]["missing_after"]
        if actual_missing != expected_missing:
            return (
                f"Verification failed: column '{col}' has {actual_missing} missing values, expected {expected_missing}"
            )
    return None


@gate_h5ad_paths
def backfill_obs_from_source(
    target_path: str, source_path: str, columns: list[str], create_missing_columns: bool = False
) -> dict:
    """Copy obs values from a source h5ad into a target, filling only gaps.

    Joins source cells to target cells on the obs index and, for each
    requested column, fills matched target cells. A blank cell (NaN or empty)
    takes any source value that is not blank, "unknown" and "na" included, so
    correct the source first. A recognized placeholder such as "unknown" (the
    same list replace_placeholder_values uses) is replaced only by a real
    value. Any other difference, two different placeholders included, leaves
    the target as it is and is reported as a conflict with examples. Source
    cells with no matching target cell are skipped silently.

    A column the target lacks is refused, unless ``create_missing_columns``
    is set: it is then created as an unordered categorical, with unmatched
    cells left NaN. Run once per source dataset; later runs fill the cells
    the earlier ones left. A leftover ``uns['<column>_colors']`` is deleted
    with the creation. A column no matched source cell has a value for is
    not created, and neither is one the HCA schema forbids (refused).

    The expression matrix is never loaded, and only the filled obs columns
    are rewritten, preserving their compression settings.
    Categorical columns get their categories extended for new values and
    cleaned of categories the fill left unused. If no column has anything to
    fill, nothing is written and an error is returned carrying the full
    per-column stats.

    Writes a new timestamped snapshot of the target with an edit-log entry,
    like every other mutating tool, and deletes the previous snapshot (never
    the original). The source file is never modified. Both paths auto-resolve
    to their latest timestamped edit snapshot, so per-source runs against the
    same target chain naturally.

    If the target's cell IDs need repair (e.g. a rename_cell_ids fix), do that
    **before** backfilling — this tool propagates values by cell identity and
    trusts the join.

    Args:
        target_path: Path to the .h5ad file to fill.
        source_path: Path to the .h5ad file holding the values.
        columns: Obs column names to backfill. Each must be a categorical or
            string column in the source, and in the target where it exists.
        create_missing_columns: Create the requested columns the target lacks.

    Returns:
        Dict with ``output_path``, ``source``, ``n_source_cells``,
        ``n_target_cells``, ``n_matched``, ``total_filled``,
        ``columns_created``, and ``per_column`` — for each column:
        ``filled``, ``source_missing`` (fillable, but the source is blank) and
        ``already_set`` (every other matched cell), which add up to
        ``n_matched``; ``conflicts`` + ``conflict_examples`` (up to five
        ``[cell_id, target_value, source_value]``); ``missing_before`` /
        ``missing_after`` (blank cells over the whole target), ``unmatched``
        (blank cells with no source cell to consult) and ``pct_full_after`` —
        or ``{"error": ...}``.
    """
    try:
        problems = _check_arguments(columns)
        if problems:
            return {"error": "Refusing to backfill: " + "; ".join(problems)}

        target_path = resolve_latest(target_path)
        source_path = resolve_latest(source_path)
        for side, path in (("Target", target_path), ("Source", source_path)):
            if not Path(path).is_file():
                return {"error": f"{side} file not found: {path}"}
        if Path(target_path).resolve() == Path(source_path).resolve():
            return {"error": "Source and target are the same file"}

        placeholders = {v.lower() for v in DEFAULT_PLACEHOLDERS}

        target, err = _read_obs_for_backfill(
            target_path,
            columns,
            placeholders,
            "Target",
            is_target=True,
            create_missing_columns=create_missing_columns,
        )
        if err is not None:
            return err
        assert target is not None
        source, err = _read_obs_for_backfill(source_path, columns, placeholders, "Source")
        if err is not None:
            return err
        assert source is not None

        target_index: pd.Index = target["index"]
        n_target = len(target_index)
        n_source = len(source["index"])

        # --- Join on cell ID ---
        indexer = source["index"].get_indexer(target_index)
        matched_rows = np.flatnonzero(indexer >= 0)
        n_matched = len(matched_rows)
        if n_matched == 0:
            return {
                "error": (
                    f"No source cells match the target on cell ID (source has {n_source}, "
                    f"target has {n_target}, 0 shared) — is this the right source file?"
                )
            }
        source_rows = indexer[matched_rows]

        # --- Per-column stats and fill plan (nothing written yet) ---
        per_column: dict[str, dict] = {}
        fills: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for col in columns:
            tgt = target["columns"][col]
            src = source["columns"][col]

            # Work in matched-row space: an integrated target dwarfs any one
            # source, so target-length scatter arrays would mostly hold air.
            tgt_blank_m = tgt["blank"][matched_rows]
            tgt_fillable_m = tgt["fillable"][matched_rows]
            src_blank_m = src["blank"][source_rows]
            src_values_m = src["values"][source_rows]

            both_set = np.flatnonzero(~tgt_blank_m & ~src_blank_m)
            differs_m = tgt_blank_m & ~src_blank_m
            differs_m[both_set] = tgt["values"][matched_rows[both_set]] != src_values_m[both_set]

            # Placeholders differ in meaning: in manner_of_death "not applicable"
            # is a living donor, which a source's "unknown" must not replace.
            src_real_m = ~src["fillable"][source_rows]
            fill_m = differs_m & (tgt_blank_m | (tgt_fillable_m & src_real_m))
            fill_rows = matched_rows[fill_m]
            fill_values = src_values_m[fill_m]
            conflict_m = np.flatnonzero(differs_m & ~fill_m)

            filled = len(fill_rows)
            if filled and tgt["kind"] == "categorical" and tgt["ordered"]:
                new_categories = sorted(set(fill_values) - set(tgt["cats"]))
                if new_categories:
                    return {
                        "error": (
                            f"Column '{col}' is an ordered categorical and the fill would introduce "
                            f"new categories {new_categories[:_N_EXAMPLES]} — appending to an ordered "
                            f"vocabulary silently corrupts its ordering. Make the column unordered or "
                            f"re-derive the ordering upstream first."
                        )
                    }
            if filled and tgt["kind"] == "string":
                # A masked value the fill does not reach has no plain-string
                # representation, and the rewrite of a filled column is a
                # plain Dataset — known here, before the snapshot. A column
                # with nothing to fill is never rewritten, so its masked
                # values are not this run's problem.
                residual = pd.isna(tgt["values"]).copy()
                residual[fill_rows] = False
                if n_residual := int(residual.sum()):
                    return {"error": (f"Target column '{col}' would still hold {n_residual} {MASKED_STRING_REMEDY}")}
            missing_before = int(tgt["blank"].sum())
            missing_after = missing_before - int((fill_m & tgt_blank_m).sum())
            source_missing = int((tgt_fillable_m & src_blank_m).sum())
            per_column[col] = {
                "filled": filled,
                "already_set": n_matched - filled - source_missing,
                "conflicts": len(conflict_m),
                "conflict_examples": [
                    [target_index[matched_rows[i]], tgt["values"][matched_rows[i]], src_values_m[i]]
                    for i in conflict_m[:_N_EXAMPLES]
                ],
                "source_missing": source_missing,
                "unmatched": missing_before - int(tgt_blank_m.sum()),
                "missing_before": missing_before,
                "missing_after": missing_after,
                "pct_full_after": round(100.0 * (n_target - missing_after) / n_target, 1),
            }
            if filled:
                fills[col] = (fill_rows, fill_values)

        total_filled = sum(stats["filled"] for stats in per_column.values())
        overlap = {
            "n_source_cells": n_source,
            "n_target_cells": n_target,
            "n_matched": n_matched,
        }
        if total_filled == 0:
            return {
                "error": (
                    "Nothing to backfill: no matched cell has a missing target value "
                    "the source can fill — no file was written"
                ),
                **overlap,
                "per_column": per_column,
            }

        # --- Copy (hashing the target in the same read), then patch ---
        if "error" in (parsed := parse_edit_log(target["raw_log"])):
            return parsed
        source_basename = Path(source_path).name
        columns_created = [col for col in target["absent"] if col in fills]

        with snapshot_copy_hashed(target_path) as (output_path, target_sha256), h5py.File(output_path, "a") as f_out:
            # A full read of a different file; ordered after the claim so an
            # unresolvable collision is refused without paying for it (#597).
            source_sha256 = _compute_sha256(source_path)
            entry = make_edit_entry(
                operation="backfill_obs_from_source",
                description=(
                    f"Backfilled {total_filled} missing obs values in "
                    f"{len(fills)} of {len(columns)} columns from {source_basename}"
                    + (f" (created: {', '.join(columns_created)})" if columns_created else "")
                ),
                details={
                    "backfill_source_file": source_basename,
                    "backfill_source_sha256": source_sha256,
                    "columns": columns,
                    "columns_created": columns_created,
                    **overlap,
                    "total_filled": total_filled,
                    "per_column": per_column,
                },
            )
            obs_out = f_out["obs"]
            for col, (fill_rows, fill_values) in fills.items():
                tgt = target["columns"][col]
                if col in columns_created:
                    _create_categorical(f_out, col, n_target, fill_rows, fill_values)
                elif tgt["kind"] == "categorical":
                    _fill_categorical(obs_out, col, tgt, fill_rows, fill_values)  # pyright: ignore[reportArgumentType]
                else:
                    new_values = tgt["values"].copy()
                    new_values[fill_rows] = fill_values
                    replace_string_dataset(obs_out, col, new_values)  # pyright: ignore[reportArgumentType]
            log_result = build_edit_log(target["raw_log"], [entry], target_path, target_sha256)
            if "error" in log_result:
                raise RuntimeError(log_result["error"])
            write_edit_log_h5py(f_out, log_result["json"])

            verify_err = verify_categorical_integrity(f_out, list(fills))
            verify_err = verify_err or _verify_backfill(f_out, per_column, fills, placeholders)
            if verify_err:
                raise RuntimeError(verify_err)

        cleanup_previous_version(target_path, output_path)

        return {
            "output_path": output_path,
            "source": source_basename,
            **overlap,
            "total_filled": total_filled,
            "columns_created": columns_created,
            "per_column": per_column,
        }

    except Exception as e:
        # No unlink here: snapshot_copy_hashed removes the snapshot itself.
        return {"error": str(e)}
