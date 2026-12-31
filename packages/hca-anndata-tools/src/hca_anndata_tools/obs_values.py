"""Set an obs column from one value or a mapping, checked against the schema's allowed values."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
from hca_metadata_schema.generated.core import AmbientCountCorrection

from ._errors import Refusal, failure_result
from ._io import _decode_bytes, gate_h5ad_paths, open_h5ad, read_edit_log_h5py, write_edit_log_h5py
from ._obs_column import replace_obs_column
from .cap import export_reason
from .guards import require_obs_group
from .write import build_edit_log, cleanup_previous_version, make_edit_entry, resolve_latest, snapshot_copy_hashed

# The columns set_obs accepts, each with its allowed values.
ALLOWED_VALUES = {"ambient_count_correction": tuple(v.value for v in AmbientCountCorrection)}

_MAX_LISTED = 5


def _listed(items: list[str], separator: str = ", ") -> str:
    more = len(items) - _MAX_LISTED
    return separator.join(items[:_MAX_LISTED]) + (f" and {more:,} more" if more > 0 else "")


def _check_request(column: str, value: str | None, by: str | None, mapping: Mapping[str, str] | None) -> None:
    if column not in ALLOWED_VALUES:
        raise Refusal(f"set_obs does not set obs['{column}']. It sets only: {', '.join(ALLOWED_VALUES)}")
    one_value = value is not None and by is None and mapping is None
    by_column = value is None and by is not None and bool(mapping)
    if not (one_value or by_column):
        raise Refusal("Give either value, or both by and a mapping with at least one entry")
    given = [value] if mapping is None else list(mapping.values())
    allowed = ALLOWED_VALUES[column]
    if bad := [repr(v) for v in dict.fromkeys(given) if v not in allowed]:
        raise Refusal(f"Not allowed in obs['{column}']: {_listed(bad)}. Allowed values: {', '.join(allowed)}")


def _as_text(obs: pd.DataFrame, column: str) -> pd.Series:
    """Each cell's value as text, or None where the cell is blank or ``obs`` lacks the column."""
    if column not in obs:
        return pd.Series([None] * len(obs), dtype=object)
    codes, uniques = pd.factorize(obs[column])  # pyright: ignore[reportArgumentType, reportCallIssue]
    texts = np.array([*(str(_decode_bytes(u)) for u in uniques), None], dtype=object)
    return pd.Series(texts[codes])


def _read_columns(path: str, column: str, by: str | None) -> tuple[object, pd.Series, pd.Series | None]:
    """The dtype of ``column``, or None if the file lacks it, its values, and the values of ``by``."""
    with open_h5ad(path) as adata:
        obs = adata.obs
        if by is not None and by not in obs:
            raise Refusal(f"The file has no obs column '{by}' to map by")
        dtype = obs[column].dtype if column in obs else None
        return dtype, _as_text(obs, column), None if by is None else _as_text(obs, by)


def _mapped(current: pd.Series, groups: pd.Series, by: str, mapping: Mapping[str, str]) -> pd.Series:
    """``current`` with the cells of each mapped group set to that group's value."""
    held = set(groups.unique())
    if unmatched := [repr(key) for key in mapping if key not in held]:
        raise Refusal(f"No cell has these values in obs['{by}']: {_listed(unmatched)}")
    replacement = groups.map(dict(mapping))
    return current.where(replacement.isna(), replacement)


def _quoted(value: str | None) -> str:
    return "blank" if value is None else repr(value)


def _check_final(final: pd.Series, groups: pd.Series, column: str, by: str) -> None:
    allowed = ALLOWED_VALUES[column]
    bad = ~final.isin(allowed)
    if not bad.any():
        return
    cells = pd.DataFrame({"value": final[bad].map(_quoted), "group": groups[bad].map(_quoted)})
    problems = []
    for value, rows in cells.groupby("value", sort=False):
        where = [f"{group}: {n:,}" for group, n in rows["group"].value_counts().items()]
        problems.append(f"{value} in {len(rows):,} cell{'s' if len(rows) > 1 else ''} ({by} {_listed(where)})")
    raise Refusal(
        f"obs['{column}'] would hold values that are not allowed: {_listed(problems, '; ')}. "
        f"Allowed values: {', '.join(allowed)}. Map these cells too, by another column if their '{by}' is blank"
    )


def _tally(current: pd.Series, final: pd.Series) -> tuple[list[dict], dict[str, int]]:
    """The changed cells as ``{from, to, cells}`` rows, and the kept cells counted by value."""
    changes, kept = [], {}
    for (old, new), cells in pd.DataFrame({"old": current, "new": final}).value_counts(dropna=False).items():
        if old == new:
            kept[new] = int(cells)
        else:
            changes.append({"from": None if pd.isna(old) else old, "to": new, "cells": int(cells)})
    return changes, kept


def _description(column: str, by: str | None, changes: list[dict]) -> str:
    if not changes:
        return f"Stored obs['{column}'] as a categorical, with no value changed"
    how = "to one value" if by is None else f"mapped by obs['{by}']"
    return f"Set obs['{column}'] in {sum(c['cells'] for c in changes):,} cells, {how}"


@gate_h5ad_paths
def set_obs(
    path: str,
    column: str,
    value: str | None = None,
    by: str | None = None,
    mapping: dict[str, str] | None = None,
) -> dict:
    """Set an obs column from values the wrangler supplies: one for every cell, or one per group of cells.

    This tool never chooses a value, and it cannot tell whether an allowed
    value is true. Get every value from the wrangler first. The only column it
    sets is ``ambient_count_correction``, to ``none``, ``soupx``,
    ``cellbender``, ``decontx``, ``other`` or ``unknown``.

    Give either ``value``, or both ``by`` and ``mapping``. With a mapping, a
    cell whose ``by`` value is not a key keeps its current value. To correct a
    spelling, map the column by itself.

    Every cell's final value is checked before anything is written. The tool
    refuses when a cell would be blank or hold a value that is not allowed,
    when a mapping key matches no cell, and when the file declares a CellxGENE
    schema version or uses the old top-level CAP layout. Some CAP exports carry
    neither mark, so never pass one. It reads no count matrix (``X``, ``raw.X``
    or a layer), except the layers of a file in a layout older than anndata 0.8.

    It writes a timestamped snapshot with an edit-log entry. The column is
    stored as a categorical, which the validator requires. When no value would
    change, the tool writes only if the column is not yet a categorical.

    Args:
        path: Path to an .h5ad file. Auto-resolves to the latest timestamped
            edit snapshot.
        column: The obs column to set. It is created if the file lacks it.
        value: The value for every cell.
        by: The obs column that groups the cells, such as ``source_dataset``.
        mapping: The new value for each ``by`` value to change. A key is the
            ``by`` value as text: ``"3"`` for a whole number, but ``"3.0"``
            in a column stored as decimals, as whole numbers with blanks are.

    Returns:
        Dict with ``output_path``, ``column``, ``value``, ``by``, ``mapping``,
        ``created``, ``changes`` (``from``, ``to`` and ``cells`` per change;
        ``from`` is None for a blank cell, and the list is empty when only the
        storage changed) and ``kept`` (cells per unchanged value);
        ``{"skipped": True, "reason": ...}`` when there is nothing to write; or
        ``{"error": ...}``.
    """
    try:
        _check_request(column, value, by, mapping)
        path = resolve_latest(path)
        if not Path(path).is_file():
            return {"error": f"File not found: {path}"}
        with h5py.File(path, "r") as f_in:
            require_obs_group(f_in)
            if reason := export_reason(f_in):
                return {"error": f"Refusing to set obs['{column}']: {reason}"}

        dtype, current, groups = _read_columns(path, column, by)
        if by is None or groups is None or mapping is None:
            final = pd.Series([value] * len(current), dtype=object)
        else:
            final = _mapped(current, groups, by, mapping)
            _check_final(final, groups, column, by)
        changes, kept = _tally(current, final)
        if not changes and isinstance(dtype, pd.CategoricalDtype):
            return {"skipped": True, "reason": f"No cell of obs['{column}'] would change"}

        request = {"column": column, "value": value, "by": by, "mapping": mapping}
        outcome = {"created": dtype is None, "changes": changes, "kept": kept}
        with snapshot_copy_hashed(path) as (output_path, source_sha256), h5py.File(output_path, "a") as f_out:
            replace_obs_column(f_out, column, pd.Categorical(final))
            entry = make_edit_entry(
                operation="set_obs",
                description=_description(column, by, changes),
                details={**request, **outcome},
            )
            log_result = build_edit_log(read_edit_log_h5py(f_out), [entry], path, source_sha256)
            if "error" in log_result:
                raise RuntimeError(log_result["error"])
            write_edit_log_h5py(f_out, log_result["json"])

        cleanup_previous_version(path, output_path)
        return {"output_path": output_path, **request, **outcome}
    except Exception as e:
        return failure_result(e)
