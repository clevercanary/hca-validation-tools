"""Every tool is labelled, and the label changes nothing a client sees."""

import pytest
from fastmcp.tools.tool import FunctionTool

from hca_anndata_mcp.server import mcp, registrar

WRITES = {
    "set_uns",
    "set_obs",
    "set_producer_uns",
    "convert_cellxgene_to_hca",
    "strip_forbidden_obs_columns",
    "drop_obs_columns",
    "merge_obs_categories",
    "rename_obs_column",
    "rename_cell_ids",
    "backfill_obs_from_source",
    "copy_cap_annotations",
    "copy_matrix_from_file",
    "strip_cap_annotations",
    "replace_placeholder_values",
    "compress_h5ad",
    "normalize_raw",
    "set_source_dataset",
    "label_h5ad",
    "populate_labels",
}

SLOW = {
    "plot_embedding",
    "validate_schema",
    "check_raw_counts",
    "check_duplicate_cells",
    "check_donor_sex",
    "find_source_datasets",
    "check_source_obs",
    "check_cap_currency",
    "compare_h5ad",
}


@pytest.mark.asyncio
async def test_every_registered_tool_is_labelled():
    assert set(registrar.tools) == set(await mcp.get_tools())
    assert len(registrar.tools) == 43


def _kind(kind: str) -> set[str]:
    return {name for name, tool in registrar.tools.items() if tool.kind == kind}


def test_write_set_is_the_nineteen_writes():
    assert _kind("write") == WRITES


@pytest.mark.asyncio
async def test_set_obs_tells_the_caller_that_it_never_chooses_a_value():
    description = (await mcp.get_tools())["set_obs"].description
    assert "never chooses a value" in description and "from the wrangler first" in description


def test_slow_set_is_the_contracts_nine_and_every_other_read_is_fast():
    assert _kind("slow") == SLOW
    assert len(_kind("fast")) == 15


@pytest.mark.asyncio
async def test_wrapped_tools_list_as_the_bare_functions_do():
    for name, tool in (await mcp.get_tools()).items():
        bare = FunctionTool.from_function(registrar.tools[name].fn)
        assert tool.to_mcp_tool().model_dump() == bare.to_mcp_tool().model_dump(), name
