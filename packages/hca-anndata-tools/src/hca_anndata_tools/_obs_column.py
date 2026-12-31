"""Replace one whole obs column in an open h5ad snapshot."""

from __future__ import annotations

import h5py
import numpy as np
import pandas as pd
from anndata.io import read_elem, write_elem

from ._io import read_uns, update_column_order


def replace_obs_column(f: h5py.File, column: str, values: pd.Categorical) -> bool:
    """Write ``obs[column]``, and return whether it replaced an existing column.

    A replaced column keeps its position and a new one goes last. A stored
    ``uns['<column>_colors']`` is deleted, because it belongs to the old values.

    Raises:
        RuntimeError: When the column reads back differently from ``values``.
    """
    obs = f["obs"]
    replaced = column in obs  # pyright: ignore[reportOperatorIssue]
    uns = read_uns(f)
    palette = f"{column}_colors"
    if uns is not None and palette in uns:
        del uns[palette]
    write_elem(obs, column, values)  # pyright: ignore[reportArgumentType]
    update_column_order(f, [column])

    written = read_elem(obs[column])  # pyright: ignore[reportIndexIssue, reportArgumentType]
    if list(written.categories) != list(values.categories) or not np.array_equal(written.codes, values.codes):
        raise RuntimeError(f"obs['{column}'] read back differently from what was written")
    return replaced
