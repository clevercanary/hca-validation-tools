"""Run the cell annotation wrapper through the real HCACellAnnotationValidator, with no mock.

The validator parses an uploader's `uns["cap_metadata"]["cellannotation_schema_version"]` with
`semver.Version.parse`, its only semver call on this service's path. These tests pin that call: a
valid version passes, a malformed one fails, the input GHSA-3qgw-g8j9-rcg4 needs (a long digitless
build identifier) never reaches `bump_build()`, and the strings semver 3.1 began to refuse fail.
"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import semver

from hca_schema_validator import __version__
from hca_schema_validator.testing import create_cap_annotated_h5ad

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from hca_schema_validator_service.cell_annotation import run_validator

PARSE = "hca_schema_validator.cell_annotation_validator.semver.Version.parse"


def test_real_validator_accepts_a_semver_schema_version(tmp_path):
    path = create_cap_annotated_h5ad(tmp_path / "cap.h5ad", schema_version="0.2.0")

    with patch(PARSE, wraps=semver.Version.parse) as parse:
        result = run_validator(str(path))

    assert result == {"valid": True, "errors": [], "warnings": [], "validator_version": __version__}
    parse.assert_called_once_with("0.2.0")


def test_real_validator_rejects_a_malformed_schema_version(tmp_path):
    path = create_cap_annotated_h5ad(tmp_path / "cap.h5ad", schema_version="not-a-version")

    with patch(PARSE, wraps=semver.Version.parse) as parse:
        result = run_validator(str(path))

    assert result["valid"] is False
    assert result["errors"] == [
        "uns['cap_metadata']['cellannotation_schema_version'] must be a semver string (e.g. '0.1.0'); "
        "got 'not-a-version'."
    ]
    parse.assert_called_once_with("not-a-version")


def test_uploaded_long_build_identifier_never_reaches_bump_build(tmp_path):
    # A long digitless build identifier: the input GHSA-3qgw-g8j9-rcg4 needs to stall bump_build().
    crafted = "1.0.0+" + "a" * 32000
    path = create_cap_annotated_h5ad(tmp_path / "cap.h5ad", schema_version=crafted)

    with (
        patch(PARSE, wraps=semver.Version.parse) as parse,
        patch.object(semver.Version, "bump_build", autospec=True) as bump_build,
    ):
        result = run_validator(str(path))

    assert not [error for error in result["errors"] if "unexpected error" in error]
    parse.assert_called_once_with(crafted)
    bump_build.assert_not_called()


@pytest.mark.parametrize(
    "schema_version",
    [
        # semver 3.1.3 caps a version string at 50 characters (Version.MAX_LENGTH)
        "0.2.0+" + "a" * 45,
        # semver 3.1.0 rejects a trailing newline
        "0.2.0\n",
    ],
    ids=["longer_than_50_characters", "trailing_newline"],
)
def test_real_validator_rejects_a_schema_version_semver_3_1_refuses(tmp_path, schema_version):
    path = create_cap_annotated_h5ad(tmp_path / "cap.h5ad", schema_version=schema_version)

    result = run_validator(str(path))

    assert result["valid"] is False
    assert result["errors"] == [
        "uns['cap_metadata']['cellannotation_schema_version'] must be a semver string (e.g. '0.1.0'); "
        f"got {schema_version!r}."
    ]
