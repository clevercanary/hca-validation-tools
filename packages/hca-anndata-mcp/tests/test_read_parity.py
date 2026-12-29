"""Each read tool returns the same result through a worker process as called in this one."""

import json

import pytest
from pydantic_core import to_jsonable_python

from hca_anndata_mcp.server import mcp, registrar


def _read_args(sample_h5ad, sample_dir) -> dict[str, dict]:
    path = str(sample_h5ad)
    args: dict[str, dict[str, object]] = {
        name: {"path": path} for name, tool in registrar.tools.items() if tool.kind != "write"
    }
    args["locate_files"] = {"directory": str(sample_dir)}
    args["check_cap_currency"] = {"path": path, "cap_url": "https://celltype.info/project/1"}
    args["validate_schema"] = {"path": path, "object_kind": "integrated"}
    args["get_descriptive_stats"] = {"path": path, "attribute": "obs", "value_counts": True}
    args["compare_cap_export"] = {"source_path": path, "target_path": path}
    args["compare_h5ad"] = {"source_path": path, "target_path": path}
    return args


def _canonical(result) -> str:
    return json.dumps(to_jsonable_python(result), sort_keys=True)


@pytest.mark.asyncio
async def test_reads_return_the_same_through_a_worker(sample_h5ad, sample_dir):
    # On this file validate_marker_genes, find_source_datasets, check_cap_currency
    # and check_source_obs return only an error, so for them this compares errors;
    # compare_cap_export and compare_h5ad report the file against itself, every check included.
    tools = await mcp.get_tools()
    args = _read_args(sample_h5ad, sample_dir)
    assert len(args) == 24
    for name, kwargs in args.items():
        direct = registrar.tools[name].fn(**kwargs)
        through_worker = await tools[name].fn(**kwargs)
        assert _canonical(through_worker) == _canonical(direct), name
