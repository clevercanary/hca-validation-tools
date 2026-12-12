import json
import subprocess
import sys
from pathlib import Path

import pytest

MAIN_SCRIPT = Path(__file__).parent.parent / "src" / "hca_schema_validator_service" / "main.py"

COLORS_ERROR = "must be either all hex colors or all CSS4 named colors"
# The wrapper's message for an exception out of the validator, and the validator's for one it catches itself
UNEXPECTED_ERROR_PREFIXES = ("Encountered an unexpected error", "ERROR: Unexpected validation error")


@pytest.mark.parametrize(
    ("colors", "rejected"),
    [(["red", "blue"], False), (["#ff0000", "#0000ff"], False), (["red", "#0000ff"], True)],
    ids=["css4_names", "hex", "mixed"],
)
def test_main_subprocess_checks_uns_colors_against_css4(colors, rejected, tmp_path):
    """The validator checks `uns["<obs column>_colors"]` names against `matplotlib.colors.CSS4_COLORS`, the one
    runtime call into matplotlib, whose `colors` module imports Pillow. Runs the real validator by path, as the
    dataset-validator does."""
    import anndata as ad
    import numpy as np
    import pandas as pd
    import scipy.sparse as sp

    path = tmp_path / "colors.h5ad"
    ad.AnnData(
        X=sp.csr_matrix(np.ones((2, 2), dtype=np.float32)),
        obs=pd.DataFrame({"author_cluster": pd.Categorical(["a", "b"])}, index=pd.Index(["c1", "c2"])),
        var=pd.DataFrame(index=pd.Index(["ENSG00000000003", "ENSG00000000005"])),
        uns={"author_cluster_colors": np.array(colors)},
    ).write_h5ad(path)

    result = subprocess.run(
        [sys.executable, str(MAIN_SCRIPT), str(path), "source"], capture_output=True, text=True, check=True
    )
    errors = json.loads(result.stdout)["errors"]

    assert not [error for error in errors if error.startswith(UNEXPECTED_ERROR_PREFIXES)]
    assert any(COLORS_ERROR in error and "author_cluster_colors" in error for error in errors) is rejected
