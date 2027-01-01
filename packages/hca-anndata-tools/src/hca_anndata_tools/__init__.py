"""HCA AnnData Tools — inspection, summarization, and statistics for h5ad files."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .backfill import backfill_obs_from_source
    from .barcodes import check_barcodes
    from .cap import get_cap_annotations
    from .cap_currency import check_cap_currency
    from .compare import compare_h5ad
    from .compare_cap import compare_cap_export
    from .compress import compress_h5ad
    from .convert import convert_cellxgene_to_hca
    from .copy_cap import copy_cap_annotations
    from .copy_matrix import copy_matrix_from_file
    from .donor_sex import check_donor_sex
    from .drop import drop_obs_columns
    from .dup_counts import check_duplicate_cells
    from .edit import (
        list_uns_fields,
        replace_placeholder_values,
        set_uns,
        view_edit_log,
    )
    from .embeddings import check_embeddings
    from .files import locate_files
    from .inspect import check_schema_type, check_x_normalization
    from .marker_genes import validate_marker_genes
    from .merge_categories import merge_obs_categories
    from .normalize import normalize_raw
    from .obs_values import set_obs
    from .plot import plot_embedding
    from .producer_uns import set_producer_uns
    from .qc import check_raw_counts
    from .rename import rename_cell_ids
    from .rename_column import rename_obs_column
    from .source_dataset import set_source_dataset
    from .source_obs import check_source_obs
    from .sources import find_source_datasets
    from .stats import get_descriptive_stats
    from .storage import get_storage_info
    from .strip import strip_forbidden_obs_columns
    from .strip_cap import strip_cap_annotations
    from .summary import get_summary
    from .view import view_data
    from .write import (
        EDIT_LOG_KEY,
        generate_output_path,
        generate_timestamp,
        has_edit_log_operation,
        resolve_latest,
        strip_timestamp,
        write_h5ad,
    )

__version__ = "0.8.1"

_LAZY_IMPORTS = {
    "locate_files": ".files",
    "get_summary": ".summary",
    "get_descriptive_stats": ".stats",
    "view_data": ".view",
    "get_storage_info": ".storage",
    "get_cap_annotations": ".cap",
    "plot_embedding": ".plot",
    "write_h5ad": ".write",
    "strip_timestamp": ".write",
    "generate_output_path": ".write",
    "generate_timestamp": ".write",
    "has_edit_log_operation": ".write",
    "EDIT_LOG_KEY": ".write",
    "resolve_latest": ".write",
    "set_uns": ".edit",
    "set_obs": ".obs_values",
    "list_uns_fields": ".edit",
    "replace_placeholder_values": ".edit",
    "view_edit_log": ".edit",
    "convert_cellxgene_to_hca": ".convert",
    "validate_marker_genes": ".marker_genes",
    "copy_cap_annotations": ".copy_cap",
    "copy_matrix_from_file": ".copy_matrix",
    "compress_h5ad": ".compress",
    "normalize_raw": ".normalize",
    "strip_forbidden_obs_columns": ".strip",
    "strip_cap_annotations": ".strip_cap",
    "drop_obs_columns": ".drop",
    "merge_obs_categories": ".merge_categories",
    "set_producer_uns": ".producer_uns",
    "rename_obs_column": ".rename_column",
    "rename_cell_ids": ".rename",
    "backfill_obs_from_source": ".backfill",
    "check_x_normalization": ".inspect",
    "check_schema_type": ".inspect",
    "check_raw_counts": ".qc",
    "check_duplicate_cells": ".dup_counts",
    "check_embeddings": ".embeddings",
    "check_donor_sex": ".donor_sex",
    "check_barcodes": ".barcodes",
    "find_source_datasets": ".sources",
    "set_source_dataset": ".source_dataset",
    "check_cap_currency": ".cap_currency",
    "compare_cap_export": ".compare_cap",
    "compare_h5ad": ".compare",
    "check_source_obs": ".source_obs",
}

__all__ = list(_LAZY_IMPORTS)  # pyright: ignore[reportUnsupportedDunderAll]


def __getattr__(name: str):
    if name in _LAZY_IMPORTS:
        import importlib

        module = importlib.import_module(_LAZY_IMPORTS[name], __name__)
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
