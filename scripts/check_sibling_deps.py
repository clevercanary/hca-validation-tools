#!/usr/bin/env python3
"""Check how a built distribution declares its dependencies on sibling packages.

Run against the artifacts in a package's dist/ before they are published, and by
CI with --upper-limits-only.

A sibling is a package published from this repo. During development each one is
resolved from the local checkout via [tool.uv.sources], and uv strips that
redirect at build time, so what reaches PyPI is whatever [project] dependencies
says. Two ways that goes wrong, both of which are invisible locally because the
path override means uv sync, pytest, and pyright all pass regardless:

  1. No version bound. The dependency publishes as a bare `Requires-Dist: foo`,
     which accepts every version of foo ever released, including future
     breaking ones.

  2. A bound that excludes the sibling's current version. uv discards the
     specifier entirely when a path source overrides it, so a sibling can be
     minor-bumped past its own declared bound and nothing complains. The wheel
     then tells consumers to install a version of the sibling that this package
     was never built against — the exact ship-vs-test divergence the bounds
     exist to prevent.

Both only surface in a consumer's environment after the wheel is on PyPI, so the
built metadata has to be read directly. Wheels and sdists are both published, so
both are checked.

Needs `packaging`, and `tomllib` (so Python >= 3.11, above this repo's 3.10
floor). The publish workflow pins 3.11 via setup-uv, so it runs this as:

    uv run --no-project --with packaging python scripts/check_sibling_deps.py <dist>...

--upper-limits-only needs packaging 26.3 or later. Locally, pass --python 3.11
(or newer) if your default is older.
"""

import argparse
import sys
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

import tomllib
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

PACKAGES_DIR = Path(__file__).resolve().parent.parent / "packages"


def siblings() -> dict[str, Version]:
    """Every package published from this repo, mapped to its current version.

    Derived from the tree rather than hardcoded: a new package under packages/
    is protected automatically, instead of silently going unchecked until
    someone remembers to update a list here.
    """
    found = {}
    for pyproject in sorted(PACKAGES_DIR.glob("*/pyproject.toml")):
        # tomllib reads binary and decodes the UTF-8 that TOML mandates, rather
        # than whatever the platform's default encoding happens to be.
        with pyproject.open("rb") as fh:
            project = tomllib.load(fh)["project"]
        found[canonicalize_name(project["name"])] = Version(project["version"])
    return found


def shallowest(names: list[str]) -> str:
    """The distribution's own metadata file, not one nested inside its payload."""
    return min(names, key=lambda n: n.count("/"))


def read_requires_dist(dist: Path) -> list[str]:
    """Requires-Dist entries from a wheel (.whl) or an sdist (.tar.gz)."""
    if dist.suffix == ".whl":
        with zipfile.ZipFile(dist) as zf:
            names = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
            if not names:
                raise ValueError(f"{dist}: no .dist-info/METADATA in wheel")
            with zf.open(shallowest(names)) as fh:
                metadata = BytesParser().parse(fh)
    else:
        with tarfile.open(dist) as tf:
            names = [n for n in tf.getnames() if n.endswith("PKG-INFO")]
            if not names:
                raise ValueError(f"{dist}: no PKG-INFO in sdist")
            handle = tf.extractfile(shallowest(names))
            if handle is None:
                raise ValueError(f"{dist}: PKG-INFO is not a regular file")
            with handle:
                metadata = BytesParser().parse(handle)

    return metadata.get_all("Requires-Dist") or []


def excludes(bound: SpecifierSet, current: Version, *, upper_limits_only: bool) -> bool:
    if upper_limits_only:
        return bound.is_disjoint(SpecifierSet(f">={current}"))
    return not bound.contains(current, prereleases=True)


def problems(dist: Path, known: dict[str, Version], *, upper_limits_only: bool = False) -> list[str]:
    found = []
    for raw in read_requires_dist(dist):
        req = Requirement(raw)
        name = canonicalize_name(req.name)
        if name not in known:
            continue

        current = known[name]
        if req.url is not None:
            found.append(f"{raw!r} is a direct reference, not a version bound")
        elif not req.specifier:
            found.append(f"{raw!r} has no version bound")
        elif excludes(req.specifier, current, upper_limits_only=upper_limits_only):
            found.append(
                f"{raw!r} excludes {name} {current}, the version in this repo — "
                f"the wheel would require a version it was not built against"
            )
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check a built distribution's bounds on sibling packages.")
    parser.add_argument("dists", nargs="+", type=Path, metavar="dist", help="a wheel or an sdist")
    parser.add_argument(
        "--upper-limits-only",
        action="store_true",
        help="ignore a bound's minimum, which may name a sibling version that is not released yet",
    )
    args = parser.parse_args(argv)

    known = siblings()
    failed = False
    for dist in args.dists:
        found = problems(dist, known, upper_limits_only=args.upper_limits_only)
        if found:
            failed = True
            print(f"FAIL {dist.name}")
            for problem in found:
                print(f"       {problem}")
        else:
            print(f"ok   {dist.name}")

    if failed:
        print(
            "\nA sibling must be declared in [project] dependencies with a bound that"
            "\nadmits its current version, e.g. hca-anndata-tools>=0.6,<0.7. See #472.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
