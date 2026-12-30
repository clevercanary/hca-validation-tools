"""Embedding and expression plots for AnnData files."""

import base64
import io
from typing import cast

import h5py
import numpy as np
import pandas as pd
from anndata import AnnData, Raw
from anndata.abc import CSCDataset, CSRDataset

from ._errors import Refusal
from ._io import open_h5ad
from .qc import DEFAULT_CHUNK_NNZ, chunk_bounds
from .write import resolve_latest


def _gene_values(source: AnnData | Raw, gene: str) -> np.ndarray:
    """The gene's value in each cell, read from the on-disk ``X`` of a backed AnnData or of its ``raw``."""
    column = source.var_names.get_loc(gene)
    if not isinstance(column, int):
        listed_in = "raw.var" if isinstance(source, Raw) else "var"
        raise Refusal(f"gene {gene!r} is listed more than once in {listed_in}, so its values are ambiguous")
    matrix = cast("CSRDataset | CSCDataset | h5py.Dataset", source.X)
    if isinstance(matrix, CSRDataset):
        values = np.zeros(matrix.shape[0], dtype=matrix.dtype)
        for start, stop in chunk_bounds(matrix.group["indptr"][:], DEFAULT_CHUNK_NNZ):
            values[start:stop] = matrix[start:stop][:, [column]].toarray().ravel()
        return values
    if isinstance(matrix, CSCDataset):
        return matrix[:, column : column + 1].toarray().ravel()
    return matrix[:, column]


def _drawn_from(adata: AnnData, color: str, basis: str) -> AnnData:
    """What scanpy draws: ``adata``, or for a gene an in-memory AnnData that holds its values as an obs column."""
    source = adata if adata.raw is None else adata.raw
    # scanpy refuses each of these itself: a name in both obs and var, one in neither, and an unknown embedding.
    is_gene = color in source.var_names and color not in adata.obs.columns
    if not is_gene or not {basis, f"X_{basis}"} & set(adata.obsm):
        return adata
    obs = pd.DataFrame({color: _gene_values(source, color)}, index=adata.obs_names)
    return AnnData(obs=obs, obsm=dict(adata.obsm))  # pyright: ignore[reportArgumentType]


def plot_embedding(
    path: str,
    color: str = "cell_type_atlas",
    embedding: str = "X_umap",
    title: str | None = None,
    palette: str | None = None,
    legend_loc: str = "right margin",
    frameon: bool = False,
    dpi: int = 150,
    width: float = 8,
    height: float = 6,
) -> dict:
    """Plot a 2D embedding (UMAP, PCA, etc.) colored by an obs column or gene.

    Returns a dict with base64-encoded PNG data on success, or an error dict.

    Args:
        path: Absolute path to an .h5ad file.
        color: Column in obs or gene name to color by. Defaults to 'cell_type_atlas'.
        embedding: Key in obsm to use for coordinates (e.g. 'X_umap', 'X_pca'). Defaults to 'X_umap'.
        title: Plot title. Defaults to '{color} — {embedding}'.
        palette: Matplotlib colormap or scanpy palette name.
        legend_loc: Legend location. One of 'right margin', 'on data', 'none'.
        frameon: Whether to show axis frame.
        dpi: Image resolution.
        width: Figure width in inches.
        height: Figure height in inches.

    Returns:
        On success: {"data": "<base64 PNG>", "mime_type": "image/png"}
        On error: {"error": "<message>"}
    """
    fig = None
    plt = None
    try:
        path = resolve_latest(path)
        # Lazy imports — scanpy/matplotlib are heavy and only needed for plotting
        import matplotlib

        if matplotlib.get_backend().lower() != "agg":
            matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import scanpy as sc

        with open_h5ad(path, backed="r") as adata:
            basis = embedding.replace("X_", "")
            plot_title = title or f"{color} — {embedding}"

            kwargs = {
                "color": color,
                "basis": basis,
                "title": plot_title,
                "legend_loc": legend_loc,
                "frameon": frameon,
                "show": False,
            }
            if palette:
                kwargs["palette"] = palette

            fig, ax = plt.subplots(figsize=(width, height))
            sc.pl.embedding(_drawn_from(adata, color, basis), ax=ax, **kwargs)  # pyright: ignore[reportArgumentType]

        with io.BytesIO() as buf:
            fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
            buf.seek(0)
            data = base64.standard_b64encode(buf.read()).decode("utf-8")

        return {"data": data, "mime_type": "image/png"}

    except Exception as e:
        return {"error": str(e)}
    finally:
        if fig is not None and plt is not None:
            plt.close(fig)
