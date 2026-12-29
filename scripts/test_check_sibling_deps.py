"""Tests for check_sibling_deps.py.

uv run --no-project --python 3.11 --with 'packaging>=26.3' --with pytest pytest scripts/test_check_sibling_deps.py
"""

import io
import tarfile
import zipfile
from pathlib import Path

import check_sibling_deps
import pytest
from packaging.version import Version


def _metadata(requirement: str) -> str:
    return f"Metadata-Version: 2.4\nName: app\nVersion: 1.0\nRequires-Dist: pytest\nRequires-Dist: {requirement}\n"


def _wheel(folder: Path, requirement: str) -> Path:
    path = folder / "app-1.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("app-1.0.dist-info/METADATA", _metadata(requirement))
    return path


def _sdist(folder: Path, requirement: str) -> Path:
    path = folder / "app-1.0.tar.gz"
    content = _metadata(requirement).encode()
    info = tarfile.TarInfo("app-1.0/PKG-INFO")
    info.size = len(content)
    with tarfile.open(path, "w:gz") as tf:
        tf.addfile(info, io.BytesIO(content))
    return path


@pytest.fixture
def repo_with_lib_0_8_0(tmp_path, monkeypatch):
    package = tmp_path / "packages" / "lib"
    package.mkdir(parents=True)
    (package / "pyproject.toml").write_text('[project]\nname = "lib"\nversion = "0.8.0"\n', encoding="utf-8")
    monkeypatch.setattr(check_sibling_deps, "PACKAGES_DIR", tmp_path / "packages")


@pytest.mark.parametrize("build", [_wheel, _sdist])
@pytest.mark.parametrize("current", ["0.5.0", "0.6.1"])
def test_a_stale_upper_limit_is_reported_when_only_upper_limits_are_checked(tmp_path, build, current):
    dist = build(tmp_path, "lib<0.5,>=0.2")

    [problem] = check_sibling_deps.problems(dist, {"lib": Version(current)}, upper_limits_only=True)

    assert f"excludes lib {current}" in problem


@pytest.mark.parametrize("bound", ["lib<0.9,>=0.8.1", "lib<0.9,>0.8.0", "lib>=0.8.1", "lib==0.8.1"])
def test_a_minimum_ahead_of_the_repo_is_reported_only_by_the_full_check(tmp_path, bound):
    dist, known = _wheel(tmp_path, bound), {"lib": Version("0.8.0")}

    [problem] = check_sibling_deps.problems(dist, known)

    assert "excludes lib 0.8.0" in problem
    assert check_sibling_deps.problems(dist, known, upper_limits_only=True) == []


@pytest.mark.parametrize("bound", ["lib<0.9,>=0.8", "lib==0.8.0"])
@pytest.mark.parametrize("upper_limits_only", [False, True])
def test_a_bound_that_admits_the_repo_version_is_not_reported(tmp_path, bound, upper_limits_only):
    dist = _wheel(tmp_path, bound)

    assert check_sibling_deps.problems(dist, {"lib": Version("0.8.0")}, upper_limits_only=upper_limits_only) == []


@pytest.mark.parametrize(
    ("requirement", "expected"),
    [("lib", "has no version bound"), ("lib @ file:///checkout/lib", "is a direct reference")],
)
def test_a_missing_bound_and_a_direct_reference_are_reported_when_only_upper_limits_are_checked(
    tmp_path, requirement, expected
):
    dist = _wheel(tmp_path, requirement)

    [problem] = check_sibling_deps.problems(dist, {"lib": Version("0.8.0")}, upper_limits_only=True)

    assert expected in problem


@pytest.mark.parametrize(
    ("bound", "options", "exit_code"),
    [
        ("lib<0.9,>=0.8.1", [], 1),
        ("lib<0.9,>=0.8.1", ["--upper-limits-only"], 0),
        ("lib<0.8,>=0.7", ["--upper-limits-only"], 1),
    ],
)
@pytest.mark.usefixtures("repo_with_lib_0_8_0")
def test_the_exit_code(tmp_path, bound, options, exit_code):
    assert check_sibling_deps.main([*options, str(_wheel(tmp_path, bound))]) == exit_code


def test_no_distributions_is_a_usage_error():
    with pytest.raises(SystemExit) as error:
        check_sibling_deps.main(["--upper-limits-only"])

    assert error.value.code == 2
