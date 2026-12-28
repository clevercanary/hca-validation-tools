"""Compare two h5ad files element by element, value by value."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeGuard, cast, get_args

import h5py
import numpy as np
import pandas as pd
from anndata.io import read_elem

from ._errors import failure_result
from ._io import _decode_bytes, describe_matrix, encoding_of, gate_named_h5ad_paths, is_sparse_matrix_group
from ._pieces import piece_slices

_CONTAINER_ENCODINGS = (None, "anndata", "raw", "dict")
_MATRIX_ARRAYS = ("data", "indices", "indptr")
_NUMERIC_KINDS = "biufc"
_MAX_LISTED = 50

_Item = h5py.Group | h5py.Dataset
_Shape = Literal["container", "frame", "sparse", "leaf"]
_Kind = Literal["equal", "difference", "encoding", "only_in_source", "only_in_target", "ignored"]


@dataclass(frozen=True)
class _Finding:
    """One thing the walk learned about the element at ``path``."""

    kind: _Kind
    path: str
    reason: str = ""
    values: int = 0


def _shape_of(item: _Item) -> _Shape:
    if isinstance(item, h5py.Dataset):
        return "leaf"
    if is_sparse_matrix_group(item):
        return "sparse"
    if encoding_of(item) == "dataframe":
        return "frame"
    return "container" if encoding_of(item) in _CONTAINER_ENCODINGS else "leaf"


def _encodings(source: _Item, target: _Item) -> str:
    return f"{encoding_of(source)} in source, {encoding_of(target)} in target"


def _first_unequal(a: np.ndarray, b: np.ndarray) -> tuple[int, ...] | None:
    """The index of the first value that differs, with a missing value equal to a missing value, or None."""
    missing_a, missing_b = pd.isna(a), pd.isna(b)
    unequal = (missing_a != missing_b) | (~missing_a & ~missing_b & (a != b))
    if not unequal.any():
        return None
    return tuple(int(i) for i in np.unravel_index(unequal.argmax(), unequal.shape))


def _array_difference(source: h5py.Dataset, target: h5py.Dataset) -> str | None:
    """How two stored numeric arrays differ, read a piece at a time, or None."""
    if source.shape != target.shape:
        return f"shape {source.shape} in source, {target.shape} in target"
    if source.dtype != target.dtype:
        return f"type {source.dtype} in source, {target.dtype} in target"
    for piece in piece_slices(source.shape):
        first = _first_unequal(source[piece], target[piece])
        if first is not None:
            return f"values differ, first at index {(first[0] + piece.start, *first[1:])}"
    return None


def _plain(value) -> np.ndarray:
    """What anndata read for an element, as a numpy array."""
    if isinstance(value, pd.api.extensions.ExtensionArray):
        value = value.to_numpy(dtype=object, na_value=None)
    return np.asarray(value)


def _is_nullable_number(dtype) -> bool:
    return isinstance(dtype, pd.api.extensions.ExtensionDtype) and pd.api.types.is_numeric_dtype(dtype)


def _dtype_difference(source, target) -> str | None:
    """How the types of two values anndata read differ, or None; a plain numpy type is not compared here."""
    a, b = getattr(source, "dtype", None), getattr(target, "dtype", None)
    if isinstance(a, pd.CategoricalDtype) and isinstance(b, pd.CategoricalDtype):
        same = list(a.categories) == list(b.categories) and a.ordered == b.ordered
        return None if same else "categories differ"
    if _is_nullable_number(a) and _is_nullable_number(b) and a != b:
        return f"type {a} in source, {b} in target"
    return None


def _value_difference(a: np.ndarray, b: np.ndarray) -> str | None:
    """How two arrays differ, with a missing value equal to a missing value, or None."""
    if a.shape != b.shape:
        return f"shape {a.shape} in source, {b.shape} in target"
    if a.dtype.names != b.dtype.names:
        return f"fields {a.dtype.names} in source, {b.dtype.names} in target"
    if a.dtype != b.dtype and a.dtype.kind in _NUMERIC_KINDS and b.dtype.kind in _NUMERIC_KINDS:
        return f"type {a.dtype} in source, {b.dtype} in target"
    if a.dtype.names:
        for field in a.dtype.names:
            if reason := _value_difference(a[field], b[field]):
                return f"{field}: {reason}"
        return None
    first = _first_unequal(np.atleast_1d(a), np.atleast_1d(b))
    return None if first is None else f"values differ, first at index {first}"


def _sparse_difference(source: h5py.Group, target: h5py.Group, path: str) -> tuple[str | None, int]:
    """How two sparse matrices differ, or None, and how many values were compared."""
    (kind, shape, _), (other_kind, other_shape, _) = describe_matrix(source, path), describe_matrix(target, path)
    if kind != other_kind:
        return f"{kind} in source, {other_kind} in target", 0
    if shape != other_shape:
        return f"shape {shape} in source, {other_shape} in target", 0
    values = 0
    for name in _MATRIX_ARRAYS:
        stored = cast(h5py.Dataset, source[name])
        if reason := _array_difference(stored, cast(h5py.Dataset, target[name])):
            return f"{name}: {reason}", values
        values += math.prod(stored.shape)
    return None, values


def _is_numeric_array(item: _Item) -> TypeGuard[h5py.Dataset]:
    return isinstance(item, h5py.Dataset) and item.ndim > 0 and item.dtype.kind in _NUMERIC_KINDS


def _leaf_difference(source: _Item, target: _Item) -> tuple[str | None, int]:
    """How two elements that hold no other element differ, or None, and how many values were compared."""
    if _is_numeric_array(source) and _is_numeric_array(target):
        return _array_difference(source, target), math.prod(source.shape)
    read, other = read_elem(source), read_elem(target)
    a = _plain(read)
    return _dtype_difference(read, other) or _value_difference(a, _plain(other)), a.size


def _verdict(
    source: _Item, target: _Item, path: str, reason: str | None, values: int, label: str = ""
) -> Iterator[_Finding]:
    """The findings for one pair of elements; ``label`` starts each reason."""
    if reason:
        yield _Finding("difference", path, label + reason, values)
        return
    if encoding_of(source) != encoding_of(target):
        yield _Finding("encoding", path, label + _encodings(source, target))
    yield _Finding("equal", path, values=values)


def _column(values: pd.Series | pd.Index) -> np.ndarray:
    if isinstance(values.dtype, pd.api.extensions.ExtensionDtype):
        return _plain(values.array)
    return values.to_numpy()


def _index_key(frame: h5py.Group) -> str:
    return cast(str, _decode_bytes(frame.attrs["_index"]))


def _compare_indexes(source: h5py.Group, target: h5py.Group, path: str, a: pd.Index, b: pd.Index) -> Iterator[_Finding]:
    reason = _dtype_difference(a, b) or _value_difference(_column(a), _column(b))
    if reason is None and a.name != b.name:
        reason = f"named {a.name!r} in source, {b.name!r} in target"
    stored, other = cast(_Item, source[_index_key(source)]), cast(_Item, target[_index_key(target)])
    yield from _verdict(stored, other, path, reason, len(a), label="index: ")


def _compare_frames(source: h5py.Group, target: h5py.Group, path: str, ignore: frozenset[str]) -> Iterator[_Finding]:
    """Compare two dataframes as anndata reads them: the index, the column order, then each column."""
    a, b = cast(pd.DataFrame, read_elem(source)), cast(pd.DataFrame, read_elem(target))
    ignored = sorted({f"{path}/{_index_key(frame)}" for frame in (source, target)} & ignore)
    if ignored:
        yield from (_Finding("ignored", index_path) for index_path in ignored)
    else:
        yield from _compare_indexes(source, target, path, a.index, b.index)
    kept, other_kept = ([name for name in frame.columns if f"{path}/{name}" not in ignore] for frame in (a, b))
    if set(kept) == set(other_kept) and kept != other_kept:
        yield _Finding("difference", path, "column order differs")
    for name in sorted(set(a.columns) | set(b.columns)):
        child = f"{path}/{name}"
        if child in ignore:
            yield _Finding("ignored", child)
        elif name not in b.columns:
            yield _Finding("only_in_source", child)
        elif name not in a.columns:
            yield _Finding("only_in_target", child)
        else:
            ours, theirs = cast(pd.Series, a[name]), cast(pd.Series, b[name])
            reason = _dtype_difference(ours, theirs) or _value_difference(_column(ours), _column(theirs))
            yield from _verdict(cast(_Item, source[name]), cast(_Item, target[name]), child, reason, len(a))


def _holds_nothing(item: h5py.Group | h5py.Dataset | h5py.Datatype, path: str, ignore: frozenset[str]) -> bool:
    """Whether ``item`` is a group whose every element is ignored or is itself such a group."""
    return isinstance(item, h5py.Group) and all(
        f"{path}/{key}" in ignore or _holds_nothing(child, f"{path}/{key}", ignore) for key, child in item.items()
    )


def _in_one_file(
    item: h5py.Group | h5py.Dataset | h5py.Datatype, path: str, side: str, other: str, ignore: frozenset[str]
) -> _Finding:
    if not _holds_nothing(item, path, ignore):
        return _Finding("only_in_source" if side == "source" else "only_in_target", path)
    held = "an empty group" if len(cast(h5py.Group, item)) == 0 else "a group that holds only ignored elements"
    return _Finding("encoding", path, f"{held} in {side}, absent in {other}")


def _compare_container(source: h5py.Group, target: h5py.Group, path: str, ignore: frozenset[str]) -> Iterator[_Finding]:
    for key in sorted(set(source) | set(target)):
        child = f"{path}/{key}".lstrip("/")
        if child in ignore:
            yield _Finding("ignored", child)
        elif key not in target:
            yield _in_one_file(source[key], child, "source", "target", ignore)
        elif key not in source:
            yield _in_one_file(target[key], child, "target", "source", ignore)
        else:
            yield from _compare(source[key], target[key], child, ignore)  # pyright: ignore[reportArgumentType]


def _compare(source: _Item, target: _Item, path: str, ignore: frozenset[str]) -> Iterator[_Finding]:
    shapes = (_shape_of(source), _shape_of(target))
    if shapes == ("container", "container"):
        yield from _compare_container(cast(h5py.Group, source), cast(h5py.Group, target), path, ignore)
        return
    if shapes == ("frame", "frame"):
        yield from _compare_frames(cast(h5py.Group, source), cast(h5py.Group, target), path, ignore)
        return
    if shapes == ("sparse", "sparse"):
        reason, values = _sparse_difference(cast(h5py.Group, source), cast(h5py.Group, target), path)
    elif shapes == ("leaf", "leaf"):
        reason, values = _leaf_difference(source, target)
    else:
        reason, values = _encodings(source, target), 0
    yield from _verdict(source, target, path, reason, values)


def _summary(findings: list[_Finding]) -> dict:
    of = {kind: [f for f in findings if f.kind == kind] for kind in get_args(_Kind)}
    listed = ("difference", "encoding", "only_in_source", "only_in_target")
    names = ("differences", "encoding_differences", "only_in_source", "only_in_target")
    return {
        "equal": not (of["difference"] or of["only_in_source"] or of["only_in_target"]),
        "elements_compared": len(of["equal"]) + len(of["difference"]),
        "values_compared": sum(f.values for f in findings),
        "differences": [{"path": f.path, "reason": f.reason} for f in of["difference"][:_MAX_LISTED]],
        "encoding_differences": [{"path": f.path, "reason": f.reason} for f in of["encoding"][:_MAX_LISTED]],
        "only_in_source": [f.path for f in of["only_in_source"][:_MAX_LISTED]],
        "only_in_target": [f.path for f in of["only_in_target"][:_MAX_LISTED]],
        "counts": {name: len(of[kind]) for name, kind in zip(names, listed, strict=True)},
        "ignored": [f.path for f in of["ignored"]],
    }


@gate_named_h5ad_paths
def compare_h5ad(source_path: str, target_path: str, ignore: list[str] | None = None) -> dict:
    """Compare two .h5ad files element by element, value by value.

    Reads exactly the two files named: neither path moves to its latest edit
    snapshot. A matrix or numeric array is read a piece at a time and must
    match in shape, type and every value, with NaN equal to NaN; a matrix
    must also be stored in the same format (CSR, CSC or dense). Any other
    element is read through anndata and compared by value, with a missing
    value equal to a missing value; a dataframe must also match in its index
    and column order. Compression and chunk layout are not compared.

    Args:
        source_path: Absolute path to an .h5ad file.
        target_path: Absolute path to the .h5ad file to compare with it.
        ignore: Element paths to skip, each with everything beneath it, such
            as ``uns/provenance``, which holds the edit log.

    Returns:
        ``equal`` (no difference and no element in one file only),
        ``elements_compared``, ``values_compared``, ``differences`` and
        ``encoding_differences`` (each a list of ``path`` and ``reason``),
        ``only_in_source``, ``only_in_target``, ``counts`` (the full length of
        each of those four lists, which hold at most 50 entries) and
        ``ignored``. Apart from a matrix in another format, an element stored
        in two encodings with equal values is in ``encoding_differences`` and
        leaves ``equal`` true, as does a group that the other file lacks and
        that is empty or holds only ignored elements. On failure, ``error``.
    """
    try:
        for path in (source_path, target_path):
            if not path.endswith(".h5ad"):
                return {"error": "Only .h5ad files supported (not zarr)"}
            if not Path(path).is_file():
                return {"error": f"File not found: {path}"}
        skip = frozenset(path.strip("/") for path in ignore or ())
        with h5py.File(source_path, "r") as source, h5py.File(target_path, "r") as target:
            findings = list(_compare(source, target, "", skip))
        return {"source": source_path, "target": target_path, **_summary(findings)}
    except Exception as e:
        return failure_result(e)
