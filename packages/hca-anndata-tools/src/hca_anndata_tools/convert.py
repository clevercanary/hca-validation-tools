"""Convert CellxGENE h5ad files to HCA schema format."""

from __future__ import annotations

import contextlib
import re
import shutil
import tempfile
from pathlib import Path

import anndata as ad
import h5py
import numpy as np
import pandas as pd

from ._errors import Refusal
from ._io import (
    ensure_provenance_group,
    masked_string_error,
    normalize_file_string_encodings,
    open_h5ad,
    read_obs_index,
    transplant_obs_columns,
    verify_obs_transplant,
)
from ._serialize import make_serializable
from .sources import tracker_name
from .strip import _OBS_COLUMNS_TO_STRIP, _strip_forbidden_obs_columns_h5py
from .write import (
    EDIT_LOG_KEY,
    _claim_snapshot_path,
    _try_claim,
    build_edit_log,
    make_edit_entry,
    resolve_latest,
    strip_timestamp,
)

# CellxGENE reserved uns keys — moved to provenance/cellxgene
_CELLXGENE_RESERVED_UNS = ["schema_version", "schema_reference", "citation"]

# CellxGENE uns keys that need to be broadcast to obs
_UNS_TO_OBS = ["organism_ontology_term_id", "organism"]

# _OBS_COLUMNS_TO_STRIP is owned by .strip — single source of truth for
# the privacy-forbidden column list shared by the standalone strip tool
# and this converter's side-effect strip.


def _slugify(text: str, max_length: int = 80) -> str:
    """Convert text to a filename-safe slug."""
    slug = text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug or "untitled"


def _title_path(source: Path, slug: str, output_dir: str | None) -> Path | None:
    """The ``<slug>.h5ad`` path to write, or None when the output is an edit of ``source``."""
    directory = Path(output_dir) if output_dir is not None else source.parent
    in_place = directory.resolve() == source.parent.resolve()
    if in_place and (tracker_name(source.name) is not None or strip_timestamp(source.name) == f"{slug}.h5ad"):
        return None
    return directory / f"{slug}.h5ad"


def _naming_error(source: Path, title_path: Path | None) -> str | None:
    """Why the output can't be named without hiding or overwriting a file, or None."""
    if title_path is not None and (title_path.exists() or title_path.is_symlink()):
        return _title_taken(title_path)
    for base in (source,) if title_path is None else (source, title_path):
        latest = Path(resolve_latest(str(base)))
        if latest != base:
            return (
                f"Refusing to convert: {latest.name}, a newer edit of {base.name}, is in {base.parent}. "
                f"Move or delete it, then convert again."
            )
    return None


def _title_taken(title_path: Path) -> str:
    return f"Refusing to convert: {title_path.name} already exists in {title_path.parent}."


def convert_cellxgene_to_hca(
    path: str,
    output_dir: str | None = None,
) -> dict:
    """Convert a CellxGENE h5ad file to HCA schema format.

    Uses a hybrid anndata + h5py approach: reads uns via AnnData
    (backed mode), writes a temp file via anndata for correct encoding,
    then copies the source and transplants new data via h5py.copy().
    Avoids loading the expression matrix into memory.

    Preserves cellxgene provenance in uns['provenance']['cellxgene'], broadcasts
    organism from uns to obs, strips HCA-forbidden obs columns
    (``self_reported_ethnicity_ontology_term_id`` and ``self_reported_ethnicity``)
    for privacy (see #370).

    The output is ``<source name>-edit-<timestamp>.h5ad`` when the source is a
    tracker download or is already named after the title, and the output goes
    beside it. Otherwise it is ``<title>.h5ad``, the title slugged, a new
    original. Refuses, writing nothing, when the source already has a newer
    ``-edit-`` file, or when ``<title>.h5ad`` or an edit of it is already in
    the output directory.

    Args:
        path: Path to a CellxGENE h5ad file; used as given, never resolved to a newer edit.
        output_dir: Directory for the output file. Defaults to same as source.

    Returns:
        Dict with 'output_path', 'source', 'title', 'conversions' on success,
        or 'error' on failure.
    """
    output_path = None
    try:
        # --- Step 1: Read uns via anndata backed mode ---
        with open_h5ad(path) as adata:
            if "schema_version" not in adata.uns:
                return {"error": "Not a CellxGENE file — uns['schema_version'] is missing"}

            schema_ver = str(adata.uns["schema_version"]).strip()
            if not schema_ver:
                return {"error": "uns['schema_version'] is empty — cannot determine CellxGENE schema version"}
            major = int(schema_ver.split(".")[0]) if schema_ver[0].isdigit() else 0
            if major < 6:
                return {
                    "error": (
                        f"CellxGENE schema {schema_ver} is not supported. "
                        f"Requires 6.0+ (organism in uns, single species per dataset)."
                    )
                }

            title = adata.uns.get("title", "")
            if not title:
                return {"error": "File has no title in uns — cannot generate output filename"}
            slug = _slugify(title)

            # Snapshot uns values we need
            cellxgene_source = {}
            for key in _CELLXGENE_RESERVED_UNS:
                if key in adata.uns:
                    cellxgene_source[key] = make_serializable(adata.uns[key])

            uns_to_broadcast = {}
            for key in _UNS_TO_OBS:
                if key in adata.uns:
                    uns_to_broadcast[key] = make_serializable(adata.uns[key])

        source = Path(path)
        title_path = _title_path(source, slug, output_dir)
        if naming_err := _naming_error(source, title_path):
            return {"error": naming_err}

        # --- Step 2: Read cell index and count via h5py ---
        source_index = read_obs_index(path)
        n_obs = len(source_index)

        # Probe actual obs members (not the `column-order` attribute) so the
        # edit-log entry honestly reflects what will be stripped. For well-
        # formed CXG files the two agree; reading members directly avoids
        # the edge case where the attr lists a column that isn't actually
        # present as a dataset (which would make the strip a no-op while
        # the edit log overclaimed).
        # Masked strings refuse HERE — mask reads only, a byte per cell
        # per nullable element, never the matrix — not after the
        # multi-gigabyte copy has been made (contract principle 7). The
        # post-copy normalization pass keeps its own check as the backstop.
        with h5py.File(path, "r") as source_f:
            # Ignore every obs column this pipeline replaces or deletes:
            # the SRE strip (unconditional), and the uns keys actually being
            # broadcast — the transplant overwrites those wholesale, so a
            # masked value there never reaches the output. A _UNS_TO_OBS
            # column with no uns counterpart survives the copy untouched,
            # so it must refuse here, not after the multi-gigabyte copy.
            replaced = tuple(_OBS_COLUMNS_TO_STRIP) + tuple(uns_to_broadcast)
            if masked_err := masked_string_error(source_f, ignore_obs_columns=replaced):
                return {"error": f"Refusing to convert: {masked_err}"}
        with h5py.File(path, "r") as _f:
            source_obs_members = set(_f["obs"].keys())

        # --- Step 3: Build temp AnnData ---
        conversions = []

        if cellxgene_source:
            conversions.append(
                f"Moved cellxgene reserved keys to uns['provenance']['cellxgene']: {list(cellxgene_source.keys())}"
            )

        # Forbidden-by-HCA obs columns to remove (privacy — see #370). The
        # h5py block below performs the actual deletion.
        obs_columns_stripped = [c for c in _OBS_COLUMNS_TO_STRIP if c in source_obs_members]
        if obs_columns_stripped:
            conversions.append(f"Stripped HCA-forbidden obs columns (privacy): {obs_columns_stripped}")

        # Broadcast obs columns (categorical, 1 category, all codes=0)
        obs_data = {}
        for key in _UNS_TO_OBS:
            if key in uns_to_broadcast:
                value = uns_to_broadcast[key]
                obs_data[key] = pd.Categorical.from_codes(
                    np.zeros(n_obs, dtype=np.int8),
                    categories=[value],
                )
                conversions.append(f"{key}: uns → obs (broadcast '{value}')")

        obs = pd.DataFrame(obs_data, index=source_index)  # pyright: ignore[reportArgumentType]

        # Build uns for temp file
        temp_uns = {}
        if cellxgene_source:
            temp_uns["provenance"] = {"cellxgene": cellxgene_source}

        entry = make_edit_entry(
            operation="import_cellxgene",
            description=f"Imported from CellxGENE Discover: {title}",
            details={
                "source_schema_version": cellxgene_source.get("schema_version"),
                "source_citation": cellxgene_source.get("citation"),
                "conversions": conversions,
                "obs_columns_stripped": obs_columns_stripped,
            },
        )

        log_result = build_edit_log("[]", [entry], path)
        if "error" in log_result:
            return log_result

        temp_uns.setdefault("provenance", {})[EDIT_LOG_KEY] = log_result["json"]

        temp_adata = ad.AnnData(
            X=np.empty((n_obs, 0), dtype=np.float32),
            obs=obs,
            uns=temp_uns,
        )

        # --- Step 4: Copy source + transplant via h5py ---
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_path = str(Path(tmpdir) / "convert_temp.h5ad")
            temp_adata.write_h5ad(temp_path)
            del temp_adata

            # The claim model (see docs/anndata-tools-contract.md, "How
            # writing works"), immediately before the copy so no error
            # return can strand the claimed empty file, and the failure
            # unlinks below only ever remove a file this run created.
            if title_path is None:
                output_path = _claim_snapshot_path(path)
            elif _try_claim(str(title_path)):
                output_path = str(title_path)
            else:
                return {"error": _title_taken(title_path)}
            shutil.copy2(path, output_path)

            with h5py.File(temp_path, "r") as f_temp, h5py.File(output_path, "a") as f_out:
                # Creates and stamps uns (and uns/provenance) up front, so the
                # key deletions below never meet a bare, unstamped group.
                prov_out = ensure_provenance_group(f_out)

                # Delete CellxGENE reserved keys from uns
                for key in _CELLXGENE_RESERVED_UNS:
                    if key in f_out["uns"]:
                        del f_out["uns"][key]

                # Delete organism keys from uns (now in obs)
                for key in _UNS_TO_OBS:
                    if key in f_out["uns"]:
                        del f_out["uns"][key]

                # Transplant provenance/cellxgene from temp (merge, don't replace whole group)
                if "provenance" in f_temp["uns"] and "cellxgene" in f_temp["uns"]["provenance"]:
                    if "cellxgene" in prov_out:
                        del prov_out["cellxgene"]
                    f_temp.copy("uns/provenance/cellxgene", prov_out, "cellxgene")

                obs_cols_added = list(obs_data.keys())
                transplant_obs_columns(f_temp, f_out, obs_cols_added, overwrite=True)

                # Strip HCA-forbidden obs columns (privacy — see #370 / #410).
                # Shared with the standalone strip_forbidden_obs_columns tool
                # so both call sites stay in lockstep on which columns count
                # as forbidden.
                _strip_forbidden_obs_columns_h5py(f_out)

                # Normalize what the copy carried over: the transplant only
                # replaces the converted obs columns, so the source's
                # nullable-string elements (index, untouched columns,
                # var/obsm/varm) survive in the copy — and the contract says
                # this tool's output contains only profile encodings. A
                # masked element raises; the except handler unlinks the
                # claimed output.
                encodings_normalized, norm_err = normalize_file_string_encodings(f_out)
                if norm_err:
                    raise Refusal(f"Refusing to convert: {norm_err}")

                # Transplant edit_history into provenance
                if EDIT_LOG_KEY in prov_out:
                    del prov_out[EDIT_LOG_KEY]
                if "provenance" in f_temp["uns"] and EDIT_LOG_KEY in f_temp["uns"]["provenance"]:
                    f_temp.copy(f"uns/provenance/{EDIT_LOG_KEY}", prov_out, EDIT_LOG_KEY)

            # --- Step 5: Verify transplant ---
            verify_err = verify_obs_transplant(temp_path, output_path, obs_cols_added)
            if verify_err:
                Path(output_path).unlink()
                return {"error": verify_err}

        result = {
            "output_path": output_path,
            "source": Path(path).name,
            "title": title,
            "conversions": conversions,
        }
        if encodings_normalized:
            result["encodings_normalized"] = encodings_normalized
        return result

    except Exception as e:
        if output_path and Path(output_path).is_file():
            with contextlib.suppress(OSError):
                Path(output_path).unlink()
        return {"error": str(e)}
