"""Tests for batch_lock_admits.py; CI runs them in the "sibling version bounds" job."""

import batch_lock_admits
import pytest


@pytest.fixture
def pyproject(tmp_path, monkeypatch):
    path = tmp_path / "pyproject.toml"
    monkeypatch.setattr(batch_lock_admits, "SERVICE_PYPROJECT", path)
    return path


@pytest.mark.parametrize(
    ("version", "printed"),
    [("0.16.2", "true\n"), ("0.17.0", "false\n"), ("0.15.2", "false\n")],
)
def test_it_prints_whether_the_range_admits_the_version(pyproject, capsys, version, printed):
    pyproject.write_text(
        '[project]\ndependencies = ["boto3>=1,<2", "hca-schema-validator>=0.16.0,<0.17.0"]\n', encoding="utf-8"
    )

    batch_lock_admits.main(version)

    assert capsys.readouterr().out == printed


def test_a_service_without_the_validator_is_an_error(pyproject, capsys):
    pyproject.write_text('[project]\ndependencies = ["boto3>=1,<2"]\n', encoding="utf-8")

    with pytest.raises(ValueError, match="not enough values"):
        batch_lock_admits.main("0.16.2")

    assert capsys.readouterr().out == ""
