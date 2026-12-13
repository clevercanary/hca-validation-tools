"""Run the wrapper through the real cellxgene-schema validator, with no mock.

The mocked cases in test_cellxgene_validator.py never import or run cellxgene-schema's dependencies, so a
dependency release that breaks reading or validating a file shows up only here:

- pandas and pyarrow, which read the h5ad;
- matplotlib and Pillow, through the CSS4 check on `uns['<column>_colors']` (importing `matplotlib.colors` imports
  Pillow);
- semver, which cellxgene-schema calls once, on its own `__schema_version__` constant. An uploader's
  `uns["schema_version"]` never reaches it.
"""

import sys
from pathlib import Path
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd
import pytest
import semver

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from cellxgene_validator.main import run_validator

FIXTURES = Path(__file__).parents[3] / "packages" / "hca-schema-validator" / "tests" / "fixtures" / "h5ads"
VALID_H5AD = FIXTURES / "example_valid.h5ad"
SEMVER_PARSE = "cellxgene_schema.schema.semver.Version.parse"
# The wrapper's message for an exception out of validate, and cellxgene-schema's for one it catches itself
UNEXPECTED_ERROR_PREFIXES = ("Encountered an unexpected error", "ERROR: Unexpected validation error")


def unexpected_errors(result: dict) -> list[str]:
    return [e for e in result["errors"] if e.startswith(UNEXPECTED_ERROR_PREFIXES)]


def write_colors_h5ad(path: Path, colors: list[str]) -> Path:
    obs = pd.DataFrame({"cluster": pd.Categorical(["a", "b", "a"])}, index=pd.Index(["c1", "c2", "c3"]))
    var = pd.DataFrame(index=pd.Index(["ENSG00000141510", "ENSG00000012048"]))
    adata = ad.AnnData(X=np.ones((3, 2), dtype=np.float32), obs=obs, var=var)
    adata.uns["cluster_colors"] = np.array(colors)
    adata.write_h5ad(path)
    return path


def color_errors(result: dict) -> list[str]:
    return [e for e in result["errors"] if "uns[cluster_colors]" in e]


@pytest.mark.parametrize(
    ("file_name", "expected_valid", "expected_error_prefix"),
    [
        ("example_valid.h5ad", True, None),
        ("example_invalid_CL.h5ad", False, "ERROR: 'CL:12312' in 'cell_type_ontology_term_id'"),
    ],
    ids=["valid", "invalid_cell_type"],
)
def test_real_validator_on_fixture_h5ad(file_name, expected_valid, expected_error_prefix):
    result = run_validator(str(FIXTURES / file_name))

    assert unexpected_errors(result) == []
    assert result["valid"] is expected_valid
    if expected_error_prefix is None:
        assert result["errors"] == []
    else:
        assert any(e.startswith(expected_error_prefix) for e in result["errors"]), result["errors"]


@pytest.mark.parametrize("colors", [["red", "blue"], ["#ff0000", "#0000ff"]], ids=["css4", "hex"])
def test_valid_colors_pass_the_colors_check(tmp_path, colors):
    result = run_validator(str(write_colors_h5ad(tmp_path / "test.h5ad", colors)))

    assert unexpected_errors(result) == []
    assert color_errors(result) == []


def test_unknown_color_name_fails_the_colors_check(tmp_path):
    result = run_validator(str(write_colors_h5ad(tmp_path / "test.h5ad", ["notacolor", "blue"])))

    assert unexpected_errors(result) == []
    assert color_errors(result) == [
        "ERROR: Colors in uns[cluster_colors] must be either all hex colors or all CSS4 named colors. "
        "Found: ['notacolor' 'blue']"
    ]


def test_real_validator_parses_its_schema_version_with_semver():
    with patch(SEMVER_PARSE, wraps=semver.Version.parse) as parse:
        result = run_validator(str(VALID_H5AD))

    assert result == {"valid": True, "errors": [], "warnings": result["warnings"]}
    parse.assert_called_once_with("7.0.0")


def test_uploaded_uns_schema_version_does_not_reach_semver(tmp_path):
    # A long digitless build identifier: the input GHSA-3qgw-g8j9-rcg4 needs to stall bump_build().
    crafted = "1.0.0+" + "a" * 32000
    adata = ad.read_h5ad(VALID_H5AD)
    adata.uns["schema_version"] = crafted
    crafted_h5ad = tmp_path / "crafted_schema_version.h5ad"
    adata.write_h5ad(crafted_h5ad)

    with patch(SEMVER_PARSE, wraps=semver.Version.parse) as parse:
        result = run_validator(str(crafted_h5ad))

    assert result["errors"] == []
    parse.assert_called_once_with("7.0.0")
