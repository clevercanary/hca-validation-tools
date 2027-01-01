"""End-to-end tests exercising all MCP tools through the FastMCP client."""

import json

import anndata as ad
import pandas as pd
import pytest
import pytest_asyncio
from fastmcp.client import Client

from hca_anndata_mcp.server import mcp
from hca_anndata_tools.donor_sex import VERDICTS


@pytest_asyncio.fixture
async def client():
    """Create a FastMCP client connected to the server."""
    async with Client(mcp) as c:
        yield c


async def _call(client, tool, args=None):
    """Call a tool and return the parsed JSON result."""
    result = await client.call_tool(tool, args or {})
    assert not result.is_error, f"{tool} returned error: {result.content}"
    text = result.content[0].text
    return json.loads(text)


@pytest.mark.asyncio
async def test_locate_files(client, sample_dir):
    data = await _call(client, "locate_files", {"directory": str(sample_dir)})
    assert data["total"] == 1
    assert data["h5ad"][0].endswith(".h5ad")


@pytest.mark.asyncio
async def test_get_summary(client, sample_h5ad):
    data = await _call(client, "get_summary", {"path": str(sample_h5ad)})
    assert data["n_obs"] == 50
    assert data["n_vars"] == 20
    obs_names = [c["name"] for c in data["obs_columns"]]
    assert "sex" in obs_names
    assert "cell_type" in obs_names
    obsm_keys = [k["key"] for k in data["obsm_keys"]]
    assert "X_umap" in obsm_keys
    assert "X_pca" in obsm_keys


@pytest.mark.asyncio
async def test_get_storage_info(client, sample_h5ad):
    data = await _call(client, "get_storage_info", {"path": str(sample_h5ad)})
    assert data["file_size_bytes"] > 0
    assert data["X"] is not None
    assert data["layers"]["raw_counts"] is not None


@pytest.mark.asyncio
async def test_get_descriptive_stats(client, sample_h5ad):
    data = await _call(
        client,
        "get_descriptive_stats",
        {
            "path": str(sample_h5ad),
            "attribute": "obs",
            "value_counts": True,
        },
    )
    assert data["n_rows"] == 50
    assert data["columns"]["sex"]["type"] == "categorical"
    assert data["columns"]["sex"]["unique"] == 3
    assert "value_counts" in data["columns"]["sex"]
    assert data["columns"]["n_counts"]["type"] == "numeric"
    assert data["columns"]["n_counts"]["mean"] is not None


@pytest.mark.asyncio
async def test_get_descriptive_stats_with_filter(client, sample_h5ad):
    data = await _call(
        client,
        "get_descriptive_stats",
        {
            "path": str(sample_h5ad),
            "attribute": "obs",
            "filter_column": "sex",
            "filter_operator": "==",
            "filter_value": "female",
        },
    )
    assert data["n_rows"] < 50


@pytest.mark.asyncio
async def test_view_data_obs(client, sample_h5ad):
    data = await _call(
        client,
        "view_data",
        {
            "path": str(sample_h5ad),
            "attribute": "obs",
            "row_end": 5,
        },
    )
    assert data["type"] == "dataframe"
    assert data["slice_shape"] == [5, 4]
    assert data["full_shape"] == [50, 4]


@pytest.mark.asyncio
async def test_view_data_obsm(client, sample_h5ad):
    data = await _call(
        client,
        "view_data",
        {
            "path": str(sample_h5ad),
            "attribute": "obsm",
            "key": "X_umap",
            "row_end": 3,
        },
    )
    assert data["type"] == "array"
    assert data["full_shape"] == [50, 2]
    assert data["slice_shape"] == [3, 2]


@pytest.mark.asyncio
async def test_view_data_uns(client, sample_h5ad):
    data = await _call(
        client,
        "view_data",
        {
            "path": str(sample_h5ad),
            "attribute": "uns",
        },
    )
    assert data["type"] == "dict"
    assert data["data"]["title"] == "Test Dataset"


@pytest.mark.asyncio
async def test_get_cap_annotations(client, sample_h5ad):
    data = await _call(client, "get_cap_annotations", {"path": str(sample_h5ad)})
    assert data["has_cap_annotations"] is False
    assert data["annotation_sets"] == []


@pytest.mark.asyncio
async def test_plot_embedding(client, sample_h5ad):
    result = await client.call_tool(
        "plot_embedding",
        {
            "path": str(sample_h5ad),
            "color": "cell_type",
            "embedding": "X_umap",
        },
    )
    assert not result.is_error
    # plot_embedding returns ImageContent, not TextContent
    content = result.content[0]
    assert content.type == "image"
    assert content.mimeType == "image/png"
    assert len(content.data) > 100  # base64 PNG data


@pytest.mark.asyncio
async def test_validate_schema(client, sample_h5ad):
    data = await _call(client, "validate_schema", {"path": str(sample_h5ad), "object_kind": "source"})
    assert data["object_kind"] == "source"
    assert isinstance(data["is_valid"], bool)
    assert isinstance(data["errors"], list)
    assert isinstance(data["warnings"], list)
    assert data["error_count"] == len(data["errors"])
    assert data["warning_count"] == len(data["warnings"])
    assert data["filename"].endswith(".h5ad")


@pytest.mark.asyncio
async def test_validate_schema_missing_file(client):
    data = await _call(client, "validate_schema", {"path": "/nonexistent/file.h5ad", "object_kind": "source"})
    assert "error" in data


@pytest.mark.asyncio
async def test_error_handling(client):
    """Verify errors propagate cleanly through MCP."""
    data = await _call(client, "get_summary", {"path": "/nonexistent/file.h5ad"})
    assert "error" in data


@pytest.mark.asyncio
async def test_check_raw_counts(client, sample_h5ad):
    """Round-trip through the server: the result shape survives serialization.
    The sample's lone X holds uniform floats, so the integer criterion is
    reported as not applicable rather than as a finding."""
    data = await _call(client, "check_raw_counts", {"path": str(sample_h5ad)})
    assert "error" not in data
    assert data["matrix"] == "X"
    assert data["format"] == "csr"
    assert data["n_obs"] == 50 and data["n_var"] == 20
    assert data["integer_check"]["status"] == "not_applicable"
    assert {f["code"] for f in data["findings"]} <= {"zero_count_cells", "undetected_genes"}


@pytest.mark.asyncio
async def test_check_duplicate_cells(client, sample_h5ad):
    """Round-trip through the server: the sample's random rows do not collide."""
    data = await _call(client, "check_duplicate_cells", {"path": str(sample_h5ad)})
    assert "error" not in data
    assert data["matrix"] == "X"
    assert data["n_obs"] == 50 and data["n_var"] == 20
    assert data["non_canonical_rows"] == 0
    assert data["findings"] == []


@pytest.mark.asyncio
async def test_check_embeddings(client, sample_h5ad):
    """Round-trip through the server: the sample's random UMAP and PCA are live."""
    data = await _call(client, "check_embeddings", {"path": str(sample_h5ad)})
    assert "error" not in data
    assert data["n_obs"] == 50
    assert {k: v["shape"] for k, v in data["embeddings"].items()} == {"X_pca": [50, 10], "X_umap": [50, 2]}
    assert data["skipped"] == []
    assert data["findings"] == []


@pytest.mark.asyncio
async def test_check_donor_sex(client, sample_h5ad):
    """Round-trip through the server: the sample's var has no Ensembl IDs, so the check is not applicable."""
    data = await _call(client, "check_donor_sex", {"path": str(sample_h5ad)})
    assert "error" not in data
    assert data["gene_panel"]["status"] == "not_applicable"
    assert data["genes_found"] == {"male": [], "female": []}
    assert data["verdict_counts"] == dict.fromkeys(VERDICTS, 0) and data["donors"] == [] and data["findings"] == []


@pytest.mark.asyncio
async def test_check_barcodes(client, sample_h5ad):
    """Round-trip through the server: the sample's IDs are ``cell_<i>``, so no cell has a barcode."""
    data = await _call(client, "check_barcodes", {"path": str(sample_h5ad)})
    assert "error" not in data
    assert data["n_obs"] == 50
    assert data["structure"]["with_barcode"] == 0 and data["structure"]["fraction"] == 0.0
    assert [f["code"] for f in data["findings"]] == ["no_barcode_in_index"]
    assert data["findings"][0]["count"] == 50
    assert data["findings"][0]["sample_ids"][:2] == ["cell_0", "cell_1"]


@pytest.mark.asyncio
async def test_find_source_datasets(client, sample_h5ad):
    """Round-trip through the server: the sample sits in a plain tmp dir, so the layout is absent and it refuses."""
    data = await _call(client, "find_source_datasets", {"path": str(sample_h5ad)})
    assert "error" in data
    assert "integrated-objects" in data["error"]


@pytest.mark.asyncio
async def test_set_obs(client, tmp_path):
    obs = pd.DataFrame({"donor_id": ["d1", "d1", "d2"]}, index=["c1", "c2", "c3"])
    path = tmp_path / "file.h5ad"
    ad.AnnData(obs=obs).write_h5ad(path)
    request = {"column": "ambient_count_correction", "by": "donor_id", "mapping": {"d1": "soupx", "d2": "none"}}
    data = await _call(client, "set_obs", {"path": str(path), **request})
    assert data["changes"] == [
        {"from": None, "to": "soupx", "cells": 2},
        {"from": None, "to": "none", "cells": 1},
    ]
    assert list(ad.read_h5ad(data["output_path"]).obs["ambient_count_correction"]) == ["soupx", "soupx", "none"]


@pytest.mark.asyncio
async def test_registered_tool_names(client):
    """Registration smoke test: the wrapper unit tests import the functions
    directly, so only this catches a tool missing from server.py's
    mcp.tool() registration."""
    names = {t.name for t in await client.list_tools()}
    assert {
        "strip_cap_annotations",
        "backfill_obs_from_source",
        "copy_cap_annotations",
        "rename_cell_ids",
        "rename_obs_column",
        "merge_obs_categories",
        "drop_obs_columns",
        "strip_forbidden_obs_columns",
        "check_raw_counts",
        "check_duplicate_cells",
        "check_embeddings",
        "check_donor_sex",
        "check_barcodes",
        "find_source_datasets",
        "set_source_dataset",
        "set_obs",
        "check_cap_currency",
        "check_source_obs",
    } <= names
