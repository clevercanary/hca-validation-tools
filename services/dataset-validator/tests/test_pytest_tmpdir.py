import getpass
import shutil
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).parent


def test_conftest_temp_dir_refuses_a_symlinked_pytest_of_user_root(pytester, monkeypatch):
    """conftest's aws_guard_log puts every test's log under <tmp>/pytest-of-<user>.

    Another local user who plants that directory as a symlink must not get it followed (CVE-2025-71176); pytest
    >= 9.0.3 refuses the run instead.
    """
    shutil.copy(TESTS_DIR / "conftest.py", pytester.path)
    shutil.copy(TESTS_DIR / "aws_guard.py", pytester.path)
    shutil.copytree(TESTS_DIR / "aws_guard_site", pytester.path / "aws_guard_site")
    pytester.makepyfile(test_inner="def test_reaches_nothing():\n    pass\n")
    temproot = pytester.mkdir("temproot")
    planted = pytester.mkdir("planted")
    (temproot / f"pytest-of-{getpass.getuser()}").symlink_to(planted, target_is_directory=True)
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(temproot))

    # A child pytest without --basetemp (which runpytest_subprocess would add), so it builds pytest-of-<user> itself
    result = pytester.run(sys.executable, "-m", "pytest", "-p", "no:cacheprovider")

    assert list(planted.iterdir()) == [], "pytest wrote its temp dirs into the planted symlink's target"
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*pytest-of-*is a symbolic link*"])
