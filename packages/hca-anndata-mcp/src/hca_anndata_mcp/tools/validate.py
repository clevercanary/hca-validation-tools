"""MCP wrappers for hca_schema_validator validators."""

from pathlib import Path

import hca_schema_validator
from hca_anndata_tools._io import gate_h5ad_paths
from hca_anndata_tools.write import resolve_latest
from hca_schema_validator import HCACellAnnotationValidator, HCAValidator, ObjectKind


def validate_schema(path: str, object_kind: ObjectKind) -> dict:
    """Validate an .h5ad file against the HCA schema.

    Wraps :class:`hca_schema_validator.HCAValidator` and returns a
    structured verdict. Auto-resolves to the latest timestamped edit
    snapshot before validating.

    ``object_kind`` is required: say whether the tracker lists the file as a
    source dataset or an integrated object. It is never read off the path.
    The kind chooses the closing sentence of some gene_annotation_version
    warnings (#774), never which findings fire; the result reports it.

    Args:
        path: Path to an .h5ad file.
        object_kind: ``"source"`` or ``"integrated"``.

    Returns:
        Dict with ``filename``, ``object_kind``, ``validator_version`` (the
        hca-schema-validator release, which pins the rules that ran),
        ``is_valid``, ``error_count``, ``warning_count``, ``errors`` (list of
        str), and ``warnings`` (list of str, with feature-ID warnings ordered last).
        On failure, ``error`` is returned instead.
    """
    try:
        path = resolve_latest(path)
        if not Path(path).is_file():
            return {"error": f"File not found: {path}"}
        v = HCAValidator(object_kind=object_kind)
        try:
            v.validate_adata(path)
        except SystemExit:
            # Vendored cellxgene code exits on unrecoverable read failures.
            # Surface a generic error if no validator errors were captured.
            if not v.errors:
                return {"error": f"Validator could not read {Path(path).name}"}
        return {
            "filename": Path(path).name,
            "object_kind": v.object_kind,
            "validator_version": hca_schema_validator.__version__,
            "is_valid": v.is_valid,
            "error_count": len(v.errors),
            "warning_count": len(v.warnings),
            "errors": v.errors,
            "warnings": v.warnings,
        }
    except Exception as e:
        return {"error": str(e)}


@gate_h5ad_paths
def validate_cell_annotation(path: str) -> dict:
    """Validate an .h5ad file against the HCA Cell Annotation schema.

    Wraps :class:`hca_schema_validator.HCACellAnnotationValidator` —
    Phase 1 structural checks only (presence of at least one CAP
    annotation set under ``uns['cap_metadata']``, well-formed
    ``cellannotation_schema_version``, per-set metadata is a dict, required
    per-set ``--<suffix>`` obs columns are present). Marker-gene coverage (Phase 2, #363) and CL-term validity
    (Phase 3, #364) are not checked here; per-set required metadata
    fields (``description``, ``algorithm_name``, ...) are the upstream
    CAP-side validator's responsibility.

    Complements :func:`validate_schema` — together they cover what the
    dataset-validator service runs at upload time under the
    ``hcaSchema`` and ``hcaCellAnnotation`` keys. Auto-resolves to the
    latest timestamped edit snapshot before validating.

    Args:
        path: Path to an .h5ad file.

    Returns:
        Dict with ``filename``, ``validator_version`` (the hca-schema-validator
        release), ``is_valid``, ``error_count``, ``warning_count``, ``errors``
        (list of str), and ``warnings`` (list of str). On failure, including a
        file anndata cannot open, ``error`` is returned instead.
    """
    try:
        path = resolve_latest(path)
        if not Path(path).is_file():
            return {"error": f"File not found: {path}"}
        v = HCACellAnnotationValidator()
        is_valid = v.validate_adata(path)
        return {
            "filename": Path(path).name,
            "validator_version": hca_schema_validator.__version__,
            "is_valid": is_valid,
            "error_count": len(v.errors),
            "warning_count": len(v.warnings),
            "errors": v.errors,
            "warnings": v.warnings,
        }
    except Exception as e:
        return {"error": str(e)}
