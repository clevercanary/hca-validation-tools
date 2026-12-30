"""Print whether the Batch service's range on hca-schema-validator admits a version: true or false.

uv run --no-project --with packaging python scripts/batch_lock_admits.py <version>
"""

import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement

SERVICE_PYPROJECT = Path(__file__).resolve().parent.parent / "services/hca-schema-validator/pyproject.toml"


def main(version: str) -> None:
    dependencies = tomllib.loads(SERVICE_PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    [validator] = [req for req in map(Requirement, dependencies) if req.name == "hca-schema-validator"]
    print("true" if validator.specifier.contains(version) else "false")


if __name__ == "__main__":
    main(sys.argv[1])
