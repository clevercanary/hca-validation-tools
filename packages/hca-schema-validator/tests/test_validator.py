"""Tests for HCA Validator."""

import tempfile
from collections import Counter
from pathlib import Path

import anndata
import numpy as np
import pandas as pd
import pytest
import yaml

from hca_schema_validator import (
    HCA_DERIVED_OBS_LABELS,
    HCAValidator,
    check_donor_consistency,
    check_gene_annotation_version,
    check_retired_feature_ids,
)
from hca_schema_validator.validator import (
    _CORRECTED_VALUES,
    _UNCORRECTED_VALUES,
    AMBIENT_COUNT_CORRECTION,
    DESOUPED_COUNTS_LAYER,
    DONOR_GRAIN_COLUMNS,
    _counted_enum_errors,
    _gene_id_events,
    _gene_release_intervals,
    _highest_gencode_release,
    _load_default_schema_def,
    _retired_findings,
    check_desouped_counts_storage,
    parse_annotation_version,
)

# Test fixtures directory
FIXTURES_DIR = Path(__file__).parent / "fixtures" / "h5ads"


def _validate_from_fixture(adata):
    """Write adata to a temp file and validate it, returning (is_valid, validator)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / "test.h5ad"
        adata.write_h5ad(str(tmp_path))
        validator = HCAValidator(object_kind="source")
        is_valid = validator.validate_adata(str(tmp_path))
        return is_valid, validator


def test_error_handling_before_reset(monkeypatch):
    """Test that exceptions before reset() don't cause AttributeError.

    Regression test for #210: self.errors was not initialized in __init__,
    so an exception raised before reset() in validate_adata caused
    AttributeError when the handler tried to append to self.errors.
    """
    from hca_schema_validator._vendored.cellxgene_schema import validate as validate_mod

    def fake_read_h5ad(path):
        raise RuntimeError("simulated read failure")

    monkeypatch.setattr(validate_mod, "read_h5ad", fake_read_h5ad)

    validator = HCAValidator(object_kind="source")
    is_valid = validator.validate_adata("dummy.h5ad")

    assert is_valid is False
    assert len(validator.errors) > 0
    assert any("simulated read failure" in e for e in validator.errors)


def test_import():
    """Test that HCAValidator can be imported."""
    assert HCAValidator is not None


def test_instantiate():
    """Test that HCAValidator can be instantiated."""
    validator = HCAValidator(object_kind="source")
    assert validator is not None
    assert hasattr(validator, "validate_adata")


def test_inheritance():
    """Test that HCAValidator inherits from Validator."""
    from hca_schema_validator._vendored.cellxgene_schema.validate import Validator

    validator = HCAValidator(object_kind="source")
    assert isinstance(validator, Validator)


def test_has_validation_methods():
    """Test that HCAValidator has expected validation methods."""
    validator = HCAValidator(object_kind="source")

    # Public methods
    assert hasattr(validator, "validate_adata")

    # Protected methods (can override later)
    assert hasattr(validator, "_deep_check")
    assert hasattr(validator, "_validate_feature_ids")
    assert hasattr(validator, "_set_schema_def")


# ---------------------------------------------------------------------------
# object_kind (#770): required, keyword-only, two values, carried and not acted on


@pytest.mark.parametrize(
    "kwargs", [{}, {"ignore_labels": True}, {"object_kind": None}], ids=["bare", "ignore_labels", "none"]
)
def test_object_kind_is_required_and_the_error_says_what_to_pass(kwargs):
    """Leaving object_kind out is an error naming both kinds, not a silent default."""
    with pytest.raises(TypeError) as excinfo:
        HCAValidator(**kwargs)
    message = str(excinfo.value)
    assert 'object_kind="source"' in message and "source dataset" in message
    assert 'object_kind="integrated"' in message and "integrated object" in message


def test_object_kind_is_keyword_only():
    """A second positional argument is not a way to pass the kind."""
    with pytest.raises(TypeError):
        HCAValidator(True, "source")  # type: ignore[misc]


@pytest.mark.parametrize("kind", ["source", "integrated"])
def test_object_kind_accepts_both_kinds_and_exposes_them(kind):
    validator = HCAValidator(object_kind=kind)
    assert validator.object_kind == kind


def test_object_kinds_constant_is_exactly_the_two():
    from hca_schema_validator import OBJECT_KINDS

    assert OBJECT_KINDS == ("source", "integrated")


@pytest.mark.parametrize("bad", ["unknown", "Source", "integrated-objects", "source-dataset", "", 1])
def test_object_kind_rejects_anything_else(bad):
    """No 'unknown', no case folding, no directory names: the two exact strings
    or an error that names the value given and what each of the two kinds means."""
    with pytest.raises(ValueError, match="object_kind must be") as exc_info:
        HCAValidator(object_kind=bad)
    message = str(exc_info.value)
    assert repr(bad) in message
    assert '"source"' in message and "source dataset" in message
    assert '"integrated"' in message and "integrated object" in message


def test_object_kind_is_read_only():
    validator = HCAValidator(object_kind="source")
    with pytest.raises(AttributeError):
        validator.object_kind = "integrated"  # type: ignore[misc]
    assert validator.object_kind == "source"


@pytest.mark.parametrize("fixture_name", ["example_valid.h5ad", "example_invalid_CL.h5ad"])
def test_object_kind_does_not_change_the_verdict(fixture_name):
    """Plumbing only (#770): the same file validated as either kind yields the
    same verdict, the same errors and the same warnings, in the same order."""
    test_file = FIXTURES_DIR / fixture_name
    if not test_file.exists():
        pytest.skip(f"Test fixture not found: {test_file}")

    as_source = HCAValidator(object_kind="source")
    as_integrated = HCAValidator(object_kind="integrated")
    source_valid = as_source.validate_adata(str(test_file))
    integrated_valid = as_integrated.validate_adata(str(test_file))

    assert source_valid == integrated_valid
    assert as_source.errors == as_integrated.errors
    assert as_source.warnings == as_integrated.warnings


def test_validate_valid_h5ad():
    """
    Test validation of a CELLxGENE v6+ h5ad file.

    This test verifies that HCA schema correctly rejects CELLxGENE v6+ files
    that have organism in uns instead of obs.
    """
    test_file = FIXTURES_DIR / "example_valid.h5ad"

    if not test_file.exists():
        pytest.skip(f"Test fixture not found: {test_file}")

    validator = HCAValidator(object_kind="source")
    is_valid = validator.validate_adata(str(test_file))

    # Should FAIL validation because CELLxGENE v6+ files have organism in uns,
    # but HCA schema requires it in obs
    assert is_valid is False
    assert len(validator.errors) > 0
    # Should have an error about missing organism_ontology_term_id in obs
    error_messages = " ".join(validator.errors)
    assert "organism_ontology_term_id" in error_messages.lower()


def test_validate_invalid_h5ad():
    """Test validation of an invalid h5ad file."""
    test_file = FIXTURES_DIR / "example_invalid_CL.h5ad"

    if not test_file.exists():
        pytest.skip(f"Test fixture not found: {test_file}")

    validator = HCAValidator(object_kind="source")
    is_valid = validator.validate_adata(str(test_file))

    # Should fail validation
    assert is_valid is False
    assert len(validator.errors) > 0


def test_organism_in_obs():
    """
    Test that HCA schema accepts organism_ontology_term_id in obs.

    This is the HCA requirement - organism fields should be in obs, not uns
    (reverting the CELLxGENE v6 change that moved them to uns).
    """
    from .fixtures.hca_fixtures import adata

    # Use TemporaryDirectory for automatic cleanup
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / "test.h5ad"
        adata.write_h5ad(str(tmp_path))

        validator = HCAValidator(object_kind="source")
        is_valid = validator.validate_adata(str(tmp_path))

        # HCA requirement: Should accept organism_ontology_term_id in obs
        assert is_valid is True, f"Validation failed with errors: {validator.errors}"

        # Should not have errors about organism being deprecated in obs
        for error in validator.errors:
            assert not ("organism" in error.lower() and "deprecated" in error.lower()), (
                "organism_ontology_term_id should not be deprecated in obs for HCA schema"
            )


def test_valid_adata_passes():
    """Test that the full valid adata fixture (with all new fields) passes validation."""
    from .fixtures.hca_fixtures import adata

    is_valid, validator = _validate_from_fixture(adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"
    # #837: is_primary_data is a CELLxGENE field with no HCA meaning; the fixture omits it and nothing asks for it.
    assert "is_primary_data" not in adata.obs.columns
    assert not [m for m in validator.errors + validator.warnings if "is_primary_data" in m]


def _cosmetic_check_messages(validator):
    """Filter validator messages to those about a derived obs label column (#377, #443).

    Matches on the column name rather than on message text, so a `warnings == []`
    or `errors == []` assertion stays honest if the check ever starts emitting a
    differently-worded message about a column it should be silent on. Every
    cosmetic-check message names its column as `obs['<col>']`; the curie validator's
    errors name the bare `<col>_ontology_term_id`, so they don't collide.
    """

    def about_a_label_column(message):
        return any(f"obs['{col}']" in message for col in HCA_DERIVED_OBS_LABELS)

    warnings = [w for w in validator.warnings if about_a_label_column(w)]
    errors = [e for e in validator.errors if about_a_label_column(e)]
    return warnings, errors


def test_cosmetic_check_silent_when_columns_absent():
    from .fixtures.hca_fixtures import adata

    _, validator = _validate_from_fixture(adata)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert errors == []


def test_cosmetic_check_silent_when_values_match():
    # A verified-canonical column is not worth reporting: populate_labels writes
    # these deliberately, and the row-level comparison below has already proven
    # the values right. Regression guard for #443.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "lung"  # canonical label for UBERON:0002048
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert errors == []


def test_cosmetic_check_error_on_mismatch():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "WRONG_LABEL"
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert any("'WRONG_LABEL'" in e and "UBERON:0002048" in e and "'lung'" in e for e in errors), errors


def test_cosmetic_check_aggregates_across_columns():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "WRONG_TISSUE"
    modified.obs["assay"] = "WRONG_ASSAY"
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert sum("'WRONG_TISSUE'" in e for e in errors) == 1
    assert sum("'WRONG_ASSAY'" in e for e in errors) == 1


def test_cosmetic_check_handles_optional_cell_type_with_source_present():
    # cell_type is the only optional column in HCA_DERIVED_OBS_LABELS — verify
    # it gets the same mismatch-error treatment as the required columns when
    # the source cell_type_ontology_term_id is present.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["cell_type"] = "WRONG_CELL_TYPE"
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert any("'WRONG_CELL_TYPE'" in e and "CL:0000066" in e and "'epithelial cell'" in e for e in errors), errors


def test_cosmetic_check_warns_when_source_column_absent():
    # The one unverifiable shape: labels with no term IDs to check them against.
    # cell_type_ontology_term_id is optional, so deleting the label column is a
    # real remediation and the warning offers it.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["cell_type"] = "PRODUCER_CELL_TYPE"
    del modified.obs["cell_type_ontology_term_id"]  # cell_type is optional, can be removed
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert len(warnings) == 1
    assert "obs['cell_type']" in warnings[0]
    assert "cell_type_ontology_term_id" in warnings[0]
    assert "Either add" in warnings[0] and "or delete" in warnings[0]
    assert errors == []  # no source → no row-level check


def test_cosmetic_check_missing_required_source_does_not_offer_delete():
    # tissue_ontology_term_id is required, so deleting obs['tissue'] would only
    # silence the warning while leaving the file missing a required column.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "lung"
    del modified.obs["tissue_ontology_term_id"]
    _, validator = _validate_from_fixture(modified)
    warnings, _ = _cosmetic_check_messages(validator)
    assert len(warnings) == 1
    assert "Add obs['tissue_ontology_term_id']" in warnings[0]
    assert "delete" not in warnings[0]


def test_cosmetic_check_silent_when_column_all_nan_and_source_absent():
    # An empty column carries no labels, so there is nothing to check against
    # the ontology and nothing to warn about.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["cell_type"] = np.nan
    del modified.obs["cell_type_ontology_term_id"]  # cell_type is optional, can be removed
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert errors == []


def test_cosmetic_check_error_on_value_with_nan_term_id():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["cell_type"] = pd.Series(["PRODUCER_LABEL", "PRODUCER_LABEL"], index=modified.obs.index)
    # Source column exists but one row has NaN.
    modified.obs["cell_type_ontology_term_id"] = modified.obs["cell_type_ontology_term_id"].astype(object)
    modified.obs.loc[modified.obs.index[0], "cell_type_ontology_term_id"] = np.nan
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert any(
        "have NaN in cell_type_ontology_term_id" in e and "1 rows labeled 'PRODUCER_LABEL'" in e for e in errors
    ), errors


def test_cosmetic_check_skips_unresolvable_term_ids():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "anything"
    modified.obs["tissue_ontology_term_id"] = modified.obs["tissue_ontology_term_id"].astype(object)
    modified.obs.loc[:, "tissue_ontology_term_id"] = "UBERON:9999999"  # nonexistent
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    # No mismatch error — unresolvable IDs are silently skipped here (the
    # curie validator surfaces the bad ID via its own pathway).
    assert errors == []


def test_cosmetic_check_sentinel_values_match():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["sex"] = "unknown"
    modified.obs["sex_ontology_term_id"] = "unknown"
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert errors == []


def test_cosmetic_check_sentinel_values_mismatch_errors():
    # Guards against a regression where sentinel term IDs ('unknown', 'na')
    # are silently treated as unresolvable. sex_ontology_term_id declares
    # its 'unknown' / 'na' exceptions only inside dependencies blocks, so
    # this exercises the union-with-dependencies path in
    # _collect_curie_exceptions.
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["sex"] = "PRODUCER_LABEL"
    modified.obs["sex_ontology_term_id"] = "unknown"
    _, validator = _validate_from_fixture(modified)
    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert any("sex_ontology_term_id" in e and "'PRODUCER_LABEL'" in e and "'unknown'" in e for e in errors), errors


def test_check_cosmetic_labels_loads_default_schema_when_omitted():
    # HCAValidator always passes schema_def, so the `schema_def=None` branch is
    # reached only by in-process callers importing the check on its own. That is
    # the supported way to run this rule outside the pipeline (#411), so pin it:
    # omitting schema_def must behave identically to passing the bundled one.
    #
    # The missing-source case is the only one whose output actually depends on
    # schema_def, so it is the only one that can tell a loaded schema from an
    # unloaded one. Label/ID errors don't consult it, and sentinels resolve
    # with or without the exception list. Here the remediation wording is read
    # from cell_type_ontology_term_id's requirement_level: the bundled schema
    # marks it non-required, so the warning offers "or delete"; with no schema
    # loaded the column looks required and the warning drops that option.
    from hca_schema_validator import check_cosmetic_labels
    from hca_schema_validator.validator import _load_default_schema_def

    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["cell_type"] = "some label"
    del modified.obs["cell_type_ontology_term_id"]

    defaulted = check_cosmetic_labels(modified)
    assert defaulted == check_cosmetic_labels(modified, _load_default_schema_def())

    warnings, errors = defaulted
    assert errors == []
    assert len(warnings) == 1
    assert "or delete obs['cell_type']" in warnings[0], warnings


def test_cosmetic_check_fires_with_ignore_labels_false():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["tissue"] = "WRONG"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / "test.h5ad"
        modified.write_h5ad(str(tmp_path))
        validator = HCAValidator(ignore_labels=False, object_kind="source")
        validator.validate_adata(str(tmp_path))

    warnings, errors = _cosmetic_check_messages(validator)
    assert warnings == []
    assert any("'WRONG'" in e for e in errors)


# ---------------------------------------------------------------------------
# Forbidden-column checks (#370): HCA must not collect self_reported_ethnicity
# (privacy). Both the *_ontology_term_id source column and the cosmetic label
# column are declared `requirement_level: forbidden` in the schema, and the
# validator errors if either appears in obs.
# ---------------------------------------------------------------------------


def _forbidden_errors(validator):
    return [e for e in validator.errors if "must not be present" in e and "self_reported_ethnicity" in e]


def test_forbidden_sre_columns_absent_passes():
    from .fixtures.hca_fixtures import adata

    _, validator = _validate_from_fixture(adata.copy())
    assert _forbidden_errors(validator) == []


def test_forbidden_sre_ontology_term_id_only_errors():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["self_reported_ethnicity_ontology_term_id"] = "HANCESTRO:0019"
    _, validator = _validate_from_fixture(modified)
    matches = _forbidden_errors(validator)
    assert len(matches) == 1, validator.errors
    assert "self_reported_ethnicity_ontology_term_id" in matches[0]
    assert "(privacy)" in matches[0]


def test_forbidden_sre_label_only_errors():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["self_reported_ethnicity"] = "Japanese"
    _, validator = _validate_from_fixture(modified)
    matches = _forbidden_errors(validator)
    assert len(matches) == 1, validator.errors
    # Must match the label column specifically, not the ontology-term-id one.
    assert "'self_reported_ethnicity'" in matches[0]
    assert "self_reported_ethnicity_ontology_term_id" not in matches[0]


def test_forbidden_sre_both_columns_double_error():
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.obs["self_reported_ethnicity_ontology_term_id"] = "HANCESTRO:0019"
    modified.obs["self_reported_ethnicity"] = "Japanese"
    _, validator = _validate_from_fixture(modified)
    matches = _forbidden_errors(validator)
    assert len(matches) == 2, validator.errors


def test_study_pi_missing():
    """Test that removing study_pi from uns produces an error."""
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    del modified.uns["study_pi"]
    is_valid, validator = _validate_from_fixture(modified)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "study_pi" in error_messages


def test_study_pi_empty_list():
    """Test that an empty study_pi list produces an error."""
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.uns["study_pi"] = []
    is_valid, validator = _validate_from_fixture(modified)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "study_pi" in error_messages


def test_study_pi_non_string_element():
    """Test that a non-string element in study_pi produces an error."""
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    modified.uns["study_pi"] = [123]
    is_valid, validator = _validate_from_fixture(modified)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "study_pi" in error_messages
    assert "string" in error_messages.lower()


def test_missing_required_obs_column():
    """Test that dropping a required new obs column produces an error."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs = obs.drop(columns=["sample_id"])
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "sample_id" in error_messages


def test_is_primary_data_is_an_unchecked_extra_column():
    """#837: a file that still carries is_primary_data passes, and its values are no longer type-checked."""
    from .fixtures.hca_fixtures import adata

    test_adata = adata.copy()
    test_adata.obs["is_primary_data"] = ["yes", "no"]
    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


@pytest.mark.parametrize("values", [[True, True], pd.Categorical(["no", "no"])])
def test_spatial_is_primary_data_rule_is_skipped(values):
    """#837: CELLxGENE's is_single=False rule must not fail, or crash on, a column HCA does not define."""
    from .fixtures.hca_fixtures import adata_spatial_is_single_false

    test_adata = adata_spatial_is_single_false.copy()
    test_adata.obs["is_primary_data"] = values
    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


def test_atac_fragment_checks_are_unreachable():
    """#837: the vendored ATAC check reads obs['is_primary_data'] unguarded, so HCA must never call it.

    Only the vendored cli.py imports atac_seq, and nothing outside _vendored imports either module.
    """
    import re
    from pathlib import Path

    imports_them = re.compile(r"^\s*(from|import)\s.*\b(atac_seq|cli)\b", re.MULTILINE)
    package_root = Path(__file__).parent.parent
    for path in (package_root / "src" / "hca_schema_validator").rglob("*.py"):
        if "_vendored" not in path.parts:
            assert not imports_them.search(path.read_text()), path
    pyproject = (package_root / "pyproject.toml").read_text()
    assert "[project.scripts]" not in pyproject and "console_scripts" not in pyproject


def test_enum_invalid_value():
    """Test that an invalid enum value for manner_of_death produces an error."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["manner_of_death"] = obs["manner_of_death"].cat.add_categories(["invalid_value"])
    obs["manner_of_death"] = "invalid_value"
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "manner_of_death" in error_messages


def test_manner_of_death_empty_string_allowed_for_prenatal():
    """Test that manner_of_death='' is allowed when development_stage is prenatal."""
    import anndata

    from .fixtures.hca_fixtures import X, good_obs, good_obsm, good_uns, good_var, non_raw_X

    obs = good_obs.copy()
    # good_obs already uses HsapDv:0000003 (Carnegie stage 01), which is prenatal
    obs["manner_of_death"] = obs["manner_of_death"].cat.add_categories([""])
    obs["manner_of_death"] = ""
    test_adata = anndata.AnnData(X=X.copy(), obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.X = non_raw_X
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


def test_manner_of_death_empty_string_allowed_for_postnatal():
    """Test that manner_of_death='' is allowed even when development_stage is postnatal."""
    import anndata

    from .fixtures.hca_fixtures import X, good_obs, good_obsm, good_uns, good_var, non_raw_X

    obs = good_obs.copy()
    # Change to a postnatal development stage (2-year-old stage)
    obs["development_stage_ontology_term_id"] = "HsapDv:0000096"
    obs["manner_of_death"] = obs["manner_of_death"].cat.add_categories([""])
    obs["manner_of_death"] = ""
    test_adata = anndata.AnnData(X=X.copy(), obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.X = non_raw_X
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


def test_manner_of_death_invalid_value_rejected():
    """Test that an invalid manner_of_death value is rejected."""
    import anndata

    from .fixtures.hca_fixtures import X, good_obs, good_obsm, good_uns, good_var, non_raw_X

    obs = good_obs.copy()
    obs["manner_of_death"] = obs["manner_of_death"].cat.add_categories(["banana"])
    obs["manner_of_death"] = "banana"
    test_adata = anndata.AnnData(X=X.copy(), obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.X = non_raw_X
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "manner_of_death" in error_messages


def test_pattern_invalid_cell_enrichment():
    """Test that an invalid cell_enrichment value not matching pattern produces an error."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["cell_enrichment"] = obs["cell_enrichment"].cat.add_categories(["INVALID"])
    obs["cell_enrichment"] = "INVALID"
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "cell_enrichment" in error_messages
    assert "not valid" in error_messages.lower()
    assert "cell ontology" in error_messages.lower()


@pytest.mark.parametrize("declared", ["v114", "v116", "GCF_000001405.40", "GCF_000001405.13"])
def test_pattern_admits_values_the_old_ceiling_rejected(declared):
    """The relaxed pattern accepts a release newer than the ceiling it replaced.

    Driven through HCAValidator rather than through check_gene_annotation_version,
    because the thing at risk is the schema pattern, not the check: the direct
    unit tests below would all still pass with the old hard-coded v75-v111 regex
    restored, so nothing would catch a revert. Ensembl had reached r116 while
    the pattern still refused anything above r111, which is the regression this
    pins (#710, #719). The accession arm is included for the same reason -- the
    old pattern enumerated a closed set of GRCh38 patch numbers.

    Asserts on errors only. Dating the fixture's genes may well warn about the
    declared release, which is the check doing its job and not a format error.
    """
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["gene_annotation_version"] = obs["gene_annotation_version"].cat.add_categories([declared])
    obs["gene_annotation_version"] = declared
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    _, validator = _validate_from_fixture(test_adata)
    offending = [e for e in validator.errors if "gene_annotation_version" in e]
    assert offending == [], f"{declared} was rejected as malformed: {offending}"


def test_pattern_invalid_gene_annotation_version():
    """A malformed gene_annotation_version is a pattern error.

    The pattern checks well-formedness only. It used to hard-code v75-v111, a
    range no schema specified and which had gone stale, so an out-of-range but
    well-formed value like 'v50' is now reported by check_gene_annotation_version
    against the Ensembl-derived table instead (#710, #719).
    """
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["gene_annotation_version"] = obs["gene_annotation_version"].cat.add_categories(["v50xyz"])
    obs["gene_annotation_version"] = "v50xyz"
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "gene_annotation_version" in error_messages
    assert "not valid" in error_messages.lower()
    assert "ensembl release" in error_messages.lower()


def test_pattern_valid_na_cell_enrichment():
    """Test that 'na' is a valid value for cell_enrichment (matches pattern)."""
    import anndata

    from .fixtures.hca_fixtures import X, good_obs, good_obsm, good_uns, good_var, non_raw_X

    obs = good_obs.copy()
    obs["cell_enrichment"] = obs["cell_enrichment"].cat.add_categories(["na"])
    obs["cell_enrichment"] = "na"
    test_adata = anndata.AnnData(X=X.copy(), obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.X = non_raw_X
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


def test_pattern_valid_multi_cell_enrichment():
    """Test that semicolon-separated cell_enrichment values are accepted."""
    import anndata

    from .fixtures.hca_fixtures import X, good_obs, good_obsm, good_uns, good_var, non_raw_X

    obs = good_obs.copy()
    obs["cell_enrichment"] = obs["cell_enrichment"].cat.add_categories(["CL:0000057+;CL:0000058-"])
    obs["cell_enrichment"] = "CL:0000057+;CL:0000058-"
    test_adata = anndata.AnnData(X=X.copy(), obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.X = non_raw_X
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is True, f"Validation failed with errors: {validator.errors}"


def test_pattern_rejects_cell_enrichment_with_trailing_garbage():
    """Test that cell_enrichment rejects a valid prefix with trailing characters."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["cell_enrichment"] = obs["cell_enrichment"].cat.add_categories(["CL:0000066+garbage"])
    obs["cell_enrichment"] = "CL:0000066+garbage"
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "cell_enrichment" in error_messages
    assert "not valid" in error_messages.lower()


def test_pattern_rejects_gene_annotation_version_with_trailing_garbage():
    """Test that gene_annotation_version rejects a valid prefix with trailing characters."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["gene_annotation_version"] = obs["gene_annotation_version"].cat.add_categories(["v101xyz"])
    obs["gene_annotation_version"] = "v101xyz"
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    is_valid, validator = _validate_from_fixture(test_adata)
    assert is_valid is False
    error_messages = " ".join(validator.errors)
    assert "gene_annotation_version" in error_messages
    assert "not valid" in error_messages.lower()


# ---------------------------------------------------------------------------
# Direct unit tests for _validate_list and _validate_column overrides
# ---------------------------------------------------------------------------


class TestValidateList:
    """Direct unit tests for HCAValidator._validate_list with element_type 'string'."""

    def _make_validator(self):
        validator = HCAValidator(object_kind="source")
        validator.errors = []
        return validator

    def test_valid_strings_no_errors(self):
        v = self._make_validator()
        v._validate_list("study_pi", ["Smith, Jane", "Doe, John"], "string")
        assert v.errors == []

    def test_non_string_element_produces_error(self):
        v = self._make_validator()
        v._validate_list("study_pi", [123], "string")
        assert len(v.errors) == 1
        assert "123" in v.errors[0]
        assert "string" in v.errors[0].lower()

    def test_empty_string_element_produces_error(self):
        v = self._make_validator()
        v._validate_list("study_pi", [""], "string")
        assert len(v.errors) == 1
        assert "empty" in v.errors[0].lower() or "whitespace" in v.errors[0].lower()

    def test_whitespace_only_element_produces_error(self):
        v = self._make_validator()
        v._validate_list("study_pi", ["   "], "string")
        assert len(v.errors) == 1
        assert "whitespace" in v.errors[0].lower()

    def test_multiple_bad_elements_produce_multiple_errors(self):
        v = self._make_validator()
        v._validate_list("study_pi", [42, "", "  "], "string")
        assert len(v.errors) == 3

    def test_non_string_element_type_ignored(self):
        """element_type values other than 'string' should not trigger string checks."""
        v = self._make_validator()
        # Use an unknown element_type that won't trigger the base class adata access
        v._validate_list("some_list", [123], "other_type")
        string_errors = [e for e in v.errors if "must be a string" in e]
        assert string_errors == []


class TestValidateColumn:
    """Direct unit tests for HCAValidator._validate_column with pattern support."""

    def _make_validator(self):
        validator = HCAValidator(object_kind="source")
        validator.errors = []
        return validator

    def test_matching_values_no_errors(self):
        v = self._make_validator()
        col = pd.Series(["abc", "abc"], dtype="category")
        v._validate_column(col, "test_col", "obs", {"pattern": "^abc$"})
        assert v.errors == []

    def test_non_matching_value_produces_error(self):
        v = self._make_validator()
        col = pd.Series(["xyz", "xyz"], dtype="category")
        v._validate_column(col, "test_col", "obs", {"pattern": "^abc$"})
        pattern_errors = [e for e in v.errors if "pattern" in e.lower()]
        assert len(pattern_errors) == 1
        assert "test_col" in pattern_errors[0]
        assert "xyz" in pattern_errors[0]

    def test_nan_values_skipped(self):
        v = self._make_validator()
        col = pd.Series([np.nan, "abc"], dtype="object")
        v._validate_column(col, "test_col", "obs", {"pattern": "^abc$"})
        pattern_errors = [e for e in v.errors if "pattern" in e.lower()]
        assert pattern_errors == []

    def test_column_def_without_pattern_no_pattern_errors(self):
        """A column_def with no 'pattern' key should not trigger pattern checks."""
        v = self._make_validator()
        col = pd.Series(["anything", "anything"], dtype="category")
        v._validate_column(col, "test_col", "obs", {"type": "categorical"})
        pattern_errors = [e for e in v.errors if "pattern" in e.lower()]
        assert pattern_errors == []

    def test_nan_in_library_id_is_error(self):
        """library_id is required: NaN produces an error."""
        import anndata
        import numpy
        from scipy import sparse

        from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

        obs = good_obs.copy()
        obs["library_id"] = obs["library_id"].astype(object)
        obs.loc["X", "library_id"] = numpy.nan

        X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
        test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
        test_adata.raw = test_adata.copy()
        test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

        is_valid, validator = _validate_from_fixture(test_adata)
        assert is_valid is False
        error_messages = " ".join(validator.errors)
        assert "library_id" in error_messages, "NaN in required library_id should be an error"

    def test_missing_library_id_is_error(self):
        """Missing required library_id column produces an error."""
        import anndata
        import numpy
        from scipy import sparse

        from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

        obs = good_obs.copy()
        obs.drop(columns=["library_id"], inplace=True)

        X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
        test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
        test_adata.raw = test_adata.copy()
        test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

        _, validator = _validate_from_fixture(test_adata)
        error_messages = " ".join(validator.errors)
        assert "library_id" in error_messages, "Missing required library_id should be an error"

    def test_blocklist_value_is_error(self):
        """Blocklisted placeholder values in strongly_recommended columns produce errors."""
        import anndata
        import numpy
        from scipy import sparse

        from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

        obs = good_obs.copy()
        obs["library_preparation_batch"] = obs["library_preparation_batch"].astype(object)
        obs["library_preparation_batch"] = "unknown"

        X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
        test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
        test_adata.raw = test_adata.copy()
        test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

        _, validator = _validate_from_fixture(test_adata)
        error_messages = " ".join(validator.errors)
        assert "library_preparation_batch" in error_messages
        assert "placeholder" in error_messages.lower()

    def test_separator_in_strongly_recommended_is_error(self):
        """Values with list separators (comma, semicolon, pipe) are rejected."""
        import anndata
        import numpy
        from scipy import sparse

        from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

        obs = good_obs.copy()
        obs["library_preparation_batch"] = obs["library_preparation_batch"].astype(object)
        obs["library_preparation_batch"] = "batch1,batch2"

        X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
        test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
        test_adata.raw = test_adata.copy()
        test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

        _, validator = _validate_from_fixture(test_adata)
        error_messages = " ".join(validator.errors)
        assert "library_preparation_batch" in error_messages
        assert "separator" in error_messages.lower()

    def test_mixed_valid_and_invalid_values(self):
        v = self._make_validator()
        col = pd.Series(["abc", "xyz", "abc"], dtype="category")
        v._validate_column(col, "test_col", "obs", {"pattern": "^abc$"})
        pattern_errors = [e for e in v.errors if "pattern" in e.lower()]
        assert len(pattern_errors) == 1
        assert "xyz" in pattern_errors[0]


def test_feature_id_warnings_come_last():
    """validate_adata moves the per-identifier pile below everything else.

    Run through validate_adata rather than by partitioning a hand-written list:
    an earlier version of this test copied the sorting into its own body and
    asserted that its copy worked, so deleting the reorder from the validator
    left it green. The ordering is what puts the retired-identifier summary and
    its legend above the pile they explain, and nothing else checks it.
    """
    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    var = good_var.copy()
    index = list(var.index)
    # One retired identifier, whose own warning is dropped in favour of its
    # Details row, and one transgene, whose warning nothing classifies and so
    # stays as the pile this test is about.
    index[0] = _RENAMED
    index[1] = "GFP"
    var.index = pd.Index(index, name=var.index.name)
    test_adata = anndata.AnnData(
        X=np.zeros((len(good_obs), len(var)), dtype=np.float32),
        obs=good_obs.copy(),
        uns=good_uns.copy(),
        obsm=good_obsm.copy(),
        var=var,
    )
    _, validator = _validate_from_fixture(test_adata)

    pile = [i for i, w in enumerate(validator.warnings) if "Feature ID '" in w]
    other = [i for i, w in enumerate(validator.warnings) if "Feature ID '" not in w]
    assert pile, validator.warnings
    assert other, validator.warnings
    # the retired identifier's own line is gone -- its Details row replaces it
    assert not any(_RENAMED in validator.warnings[i] for i in pile), validator.warnings
    assert any("'GFP'" in validator.warnings[i] for i in pile), validator.warnings
    # every per-identifier warning sits after every other warning ...
    assert min(pile) > max(other), validator.warnings
    # ... and the summary that introduces them sits above the pile, not in it
    summary = next(i for i, w in enumerate(validator.warnings) if "not in GENCODE v48" in w and "Feature ID '" not in w)
    assert summary < min(pile), validator.warnings


def test_missing_optional_column_is_silent():
    """Missing optional column (cell_type_ontology_term_id) produces no warning or error."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs.drop(columns=["cell_type_ontology_term_id"], inplace=True)

    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    _, validator = _validate_from_fixture(test_adata)
    all_messages = " ".join(validator.warnings + validator.errors)
    assert "cell_type_ontology_term_id" not in all_messages


def test_present_optional_column_with_invalid_value_is_error():
    """Optional column present with invalid value still produces an error."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    obs["cell_type_ontology_term_id"] = pd.Categorical(["INVALID:9999"] * len(obs))

    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    _, validator = _validate_from_fixture(test_adata)
    error_messages = " ".join(validator.errors)
    assert "cell_type_ontology_term_id" in error_messages


def test_optional_column_emits_warning_message():
    """Optional column with warning_message in schema emits it when column is present."""
    import anndata
    import numpy
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    obs = good_obs.copy()
    X = sparse.csr_matrix((obs.shape[0], good_var.shape[0]), dtype=numpy.float32)
    test_adata = anndata.AnnData(X=X, obs=obs, uns=good_uns.copy(), obsm=good_obsm.copy(), var=good_var.copy())
    test_adata.raw = test_adata.copy()
    test_adata.raw.var.drop("feature_is_filtered", axis=1, inplace=True)

    from hca_schema_validator.validator import HCAValidator

    v = HCAValidator(object_kind="source")
    v.reset()
    v.adata = test_adata
    v._set_schema_def()

    # Inject warning_message into the optional column before validation
    col_def = v.schema_def["components"]["obs"]["columns"]["cell_type_ontology_term_id"]
    col_def["warning_message"] = "Test warning for optional column"
    try:
        v._validate_dataframe("obs")
    finally:
        col_def.pop("warning_message", None)

    warning_messages = " ".join(v.warnings)
    assert "Test warning for optional column" in warning_messages


def test_raw_validation_runs_despite_unrelated_errors():
    """Raw validation should run even when unrelated HCA fields are missing.

    Regression test for #243: the base class skips raw validation if any
    errors exist, but our override retries it when assay_ontology_term_id
    is present.
    """
    from .fixtures.hca_fixtures import adata

    # Remove an HCA-specific field to create an unrelated error
    modified = adata.copy()
    del modified.uns["study_pi"]

    is_valid, validator = _validate_from_fixture(modified)
    assert is_valid is False

    # The "raw layer was not performed" warning should be absent
    raw_skip_warnings = [w for w in validator.warnings if "Validation of raw layer was not performed" in w]
    assert len(raw_skip_warnings) == 0, (
        f"Raw validation was skipped despite assay_ontology_term_id being present. Warnings: {validator.warnings}"
    )


# The checks _deep_check runs after the base pass. A crash anywhere before them
# is caught by validate_adata and silently skips them all (#754). Read from the
# class, not listed, so a check added later is covered without editing this.
_FOLLOW_ON_CHECKS = tuple(name for name in vars(HCAValidator) if name.startswith("_check_"))


def _record_follow_on_checks(monkeypatch):
    ran = []
    for name in _FOLLOW_ON_CHECKS:
        original = getattr(HCAValidator, name)

        def wrapper(self, _name=name, _original=original):
            ran.append(_name)
            return _original(self)

        monkeypatch.setattr(HCAValidator, name, wrapper)
    return ran


@pytest.mark.parametrize(
    "empty_columns",
    [
        ("assay_ontology_term_id",),
        ("organism_ontology_term_id",),
        ("assay_ontology_term_id", "organism_ontology_term_id"),
    ],
)
def test_empty_assay_or_organism_does_not_cut_the_run_short(monkeypatch, empty_columns):
    """An empty value in the first cell's assay or organism is reported, not crashed on.

    Regression test for #754: on kidney, NaN assay values reached the ontology
    parser in the raw re-run, and a NaN first-cell organism became the string
    "nan" in _validate_feature_ids. Either one ended the run with "Unexpected
    validation error" and skipped every check after it, including the raw-layer
    check that should have caught a normalized raw.X.
    """
    from .fixtures.hca_fixtures import adata_no_raw_values

    modified = adata_no_raw_values.copy()
    for col in empty_columns:
        modified.obs[col] = [np.nan, *modified.obs[col].iloc[1:]]
    ran = _record_follow_on_checks(monkeypatch)

    _, validator = _validate_from_fixture(modified)

    assert not [e for e in validator.errors if "Unexpected validation error" in e], validator.errors
    for col in empty_columns:
        assert f"ERROR: Column '{col}' in dataframe 'obs' must not contain NaN values." in validator.errors
    assert "ERROR: Raw data may be missing: data in 'raw.X' does not meet schema requirements." in validator.errors
    assert _FOLLOW_ON_CHECKS
    assert set(ran) == set(_FOLLOW_ON_CHECKS)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["NCBITaxon:9606", "NCBITaxon:10090"], "NCBITaxon:9606"),
        ([np.nan, "NCBITaxon:9606"], "NCBITaxon:9606"),
        ([np.nan, np.nan], None),
        (["", "NCBITaxon:9606"], "NCBITaxon:9606"),
        (["   ", "NCBITaxon:9606"], "NCBITaxon:9606"),
        (["nan", "NCBITaxon:9606"], "NCBITaxon:9606"),
        (["human", "NCBITaxon:9606"], "NCBITaxon:9606"),
        (["EFO:0009899", "NCBITaxon:9606"], "NCBITaxon:9606"),  # a real term, but not an organism
        (["nan", "human"], None),
    ],
)
def test_organism_from_obs_is_the_first_valid_term_id(values, expected):
    """Values the ontology parser can't query are skipped, never handed to it (#754)."""
    validator = HCAValidator(object_kind="source")
    validator.adata = _obs_only_adata(organism_ontology_term_id=values)
    assert validator._get_organism_from_obs() == expected


def test_organism_from_obs_without_the_column_or_rows():
    validator = HCAValidator(object_kind="source")
    validator.adata = anndata.AnnData(obs=pd.DataFrame(index=["a"]))
    assert validator._get_organism_from_obs() is None
    validator.adata = _obs_only_adata(organism_ontology_term_id=[])
    assert validator._get_organism_from_obs() is None


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([np.nan, "EFO:0007045"], True),  # ATAC-seq beside an empty value
        ([np.nan, "EFO:0009899"], False),  # 10x 3' v2 is not under ATAC-seq
        ([np.nan, np.nan], False),
    ],
)
def test_are_descendants_of_skips_empty_values(values, expected):
    """The raw re-run hands assay values to the ontology parser; NaN is not one (#754)."""
    validator = HCAValidator(object_kind="source")
    validator.adata = _obs_only_adata(assay_ontology_term_id=values)
    assert validator._are_descendants_of("obs", "assay_ontology_term_id", "EFO", ["EFO:0007045"]) is expected


def test_non_schema_obs_column_with_unused_categories_is_skipped():
    """Non-schema obs columns are excluded from the vendored per-column sanity
    loop. A curator-extra column with many unused Categorical levels would
    otherwise generate one warning per unused level (#400).
    """
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    # Curator-added column carrying unused Categorical levels. If the gating
    # is not in effect the vendored loop emits one "zero observations"
    # warning per unused category; with #400 the column is skipped entirely.
    modified.obs["barcode"] = pd.Categorical(
        ["AAAA"] * modified.n_obs,
        categories=["AAAA"] + [f"UNUSED_{i}" for i in range(100)],
    )

    _, validator = _validate_from_fixture(modified)

    barcode_messages = [m for m in (validator.warnings + validator.errors) if "barcode" in m]
    assert barcode_messages == [], (
        f"Expected no validator messages about non-schema 'barcode' column; got: {barcode_messages}"
    )


def test_schema_obs_column_with_unused_categories_still_warns():
    """Schema-defined obs columns are still subject to the vendored per-column
    sanity loop. Regression check that #400 didn't accidentally suppress
    warnings on legitimate schema columns.
    """
    from .fixtures.hca_fixtures import adata

    modified = adata.copy()
    # sample_id is a schema-defined obs column. Replace it with a Categorical
    # carrying a real value plus several unused levels.
    real_values = list(modified.obs["sample_id"])
    modified.obs["sample_id"] = pd.Categorical(
        real_values,
        categories=list(set(real_values)) + [f"UNUSED_SAMPLE_{i}" for i in range(3)],
    )

    _, validator = _validate_from_fixture(modified)

    sample_id_zero_obs = [w for w in validator.warnings if "sample_id" in w and "zero observations" in w]
    assert len(sample_id_zero_obs) >= 1, (
        f"Expected at least one zero-observation warning for schema column 'sample_id'; "
        f"got warnings: {validator.warnings}"
    )


class TestCLOntologyOverlay:
    """Tests that the CL ontology overlay includes newer salivary gland cell types."""

    def test_new_salivary_gland_cl_terms_are_valid(self):
        """CL terms added in Aug 2025 (post v2025-07-30) should be recognized."""
        from hca_schema_validator._vendored.cellxgene_schema.ontology_parser import ONTOLOGY_PARSER

        new_terms = {
            "CL:4052065": "serous acinar cell of salivary gland",
            "CL:4052066": "mucous acinar cell of salivary gland",
            "CL:4052067": "seromucous acinar cell of salivary gland",
            "CL:4052069": "excretory duct cell of salivary gland",
        }
        for term_id, expected_label in new_terms.items():
            assert ONTOLOGY_PARSER.is_valid_term_id(term_id), f"{term_id} should be valid"
            assert ONTOLOGY_PARSER.get_term_label(term_id) == expected_label

    def test_existing_cl_terms_still_valid(self):
        """Ensure the overlay doesn't break existing CL terms."""
        from hca_schema_validator._vendored.cellxgene_schema.ontology_parser import ONTOLOGY_PARSER

        assert ONTOLOGY_PARSER.is_valid_term_id("CL:0000000")
        assert ONTOLOGY_PARSER.get_term_label("CL:0000000") == "cell"
        assert ONTOLOGY_PARSER.is_valid_term_id("CL:0000540")
        assert ONTOLOGY_PARSER.get_term_label("CL:0000540") == "neuron"

    def test_non_cl_ontologies_still_work(self):
        """Non-CL ontologies should continue using bundled package data."""
        from hca_schema_validator._vendored.cellxgene_schema.ontology_parser import ONTOLOGY_PARSER

        assert ONTOLOGY_PARSER.is_valid_term_id("EFO:0010961")
        assert ONTOLOGY_PARSER.is_valid_term_id("UBERON:0000955")


# --- #524: X must hold a normalization of raw.X ------------------------------
#
# The gap these close: the vendored validator checks that raw.X *is* raw
# (`_has_valid_raw`) and that the two matrices agree on shape and indices
# (`_validate_x_raw_x_dimensions`), but never that X differs from raw.X or is
# derived from it. All seven breast-v1 source datasets ship X byte-identical to
# raw.X and validated clean before this.


def _raw_counts():
    """The fixture's raw count matrix, as a concrete sparse matrix."""
    from .fixtures.hca_fixtures import X

    return X.compute()


def _normalize_counts(counts, target_sum=1e4):
    from .fixtures.hca_fixtures import normalize_counts

    return normalize_counts(counts, target_sum)


def _declaring(values):
    """The fixture's two-cell obs, holding ``values`` in ambient_count_correction. None for no ``values``."""
    from .fixtures.hca_fixtures import good_obs

    if values is None:
        return None
    obs = good_obs.copy()
    obs[AMBIENT_COUNT_CORRECTION] = pd.Categorical(values)
    return obs


def _make_adata(x, raw_x, layers=None, declared=None):
    from .fixtures.hca_fixtures import make_adata

    return make_adata(x, raw_x, obs=_declaring(declared), layers=layers)


# The fixture h5ad is 2x7. That reaches every branch of the verdict, but a row of
# seven genes sits under the _SCALE_MIN_GENES floor and gives no scale, so the
# tests that need a verdict *through the validator* use this 2x40 matrix. The
# shared 2x7 fixture is left alone; everything else about the object is the same.
_WIDE_GENES = 40


def _wide_var():
    """`feature_is_filtered` over 40 human protein-coding genes from the vendored gene table."""
    from hca_schema_validator._vendored.cellxgene_schema.gencode import SupportedOrganisms, get_gene_checker

    table = get_gene_checker(SupportedOrganisms.HOMO_SAPIENS).gene_dict
    ids = [gene for gene, (_, _, kind) in table.items() if kind == "protein_coding"][:_WIDE_GENES]
    return pd.DataFrame({"feature_is_filtered": [False] * len(ids)}, index=ids)


def _wide_counts():
    """2x40 counts with the 2x7 fixture's point of disagreement: cell 1, gene 3 holds 4."""
    from scipy import sparse

    counts = np.random.default_rng(570).integers(1, 6, size=(2, _WIDE_GENES)).astype(np.float32)
    counts[:, 0] = 1  # a single-count gene pins the scale (``_row_scale``)
    counts[1, 3] = 4  # what ``_desouped`` alters, as in the 2x7 fixture
    return sparse.csr_matrix(counts)


def _make_wide_adata(x, raw_x, layers=None, declared=None):
    from .fixtures.hca_fixtures import make_adata

    return make_adata(x, raw_x, obs=_declaring(declared), var=_wide_var(), layers=layers)


def _x_normalization_errors(validator):
    """Validator errors raised by the X/source-matrix checks.

    Matched on the message *subject* — every message leads with either "X" or
    the layer it is about — rather than on interior wording, so rewording a
    message cannot silently turn an `== []` assertion into a vacuous pass.
    Keying on "raw.X" would not work: the magnitude check never mentions raw.X,
    since it is a statement about X alone.

    The vendored errors that discuss both matrices lead with their own subjects
    ("Number of genes in X ...", "Cells in X and raw.X ..."), so they do not
    collide.
    """
    subjects = ("X ", f"layers['{DESOUPED_COUNTS_LAYER}'] ")
    return [e for e in validator.errors if e.removeprefix("ERROR: ").startswith(subjects)]


def _assert_only_x_error(is_valid, validator, fragment):
    """The X checks produced exactly one error, and it is the expected one.

    The `len(errors) == 1` half is the part that proves short-circuiting works —
    each check returns rather than accumulating — so it is asserted through one
    helper rather than restated at every call site, where a new test could copy
    the substring check alone and quietly drop the guarantee.
    """
    assert is_valid is False
    errors = _x_normalization_errors(validator)
    assert len(errors) == 1, errors
    assert fragment in errors[0]


def _log2_cpm(counts):
    """log2(CPM+1) — a real normalization this contract does not accept.

    The log base was never 'e', so undoing log1p recovers values off the integer
    grid. Shared by the two tests that pin the NOT_COUNTS verdict, so they cannot
    disagree about what the rejected transform is.
    """
    dense = np.asarray(counts, dtype=np.float64)
    row_sums = dense.sum(axis=1, keepdims=True)
    row_sums[row_sums == 0] = 1.0
    return np.log2(dense / row_sums * 1e4 + 1.0).astype(np.float32)


def _desouped(counts, gene, value):
    """The fixture's counts with one gene in the second cell set to `value`.

    Below the raw count it stands in for ambient RNA removal; above it, for a
    layer that cannot be a desouped version of raw.X at all. Only the second
    cell is touched because the first carries a zero in the fixture, and a gene
    absent from X is outside every comparison here.
    """
    from scipy import sparse

    altered = counts.toarray().astype(np.float32)
    altered[1, gene] = value
    return sparse.csr_matrix(altered)


def test_x_identical_to_raw_x_errors():
    """The breast-v1 case: normalization never ran, so X *is* the count matrix.

    Reported on its own rather than left to the profile check, which would also
    fire but describe the symptom instead of the cause.

    An error since #562 removed the spec sentence that made X == raw.X a
    documented state ("if no normalized matrix is provided, adata.X = the raw
    matrix", with raw.X required regardless). CELLxGENE has no such state, which
    is why its `_has_valid_raw` walks straight past these files.
    """
    counts = _raw_counts()
    is_valid, validator = _validate_from_fixture(_make_adata(counts.copy(), counts))

    _assert_only_x_error(is_valid, validator, "identical to raw.X")


def test_x_holding_raw_counts_errors_before_expm1_overflows():
    """Raw counts in X that are *not* byte-identical to raw.X.

    Scaled counts stay integral and far above the log1p ceiling. This is the
    guard that keeps expm1 from overflowing float64 on real count magnitudes —
    without it the profile check returns inf and blames the wrong thing.
    """
    from scipy import sparse

    counts = _raw_counts()
    inflated = (counts.toarray() * 100.0).astype("float32")
    is_valid, validator = _validate_from_fixture(_make_adata(sparse.csr_matrix(inflated), counts))

    _assert_only_x_error(is_valid, validator, "too large to be log1p output")


def test_x_normalized_from_a_matrix_holding_more_counts_errors():
    """X is plausibly normalized — fractional, correctly scaled, right shape —
    and its implied counts are whole numbers, but one of them exceeds raw.X.

    That single entry settles it without any appeal to tolerances: filtering, QC
    and ambient RNA removal all take counts away, and nothing puts them back, so
    a matrix holding *more* than raw.X cannot have been derived from it.
    """
    counts = _wide_counts()
    inflated = _desouped(counts, gene=3, value=9)  # raw holds 4 there
    is_valid, validator = _validate_from_fixture(_make_wide_adata(_normalize_counts(inflated.toarray()), counts))

    _assert_only_x_error(is_valid, validator, "normalized from a different matrix than raw.X")


def test_x_normalized_from_desouped_counts_without_the_layer_errors():
    """The eye case: ambient RNA removal ran and its output was discarded.

    The implied counts are whole numbers that sit at or below raw.X and never
    above it — counts were removed between the two. Those removed counts cannot
    be recomputed, so the file is unverifiable until the layer is retained.
    """
    counts = _wide_counts()
    desouped = _desouped(counts, gene=3, value=3)  # raw holds 4 there
    is_valid, validator = _validate_from_fixture(_make_wide_adata(_normalize_counts(desouped.toarray()), counts))

    _assert_only_x_error(is_valid, validator, f"layers['{DESOUPED_COUNTS_LAYER}'] is missing")


def test_x_from_a_non_count_transform_errors():
    """log2(CPM+1) — a real normalization, of a real count matrix, that this
    contract does not accept.

    Undoing log1p and the per-cell scaling recovers values that are not whole
    numbers, because the log base was never 'e'. Distinguished from the two
    verdicts above precisely so the message does not accuse the file of coming
    from the wrong matrix when the transform is what differs.
    """
    from scipy import sparse

    counts = _wide_counts()
    is_valid, validator = _validate_from_fixture(
        _make_wide_adata(sparse.csr_matrix(_log2_cpm(counts.toarray())), counts),
    )

    _assert_only_x_error(is_valid, validator, "not a normalization of any count matrix")


def test_x_normalization_accepts_any_target_sum():
    """The positive control, and the guard against over-firing.

    `scanpy.pp.normalize_total` defaults to `target_sum=None`, which scales to
    the median of per-cell totals rather than 1e4. The check compares per-cell
    *profiles*, so the target cancels — a check written against an assumed 1e4
    would reject every file that took the default."""
    counts = _raw_counts()
    for target_sum in (1e4, 1e6, 42.0):
        _, validator = _validate_from_fixture(_make_adata(_normalize_counts(counts.toarray(), target_sum), counts))
        assert _x_normalization_errors(validator) == [], f"target_sum={target_sum}"


def test_x_normalization_silent_without_raw_x():
    """With no raw.X there is nothing to compare against, and the vendored
    `_validate_raw` already reports that case. A second message here would be
    noise, so all three checks stay silent."""
    import anndata

    from .fixtures.hca_fixtures import good_obs, good_obsm, good_uns, good_var

    counts = _raw_counts()
    adata = anndata.AnnData(X=counts.copy(), obs=good_obs, uns=good_uns, obsm=good_obsm, var=good_var)
    _, validator = _validate_from_fixture(adata)
    assert _x_normalization_errors(validator) == []


def test_scan_x_against_raw_reduces_every_block_in_either_grid():
    """Unit-level, because the fixture h5ad is a single 2x7 block and so
    exercises no multi-chunk path at all.

    Dask reassembles the per-block ``(1, 3)`` results along the *grid* axes: a
    row-chunked grid ``(k, 1)`` gives ``(k, 3)``, but a column-chunked grid
    ``(1, m)`` gives ``(1, 3m)``. Reading that as rows would report block 0's
    verdict for the whole matrix — claiming "identical" off one block and a
    maximum blind to every column past the first chunk. Column-chunked grids
    are reachable: ``read_backed`` chunks a CSC matrix as ``(n_obs, chunk_size)``.
    """
    import dask.array as da
    from scipy import sparse

    from hca_schema_validator.validator import _scan_x_against_raw

    base = np.arange(60, dtype=np.float32).reshape(4, 15)
    differs_late = base.copy()
    differs_late[0, 14] = 999.0  # only in the final column chunk

    x = sparse.csr_matrix(differs_late)
    raw = sparse.csr_matrix(base)

    for chunks in ((4, 5), (2, 15)):  # column-chunked grid (1, 3), then row-chunked (2, 1)
        dask_x = da.from_array(x, chunks=chunks)
        dask_raw = da.from_array(raw, chunks=chunks)

        assert _scan_x_against_raw(dask_x, dask_raw) == (False, 999.0, False), chunks
        # And the same matrix against itself still reads as identical.
        assert _scan_x_against_raw(dask_x, da.from_array(x, chunks=chunks)) == (True, 999.0, False), chunks


def test_x_with_no_positive_values_errors():
    """An emptied X. Nothing else catches this.

    The vendored validator emits only a warning, and a misleading one — it
    frames all-zero columns as a `feature_is_filtered` problem rather than an
    empty matrix — so before this the file validated `is_valid is True`. The
    profile check cannot see it either: every row divides out as unusable and
    returns no verdict.
    """
    from scipy import sparse

    counts = _raw_counts()
    zeros = sparse.csr_matrix(np.zeros(counts.shape, dtype=np.float32))
    is_valid, validator = _validate_from_fixture(_make_adata(zeros, counts))

    _assert_only_x_error(is_valid, validator, "no positive values")


def test_x_log_transformed_without_normalize_total_errors():
    """`log1p(raw.X)` with the `normalize_total` step skipped.

    The profile identity holds *exactly* here — expm1 inverts log1p and the
    profile is scale-free — so this passes every other check. What separates it
    is the recovered per-cell total: constant after normalize_total, equal to
    each cell's own depth without it.
    """
    from scipy import sparse

    counts = _raw_counts()
    log_only = sparse.csr_matrix(np.log1p(counts.toarray()).astype(np.float32))
    is_valid, validator = _validate_from_fixture(_make_adata(log_only, counts))

    _assert_only_x_error(is_valid, validator, "never total-normalized")


def test_x_with_non_finite_values_errors():
    """NaN in X, on rows that are otherwise correctly normalized.

    Nothing caught this before: the vendored validator says nothing about
    non-finite X, and the profile check *skips* any row whose expanded total is
    non-finite — so the file was judged on its remaining rows and reported
    clean. That is worse than a miss: success claimed over a matrix that was
    never fully evaluated. Verified as `is_valid is True` before this check.
    """
    from scipy import sparse

    counts = _raw_counts()
    partial = _normalize_counts(counts.toarray()).toarray()
    partial[0, 0] = np.nan  # a single bad entry in an otherwise valid matrix
    is_valid, validator = _validate_from_fixture(_make_adata(sparse.csr_matrix(partial), counts))

    _assert_only_x_error(is_valid, validator, "NaN or infinite")


def test_x_normalization_allows_genes_zeroed_in_x():
    """`feature_is_filtered` means "zero in X, present in raw.X" — a state the
    vendored validator actively tells curators to create.

    Comparing full rows made every such gene read as a total mismatch
    (deviation/scale == 1.0), so following the existing remediation produced a
    hard error from this check. The comparison is restricted to the genes X
    carries, which is exact rather than lenient: normalize_total scaled the row
    by a constant, so both the target and the full total cancel from a profile
    taken over any subset.
    """
    from scipy import sparse

    counts = _raw_counts()
    normalized = _normalize_counts(counts.toarray()).toarray()
    normalized[:, 1] = 0.0  # one gene filtered out of X

    _, validator = _validate_from_fixture(_make_adata(sparse.csr_matrix(normalized), counts))
    assert _x_normalization_errors(validator) == []


def test_non_finite_raw_x_does_not_disable_the_profile_check():
    """One NaN in raw.X used to silence the check for the whole file.

    A NaN raw total passes a `<= 0` test, so that row's deviation became NaN;
    `max` keeps NaN once it appears, and `nan > tolerance` is False, so no error
    was raised however badly the other rows disagreed. Rows with non-finite raw
    values are skipped instead. Nothing upstream catches this either — the
    vendored `_matrix_has_invalid_nonzero_values` tests `(data % 1 > 0) | (data < 0)`,
    both False for NaN.
    """
    from scipy import sparse

    counts = _raw_counts()
    wrong_source = _normalize_counts(counts.toarray() + 3.0)  # normalized from other counts
    poisoned = counts.toarray().astype(np.float32)
    poisoned[0, 0] = np.nan

    _, validator = _validate_from_fixture(_make_adata(wrong_source, sparse.csr_matrix(poisoned)))

    # Which of the mismatch messages fires is not the point here — that the NaN
    # row no longer suppresses the verdict for the rows that do disagree is.
    assert len(_x_normalization_errors(validator)) == 1, validator.errors


# --- #562: X is verified against the matrix it was actually normalized from ---
#
# When ambient RNA removal ran, raw.X is not that matrix. The counts it left
# behind are, they cannot be recomputed from raw.X, and so they have to be kept.


def test_x_normalized_from_the_desouped_counts_layer_passes():
    """The state #562 exists to make possible.

    X disagrees with raw.X — counts were removed — but agrees exactly with the
    layer holding what survived, so the file is complete and verifiable. Without
    the layer this same X is the error two tests above.
    """
    counts = _raw_counts()
    desouped = _desouped(counts, gene=3, value=3)

    is_valid, validator = _validate_from_fixture(
        _make_adata(
            _normalize_counts(desouped.toarray()),
            counts,
            layers={DESOUPED_COUNTS_LAYER: desouped},
            declared=["none", "soupx"],
        )
    )

    assert _x_normalization_errors(validator) == [], validator.errors
    assert is_valid is True


def test_x_not_normalized_from_the_desouped_counts_layer_errors():
    """The layer is present and X did not come from it.

    No cause is named here, unlike the raw.X path: the file states which matrix
    X was derived from, so there is nothing left to infer when X disagrees with
    it. X here is a normalization of raw.X, which the layer says is the wrong
    source.
    """
    counts = _raw_counts()
    desouped = _desouped(counts, gene=3, value=3)

    is_valid, validator = _validate_from_fixture(
        _make_adata(
            _normalize_counts(counts.toarray()),
            counts,
            layers={DESOUPED_COUNTS_LAYER: desouped},
            declared=["none", "soupx"],
        )
    )

    _assert_only_x_error(is_valid, validator, f"not a normalization of layers['{DESOUPED_COUNTS_LAYER}']")


def test_desouped_counts_layer_holding_more_than_raw_x_errors():
    """The layer is checked before it is trusted as the reference.

    A desouped matrix holding more counts than raw.X is not a desouped version
    of raw.X, so judging X against it would report on a relationship between two
    matrices the contract does not describe. Reported instead of the mismatch
    that X would otherwise be blamed for.
    """
    counts = _raw_counts()
    inflated = _desouped(counts, gene=3, value=9)

    is_valid, validator = _validate_from_fixture(
        _make_adata(
            _normalize_counts(inflated.toarray()),
            counts,
            layers={DESOUPED_COUNTS_LAYER: inflated},
        )
    )

    _assert_only_x_error(is_valid, validator, "holds more counts than raw.X")


@pytest.mark.parametrize(
    "poison, fragment",
    [
        (np.nan, "NaN or infinite"),
        (np.inf, "NaN or infinite"),
        (0.0, "holds no counts"),
        (-3.0, "contains negative values"),
    ],
)
def test_unusable_desouped_counts_layer_cannot_switch_the_contract_off(poison, fragment):
    """A degenerate layer must fail the checks, not disable them.

    The layer is trusted as the reference on presence, and every downstream row
    comparison drops out on it: `_comparable_cell` refuses a row with a non-finite
    source value, and a row whose total is not positive — nothing in it, or
    negatives cancelling its positives — divides out as unusable. So without this
    guard a layer that is entirely NaN, infinite, zero, or negative leaves no
    cell with a deviation or a rescale factor, both remaining checks are
    skipped, and an X that is a normalization of *nothing* validates clean.
    Nothing else in the stack would catch it: the vendored sparsity check reads
    layer encodings, never layer values.

    X here is deliberately unrelated to raw.X, so a passing result would mean the
    contract was switched off rather than satisfied.
    """
    counts = _raw_counts()
    unrelated = np.full(counts.shape, 0.5, dtype=np.float32)
    layer = np.full(counts.shape, poison, dtype=np.float32)

    is_valid, validator = _validate_from_fixture(_make_adata(unrelated, counts, layers={DESOUPED_COUNTS_LAYER: layer}))

    _assert_only_x_error(is_valid, validator, fragment)


def test_a_file_with_no_cell_to_compare_is_an_error_not_a_pass():
    """ "The check never ran" must not look like "the check found nothing wrong".

    The whole-matrix checks clear this X: it is finite and holds a positive
    value. But row 0 holds no value in X or in the layer, and the values of
    row 1 undo to a negative total, so neither cell has a profile to compare
    with the layer.
    """
    counts = _raw_counts()

    x = _normalize_counts(counts.toarray()).toarray()
    x[0, :] = 0
    x[1, :] = -1.0
    x[1, 0] = 0.1
    layer = counts.toarray()
    layer[0, :] = 0

    is_valid, validator = _validate_from_fixture(
        _make_adata(x.astype(np.float32), counts, layers={DESOUPED_COUNTS_LAYER: layer})
    )

    _assert_only_x_error(is_valid, validator, "could not be checked against")


def _causes(x, raw):
    """The cause ``_cell_cause`` gives each cell of ``x`` against ``raw``, counted.

    Every cell is asked, whether or not its profile matches, so a test can also
    show that a correct normalization gets no cause.
    """
    from scipy import sparse

    from hca_schema_validator.validator import _cell_cause, _comparable_cell, _csr_row

    x, raw = sparse.csr_matrix(x), sparse.csr_matrix(raw)
    scratch = np.zeros(x.shape[1])
    causes = Counter()
    for cell in range(x.shape[0]):
        causes[_cell_cause(*_comparable_cell(*_csr_row(x, cell), *_csr_row(raw, cell), scratch))] += 1
    return causes


def test_integrality_is_decidable_up_to_the_documented_ceiling():
    """The ceiling is the ceiling — no relative term retires the test early.

    Scoring integrality with `_counts_equal` would carry its 1e-3 relative term,
    and the furthest a value can sit from a whole number is 0.5, so every count
    above 450 would score integral unconditionally while still counting toward
    the cell's tested values. Deep data would dilute the non-integral fraction
    below the threshold and NOT_COUNTS could not fire at all — well under the
    1e4 ceiling that is supposed to govern.
    """
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(1)
    raw = rng.integers(600, 5000, size=(40, 60)).astype(np.float64)
    raw[:, 0] = 1  # one single-count gene per cell pins the scale (``_row_scale``)

    # Whole-number counts offset by a constant fraction: integral nowhere, and
    # every other entry sits between 450 and _INTEGRAL_TEST_MAX_COUNT.
    fractional = raw + 0.37
    assert _causes(_normalize_counts(fractional), raw) == {_Cause.NOT_COUNTS: 40}

    # The control at the same depth: genuine counts still recover as integral.
    assert _causes(_normalize_counts(raw), raw) == {_Cause.NONE: 40}


def test_cell_cause_separates_the_failure_modes():
    """Unit-level, on cells wide enough to be classified.

    The fixture h5ad is 2x7, which sits under the _SCALE_MIN_GENES floor; the
    validator-level tests use a 2x40 matrix, enough to reach every branch but
    not to show that the classification holds up at a realistic width. These
    are the same shapes at 40x60, and every one of the 40 cells gets the cause.
    """
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(0)
    raw = rng.integers(1, 200, size=(40, 60)).astype(np.float64)
    raw[:, 0] = 1  # one single-count gene per cell pins the scale (``_row_scale``)

    desouped = raw.copy()
    desouped[:, 7] -= 1  # one gene loses a count in every cell
    assert _causes(_normalize_counts(desouped), raw) == {_Cause.DESOUPED: 40}

    inflated = raw.copy()
    inflated[:, 7] += 5
    assert _causes(_normalize_counts(inflated), raw) == {_Cause.EXCESS: 40}

    # Counts removed from most genes that differ, and a few appearing from
    # nowhere — the Ocular Outflow shape. raw.X cannot be the source; the
    # removal says where the source belongs.
    both = raw.copy()
    both[:, 7:20] -= 1
    both[:, 3] += 2
    assert _causes(_normalize_counts(both), raw) == {_Cause.MIXED: 40}

    assert _causes(_log2_cpm(raw), raw) == {_Cause.NOT_COUNTS: 40}

    # The control: a correct normalization recovers raw exactly, so nothing is
    # claimed. The pass never asks in this case — the profile has already
    # matched — but a classifier that condemned it would make every cause above
    # suspect.
    assert _causes(_normalize_counts(raw), raw) == {_Cause.NONE: 40}


def test_x_disagreeing_with_raw_x_in_both_directions_errors():
    """Counts removed *and* counts invented, through the validator.

    The claim is the one EXCESS makes — X did not come from raw.X — and the
    message leads with it; the removal is mentioned only to point at where the
    desouped counts belong once raw.X is corrected.
    """
    counts = _wide_counts()
    source = counts.toarray()
    source[1, 3] -= 1  # a count removed
    source[1, 5] += 2  # a count that raw.X does not have

    is_valid, validator = _validate_from_fixture(_make_wide_adata(_normalize_counts(source), counts))

    _assert_only_x_error(is_valid, validator, "higher for some genes, lower for others")


# --- #764: checks 5 to 9 read every cell, and name the cause per cell ---------

# Past the first 200 cells, where these checks once stopped reading.
_LATE_CELL = 250


def _many_counts(n_cells=300):
    """Whole-number counts for ``n_cells`` cells over 40 genes, as a dense array.

    Gene 0 holds one count in every cell, which pins the scale (``_row_scale``),
    and gene 3 holds four, so a test can lower it.
    """
    counts = np.random.default_rng(764).integers(1, 6, size=(n_cells, _WIDE_GENES)).astype(np.float32)
    counts[:, 0] = 1
    counts[:, 3] = 4
    return counts


def _matrix_adata(x, raw, layer=None, declared=None):
    """An AnnData holding what ``check_x_normalization`` reads, with cells named cell_0, cell_1, ...

    ``declared`` is each cell's ambient_count_correction value. Without it, obs has no such column.
    """
    from .fixtures.hca_fixtures import make_adata

    obs = pd.DataFrame(index=[f"cell_{cell}" for cell in range(raw.shape[0])])
    if declared is not None:
        obs[AMBIENT_COUNT_CORRECTION] = pd.Categorical(declared)
    layers = None if layer is None else {DESOUPED_COUNTS_LAYER: layer}
    return make_adata(x, raw, obs=obs, obsm={}, var=_wide_var(), layers=layers)


def _matrix_findings(x, raw, layer=None, declared=None):
    """``(warnings, errors)`` from ``check_x_normalization`` for these matrices, each a dense or a dask array."""
    from scipy import sparse

    from hca_schema_validator.validator import check_x_normalization

    def stored(matrix):
        return sparse.csr_matrix(matrix) if isinstance(matrix, np.ndarray) else matrix

    return check_x_normalization(
        _matrix_adata(stored(x), stored(raw), None if layer is None else stored(layer), declared)
    )


def _matrix_errors(x, raw, layer=None, declared=None):
    """The errors from ``_matrix_findings``, for a file that gets no warning."""
    warnings, errors = _matrix_findings(x, raw, layer, declared)
    assert warnings == []
    return errors


def _chunked(matrix, chunks):
    """``matrix`` as a dask array of CSR chunks, as the validator reads a file."""
    import dask.array as da
    from scipy import sparse

    return da.from_array(sparse.csr_matrix(matrix), chunks=chunks)


def _in_chunks_of_four(matrix):
    return _chunked(matrix, (4, _WIDE_GENES))


def _normalized(counts):
    return _normalize_counts(counts).toarray()


def test_a_negative_layer_value_in_a_late_cell_is_an_error():
    """Check 5 on every cell: the first 200 cells of the layer are clean."""
    counts = _many_counts()
    layer = counts.copy()
    layer[_LATE_CELL, 3] = -1

    errors = _matrix_errors(_normalized(counts), counts, layer)

    assert len(errors) == 1
    assert errors[0].startswith(f"layers['{DESOUPED_COUNTS_LAYER}'] contains negative values")


def test_a_layer_value_above_raw_x_in_a_late_cell_names_the_cell():
    """Check 6 on every cell."""
    counts = _many_counts()
    layer = counts.copy()
    layer[_LATE_CELL, 3] += 2

    errors = _matrix_errors(_normalized(layer), counts, layer)

    assert len(errors) == 1
    assert errors[0].startswith(
        f"layers['{DESOUPED_COUNTS_LAYER}'] holds more counts than raw.X in 1 of 300 cells (cell: cell_250)."
    )


@pytest.mark.parametrize(
    "with_layer, expected",
    [
        (False, "X was normalized from a different matrix than raw.X in 1 of 300 cells (cell: cell_250): "),
        (True, f"X is not a normalization of layers['{DESOUPED_COUNTS_LAYER}'] in 1 of 300 cells (cell: cell_250). "),
    ],
)
def test_x_from_other_counts_in_a_late_cell_names_the_cell(with_layer, expected):
    """Check 7 on every cell, against raw.X and against the layer."""
    counts = _many_counts()
    other = counts.copy()
    other[_LATE_CELL, 5] += 2

    errors = _matrix_errors(_normalized(other), counts, counts.copy() if with_layer else None)

    assert len(errors) == 1
    assert errors[0].startswith(expected)


def test_late_cells_that_were_never_normalized_are_counted():
    """Check 9 on every cell: the last 26 of 500 cells, just over 5%, are log1p only."""
    counts = _many_counts(500)
    x = _normalized(counts)
    x[-26:] = np.log1p(counts[-26:])

    errors = _matrix_errors(x, counts)

    assert len(errors) == 1
    assert errors[0].startswith("X was log-transformed but never total-normalized: for 26 of 500 cells ")


def test_five_percent_of_cells_at_their_own_depth_is_not_an_error():
    counts = _many_counts(500)
    x = _normalized(counts)
    x[-25:] = np.log1p(counts[-25:])

    assert _matrix_errors(x, counts) == []


def test_late_cells_are_enough_to_compare():
    """Check 8 on every cell: the first 200 cells hold nothing in X or in raw.X, and the later cells are valid."""
    counts = _many_counts()
    x = _normalized(counts)
    x[:200] = 0
    counts[:200] = 0

    assert _matrix_errors(x, counts) == []


@pytest.mark.parametrize(
    "with_layer, expected",
    [
        (False, "X is not a normalization of raw.X in 2 of 300 cells (cells: cell_3, cell_250): X holds no value in "),
        (True, f"X is not a normalization of layers['{DESOUPED_COUNTS_LAYER}'] in 2 of 300 cells (cells: cell_3, "),
    ],
)
def test_a_cell_with_counts_in_its_source_and_no_value_in_x_is_a_mismatch(with_layer, expected):
    counts = _many_counts()
    x = _normalized(counts)
    x[[3, _LATE_CELL]] = 0

    errors = _matrix_errors(x, counts, counts.copy() if with_layer else None)

    assert len(errors) == 1
    assert errors[0].startswith(expected)


def test_each_cause_gets_one_error_with_its_cells():
    """Removal in three cells, counts above raw.X in two, and two mismatching cells that give no cause.

    Cell 7 is too narrow to judge, and cell 8 holds no value in X.
    """
    counts = _many_counts(10)
    counts[7, 10:] = 0  # 10 genes, under _SCALE_MIN_GENES
    source = counts.copy()
    source[[0, 1, 2, 7], 3] -= 1
    source[[4, 5], 5] += 2
    x = _normalized(source)
    x[8] = 0

    errors = _matrix_errors(x, counts)

    unexplained = " X does not match raw.X in 2 more cells, for which no cause can be named."
    assert len(errors) == 2
    assert errors[0].startswith(
        "X was normalized from a different matrix than raw.X in 2 of 10 cells (cells: cell_4, cell_5): "
        "undoing the normalization recovers more counts than raw.X holds."
    )
    assert errors[0].endswith(unexplained)
    assert errors[1].startswith(
        "X appears to be normalized from desouped counts in 3 of 10 cells (cells: cell_0, cell_1, cell_2), "
    )
    assert errors[1].endswith(unexplained)


def test_cells_with_no_cause_get_their_own_error_when_no_cell_has_one():
    counts = _many_counts(10)
    counts[7, 10:] = 0  # 10 genes, under _SCALE_MIN_GENES
    source = counts.copy()
    source[7, 3] -= 1

    errors = _matrix_errors(_normalized(source), counts)

    assert len(errors) == 1
    assert errors[0].startswith("X is not a normalization of raw.X in 1 of 10 cells (cell: cell_7): ")


@pytest.mark.parametrize(
    "other_cell_also_differs, detail",
    [
        (False, ": X holds no value in any gene where raw.X has counts. "),
        (True, " disagrees with raw.X by a relative error of up to 0."),
    ],
)
def test_a_narrow_cell_with_no_counts_in_raw_x_is_described_without_a_number(other_cell_also_differs, detail):
    """Both cells carry 10 genes, too few for a cause. Cell 5 has no counts in raw.X at all."""
    counts = _many_counts(10)
    counts[[5, 7], 10:] = 0
    source = counts.copy()
    if other_cell_also_differs:
        source[7, 3] -= 1
    raw = counts.copy()
    raw[5] = 0

    errors = _matrix_errors(_normalized(source), raw)

    assert len(errors) == 1
    assert errors[0].startswith("X is not a normalization of raw.X in ")
    assert detail in errors[0]
    assert "inf" not in errors[0]


def test_an_error_lists_twenty_cell_ids_and_counts_the_rest():
    counts = _many_counts()
    layer = counts.copy()
    layer[:25, 3] += 2

    errors = _matrix_errors(_normalized(layer), counts, layer)

    first_twenty = ", ".join(f"cell_{cell}" for cell in range(20))
    assert len(errors) == 1
    assert f" in 25 of 300 cells (first 20: {first_twenty}). " in errors[0]


@pytest.mark.parametrize(
    "with_layer, expected",
    [
        (False, "X was normalized from a different matrix than raw.X in 1 of 10 cells (cell: cell_5): "),
        (True, f"X is not a normalization of layers['{DESOUPED_COUNTS_LAYER}'] in 1 of 10 cells (cell: cell_5). "),
    ],
)
def test_a_cell_with_values_in_x_and_no_counts_in_its_source_is_a_mismatch(with_layer, expected):
    counts = _many_counts(10)
    emptied = counts.copy()
    emptied[5] = 0

    if with_layer:
        errors = _matrix_errors(_normalized(counts), counts, emptied)
    else:
        errors = _matrix_errors(_normalized(counts), emptied)

    assert len(errors) == 1
    assert errors[0].startswith(expected)


@pytest.mark.parametrize(
    "with_layer, expected",
    [
        (False, "X was normalized from a different matrix than raw.X in 1 of 10 cells (cell: cell_9): "),
        (True, f"X is not a normalization of layers['{DESOUPED_COUNTS_LAYER}'] in 1 of 10 cells (cell: cell_9). "),
    ],
)
def test_a_defect_in_the_last_chunk_names_its_cell_and_no_chunk_is_the_whole_matrix(monkeypatch, with_layer, expected):
    """Ten cells in chunks of four rows: the pass keeps every chunk's results, in row order."""

    from hca_schema_validator import validator as V

    counts = _many_counts(10)
    other = counts.copy()
    other[9, 5] += 2  # only in the last chunk
    chunked = _in_chunks_of_four

    rows_seen = []
    scan_chunk = V._scan_cell_chunk

    def recording(x_chunk, *others):
        rows_seen.append(x_chunk.shape[0])
        return scan_chunk(x_chunk, *others)

    monkeypatch.setattr(V, "_scan_cell_chunk", recording)

    errors = _matrix_errors(chunked(_normalized(other)), chunked(counts), chunked(counts) if with_layer else None)

    assert len(errors) == 1
    assert errors[0].startswith(expected)
    assert sorted(rows_seen) == [2, 4, 4]


@pytest.mark.parametrize(
    "dense_x, dense_raw, rows_scanned",
    [
        (True, True, [4, 4, 2]),
        (True, False, [4, 4, 2]),
        (False, False, [10]),
    ],
)
def test_a_chunk_with_a_dense_matrix_is_scanned_in_batches_of_rows(monkeypatch, dense_x, dense_raw, rows_scanned):
    """Ten cells with batches capped at four rows. The defect is in the last batch."""
    from scipy import sparse

    from hca_schema_validator import validator as V

    counts = _many_counts(10)
    other = counts.copy()
    other[9, 5] += 2
    x = _normalized(other) if dense_x else sparse.csr_matrix(_normalized(other))
    raw = counts if dense_raw else sparse.csr_matrix(counts)

    rows_seen = []
    scan_rows = V._scan_rows

    def recording(x_rows, *others):
        rows_seen.append(x_rows.shape[0])
        return scan_rows(x_rows, *others)

    monkeypatch.setattr(V, "_scan_rows", recording)
    monkeypatch.setattr(V, "_DENSE_ROWS_PER_BATCH", 4)

    warnings, errors = V.check_x_normalization(_matrix_adata(x, raw))

    assert warnings == []
    assert len(errors) == 1
    assert errors[0].startswith("X was normalized from a different matrix than raw.X in 1 of 10 cells (cell: cell_9): ")
    assert rows_seen == rows_scanned


def test_a_dense_layer_stored_as_float16_is_read():
    from hca_schema_validator.validator import check_x_normalization

    counts = _many_counts(10)
    adata = _matrix_adata(_normalized(counts), counts, counts.astype(np.float16))

    assert adata.layers[DESOUPED_COUNTS_LAYER].dtype == np.float16
    assert check_x_normalization(adata) == ([], [])


def test_a_dense_x_stored_as_float16_gets_a_finding():
    """float16 cannot hold a normalized value to within the profile tolerance."""
    from hca_schema_validator.validator import check_x_normalization

    counts = _many_counts(10)
    adata = _matrix_adata(_normalized(counts).astype(np.float16), counts)

    warnings, errors = check_x_normalization(adata)

    assert adata.X.dtype == np.float16
    assert warnings == []
    assert len(errors) == 1
    assert errors[0].startswith("X is not a normalization of raw.X in 10 of 10 cells ")


@pytest.mark.parametrize(
    "layer_value, expected",
    [
        (np.nan, f"layers['{DESOUPED_COUNTS_LAYER}'] contains NaN or infinite values"),
        (-1, f"layers['{DESOUPED_COUNTS_LAYER}'] contains negative values"),
        (6, f"layers['{DESOUPED_COUNTS_LAYER}'] holds more counts than raw.X in 1 of 10 cells (cell: cell_9)."),
    ],
)
def test_a_layer_defect_in_the_last_chunk_is_reported(layer_value, expected):
    """Ten cells in chunks of four rows. Gene 3 holds four counts in raw.X."""
    counts = _many_counts(10)
    layer = counts.copy()
    layer[9, 3] = layer_value

    errors = _matrix_errors(*(_in_chunks_of_four(matrix) for matrix in (_normalized(counts), counts, layer)))

    assert len(errors) == 1
    assert errors[0].startswith(expected)


def test_a_layer_with_counts_only_in_later_chunks_holds_counts():
    """The first chunk of four rows is empty in the layer and in X."""
    counts = _many_counts(10)
    layer = counts.copy()
    layer[:4] = 0
    x = _normalized(counts)
    x[:4] = 0

    assert _matrix_errors(*(_in_chunks_of_four(matrix) for matrix in (x, counts, layer))) == []


def test_cells_never_normalized_in_the_last_chunk_are_counted():
    counts = _many_counts(10)
    x = _normalized(counts)
    x[8:] = np.log1p(counts[8:])

    errors = _matrix_errors(_in_chunks_of_four(x), _in_chunks_of_four(counts))

    assert len(errors) == 1
    assert errors[0].startswith("X was log-transformed but never total-normalized: for 2 of 10 cells ")


def test_a_count_stored_as_two_entries_is_read_as_their_sum_and_left_as_it_was():
    from scipy import sparse

    counts = _many_counts(10)
    # Gene 3 holds four counts in every cell. Here each is stored as 1 + 3, with the 1 placed last in its row.
    rest = counts.copy()
    rest[:, 3] = 3
    split = sparse.csr_matrix(
        (
            np.hstack([rest, np.ones((10, 1), dtype=np.float32)]).ravel(),
            np.tile(np.append(np.arange(_WIDE_GENES), 3), 10),
            np.arange(11) * (_WIDE_GENES + 1),
        ),
        shape=counts.shape,
    )
    assert (split != sparse.csr_matrix(counts)).nnz == 0

    from hca_schema_validator.validator import _PROFILE_RTOL, _scan_cells

    scan = _scan_cells(_normalize_counts(counts), split)

    assert (scan.deviation <= _PROFILE_RTOL).all()
    assert split.nnz == 10 * (_WIDE_GENES + 1)
    assert not split.has_canonical_format


def test_matrices_chunked_by_columns_get_no_finding_from_checks_5_to_9():
    """The whole-matrix checks read either grid; the per-cell pass reads rows only."""

    counts = _many_counts(10)
    other = counts.copy()
    other[9, 5] += 2

    by_columns = (10, 20)
    assert _matrix_errors(_chunked(_normalized(other), by_columns), _chunked(counts, by_columns)) == []


def test_scan_cells_refuses_matrices_it_cannot_read_by_rows():
    from scipy import sparse

    from hca_schema_validator.validator import _scan_cells

    counts = sparse.csr_matrix(_many_counts(10))
    by_rows = _chunked(counts, (4, _WIDE_GENES))
    by_columns = _chunked(counts, (10, 20))

    assert _scan_cells(by_columns, by_columns) is None
    assert _scan_cells(by_rows, by_columns) is None
    assert _scan_cells(by_rows, counts) is None
    assert _scan_cells(by_rows, by_rows) is not None


# ---------------------------------------------------------------------------
# Per-cell scale recovery (#570)


def _sparse_counts(rng, n_cells, n_genes):
    """Counts shaped like a droplet matrix: mostly zeros, and mostly 1s among the rest.

    The shape matters here in a way uniform counts hide: the scale is read off the
    single-count genes (``_row_scale``), which real data has in every cell.
    """
    counts = rng.geometric(0.5, size=(n_cells, n_genes)).astype(np.float64)
    counts[rng.random(counts.shape) < 0.6] = 0
    counts[:, 0] += 5  # no empty rows
    return counts


def _round_trip(desouped, scale):
    """``expm1(X)`` for one row of ``desouped`` counts normalized by ``scale`` and stored float32."""
    return np.expm1(np.log1p(desouped * scale).astype(np.float32).astype(np.float64))


def _halved_cell():
    """``(raw, desouped)`` for a cell where most genes lost counts, and most of those were halved.

    Modelled on RPE/Choroid row 50836 (#570): 2→1, 4→2 and 6→3 put 384 genes at
    half the scale, against 183 left untouched, so the median ratio lands on an
    altered gene. 543 genes end at one count, which is where the scale is read.
    """
    raw, desouped = [], []

    def take(count, n, to):
        raw.extend([count] * n)
        desouped.extend([to] * n)

    take(1, 133, 1)
    take(2, 304, 1)
    take(2, 32, 2)
    take(3, 150, 2)
    take(3, 106, 1)
    take(3, 7, 3)
    take(4, 74, 2)
    take(4, 82, 1)
    take(4, 12, 3)
    take(4, 6, 4)
    take(5, 93, 2)
    take(5, 3, 5)
    take(6, 6, 3)
    take(6, 58, 4)
    take(6, 2, 6)
    take(7, 45, 5)
    return np.array(raw, dtype=np.float64), np.array(desouped, dtype=np.float64)


def _desouped_at_random(rng, raw, share, drop_ones=0.0):
    """``raw`` with ``share`` of its reducible genes lowered by a random whole amount.

    Single-count genes can only go to zero, which takes them out of X entirely, so
    they are handled apart: each is removed with probability ``drop_ones``.
    """
    desouped = raw.copy()
    reducible = np.flatnonzero(raw >= 2)
    touched = rng.choice(reducible, size=int(reducible.size * share), replace=False)
    desouped[touched] -= rng.integers(1, raw[touched].astype(int))
    ones = raw == 1
    desouped[ones & (rng.random(raw.shape) < drop_ones)] = 0
    return desouped


def test_row_scale_is_the_smallest_nonzero_entry():
    from hca_schema_validator.validator import _row_scale

    assert _row_scale(np.array([6.0, 0.0, 1.5, 4.5] + [3.0] * 27)) == 1.5
    assert _row_scale(np.zeros(40)) is None
    assert _row_scale(np.array([np.nan, np.inf, -1.0] * 10)) is None


def test_row_scale_needs_the_gene_floor():
    """A near-empty row carries no lattice to read, so it gives no scale and casts no vote."""
    from hca_schema_validator.validator import _SCALE_MIN_GENES, _row_scale

    lattice = np.arange(1, _SCALE_MIN_GENES + 1) * 0.7
    assert _row_scale(lattice) == pytest.approx(0.7)
    assert _row_scale(lattice[:-1]) is None
    # Zeros, non-finite and negative entries are not genes the row carries.
    assert _row_scale(np.concatenate([lattice[:-1], [0.0, np.nan, -0.7]])) is None


@pytest.mark.parametrize("seed", range(20))
def test_row_scale_is_exact_while_any_gene_keeps_one_count(seed):
    """However heavy the removal, one count-1 gene pins the scale."""
    from hca_schema_validator.validator import _row_scale

    rng = np.random.default_rng(seed)
    raw = _sparse_counts(rng, 1, 2000)[0]
    raw = raw[raw > 0]
    desouped = _desouped_at_random(rng, raw, rng.uniform(0.0, 1.0))
    assert (desouped == 1).any()
    scale = rng.uniform(0.05, 5.0)

    assert _row_scale(_round_trip(desouped, scale)) == pytest.approx(scale, rel=1e-5)


@pytest.mark.parametrize("seed", range(20))
def test_row_scale_never_sits_below_the_true_scale_on_whole_counts(seed):
    """Too low is the direction that manufactures excess; whole counts rule it out."""
    from hca_schema_validator.validator import _row_scale

    rng = np.random.default_rng(seed)
    raw = rng.integers(1, 50, size=500).astype(np.float64)
    desouped = _desouped_at_random(rng, raw, rng.uniform(0.0, 1.0), drop_ones=0.5)
    scale = rng.uniform(0.05, 5.0)

    assert _row_scale(_round_trip(desouped, scale)) >= scale * (1 - 1e-5)


def test_row_scale_errs_high_by_a_whole_multiple_when_no_gene_kept_one_count():
    """The failure that remains, and the shape it takes: fractional counts, never excess."""
    from hca_schema_validator.validator import _row_scale

    desouped = np.tile([2.0, 3.0, 5.0, 2.0, 8.0], 6)
    scale = _row_scale(_round_trip(desouped, 0.7))

    assert scale == pytest.approx(2 * 0.7, rel=1e-5)
    implied = _round_trip(desouped, 0.7) / scale
    assert not np.allclose(implied, np.rint(implied), atol=0.05)
    assert (implied <= desouped).all()


def test_near_empty_cells_get_no_cause(monkeypatch):
    """The control failure (#570): three-gene barcodes in a correctly normalized file read as desouped.

    With counts 3, 18 and 198 the smallest entry is three times the scale, the
    recovered counts are 1, 6 and 66 — whole, and below raw.X — and each such
    cell reads DESOUPED on a file where nothing was removed. 998 of the 1,080
    false blocks in the control sweep came from rows like these.
    """
    from hca_schema_validator import validator as V

    raw = _sparse_counts(np.random.default_rng(0), 200, 1000)
    raw[:150] = 0
    raw[:150, :3] = [3.0, 18.0, 198.0]
    normalized = _normalize_counts(raw)

    assert _causes(normalized, raw) == {V._Cause.NONE: 200}

    monkeypatch.setattr(V, "_SCALE_MIN_GENES", 1)
    assert _causes(normalized, raw) == {V._Cause.DESOUPED: 150, V._Cause.NONE: 50}


def test_row_scale_recovers_the_scale_when_most_genes_lost_counts():
    from hca_schema_validator.validator import _row_scale

    raw, desouped = _halved_cell()
    expanded = _round_trip(desouped, 2.124)

    # The median this replaces misses, so the case discriminates.
    assert float(np.median(expanded / raw)) != pytest.approx(2.124, rel=1e-3)

    assert _row_scale(expanded) == pytest.approx(2.124, rel=1e-5)


@pytest.mark.parametrize("share", [0.6, 0.8, 0.9])
def test_heavy_desouping_is_named_as_desouping(share):
    """At 60%+ of genes the median absorbed the removal and the cause read NOT_COUNTS or MIXED."""
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(0)
    raw = _sparse_counts(rng, 200, 1000)
    desouped = np.stack([_desouped_at_random(rng, row, share, drop_ones=share) for row in raw])

    assert _causes(_normalize_counts(desouped), raw) == {_Cause.DESOUPED: 200}


def test_a_heavily_desouped_cell_reads_as_removal_not_both_directions():
    """The RPE/Choroid failure (#570): one cell's wrong scale read as excess."""
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(0)
    halved_raw, halved_desouped = _halved_cell()
    raw = _sparse_counts(rng, 200, halved_raw.size)
    raw[0] = halved_raw
    desouped = raw.copy()
    desouped[1:, 0] -= 1  # light desouping everywhere else
    desouped[0] = halved_desouped

    assert _causes(_normalize_counts(desouped)[:1], raw[:1]) == {_Cause.DESOUPED: 1}
    assert _causes(_normalize_counts(desouped), raw) == {_Cause.DESOUPED: 200}


def test_removal_beside_counts_raw_x_lacks_is_both_directions_in_those_cells():
    """The Ocular Outflow shape (#566): the excess is in the data, and is named for the cells that hold it."""
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(0)
    raw = _sparse_counts(rng, 200, 1000)
    source = raw.copy()
    source[:, 0] -= 1
    for cell in range(70):
        source[cell, np.flatnonzero(raw[cell] == 0)[:2]] += 1  # a count where raw.X has none

    assert _causes(_normalize_counts(source), raw) == {_Cause.MIXED: 70, _Cause.DESOUPED: 130}


def test_a_cell_raw_x_lacks_entirely_is_above_raw_x():
    """A cell with counts in X and none in raw.X came from a different matrix.

    The median scale needed raw.X > 0 to exist at all, so such a cell silently
    dropped out. The scale now comes from X alone, and the cell reads what it
    shows: every gene is a count raw.X does not hold.
    """
    from hca_schema_validator.validator import _Cause

    rng = np.random.default_rng(0)
    source = _sparse_counts(rng, 200, 1000)
    raw = source.copy()
    raw[:, 0] += 1  # light desouping everywhere
    raw[5] = 0  # one cell raw.X never had

    assert _causes(_normalize_counts(source)[5:6], raw[5:6]) == {_Cause.EXCESS: 1}
    assert _causes(_normalize_counts(source), raw) == {_Cause.EXCESS: 1, _Cause.DESOUPED: 199}


def test_a_transform_on_droplet_shaped_counts_is_still_not_counts():
    """The count-1 genes share a ratio under log2(CPM+1); that must not pass as the scale."""
    from hca_schema_validator.validator import _Cause

    raw = _sparse_counts(np.random.default_rng(0), 200, 1000)

    assert _causes(_log2_cpm(raw), raw) == {_Cause.NOT_COUNTS: 200}


# ---------------------------------------------------------------------------
# Donor-level consistency (#680)


def _donor_check_via_validator(validator):
    """Run the check on the validator's read-back AnnData and assert every message reached the report.

    Proves the wiring without text-filtering the report, which other checks can
    collide with (the cosmetic check names the source column when a label has no
    term-ID column; the feature-ID check names obs['organism_ontology_term_id']).
    Using validator.adata rather than the pre-write fixture keeps the comparison
    like-for-like across h5ad serialization. validate_adata prefixes each message
    with "ERROR: " / "WARNING: ", so match on the suffix.
    """
    warnings, errors = check_donor_consistency(validator.adata)
    for expected, reported in ((warnings, validator.warnings), (errors, validator.errors)):
        for message in expected:
            assert any(m.endswith(message) for m in reported), (message, reported)
    return warnings, errors


def _with_cell_y_set(adata, col, value):
    """Copy the fixture with obs[col] of cell "Y" changed; the fixture columns are categorical."""
    modified = adata.copy()
    modified.obs[col] = modified.obs[col].astype(str)
    modified.obs.loc["Y", col] = value
    return modified


def _obs_only_adata(**columns):
    n = len(next(iter(columns.values())))
    return anndata.AnnData(obs=pd.DataFrame(columns, index=[f"cell_{i}" for i in range(n)]))


def test_donor_check_silent_on_clean_fixture():
    from .fixtures.hca_fixtures import adata

    is_valid, validator = _validate_from_fixture(adata)
    assert is_valid, validator.errors
    assert _donor_check_via_validator(validator) == ([], [])


def test_donor_check_error_on_sex_conflict():
    from .fixtures.hca_fixtures import adata

    modified = _with_cell_y_set(adata, "sex_ontology_term_id", "PATO:0000384")  # X stays PATO:0000383
    is_valid, validator = _validate_from_fixture(modified)
    warnings, errors = _donor_check_via_validator(validator)
    assert not is_valid
    assert warnings == []
    assert len(errors) == 1
    assert "'donor_1' has ['PATO:0000383', 'PATO:0000384']" in errors[0], errors


def test_donor_check_warning_on_disease_conflict():
    from .fixtures.hca_fixtures import adata

    modified = _with_cell_y_set(adata, "disease_ontology_term_id", "PATO:0000461")  # X stays MONDO:0100096
    is_valid, validator = _validate_from_fixture(modified)
    warnings, errors = _donor_check_via_validator(validator)
    assert is_valid, validator.errors
    assert errors == []
    assert len(warnings) == 1
    assert "'donor_1' has ['MONDO:0100096', 'PATO:0000461']" in warnings[0], warnings
    assert "longitudinal" in warnings[0]


def test_donor_check_unknown_plus_value_is_fill_in_warning():
    from .fixtures.hca_fixtures import adata

    modified = _with_cell_y_set(adata, "sex_ontology_term_id", "unknown")
    is_valid, validator = _validate_from_fixture(modified)
    warnings, errors = _donor_check_via_validator(validator)
    assert is_valid, validator.errors
    assert errors == []
    assert len(warnings) == 1
    assert "can be filled in" in warnings[0], warnings
    assert "'donor_1' has ['PATO:0000383', 'unknown']" in warnings[0], warnings


def test_donor_check_ignores_nulls():
    adata = _obs_only_adata(
        donor_id=["d1", "d1", "d1"],
        sex_ontology_term_id=["PATO:0000383", None, np.nan],
        manner_of_death=pd.Categorical(["1", None, "1"]),
    )
    assert check_donor_consistency(adata) == ([], [])


def test_donor_check_sentinels_only_are_silent():
    adata = _obs_only_adata(donor_id=["d1", "d1"], sex_ontology_term_id=["unknown", "na"])
    assert check_donor_consistency(adata) == ([], [])


def test_donor_check_not_applicable_is_a_claim():
    # manner_of_death "not applicable" means alive; alive plus a Hardy category is a conflict.
    adata = _obs_only_adata(donor_id=["d1", "d1"], manner_of_death=["1", "not applicable"])
    warnings, errors = check_donor_consistency(adata)
    assert warnings == []
    assert len(errors) == 1 and "'d1' has ['1', 'not applicable']" in errors[0], errors


@pytest.mark.parametrize("reserved", ["pooled", "unknown", "na", ""])
def test_donor_check_skips_donor_ids_that_are_not_an_individual(reserved):
    # A pool of a male and a female donor, cells of unknown provenance, or a missing ID is not a mis-join.
    adata = _obs_only_adata(
        donor_id=[reserved, reserved, "d1", "d1"],
        sex_ontology_term_id=["PATO:0000383", "PATO:0000384", "PATO:0000383", "PATO:0000384"],
    )
    _, errors = check_donor_consistency(adata)
    assert len(errors) == 1, errors
    assert "'d1' has [" in errors[0], errors
    assert f"'{reserved}' has [" not in errors[0], errors


def test_donor_check_caps_donors_and_values():
    donors = [f"d{i:02d}" for i in range(12)]
    adata = _obs_only_adata(
        donor_id=donors + donors + ["d00"] * 4,
        sex_ontology_term_id=["PATO:0000383"] * 12 + ["PATO:0000384"] * 12 + ["PATO:0000383"] * 4,
        manner_of_death=["0"] * 12 + ["1"] * 12 + ["2", "3", "4", "not applicable"],
    )
    warnings, errors = check_donor_consistency(adata)
    assert warnings == []
    assert len(errors) == 2, errors
    sex_error = next(e for e in errors if "sex_ontology_term_id" in e)
    assert "varies within 12 donors" in sex_error
    assert sex_error.count(" has [") == 10
    assert "; and 2 more donors. Either the donor_id merges two individuals" in sex_error
    mod_error = next(e for e in errors if "manner_of_death" in e)
    assert "'d00' has ['0', '1', '2', '3', '4', and 1 more]" in mod_error, mod_error


def test_donor_check_unused_categories_are_not_donors(recwarn):
    adata = _obs_only_adata(
        donor_id=pd.Categorical(["d1", "d1", "d2"], categories=["d1", "d2", "ghost"]),
        sex_ontology_term_id=pd.Categorical(
            ["PATO:0000383", "PATO:0000383", "PATO:0000384"], categories=["PATO:0000383", "PATO:0000384", "unknown"]
        ),
    )
    assert check_donor_consistency(adata) == ([], [])
    # A categorical groupby that still saw the unused categories would warn about observed=False.
    assert [str(w.message) for w in recwarn] == []


def test_donor_check_values_compare_as_strings():
    # Only reachable in memory (anndata's writer NaNs mixed object columns), but the
    # public function accepts any AnnData: 1 and "1" are the same claim.
    adata = _obs_only_adata(
        donor_id=pd.Series([1, "1"], dtype=object),
        manner_of_death=pd.Series([1, "1"], dtype=object),
    )
    assert check_donor_consistency(adata) == ([], [])


def test_donor_check_overflow_of_one_is_singular():
    donors = [f"d{i:02d}" for i in range(11)]
    adata = _obs_only_adata(
        donor_id=donors + donors,
        sex_ontology_term_id=["PATO:0000383"] * 11 + ["PATO:0000384"] * 11,
    )
    _, errors = check_donor_consistency(adata)
    assert "; and 1 more donor. Either" in errors[0], errors


def test_donor_check_silent_when_donor_id_absent():
    adata = _obs_only_adata(sex_ontology_term_id=["PATO:0000383", "PATO:0000384"])
    assert check_donor_consistency(adata) == ([], [])


def test_donor_check_skips_absent_columns():
    adata = _obs_only_adata(donor_id=["d1", "d1"], organism_ontology_term_id=["NCBITaxon:9606", "NCBITaxon:10090"])
    warnings, errors = check_donor_consistency(adata)
    assert warnings == []
    assert len(errors) == 1 and "organism_ontology_term_id" in errors[0], errors


# LinkML Donor slots that are not donor-level metadata, with the reason each is
# left out of the consistency check. A new Donor slot fails the parity test
# until it is either added to DONOR_GRAIN_COLUMNS or listed here with a reason.
_DONOR_SLOTS_NOT_CHECKED = {
    "donor_id": "the grouping key",
    "dataset_id": "join column; one donor legitimately spans datasets (#680)",
    "sex_ontology_term": "deprecated label column",
}


def test_donor_grain_columns_match_linkml_donor_slots():
    """The error-tier columns are exactly the LinkML Donor slots, minus the listed exclusions.

    The validator does not load the LinkML schema, so the column map is a
    constant; this reads the schema from hca-metadata-schema (a test-only
    dependency) and fails if the two ever drift. #680, and #540 for the
    eventual generation of the validator config from LinkML.
    """
    # A dev-group dependency, so an environment without it (e.g. tests run from the sdist) skips this one test.
    schema = pytest.importorskip("hca_metadata_schema")
    donor_yaml = schema.CORE_SCHEMA_PATH.parent / "donor.yaml"
    assert donor_yaml.is_file(), f"LinkML donor schema not found at {donor_yaml}"
    donor_slots = set(yaml.safe_load(donor_yaml.read_text())["classes"]["Donor"]["slots"])
    assert set(_DONOR_SLOTS_NOT_CHECKED) <= donor_slots, "exclusion list names a slot Donor no longer has"

    error_tier = {col for col, severity in DONOR_GRAIN_COLUMNS.items() if severity == "error"}
    warning_tier = {col for col, severity in DONOR_GRAIN_COLUMNS.items() if severity == "warning"}
    assert error_tier == donor_slots - set(_DONOR_SLOTS_NOT_CHECKED)
    # The warning tier is deliberately sample-grain; a slot moving onto Donor must be promoted.
    assert not warning_tier & donor_slots


# --- ambient_count_correction (#840) -----------------------------------------
_AMBIENT = "ambient_count_correction"
_AMBIENT_VALUES = ["none", "soupx", "cellbender", "decontx", "other", "unknown"]
_AMBIENT_COLUMN = f"Column '{_AMBIENT}' in dataframe 'obs'"
_AMBIENT_ALLOWED = f"Values must be one of {_AMBIENT_VALUES}."


def _adata_with_ambient(values):
    """An AnnData that is valid apart from obs['ambient_count_correction'], with one cell per value."""
    from scipy import sparse

    from .fixtures.hca_fixtures import good_obs, good_var, make_adata, normalize_counts

    n_cells = len(values)
    obs = pd.concat([good_obs.iloc[[0]]] * n_cells)
    obs.index = [f"cell_{i}" for i in range(n_cells)]
    obs[_AMBIENT] = pd.Categorical(values)
    counts = np.add.outer(np.arange(n_cells), np.arange(len(good_var))).astype(np.float32)
    return make_adata(
        normalize_counts(counts), sparse.csr_matrix(counts), obs=obs, obsm={"X_umap": np.zeros([n_cells, 2])}
    )


def _ambient_errors(validator):
    return [e for e in validator.errors if _AMBIENT in e]


def test_missing_ambient_count_correction_is_one_error():
    from .fixtures.hca_fixtures import adata

    test_adata = adata.copy()
    del test_adata.obs[_AMBIENT]
    is_valid, validator = _validate_from_fixture(test_adata)

    assert is_valid is False
    assert _ambient_errors(validator) == [f"ERROR: Dataframe 'obs' is missing column '{_AMBIENT}'."]


def test_ambient_count_correction_error_counts_the_cells_of_each_bad_value():
    values = ["decontX"] * 3 + ["None"] * 2 + ["nan", np.nan, "", " ", "none"]
    is_valid, validator = _validate_from_fixture(_adata_with_ambient(values))

    assert is_valid is False
    assert _ambient_errors(validator) == [
        f"ERROR: {_AMBIENT_COLUMN} contains invalid values: 'decontX' (3 cells), blank (3 cells), "
        f"'None' (2 cells), 'nan' (1 cell). {_AMBIENT_ALLOWED}"
    ]


def test_each_ambient_count_correction_value_is_accepted():
    from scipy import sparse

    test_adata = _adata_with_ambient(_AMBIENT_VALUES)
    # The four corrected cells need a layer that holds fewer counts than raw.X.
    layer = test_adata.raw.X.toarray()
    layer[np.isin(_AMBIENT_VALUES, _CORRECTED_VALUES), -1] -= 1
    test_adata.layers[DESOUPED_COUNTS_LAYER] = sparse.csr_matrix(layer)
    test_adata.X = _normalize_counts(layer)
    is_valid, validator = _validate_from_fixture(test_adata)

    assert _ambient_errors(validator) == []
    assert is_valid is True, validator.errors


def test_counted_enum_errors_rejects_a_column_that_is_not_categorical():
    column = pd.Series(["none", "soupx"], dtype=object)

    assert _counted_enum_errors(column, _AMBIENT, "obs", _AMBIENT_VALUES) == [
        f"{_AMBIENT_COLUMN} must be categorical, not object."
    ]


def test_counted_enum_errors_lists_ten_values_and_totals_the_rest():
    values = [f"bad{i:02d}" for i in range(12) for _ in range(12 - i)]
    listed = ", ".join(f"'bad{i:02d}' ({12 - i} cells)" for i in range(10))

    assert _counted_enum_errors(pd.Series(pd.Categorical(values)), _AMBIENT, "obs", _AMBIENT_VALUES) == [
        f"{_AMBIENT_COLUMN} contains invalid values: {listed}, and 2 more values in 3 cells. {_AMBIENT_ALLOWED}"
    ]


@pytest.mark.parametrize("categories", [["a", "b"], ["b", "a"]])
def test_counted_enum_errors_orders_equal_counts_by_value_text(categories):
    column = pd.Series(pd.Categorical(["a", "b"], categories=categories))

    assert _counted_enum_errors(column, _AMBIENT, "obs", _AMBIENT_VALUES) == [
        f"{_AMBIENT_COLUMN} contains invalid values: 'a' (1 cell), 'b' (1 cell). {_AMBIENT_ALLOWED}"
    ]


def test_counted_enum_errors_counts_a_missing_nullable_string_as_blank():
    column = pd.Series(pd.Categorical(pd.array(["none", None], dtype="string")))

    assert _counted_enum_errors(column, _AMBIENT, "obs", _AMBIENT_VALUES) == [
        f"{_AMBIENT_COLUMN} contains invalid values: blank (1 cell). {_AMBIENT_ALLOWED}"
    ]


def test_counted_enum_errors_ignores_a_category_no_cell_holds():
    column = pd.Series(pd.Categorical(["none", "none"], categories=["none", "decontX"]))

    assert _counted_enum_errors(column, _AMBIENT, "obs", _AMBIENT_VALUES) == []


def test_ambient_count_correction_values_match_linkml_enum():
    # A dev-group dependency, so an environment without it (e.g. tests run from the sdist) skips this one test.
    schema = pytest.importorskip("hca_metadata_schema")
    enums = yaml.safe_load((schema.CORE_SCHEMA_PATH.parent / "enums.yaml").read_text())["enums"]
    column_def = _load_default_schema_def()["components"]["obs"]["columns"][_AMBIENT]

    assert column_def["enum"] == list(enums["AmbientCountCorrection"]["permissible_values"])
    assert column_def["enum"] == _AMBIENT_VALUES


# --- #767: the layer is compared with ambient_count_correction, cell by cell ---
_LAYER = f"layers['{DESOUPED_COUNTS_LAYER}']"
_COLUMN = f"obs['{AMBIENT_COUNT_CORRECTION}']"
_SET_THE_TOOL = f"Set {_COLUMN} to the tool that corrected this cell."
_NONE_LAYER_REMOVAL = f"{_LAYER} has fewer counts than raw.X in 1 of 3 'none' cells (cell: cell_1). {_SET_THE_TOOL}"
_X_SHOWS_REMOVAL = "X appears to be normalized from desouped counts in "


def _lowered(counts, cells):
    """``counts`` with one count taken from gene 3 in each of ``cells``."""
    lowered = counts.copy()
    lowered[cells, 3] -= 1
    return lowered


def test_the_values_compared_with_the_counts_are_the_schema_enum():
    column_def = _load_default_schema_def()["components"]["obs"]["columns"][AMBIENT_COUNT_CORRECTION]

    assert sorted(_CORRECTED_VALUES + _UNCORRECTED_VALUES) == sorted(column_def["enum"])


@pytest.mark.parametrize("value", ["none", "unknown"])
def test_an_uncorrected_cell_whose_layer_row_shows_removal_is_an_error(value):
    counts = _many_counts(6)
    layer = _lowered(counts, [0, 1, 2, 3, 5])
    declared = ["soupx"] * 4 + [value] * 2

    errors = _matrix_errors(_normalized(layer), counts, layer, declared)

    assert errors == [f"{_LAYER} has fewer counts than raw.X in 1 of 2 '{value}' cells (cell: cell_5). {_SET_THE_TOOL}"]


def test_removal_in_every_cell_of_an_uncorrected_value_lists_no_cell_ids():
    counts = _many_counts(6)
    layer = _lowered(counts, [0, 1, 2, 3, 4])

    errors = _matrix_errors(_normalized(layer), counts, layer, ["soupx"] * 3 + ["none"] * 2 + ["unknown"])

    assert errors == [
        f"{_LAYER} has fewer counts than raw.X in all 2 'none' cells. "
        f"Set {_COLUMN} to the tool that corrected these cells."
    ]


def test_some_corrected_cells_unchanged_in_the_layer_is_a_warning():
    counts = _many_counts(6)
    layer = _lowered(counts, [0, 2, 4])

    warnings, errors = _matrix_findings(_normalized(layer), counts, layer, ["soupx"] * 5 + ["none"])

    assert errors == []
    assert warnings == [
        f"{_LAYER} has the same counts as raw.X in 2 of 5 'soupx' cells (cells: cell_1, cell_3). "
        f"If correction changed the counts of these cells, put the corrected counts in {_LAYER}."
    ]


def test_every_cell_of_a_corrected_value_unchanged_in_the_layer_is_an_error():
    counts = _many_counts(6)
    layer = _lowered(counts, [3, 4])

    warnings, errors = _matrix_findings(_normalized(layer), counts, layer, ["cellbender"] * 3 + ["soupx"] * 3)

    assert errors == [
        f"{_LAYER} has the same counts as raw.X in all 3 'cellbender' cells. "
        f"Put the corrected counts of these cells in {_LAYER}."
    ]
    assert warnings == [
        f"{_LAYER} has the same counts as raw.X in 1 of 3 'soupx' cells (cell: cell_5). "
        f"If correction changed the counts of this cell, put the corrected counts in {_LAYER}."
    ]


def test_a_layer_equal_to_raw_x_with_no_corrected_cell_must_be_removed():
    counts = _many_counts(6)

    errors = _matrix_errors(_normalized(counts), counts, counts.copy(), ["none"] * 3 + ["unknown"] * 3)

    assert errors == [
        f"{_LAYER} has the same counts as raw.X in every cell, and no cell names a tool in {_COLUMN}. Remove {_LAYER}."
    ]


def test_a_layer_equal_to_raw_x_with_a_corrected_cell_gets_no_error_to_remove_the_layer():
    counts = _many_counts(6)

    errors = _matrix_errors(_normalized(counts), counts, counts.copy(), ["none"] * 5 + ["soupx"])

    assert errors == [
        f"{_LAYER} has the same counts as raw.X in the one 'soupx' cell. "
        f"Put the corrected counts of this cell in {_LAYER}."
    ]


def test_removal_with_no_corrected_cell_gets_no_error_to_remove_the_layer():
    counts = _many_counts(6)
    layer = _lowered(counts, [1, 4])

    errors = _matrix_errors(_normalized(layer), counts, layer, ["none"] * 3 + ["unknown"] * 3)

    assert errors == [
        _NONE_LAYER_REMOVAL,
        f"{_LAYER} has fewer counts than raw.X in 1 of 3 'unknown' cells (cell: cell_4). {_SET_THE_TOOL}",
    ]


def test_a_layer_value_just_under_the_raw_count_is_removal():
    """0.97 where raw.X holds 1 is inside the tolerance that "higher" allows."""
    counts = _many_counts(6)
    layer = _lowered(counts, [3, 4, 5])
    layer[2, 0] = 0.97

    errors = _matrix_errors(_normalized(layer), counts, layer, ["none"] * 3 + ["soupx"] * 3)

    assert errors == [f"{_LAYER} has fewer counts than raw.X in 1 of 3 'none' cells (cell: cell_2). {_SET_THE_TOOL}"]


def _layer_one_count_above(counts, cell):
    """``counts`` with gene 5 of ``cell`` raised by 1, which check 6 allows on a count of 2,000."""
    layer = counts.copy()
    layer[cell, 5] += 1
    return layer


def test_a_layer_value_just_above_the_raw_count_is_not_the_same_counts():
    counts = _many_counts(6)
    counts[:, 5] = 2000
    layer = _layer_one_count_above(counts, 2)

    assert _matrix_findings(_normalized(layer), counts, layer, ["none"] * 6) == ([], [])


def test_a_corrected_cell_just_above_the_raw_count_is_left_out_of_the_same_counts_finding():
    counts = _many_counts(6)
    counts[:, 5] = 2000
    layer = _layer_one_count_above(counts, 2)

    warnings, errors = _matrix_findings(_normalized(layer), counts, layer, ["cellbender"] * 3 + ["none"] * 3)

    assert errors == []
    assert warnings == [
        f"{_LAYER} has the same counts as raw.X in 2 of 3 'cellbender' cells (cells: cell_0, cell_1). "
        f"If correction changed the counts of these cells, put the corrected counts in {_LAYER}."
    ]


def test_an_int64_layer_row_equals_the_same_float32_raw_x_row():
    counts = _many_counts(6)
    layer = _lowered(counts, [3, 4, 5])
    declared = ["none"] * 3 + ["cellbender"] * 3

    assert counts.dtype == np.float32
    assert _matrix_findings(_normalized(layer), counts, layer.astype(np.int64), declared) == ([], [])


# --- #567: the layer is stored as float32 ---
def _storage_error(stored_type):
    return f"{_LAYER} is stored as {stored_type}. Store {_LAYER} as float32."


@pytest.mark.parametrize(
    "stored_type, as_sparse",
    [("int64", False), ("int64", True), ("float64", False), ("float64", True), ("float16", False)],
)
def test_a_layer_not_stored_as_float32_is_an_error(stored_type, as_sparse):
    from scipy import sparse

    counts = _many_counts(6)
    layer = counts.astype(stored_type)
    adata = _matrix_adata(counts, counts, sparse.csr_matrix(layer) if as_sparse else layer)

    assert check_desouped_counts_storage(adata) == [_storage_error(stored_type)]


def test_a_float32_layer_holding_a_fractional_value_gets_no_storage_error():
    counts = _many_counts(6)
    layer = counts.copy()
    layer[2, 0] = 0.97

    assert layer.dtype == np.float32
    assert check_desouped_counts_storage(_matrix_adata(counts, counts, layer)) == []


def test_a_file_with_no_layer_gets_no_storage_error():
    counts = _many_counts(6)

    assert check_desouped_counts_storage(_matrix_adata(counts, counts)) == []


def test_a_storage_error_comes_before_the_check_10_finding_for_the_same_file():
    counts = _wide_counts()
    desouped = _desouped(counts, gene=3, value=3)  # cell 1 holds 4 there in raw.X
    test_adata = _make_wide_adata(
        _normalize_counts(desouped.toarray()),
        counts,
        layers={DESOUPED_COUNTS_LAYER: desouped.astype(np.int64)},
        declared=["none", "none"],
    )

    _, validator = _validate_from_fixture(test_adata)

    assert _x_normalization_errors(validator) == [
        f"ERROR: {_storage_error('int64')}",
        f"ERROR: {_LAYER} has fewer counts than raw.X in 1 of 2 'none' cells (cell: {test_adata.obs_names[1]}). "
        f"{_SET_THE_TOOL}",
    ]


def test_a_storage_error_is_reported_when_x_is_identical_to_raw_x():
    counts = _wide_counts()
    test_adata = _make_wide_adata(counts.copy(), counts, layers={DESOUPED_COUNTS_LAYER: counts.astype(np.int64)})

    _, validator = _validate_from_fixture(test_adata)

    errors = _x_normalization_errors(validator)
    assert len(errors) == 2, errors
    assert errors[0] == f"ERROR: {_storage_error('int64')}"
    assert errors[1].startswith("ERROR: X is identical to raw.X")


def test_a_storage_error_is_reported_for_a_file_with_no_raw_x():
    counts = _wide_counts()
    test_adata = _make_wide_adata(counts.copy(), counts, layers={DESOUPED_COUNTS_LAYER: counts.astype(np.int64)})
    test_adata.raw = None

    _, validator = _validate_from_fixture(test_adata)

    assert _x_normalization_errors(validator) == [f"ERROR: {_storage_error('int64')}"]


@pytest.mark.parametrize(
    "declared, corrected, these",
    [
        (["soupx"] * 2 + ["none"] * 4, "2 'soupx' cells were", "these cells"),
        (["unknown"] * 5 + ["other"], "1 'other' cell was", "this cell"),
        (
            ["cellbender"] * 2 + ["decontx", "other", "none", "none"],
            "2 'cellbender' cells, 1 'decontx' cell and 1 'other' cell were",
            "these cells",
        ),
    ],
)
def test_corrected_cells_with_no_layer_need_the_layer(declared, corrected, these):
    counts = _many_counts(6)

    errors = _matrix_errors(_normalized(counts), counts, declared=declared)

    assert errors == [
        f"{_LAYER} is missing, and {_COLUMN} says {corrected} corrected. "
        f"Add the corrected counts of {these} as {_LAYER}."
    ]


def _findings_without_raw_x(layer=None, declared=None):
    from scipy import sparse

    from hca_schema_validator.validator import check_x_normalization

    counts = sparse.csr_matrix(_many_counts(6))
    adata = _matrix_adata(counts, counts, None if layer is None else sparse.csr_matrix(layer), declared)
    adata.raw = None
    return check_x_normalization(adata)


def test_corrected_cells_with_no_layer_and_no_raw_x_need_the_layer():
    findings = _findings_without_raw_x(declared=["soupx"] * 2 + ["none"] * 4)

    assert findings == (
        [],
        [
            f"{_LAYER} is missing, and {_COLUMN} says 2 'soupx' cells were corrected. "
            f"Add the corrected counts of these cells as {_LAYER}."
        ],
    )


@pytest.mark.parametrize(
    "has_layer, declared",
    [
        (True, ["soupx"] * 2 + ["none"] * 4),
        (True, ["none"] * 6),
        (False, ["none"] * 5 + ["unknown"]),
        (False, ["soupX"] + ["soupx"] * 5),
        (False, None),
    ],
)
def test_a_file_with_no_raw_x_gets_no_finding_that_needs_raw_x(has_layer, declared):
    layer = _many_counts(6) if has_layer else None

    assert _findings_without_raw_x(layer, declared) == ([], [])


def test_x_showing_removal_with_no_layer_is_reported_before_the_missing_layer():
    counts = _many_counts(6)

    errors = _matrix_errors(_normalized(_lowered(counts, [0, 1])), counts, declared=["cellbender"] * 2 + ["none"] * 4)

    assert len(errors) == 2
    assert errors[0].startswith(f"{_X_SHOWS_REMOVAL}2 of 6 cells (cells: cell_0, cell_1), but ")
    assert errors[1].startswith(f"{_LAYER} is missing, and {_COLUMN} says 2 'cellbender' cells were corrected. ")


@pytest.mark.parametrize(
    "declared, n_errors",
    [
        (["none", "none", "none", "soupx", "soupx", "soupx"], 1),
        (["none", "none", "soupX", "soupx", "soupx", "soupx"], 0),
        (None, 0),
    ],
)
def test_the_layer_is_compared_only_when_every_cell_holds_an_allowed_value(declared, n_errors):
    """The layer shows removal in cell 1, which is declared `none`."""
    counts = _many_counts(6)
    layer = _lowered(counts, [1, 3, 4, 5])

    errors = _matrix_errors(_normalized(layer), counts, layer, declared)

    assert len(errors) == n_errors


@pytest.mark.parametrize(
    "declared", [["none"] * 6, ["unknown"] * 6, ["none", "none", "soupX", "none", "none", "none"], None]
)
def test_x_showing_removal_in_uncorrected_cells_with_no_layer_gets_one_error_that_names_no_value(declared):
    counts = _many_counts(6)

    errors = _matrix_errors(_normalized(_lowered(counts, [1])), counts, declared=declared)

    assert len(errors) == 1
    assert errors[0].startswith(f"{_X_SHOWS_REMOVAL}1 of 6 cells (cell: cell_1), but ")
    assert AMBIENT_COUNT_CORRECTION not in errors[0]


def test_an_invalid_column_gets_the_column_error_and_the_matrix_finding():
    counts = _wide_counts()
    desouped = _desouped(counts, gene=3, value=3)
    test_adata = _make_wide_adata(_normalize_counts(desouped.toarray()), counts, declared=["decontX", "none"])

    is_valid, validator = _validate_from_fixture(test_adata)

    assert is_valid is False
    assert _ambient_errors(validator) == [
        f"ERROR: {_AMBIENT_COLUMN} contains invalid values: 'decontX' (1 cell). {_AMBIENT_ALLOWED}"
    ]
    errors = _x_normalization_errors(validator)
    assert len(errors) == 1
    assert errors[0].startswith("ERROR: X appears to be normalized from desouped counts in 1 of 2 cells (cell: ")


def test_x_identical_to_raw_x_stops_the_comparison_with_the_column():
    counts = _many_counts(6)

    errors = _matrix_errors(counts.copy(), counts, declared=["cellbender"] * 6)

    assert len(errors) == 1
    assert errors[0].startswith("X is identical to raw.X")


def test_an_unusable_layer_stops_the_comparison_with_the_column():
    """Cell 1 is declared `none` and its layer row shows removal."""
    counts = _many_counts(6)
    layer = _lowered(counts, [1])
    layer[0, 3] = -1

    errors = _matrix_errors(_normalized(counts), counts, layer, ["none"] * 6)

    assert len(errors) == 1
    assert errors[0].startswith(f"{_LAYER} contains negative values")


def test_no_cell_to_compare_stops_the_comparison_with_the_column():
    """Cell 0 holds nothing in X or raw.X, and cell 1's X undoes to a negative total."""
    counts = _many_counts(2)
    raw = counts.copy()
    raw[0] = 0
    x = _normalized(counts)
    x[0] = 0
    x[1] = -1.0
    x[1, 0] = 0.1

    errors = _matrix_errors(x, raw, declared=["cellbender"] * 2)

    assert len(errors) == 1
    assert errors[0].startswith("X could not be checked against raw.X")


def test_a_layer_above_raw_x_is_reported_with_the_comparison():
    """Cell 0 is above raw.X in one gene and below it in another, so it does not show removal."""
    counts = _many_counts(6)
    layer = _lowered(counts, [1, 3, 4, 5])
    layer[0, 3] += 2
    layer[0, 5] -= 1

    errors = _matrix_errors(_normalized(layer), counts, layer, ["none"] * 3 + ["soupx"] * 3)

    assert len(errors) == 2
    assert errors[0].startswith(f"{_LAYER} holds more counts than raw.X in 1 of 6 cells (cell: cell_0). ")
    assert errors[1] == _NONE_LAYER_REMOVAL


def test_x_not_made_from_the_layer_is_reported_with_the_comparison():
    counts = _many_counts(6)
    layer = _lowered(counts, [1, 3, 4, 5])

    errors = _matrix_errors(_normalized(counts), counts, layer, ["none"] * 3 + ["soupx"] * 3)

    assert len(errors) == 2
    assert errors[0].startswith(f"X is not a normalization of {_LAYER} in 4 of 6 cells ")
    assert errors[1] == _NONE_LAYER_REMOVAL


def test_x_never_total_normalized_is_reported_with_the_comparison():
    counts = _many_counts(6)

    errors = _matrix_errors(np.log1p(counts), counts, declared=["soupx"] * 6)

    assert len(errors) == 2
    assert errors[0].startswith("X was log-transformed but never total-normalized: for 6 of 6 cells ")
    assert errors[1].startswith(f"{_LAYER} is missing, and {_COLUMN} says 6 'soupx' cells were corrected. ")


def test_removal_in_a_late_chunk_of_the_layer_names_its_cell():
    counts = _many_counts()
    layer = _lowered(counts, [_LATE_CELL])
    matrices = [_in_chunks_of_four(matrix) for matrix in (_normalized(layer), counts, layer)]

    errors = _matrix_errors(*matrices, declared=["none"] * 300)

    assert errors == [
        f"{_LAYER} has fewer counts than raw.X in 1 of 300 'none' cells (cell: cell_250). {_SET_THE_TOOL}"
    ]


def test_mixed_corrected_and_uncorrected_cells_with_a_correct_layer_validate_clean():
    counts = _wide_counts()
    desouped = _desouped(counts, gene=3, value=3)  # cell 1 holds 4 there in raw.X
    test_adata = _make_wide_adata(
        _normalize_counts(desouped.toarray()),
        counts,
        layers={DESOUPED_COUNTS_LAYER: desouped},
        declared=["none", "cellbender"],
    )

    is_valid, validator = _validate_from_fixture(test_adata)

    assert is_valid is True, validator.errors
    assert [warning for warning in validator.warnings if DESOUPED_COUNTS_LAYER in warning] == []


# --- gene_annotation_version (#710) ------------------------------------------
# Gene identifiers below are real and their release histories were measured
# against Ensembl's archive databases, so these fixtures assert facts rather
# than invented ones. ENSG00000141510 is TP53, present throughout.
_TP53 = "ENSG00000141510"
# First appears after r98; found in gray2022, which declares v87.
_POST_R98 = "ENSG00000288825"
# Retired at r105 and present again at r109 -- the reason the table stores
# intervals rather than one (first, last) pair.
_RESURRECTED = "ENSG00000288593"
# Present from r76 and retired at r102 -- the gene that makes a *late* declaration wrong.
_RETIRED_AT_102 = "ENSG00000130723"


def _version_adata(genes, version="v98", genome="GRCh38", organism="NCBITaxon:9606", n=2):
    obs = {"gene_annotation_version": [version] * n}
    if genome is not None:
        obs["reference_genome"] = [genome] * n
    if organism is not None:
        obs["organism_ontology_term_id"] = [organism] * n
    return anndata.AnnData(
        X=np.zeros((n, len(genes)), dtype=np.float32),
        obs=pd.DataFrame(obs, index=[f"cell_{i}" for i in range(n)]),
        var=pd.DataFrame(index=list(genes)),
    )


@pytest.mark.parametrize(
    ("value", "kind", "release"),
    [
        ("v98", "release", 98),
        ("98", "release", 98),
        ("v110", "release", 110),
        ("GCF_000001405.39", "assembly", None),
        ("GCF_000001405.25", "assembly", None),
        ("v75", "ambiguous", 75),
        ("v32", "ambiguous", 32),
        ("nan", "missing", None),
        ("Not available", "missing", None),
        ("", "missing", None),
        ("Ensembl 98-GENCODE 32", "uninterpretable", None),
    ],
)
def test_annotation_version_parses_exactly_or_declines(value, kind, release):
    parsed = parse_annotation_version(value)
    assert (parsed.kind, parsed.release) == (kind, release), parsed


def test_annotation_version_accession_assemblies():
    # .26 is the first GRCh38 accession; .25 and below are GRCh37 patches.
    assert parse_annotation_version("GCF_000001405.26").assembly == "GRCh38"
    assert parse_annotation_version("GCF_000001405.25").assembly == "GRCh37"


def test_annotation_version_silent_when_consistent():
    # TP53 exists in every release, so no release is ruled out by it.
    assert check_gene_annotation_version(_version_adata([_TP53], version="v98"), object_kind="source") == ([], [])


def test_annotation_version_too_early_names_the_genes():
    warnings, errors = check_gene_annotation_version(
        _version_adata([_TP53, _POST_R98], version="v87"), object_kind="source"
    )
    assert errors == []
    assert len(warnings) == 1, warnings
    assert _POST_R98 in warnings[0] and "did not exist in Ensembl r87" in warnings[0]


def test_annotation_version_too_late_is_reported_too():
    # Genes are retired as well as born, so the explaining releases are a window
    # and a declared release can fall after it. ENSG00000130723 exists r76-r102,
    # so r110 cannot have produced a file containing it. Nine prod declarations
    # are wrong in this direction; without a retired gene in the fixture the
    # too-late path is never exercised.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53, _RETIRED_AT_102], version="v110"), object_kind="source"
    )
    assert len(warnings) == 1, warnings
    assert _RETIRED_AT_102 in warnings[0], warnings[0]
    # The direction, not just the release number -- "r110" alone appears in any
    # message naming the declared value, including the too-early wording.
    assert "are not in Ensembl r110: they were retired before it" in warnings[0], warnings[0]


def test_annotation_version_later_declaration_is_allowed():
    # The gene content gives a lower bound; declaring something newer is legitimate.
    assert check_gene_annotation_version(_version_adata([_TP53, _POST_R98], version="v114"), object_kind="source") == (
        [],
        [],
    )


def test_annotation_version_assembly_mismatch():
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v98", genome="GRCh37"), object_kind="source"
    )
    assert any("name different assemblies" in w for w in warnings), warnings


@pytest.mark.parametrize("genome", ["GRCh37", " GRCh37 ", "\tGRCh37\n"])
def test_annotation_version_assembly_mismatch_survives_padded_genome(genome):
    """Whitespace in reference_genome must not drop the pair either.

    A padded name fails the _KNOWN_ASSEMBLIES membership test, so the pair was
    discarded and the version compared against nothing -- the same silent loss
    as a padded version, from the other column.
    """
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v98", genome=genome), object_kind="source"
    )
    assert any("name different assemblies" in w for w in warnings), warnings


def test_annotation_version_padded_genome_is_not_a_second_assembly():
    """Two spellings of one assembly are one assembly, in the count as well as the key.

    n_genomes decides whether the message names a cell count or just the column.
    Counting " GRCh37 " as distinct from "GRCh37" would make a file whose column
    does not vary look split, and the message would then attribute a partition
    to reference_genome that belongs to nothing -- the precise misreading that
    counter was added to prevent.
    """
    obs = pd.DataFrame(
        {
            "gene_annotation_version": ["v98"] * 4,
            "reference_genome": ["GRCh37", " GRCh37 ", "GRCh37", "GRCh37\n"],
            "organism_ontology_term_id": ["NCBITaxon:9606"] * 4,
        },
        index=[f"cell_{i}" for i in range(4)],
    )
    adata = anndata.AnnData(X=np.zeros((4, 1), dtype=np.float32), obs=obs, var=pd.DataFrame(index=[_TP53]))
    mismatch = [
        w for w in check_gene_annotation_version(adata, object_kind="source")[0] if "name different assemblies" in w
    ]
    assert len(mismatch) == 1, mismatch
    assert "obs['reference_genome'] is 'GRCh37'" in mismatch[0], mismatch[0]
    assert "cells pair it with" not in mismatch[0], mismatch[0]


def test_annotation_version_assembly_name_is_not_case_folded():
    """Stripping is not the same as normalising, and only stripping was intended.

    'grch37' is not a name the enum allows, and quietly accepting it here would
    let this check validate a value the column itself rejects -- so the pair is
    dropped and the enum keeps the error. Pinned because the padding fix sits one
    expression away from making this true by accident.
    """
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v98", genome="grch37"), object_kind="source"
    )
    assert not any("name different assemblies" in w for w in warnings), warnings


@pytest.mark.parametrize("version", ["v98", " v98 ", "\tv98\n"])
def test_annotation_version_assembly_mismatch_survives_padding(version):
    """Whitespace around the declared value must not lose the assembly comparison.

    The declared set is stripped before use, because parse_annotation_version
    strips and "v98" and " v98 " are one declaration -- but _assembly_pairs keyed
    on the raw column value, so the stripped lookup found nothing and the
    GRCh37/GRCh38 contradiction was skipped without a word. Silently dropping the
    one comparison that needs no reference data is the worst shape this failure
    could take, so every spelling is pinned rather than just the bare one.
    """
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=version, genome="GRCh37"), object_kind="source"
    )
    assert any("name different assemblies" in w for w in warnings), warnings


def test_annotation_version_accession_is_not_an_annotation():
    # The schema's own example is an accession (#719), so this is not the producer's error.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="GCF_000001405.39"), object_kind="source"
    )
    assert len(warnings) == 1 and "names a genome assembly rather than a gene annotation" in warnings[0]


def test_annotation_version_sub_76_refutation_needs_no_organism():
    # The refutation rests on ENSG identifiers and the human table alone, so it
    # must survive an absent organism column -- it was reachable only on the
    # human-confirmed path, and vanished on the 20 prod files that have none.
    # A stated non-human organism still silences it.
    genes = [_TP53, _POST_R98]
    human, _ = check_gene_annotation_version(_version_adata(genes, version="v75", genome=None), object_kind="source")
    unknown = _version_adata(genes, version="v75", genome=None, organism=None)
    mouse = _version_adata(genes, version="v75", genome=None, organism=None)
    mouse.obs["organism_ontology_term_id"] = ["NCBITaxon:10090"] * len(mouse.obs)
    assert "cannot have been in r75" in human[0], human
    assert check_gene_annotation_version(unknown, object_kind="source")[0] == human
    # The organism gates assembly claims, not dating, so a stated mouse organism
    # does not suppress a refutation resting on ENSG identifiers.
    assert check_gene_annotation_version(mouse, object_kind="source")[0] == human


def test_annotation_version_below_the_table_is_refuted_by_later_genes():
    # A gene first appearing above the table's floor did not exist at any earlier
    # release, covered or not -- so it rules out a sub-r76 declaration without
    # the GRCh37 data being shipped (#724). twigger2022 declares v75 and carries
    # 11 such genes.
    adata = _version_adata([_TP53, _POST_R98], version="v75", genome=None)
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    assert "did not exist until after Ensembl r76" in warnings[0], warnings[0]
    assert "cannot have been in r75" in warnings[0], warnings[0]


def test_annotation_version_below_the_table_without_later_genes_says_so():
    # With nothing to refute it, the limit is our coverage rather than the
    # declaration, and the message must say which.
    adata = _version_adata([_TP53], version="v75", genome=None)
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    assert "does not cover" in warnings[0], warnings[0]


def test_annotation_version_below_the_table_is_grch37_not_nonexistent():
    # v75 is a real release -- the last GRCh37 one. Saying "no such release" would
    # be false, and would hide the finding that actually applies.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v75", genome=None), object_kind="source"
    )
    assert len(warnings) == 1, warnings
    assert "GRCh37 annotation" in warnings[0] and "no such" not in warnings[0]


def test_annotation_version_pre_grch37_accession_claims_no_assembly():
    # .13-.25 are GRCh37 patches; .12 is NCBI36. Calling .12 GRCh37 would make a
    # genuinely wrong declaration compare clean against reference_genome GRCh37.
    assert parse_annotation_version("GCF_000001405.13").assembly == "GRCh37"
    assert parse_annotation_version("GCF_000001405.12").assembly is None
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="GCF_000001405.12", genome="GRCh37"), object_kind="source"
    )
    assert not any("name different assemblies" in w for w in warnings), warnings


def test_annotation_version_reports_each_declared_value_separately():
    # An integrated object legitimately spans several annotations, carried as
    # different cells holding different values -- the issue's "check each, report
    # per value". A joined value such as 'v75,v87,v98' is not the shape that takes:
    # the column holds one value per cell and the pattern rejects the joined form.
    adata = _version_adata([_TP53, _POST_R98], version="v87", n=2)
    adata.obs["gene_annotation_version"] = ["v87", "v93"]
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    dated = [w for w in warnings if "did not exist in Ensembl" in w]
    assert len(dated) == 2, warnings
    assert any("'v87'" in w and "r87" in w for w in dated), dated
    assert any("'v93'" in w and "r93" in w for w in dated), dated


def test_annotation_version_unknown_identifiers_reported_once_per_file():
    # The unknown-gene finding is about the gene list, not about any declared
    # value, so a file carrying two values must not get it twice.
    adata = _version_adata([_TP53, "ENSG99999999999"], version="v98")
    adata.obs["gene_annotation_version"] = ["v98", "v110"]
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert sum("none of the releases" in w for w in warnings) == 1, warnings


def test_annotation_version_settled_sub_76_still_compares_assemblies():
    # twigger2022 declares v75 against reference_genome GRCh38. GENCODE never
    # issued a 75, so the value can only be Ensembl r75 (GRCh37) -- and that
    # contradiction is one the issue names, so it must survive the ambiguity
    # handling rather than being silenced by it.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v75", genome="GRCh38"), object_kind="source"
    )
    assert any("name different assemblies" in w for w in warnings), warnings
    assert any("GRCh37 annotation" in w for w in warnings), warnings


def test_annotation_version_truly_ambiguous_makes_no_assembly_claim():
    # v32 is inside GENCODE's range, so no assembly can be asserted and no
    # mismatch may be reported against reference_genome.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v32", genome="GRCh38"), object_kind="source"
    )
    assert len(warnings) == 1 and "could be Ensembl r32 or GENCODE 32" in warnings[0], warnings


def test_annotation_version_gencode_number_is_not_called_grch37():
    # GENCODE names its releases the way Ensembl does, and GENCODE v32 is the
    # Cell Ranger 2020-A reference (= Ensembl r98, GRCh38). Reading it as Ensembl
    # r32 would report correct GRCh38 metadata as a GRCh37/GRCh38 mismatch.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v32", genome="GRCh38"), object_kind="source"
    )
    assert len(warnings) == 1, warnings
    assert "could be Ensembl r32 or GENCODE 32" in warnings[0]
    # No Ensembl equivalent is quoted: the two schemes only run a fixed distance
    # apart recently, so converting an old GENCODE number would be a false claim.
    assert "= Ensembl" not in warnings[0]
    assert "obs['reference_genome']" not in warnings[0]


def test_gencode_ceiling_tracks_the_ensembl_table_not_the_vendored_pin():
    # The vendored gene_info.yml records the GENCODE version cellxgene-schema
    # pinned, which lags what GENCODE has issued: it says 48 while the shipped
    # table reaches Ensembl r116, and r115/r116 are GENCODE 49/50. Reading the
    # ceiling from the pin made v49 and v50 Ensembl-only, hence GRCh37, hence a
    # false assembly mismatch on a valid GENCODE declaration.
    import yaml

    from hca_schema_validator._vendored.cellxgene_schema import env
    from hca_schema_validator.validator import _gene_release_intervals, _highest_gencode_release

    _, _, last_covered = _gene_release_intervals()
    with Path(env.GENE_INFO_YAML).open() as fh:
        pinned = int(yaml.safe_load(fh)["human"]["version"])
    ceiling = _highest_gencode_release()
    # Not "ceiling == last_covered - 66" -- that restates the function body and
    # can only fail if someone edits the constant. What matters is the relation
    # to the two sources: the ceiling tracks the Ensembl table, and never falls
    # behind the vendored pin the way reading the pin directly did.
    assert ceiling >= pinned, "the ceiling must not fall behind the vendored pin"
    assert last_covered - 70 < ceiling < last_covered, (ceiling, last_covered)
    # The releases the pin would have excluded stay ambiguous.
    for release in range(pinned + 1, ceiling + 1):
        warnings, _ = check_gene_annotation_version(
            _version_adata([_TP53], version=f"v{release}", genome="GRCh38"), object_kind="source"
        )
        assert len(warnings) == 1 and "could be Ensembl" in warnings[0], (release, warnings)


def test_annotation_version_duplicate_columns_do_not_raise():
    # A duplicated column name makes obs[name] a DataFrame, so .unique() raises
    # and the run reports "Unexpected validation error" over the real defect,
    # which the base validator already reports.
    adata = _version_adata([_TP53], version="v87")
    adata.obs = pd.concat([adata.obs, adata.obs[["gene_annotation_version"]]], axis=1)
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_ambiguity_stops_where_gencode_has_not_reached():
    # The ceiling is GENCODE's newest human release, derived from the shipped
    # Ensembl table (its last release minus 66) -- not from the vendored
    # gene_info.yml, which lags. Above the ceiling only Ensembl has issued the
    # number, so the value can only be an Ensembl release.
    highest = _highest_gencode_release()
    ambiguous, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{highest}", genome=None), object_kind="source"
    )
    settled, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{highest + 1}", genome=None), object_kind="source"
    )
    assert "could be Ensembl" in ambiguous[0]
    assert "could be Ensembl" not in settled[0]


def test_annotation_version_pre_grch37_releases_claim_no_assembly():
    # Verified against the archive's own database names, grouped by assembly
    # family: r48-r54 NCBI36, r55-r75 GRCh37, r76-r116 GRCh38, none with gaps.
    # So r55 is the first GRCh37 release and r54 and earlier used NCBI36 -- and
    # those older releases are served, under _36j through _36p, rather than
    # absent. An earlier revision called everything below r76 GRCh37, which this
    # pinned at v51.
    from hca_schema_validator.validator import _FIRST_GRCH37_RELEASE

    older, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{_FIRST_GRCH37_RELEASE - 1}", genome=None), object_kind="source"
    )
    grch37, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{_FIRST_GRCH37_RELEASE}", genome=None), object_kind="source"
    )
    assert "predates both" in older[0] and "is a GRCh37 annotation" not in older[0], older[0]
    assert "is a GRCh37 annotation" in grch37[0], grch37[0]
    # And claiming no assembly means no mismatch is reported against GRCh38.
    against_38, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{_FIRST_GRCH37_RELEASE - 1}", genome="GRCh38"), object_kind="source"
    )
    assert not any("name different assemblies" in w for w in against_38), against_38


def test_annotation_version_above_the_table_blames_the_reference_data():
    # A release newer than the shipped table is a gap in our reference data, not a
    # producer error: Ensembl keeps shipping releases after we regenerate.
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version="v999", genome=None), object_kind="source"
    )
    assert len(warnings) == 1, warnings
    assert "newer than this reference data covers" in warnings[0]


def test_annotation_version_ignores_non_human_ensg_lookalikes():
    # Gorilla identifiers are ENSGGOG..., so a prefix test would date them as human
    # and report every one of them as unknown to Ensembl.
    adata = _version_adata([_TP53, "ENSGGOG00000010861"], version="v98")
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_not_applicable_genome_is_not_a_different_assembly():
    # "not applicable" is one of reference_genome's own enum values; it declines to
    # name an assembly rather than naming one that disagrees.
    adata = _version_adata([_TP53], version="v98", genome="not applicable")
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_all_unknown_genes_says_it_once():
    # With nothing the table knows, there is nothing left to date: the second
    # message would read "0 of 0 remain unexplained".
    adata = _version_adata(["ENSG99999999999", "ENSG99999999998"], version="v98")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1 and "none of the releases" in warnings[0], warnings


def test_annotation_version_examples_are_drawn_from_the_counted_genes():
    # The count is of genes the table knows and the release predates; an identifier
    # no release contains has its own message, and must not pad these examples.
    adata = _version_adata([_TP53, _POST_R98, "ENSG99999999999"], version="v87")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    dated = next(w for w in warnings if "did not exist in Ensembl r87" in w)
    # Only _POST_R98 is both known to the table and absent at r87, so it is the
    # whole of the count and the whole of the examples. Asserting the identifier
    # rather than the arithmetic: examples are capped at three, so comparing the
    # count against how many are shown holds only while the count is below the
    # cap, which is not the case on any real file.
    # Two of the three ENSG ids are in the table; the third is unknown and is
    # excluded from the count, so it must be excluded from the total as well.
    assert "1 of this file's 2 known genes" in dated, dated
    assert _POST_R98 in dated
    assert "ENSG99999999999" not in dated
    # Some identifiers are unknown to the table, so a claim about the whole gene
    # set would contradict the unknown-identifiers warning alongside it.
    assert "This file's known genes are consistent with" in dated, dated


def test_annotation_version_leaves_format_to_the_schema_pattern():
    # 'Ensembl 98-GENCODE 32' is a format error from the pattern; repeating it as a
    # warning here would say the same thing more quietly.
    adata = _version_adata([_TP53], version="Ensembl 98-GENCODE 32")
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_dates_genes_without_an_organism_statement():
    # Dating rests on ENSG identifiers, which are human by construction, so it
    # needs no organism column. A blanket gate silenced 20 prod files that have
    # none -- 17 of them eye -- losing findings that were true of them.
    adata = _version_adata([_TP53, _POST_R98], version="v87", genome="GRCh38", organism=None)
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    assert "did not exist in Ensembl r87" in warnings[0], warnings[0]
    # ...but nothing assembly-shaped, since r87 means GRCh37 only for a human file.
    assert "assemblies" not in warnings[0] and "GRCh37" not in warnings[0], warnings[0]


@pytest.mark.parametrize("organism", [None, [None, None], ["unknown"] * 2, ["NA"] * 2, [""] * 2, ["Homo sapiens"] * 2])
def test_annotation_version_only_a_curie_is_a_claim_about_organism(organism):
    # A placeholder states nothing, so it is the same "we do not know" as an
    # absent column: dating runs on the ENSG ids, the assembly claim stays
    # gated. Treating any non-null value as a stated organism silenced the whole
    # check on a column of "unknown" while an absent one dated the genes.
    adata = _version_adata([_TP53, _POST_R98], version="v87", genome="GRCh37", organism=None)
    if organism is not None:
        adata.obs["organism_ontology_term_id"] = organism
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert any("did not exist in Ensembl r87" in w for w in warnings), (organism, warnings)
    assert not any("name different assemblies" in w for w in warnings), (organism, warnings)


def test_annotation_version_stated_non_human_does_not_silence_dating():
    # A stated non-human organism used to return early, which silenced findings
    # rather than adding any: ENSG identifiers are human by construction, so the
    # column cannot make a human gene stop being one, and a file whose taxon and
    # features disagree is already reported by the feature-id organism check.
    # Three mouse cells in two million were discarding the other two million.
    for organism in (["NCBITaxon:10090"] * 2, ["NCBITaxon:9606", "NCBITaxon:10090"]):
        adata = _version_adata([_TP53, _POST_R98], version="v87", genome="GRCh38", organism=None)
        adata.obs["organism_ontology_term_id"] = organism
        warnings, _ = check_gene_annotation_version(adata, object_kind="source")
        assert any("did not exist in Ensembl r87" in w for w in warnings), (organism, warnings)
        # ...but the assembly claim stays gated: r87 means GRCh37 only for human.
        assert not any("name different assemblies" in w for w in warnings), (organism, warnings)


def test_annotation_version_a_real_non_human_file_is_silent_anyway():
    # Nothing has to suppress it: a mouse file carries ENSMUSG features, the
    # ENSG match leaves nothing to date, and the check falls silent on its own.
    adata = _version_adata(["ENSMUSG00000102693", "ENSMUSG00000051951"], version="v98", genome="GRCm39", organism=None)
    adata.obs["organism_ontology_term_id"] = ["NCBITaxon:10090"] * len(adata.obs)
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_mouse_file_is_silent():
    # A real non-human file carries non-human features, so the ENSG filter
    # leaves nothing to date and the organism gate never has to catch it.
    adata = _version_adata(["ENSMUSG00000102693", "ENSMUSG00000051951"], version="v98", genome="GRCm39", organism=None)
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_needs_organism_stated_not_merely_not_contradicted():
    # _deep_check runs after schema errors are collected, so a mouse file whose
    # required organism column is missing or null still reaches this check. The
    # gate must require the positive statement: rejecting only an explicit
    # non-human value told such a file its GRCm39 reference contradicted r98.
    for organism in (None, [None, None], ["NCBITaxon:10090", None]):
        adata = _version_adata([_TP53], version="v98", genome="GRCm39", organism=None)
        if organism is not None:
            adata.obs["organism_ontology_term_id"] = organism
        assert check_gene_annotation_version(adata, object_kind="source") == ([], []), organism


def test_annotation_version_silent_on_non_human():
    adata = _version_adata([_TP53], version="v87", organism="NCBITaxon:10090")
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


@pytest.mark.parametrize(
    "sentinel", ["nan", "unknown", "Not available", "NA", "", "none", "not applicable", float("nan"), None]
)
def test_annotation_version_every_missing_sentinel_is_undeclared(sentinel):
    # A column of sentinels is not a declaration -- a real null that stays in
    # the column (float nan) included -- and neither is no column at all (None
    # here), so nothing is contradicted -- but the gene list is still
    # dated (#734). Every sentinel gets the same output, which is what the
    # file-level findings lacked when the filter was one hardcoded string.
    adata = _version_adata([_TP53, _RETIRED_AT_102], version=sentinel)
    if sentinel is None:
        del adata.obs["gene_annotation_version"]
    assert check_gene_annotation_version(adata, object_kind="source") == (
        ["obs['gene_annotation_version'] is not declared. This file's gene set is consistent with r76 to r102."],
        [],
    ), sentinel


def test_annotation_version_undeclared_window_keeps_resurrection_gaps():
    # The same runs rendering as the contradiction finding: a resurrected gene
    # punches a hole, and naming the releases in it would be wrong.
    adata = _version_adata([_RESURRECTED], version="nan")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert warnings == [
        "obs['gene_annotation_version'] is not declared. This file's gene set is consistent with "
        "r100 to r104 and r109 to r116."
    ]


def test_annotation_version_undeclared_reuses_the_file_level_findings():
    # Unknown identifiers and a gene list no release fits are reported exactly
    # as they are for a declared file; the undeclared branch adds only a window,
    # and there is none to add when no release fits.
    unknown = check_gene_annotation_version(
        _version_adata([_TP53, "ENSG99999999999"], version="nan"), object_kind="source"
    )[0]
    assert len(unknown) == 2, unknown
    assert "are in none of the releases" in unknown[0], unknown
    assert unknown[1] == (
        "obs['gene_annotation_version'] is not declared. This file's known genes are consistent with r76 to r116."
    )

    cannot_infer = (
        "obs['gene_annotation_version'] is not declared, and no release this reference data covers explains "
        "this file's genes, so it cannot be inferred."
    )
    no_fit = check_gene_annotation_version(
        _version_adata([_POST_R98, _RETIRED_AT_102], version="nan"), object_kind="source"
    )[0]
    assert len(no_fit) == 2, no_fit
    assert no_fit[0].startswith("No Ensembl release this reference data covers"), no_fit
    assert no_fit[1] == cannot_infer

    # Every identifier unknown to the table: the unknown-identifier finding says
    # why, and the undeclared value is still asked for.
    all_unknown = check_gene_annotation_version(
        _version_adata(["ENSG99999999999"], version="nan"), object_kind="source"
    )[0]
    assert len(all_unknown) == 2, all_unknown
    assert "are in none of the releases" in all_unknown[0], all_unknown
    assert all_unknown[1] == cannot_infer


def test_annotation_version_undeclared_without_human_genes():
    # Human cells with no ENSG identifiers to date: say the release cannot be
    # inferred. A file that does not state human cells was never going to have
    # any, so it stays silent.
    adata = _version_adata(["TP53", "ERCC-00002"], version="nan")
    assert check_gene_annotation_version(adata, object_kind="source") == (
        [
            "obs['gene_annotation_version'] is not declared, and this file has no human Ensembl gene ids "
            "to infer it from."
        ],
        [],
    )
    for organism in ("NCBITaxon:10090", None):
        adata = _version_adata(["ENSMUSG00000059552"], version="nan", organism=organism)
        assert check_gene_annotation_version(adata, object_kind="source") == ([], []), organism


def test_annotation_version_silent_with_nothing_to_read():
    # No annotation column, no organism, no genes: nothing declared and nothing
    # to date.
    adata = anndata.AnnData(obs=pd.DataFrame({"donor_id": ["d1"]}, index=["cell_0"]))
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


# The closing sentence each kind gets (#774). Spelled out rather than imported,
# so a change to the wording has to be made here as well.
_RULED_OUT = {
    "source": "This file is a source dataset -- one study, one annotation -- so the declared value cannot be correct.",
    "integrated": (
        "This file is an integrated object, so each declared value must match the source dataset its cells came from."
    ),
}
_NO_RELEASE = {
    "source": (
        "This file is a source dataset, so its gene list spans releases -- a reference that mixes them, or one built "
        "outside Ensembl."
    ),
    "integrated": (
        "This file is an integrated object, so this is expected: a union of sources annotated against different "
        "releases matches none of them, and each declared value must match the source dataset its cells came from."
    ),
}
# One case per site that appends a scope sentence: the fixture, the phrase that
# picks out the finding, and which sentence it ends with.
_SCOPE_SITES = {
    "no release fits the file": ([_POST_R98, _RETIRED_AT_102], "v110", "GRCh38", "comes closest", _NO_RELEASE),
    "declared release fits worse than the closest": (
        [_POST_R98, _RETIRED_AT_102, _RESURRECTED],
        "v76",
        "GRCh38",
        "more than the closest",
        _NO_RELEASE,
    ),
    "below the table, refuted by later genes": ([_TP53, _POST_R98], "v75", None, "cannot have been in r75", _RULED_OUT),
    "too early for the window that fits": ([_TP53, _POST_R98], "v98", "GRCh38", "consistent with r105", _RULED_OUT),
    "too late for the window that fits": ([_TP53, _RETIRED_AT_102], "v110", "GRCh38", "retired before it", _RULED_OUT),
}


@pytest.mark.parametrize("object_kind", ["source", "integrated"])
@pytest.mark.parametrize("site", list(_SCOPE_SITES))
def test_annotation_version_scope_sentence_follows_object_kind(site, object_kind):
    # Each finding ends with the one sentence its kind implies, and only that one (#774).
    genes, version, genome, needle, scope = _SCOPE_SITES[site]
    adata = _version_adata(genes, version=version, genome=genome)
    warnings, _ = check_gene_annotation_version(adata, object_kind=object_kind)
    finding = next(w for w in warnings if needle in w)
    assert finding.endswith(f". {scope[object_kind]}"), finding
    assert finding.count("This file is a") == 1, finding


@pytest.mark.parametrize("site", list(_SCOPE_SITES))
def test_annotation_version_verdict_does_not_depend_on_object_kind(site):
    # The kind chooses a sentence, never a finding: the same file yields the
    # same findings in the same order, differing only in the scope sentence.
    genes, version, genome, _, _ = _SCOPE_SITES[site]
    adata = _version_adata(genes, version=version, genome=genome)
    source, source_errors = check_gene_annotation_version(adata, object_kind="source")
    integrated, integrated_errors = check_gene_annotation_version(adata, object_kind="integrated")
    assert source_errors == integrated_errors == []
    translated = source
    for scope in (_RULED_OUT, _NO_RELEASE):
        translated = [w.replace(scope["source"], scope["integrated"]) for w in translated]
    assert translated == integrated
    assert source != integrated


def test_annotation_version_rejects_an_unknown_object_kind():
    with pytest.raises(ValueError, match="object_kind must be"):
        check_gene_annotation_version(_version_adata([_TP53]), object_kind="merged")  # type: ignore[arg-type]


def test_hca_validator_passes_its_object_kind_to_the_annotation_check():
    validator = HCAValidator(object_kind="integrated")
    validator.adata = _version_adata([_TP53, _POST_R98], version="v98")
    validator._check_gene_annotation_version()
    assert any(w.endswith(_RULED_OUT["integrated"]) for w in validator.warnings), validator.warnings


def test_annotation_version_undeclared_only_when_nothing_is_declared():
    # One declared value is a declaration: the file gets exactly the existing
    # contradiction finding and nothing from the undeclared branch.
    adata = _version_adata([_TP53, _POST_R98], version="v98")
    adata.obs["gene_annotation_version"] = ["v98", "nan"]
    assert check_gene_annotation_version(adata, object_kind="source") == (
        [
            f"obs['gene_annotation_version'] is 'v98', but 1 of this file's 2 genes did not exist in Ensembl r98: "
            f"they were defined after it -- for example {_POST_R98}. This file's gene set is consistent with "
            f"r105 to r116. This file is a source dataset -- one study, one annotation -- so the declared value "
            f"cannot be correct."
        ],
        [],
    )


def test_annotation_version_undeclared_prints_above_the_retired_identifier_blocks():
    # #734: like the other gene_annotation_version findings, the undeclared line
    # sits above the retired-identifier blocks once validate_adata has ordered
    # the warnings. ENSG00000112096 was renamed to ENSG00000291237.
    from .fixtures.hca_fixtures import adata

    adata = adata.copy()
    adata.obs["gene_annotation_version"] = "nan"
    index = ["ENSG00000112096", *adata.var.index[1:]]
    raw = adata.raw.to_adata()
    raw.var.index = index
    adata.var.index = index
    adata.raw = raw
    _, validator = _validate_from_fixture(adata)

    def position(fragment):
        return next(i for i, w in enumerate(validator.warnings) if fragment in w)

    undeclared = position("obs['gene_annotation_version'] is not declared.")
    assert undeclared < position("gene ID is not in GENCODE"), validator.warnings
    assert undeclared < position("Summary:"), validator.warnings


def test_annotation_version_undeclared_prose_keeps_the_routing_invariants():
    # Contract 5.6-5.7: the ordering rule and /curate-h5ad's routing match on
    # these phrases, so the new finding must not carry them.
    for genes in ([_TP53, _RETIRED_AT_102], ["TP53"], [_POST_R98, _RETIRED_AT_102]):
        for w in check_gene_annotation_version(_version_adata(genes, version="nan"), object_kind="source")[0]:
            for phrase in ("Feature ID '", "are not in the declared release", "did not exist in"):
                assert phrase not in w, (phrase, w)


def test_annotation_version_version_suffix_is_matched_not_split_off():
    # Splitting every id at its first dot turned a custom feature into a real
    # gene -- ENSG00000141510.beta became TP53 and was dated -- and collapsed
    # distinct ids such as mycustom.1 and mycustom.2 into one, understating the
    # excluded-feature count. Only Ensembl's numeric version suffix is stripped.
    from hca_schema_validator.validator import _HUMAN_ENSG_RE

    assert _HUMAN_ENSG_RE.match("ENSG00000141510.18").group(1) == _TP53
    assert _HUMAN_ENSG_RE.match(_TP53).group(1) == _TP53
    assert _HUMAN_ENSG_RE.match("ENSG00000141510.beta") is None
    assert _HUMAN_ENSG_RE.match("mycustom.1") is None
    assert _HUMAN_ENSG_RE.match("ENSGGOG00000010861") is None

    # The dotted custom id is not dated, and both custom ids still count as
    # separate excluded features.
    adata = _version_adata(["ENSG00000141510.beta", _POST_R98, "mycustom.1", "mycustom.2"], version="v87")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    assert "3 features excluded from release matching" in warnings[0], warnings[0]
    assert "1 of this file's 1 gene did not exist" in warnings[0], warnings[0]


def test_annotation_version_excluded_count_is_of_rejected_features():
    # Derived as len(features) - len(ensg), the count compared a list against a
    # set, so anything collapsing under de-duplication was reported as a feature
    # with no Ensembl release: duplicates, version variants, and _PAR_Y pairs are
    # all Ensembl genes. Counted as they are rejected now.
    def excluded(ids):
        warnings, _ = check_gene_annotation_version(_version_adata(ids, version="v87"), object_kind="source")
        return warnings[0] if warnings else ""

    assert "excluded from release matching" not in excluded([_TP53, _TP53, _TP53, _POST_R98])
    assert "excluded from release matching" not in excluded([f"{_TP53}.18", f"{_TP53}.19", _POST_R98])
    # Real non-Ensembl features are still counted, and the reason no longer
    # claims they have no Ensembl release -- _PAR_Y ids do.
    assert "2 features excluded from release matching" in excluded([_TP53, _POST_R98, "ERCC-00002", "ERCC-00003"])
    assert "2 features excluded from release matching" in excluded(
        [_TP53, "ENSG00000182378_PAR_Y", "ENSG00000185960_PAR_Y", _POST_R98]
    )


def test_annotation_version_trailing_newline_is_not_an_ensembl_id():
    # Python's "$" matches before a final newline, so match() normalised
    # "ENSG...\n" to TP53 and dated it. fullmatch is the contract.
    from hca_schema_validator.validator import _HUMAN_ENSG_RE

    assert _HUMAN_ENSG_RE.match(f"{_TP53}\n") is not None
    assert _HUMAN_ENSG_RE.fullmatch(f"{_TP53}\n") is None
    warnings, _ = check_gene_annotation_version(
        _version_adata([f"{_TP53}\n", _POST_R98], version="v87"), object_kind="source"
    )
    assert "1 of this file's 1 gene did not exist" in warnings[0], warnings[0]


def test_annotation_version_ignores_non_ensembl_features():
    # Spike-ins have no Ensembl release; left in, every release would fail to explain them.
    adata = _version_adata([_TP53, "ERCC-00096", "ERCC-00171"], version="v98")
    assert check_gene_annotation_version(adata, object_kind="source") == ([], [])


def test_annotation_version_reports_genes_no_release_knows():
    adata = _version_adata([_TP53, "ENSG99999999999"], version="v98")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    # Both ends of the covered range, and both readings. Naming only the upper
    # bound points the reader at a newer annotation, when a gene retired before
    # the lower bound is equally unknown to the table -- the likelier cause for a
    # low-numbered identifier.
    # Bounds read from the table, not pinned: the README documents regenerating
    # it when Ensembl ships a release, and a test that fails on a valid refresh
    # would make the documented workflow look broken.
    _, first_covered, last_covered = _gene_release_intervals()
    assert f"r{first_covered} to r{last_covered}" in warnings[0], warnings[0]
    assert f"newer than r{last_covered}" in warnings[0], warnings[0]
    assert f"older than r{first_covered}" in warnings[0], warnings[0]


def test_annotation_version_resurrection_gap_is_explained_and_excluded():
    # ENSG00000288593 exists r100-r104 and again r109-r116. Declaring r106 is
    # wrong, and the reason is neither "defined after" nor "retired before" --
    # counting only those two rendered "0 were defined after it and 0 retired
    # before it". The window must also exclude the hole: a min-max span would
    # say the file is consistent with r100 to r116, which contains the very
    # release being reported as wrong.
    adata = _version_adata([_TP53, _RESURRECTED], version="v106")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    assert len(warnings) == 1, warnings
    assert "retired before it and defined again later" in warnings[0], warnings[0]
    # Only the gap is asserted. The run after it ends at whatever release the
    # table covers, so pinning r116 would break on a regeneration that is valid.
    assert "consistent with r100 to r104 and r109 to r" in warnings[0], warnings[0]
    # The pair-only wording rendered this as "0 were defined after it and 0
    # retired before it"; neither clause may survive.
    assert "0 were defined after it" not in warnings[0], warnings[0]
    assert "0 retired before it" not in warnings[0], warnings[0]


def test_annotation_version_zero_is_not_a_release():
    # The relaxed pattern must still reject zero: neither scheme has a release 0,
    # so there is nothing for the check to be ambiguous between.
    assert parse_annotation_version("v00").kind == "uninterpretable"
    assert parse_annotation_version("GCF_000001405.0").kind == "uninterpretable"
    assert parse_annotation_version("v98").kind == "release"
    assert parse_annotation_version("GCF_000001405.40").kind == "assembly"


def test_annotation_version_no_release_names_the_unexplained_genes():
    # #710 asks for the minimum *and* the genes. _POST_R98 appears at r105 and
    # _RETIRED_AT_102 is gone by r103, so no release holds both -- and nothing
    # else in the output would name an identifier to investigate.
    adata = _version_adata([_POST_R98, _RETIRED_AT_102], version="v110")
    warnings, _ = check_gene_annotation_version(adata, object_kind="source")
    no_release = next(w for w in warnings if "comes closest" in w)
    assert "for example" in no_release, no_release
    # Not a disjunction: the closest release here is the table's floor (ties
    # resolve to the earliest), where the gene missing is the one not yet born
    # rather than the one already retired. Naming which is the point.
    assert _POST_R98 in no_release, no_release
    assert _RETIRED_AT_102 not in no_release, no_release


def test_first_grch38_release_is_not_read_off_the_table():
    # The shipped table happens to start at r76, but which release first carried
    # GRCh38 is a fact about Ensembl, not about our data. If the archive ever
    # stops serving r76 the table narrows, and reading the floor off it would
    # make the check announce r77 as the first GRCh38 release and call r76 a
    # GRCh37 annotation. The generator refuses to build such a table; this pins
    # the claim to the constant so both ends have to fail before that is said.
    from hca_schema_validator.validator import _FIRST_GRCH38_RELEASE, _gene_release_intervals

    _, first_covered, _ = _gene_release_intervals()
    assert first_covered == _FIRST_GRCH38_RELEASE
    warnings, _ = check_gene_annotation_version(
        _version_adata([_TP53], version=f"v{_FIRST_GRCH38_RELEASE - 1}", genome=None), object_kind="source"
    )
    assert f"Ensembl r{_FIRST_GRCH38_RELEASE} is the first GRCh38 release" in warnings[0], warnings[0]


def test_resurrected_gene_is_absent_between_its_runs():
    # ENSG00000288593 is retired at r105 and returns at r109. A flat (first, last)
    # pair would claim it existed throughout, and r106 would wrongly look valid.
    from hca_schema_validator.validator import _gene_release_intervals

    table, _, _ = _gene_release_intervals()
    runs = table.get(_RESURRECTED)
    assert runs is not None and len(runs) > 1, f"expected more than one run, got {runs}"
    assert not any(first <= 107 <= last for first, last in runs), runs


# ---------------------------------------------------------------------------
# Retired feature identifiers (#728)
# ---------------------------------------------------------------------------

# Real identifiers from the shipped event table, so a test that passes says
# something about the artifact the validator actually reads rather than about a
# fixture invented to match the code.
#
# ENSG00000112096 -> ENSG00000291237 is a plain rename, SOD2's old identifier.
_RENAMED = "ENSG00000112096"
_RENAMED_SUCCESSOR = "ENSG00000291237"
# ENSG00000132832 -> ENSG00000244558 is a merge: several old identifiers name it.
_MERGED = "ENSG00000132832"
_MERGED_SUCCESSOR = "ENSG00000244558"
# Retired at r113 with nothing recorded in its place.
_NO_SUCCESSOR = "ENSG00000002079"
# Split at r100 into three genes, all three in the allowed set. (Breast v1's one
# split identifier, ENSG00000258081, became two.)
_SPLIT = "ENSG00000183791"
# Split into genes none of which reach anything in the allowed gene set at any
# depth: 38 of the table's 94 splits have this shape once every branch is walked.
_SPLIT_OFF_REFERENCE = "ENSG00000221145"
# Split at r76 into two genes that Ensembl later brought back together as one.
# Following the branches makes this a rename, not a dead end; 2 of the table's
# 94 splits converge on a single current gene this way.
_SPLIT_CONVERGENT = "ENSG00000157828"
_SPLIT_CONVERGENT_END = "ENSG00000280969"
# Split into six, whose pieces split again before reaching six current genes.
# Stopping at the first split reported six dead ends; one level down reported a
# single survivor; only walking every branch finds all six.
_SPLIT_NESTED = "ENSG00000207553"
_SPLIT_NESTED_ENDS = (
    "ENSG00000283289",
    "ENSG00000283330",
    "ENSG00000283455",
    "ENSG00000283490",
    "ENSG00000283540",
    "ENSG00000283685",
)
# Replaced by a gene that is alive in Ensembl but annotated on an alt haplotype,
# so it is absent from the allowed gene set. 13 identifiers have this shape.
_OFF_REFERENCE = "ENSG00000237093"
# Replaced by an identifier that was then replaced again, so one hop is not enough.
_CHAINED = "ENSG00000229611"
_CHAIN_END = "ENSG00000236924"
# Replaced by an identifier that has itself since been retired, leaving nothing
# current to point at however far the chain is followed.
_CHAIN_ENDS_DEAD = "ENSG00000215924"
# A claimed replacement the genome does not support: chr8:107.25Mb becoming
# chr8:123.35Mb is not the same locus, whatever the bookkeeping says.
_REFUTED = "ENSG00000211995"
_REFUTED_SUCCESSOR = "ENSG00000283172"
# Same locus, redrawn: the old gene starts 4 bases before its successor and is
# otherwise contained in it. One of breast v1's three non-nesting pairs.
_REDRAWN = "ENSG00000231255"
_REDRAWN_SUCCESSOR = "ENSG00000233073"
# The successor's span lies inside the old gene's -- the reverse of the ordinary
# merge shape. 4 of the table's 1,239 resolvable replacements sit this way.
_OLD_CONTAINS_NEW = "ENSG00000185928"
# A current gene, for files that must contain something valid.
_CURRENT = "ENSG00000141510"
# Alive in Ensembl r83-r116 and absent from the allowed gene set: a patch-region
# gene. 7,470 genes are in this position; 3,231 of them appear in the prod corpus.
_PATCH_GENE = "ENSG00000282823"
# First issued after the reference's Ensembl release, on a primary chromosome.
# 87 genes are in this position and none appear in the prod corpus yet.
_NEWER_THAN_REFERENCE = "ENSG00000310578"


def _retired_adata(genes, raw=False):
    """A file carrying the given feature IDs, and optionally the same raw.var."""
    var = pd.DataFrame(index=pd.Index(list(genes), name="feature_id"))
    adata = anndata.AnnData(
        X=np.zeros((2, len(var)), dtype=np.float32),
        obs=pd.DataFrame(index=["cell1", "cell2"]),
        var=var,
    )
    if raw:
        adata.raw = adata
    return adata


def _finding(warnings, fragment):
    """The one warning containing a fragment, failing loudly when it is absent."""
    matched = [w for w in warnings if fragment in w]
    assert len(matched) == 1, f"expected exactly one warning containing {fragment!r}, got {warnings}"
    return matched[0]


def _rows(genes, gene):
    """The Details row for one identifier, which is where the per-gene facts are."""
    return _rows_of(_retired_adata(genes), gene)


def _rows_of(adata, gene):
    warnings, errors = check_retired_feature_ids(adata)
    assert errors == []
    details = _finding(warnings, "Details:")
    matched = [line for line in details.splitlines() if line.strip().startswith(gene)]
    assert len(matched) == 1, f"expected one row for {gene}, got {details}"
    return matched[0]


def _summary(genes):
    return _finding(check_retired_feature_ids(_retired_adata(genes))[0], "Summary:")


def test_retired_ids_silent_when_every_gene_is_current():
    assert check_retired_feature_ids(_retired_adata([_CURRENT])) == ([], [])


def test_retired_ids_silent_on_a_file_with_no_var():
    adata = anndata.AnnData(X=np.zeros((2, 0), dtype=np.float32), obs=pd.DataFrame(index=["c1", "c2"]))
    assert check_retired_feature_ids(adata) == ([], [])


def test_a_rename_names_its_successor():
    row = _rows([_CURRENT, _RENAMED], _RENAMED)
    assert f"-> {_RENAMED_SUCCESSOR}" in row and "[rename]" in row, row


def test_a_successor_already_in_the_file_needs_a_decision():
    """Renaming here would leave two columns under one name."""
    row = _rows([_MERGED, _MERGED_SUCCESSOR], _MERGED)
    assert "successor already in file" in row and "[review]" in row, row


def test_shared_successors_need_a_decision_too():
    """Renaming each is individually safe and collectively a collision.

    Breast v1 has nine such groups covering 21 identifiers; this is the smallest
    shape of one.
    """
    pair = sorted(g for g, e in _gene_id_events()[0].items() if tuple(e.successors) == (_MERGED_SUCCESSOR,))
    assert len(pair) > 1, pair
    for gene in pair:
        row = _rows(pair, gene)
        assert "successor shared" in row and "[review]" in row, row


def test_the_same_identifier_is_a_rename_when_its_successor_is_absent():
    """Same identifier, different file: the action is a fact about this file."""
    assert "[rename]" in _rows([_MERGED], _MERGED)


def test_no_successor_is_droppable():
    row = _rows([_NO_SUCCESSOR], _NO_SUCCESSOR)
    assert "retired; no successor" in row and "[drop]" in row, row


def test_a_split_is_not_offered_a_single_successor():
    """The pieces are named in the status, never one of them as the successor."""
    row = _rows([_SPLIT], _SPLIT)
    assert "split into ENSG" in row and "[drop or re-align]" in row, row
    assert "->" not in row, row


def test_details_columns_align_within_a_class_not_across_the_block():
    """A split's row names every piece; the rename rows above it are not padded to match."""
    warnings, _ = check_retired_feature_ids(_retired_adata([_RENAMED, _SPLIT_NESTED]))
    rename, split = (line for line in _finding(warnings, "Details:").splitlines()[1:])
    assert rename.index("[rename]") < split.index("[drop or re-align]"), (rename, split)


def test_a_chain_is_followed_to_its_end():
    """One hop would name an identifier CELLxGENE still rejects."""
    assert f"-> {_CHAIN_END}" in _rows([_CHAINED], _CHAINED)


def test_a_chain_ending_in_a_retired_gene_is_dropped_and_names_it():
    """Ensembl did record a successor; the row says so and names the gene whose
    retirement ended the chain, rather than claiming nothing was recorded."""
    row = _rows([_CHAIN_ENDS_DEAD], _CHAIN_ENDS_DEAD)
    assert f"{_CHAIN_ENDS_DEAD} -> ENSG" in row, row
    assert "replaced; successor since retired" in row and "[drop]" in row, row


def test_a_successor_off_the_allowed_set_is_dropped_not_renamed():
    """Ensembl replaced it, and the replacement is alive -- on a patch sequence."""
    row = _rows([_OFF_REFERENCE], _OFF_REFERENCE)
    assert "successor not in the allowed set" in row and "[drop]" in row, row
    # the successor is named, so the row can be checked against Ensembl ...
    assert f"{_OFF_REFERENCE} -> ENSG" in row, row
    # ... but its coordinates are not compared: it sits on a patch or alt
    # contig, where the comparison could only ever say "disjoint"
    assert "disjoint" not in row and "overlap" not in row, row


def test_a_split_whose_branches_converge_is_a_rename():
    """Ensembl split it into two and later brought both back as one gene.

    Stopping at the split reported two dead ends and told the curator to drop a
    column that has a current gene to point at.
    """
    row = _rows([_SPLIT_CONVERGENT], _SPLIT_CONVERGENT)
    assert f"-> {_SPLIT_CONVERGENT_END}" in row and "[rename]" in row, row


def test_a_convergent_split_whose_target_is_in_the_file_is_a_review_not_a_rename():
    """The collapsed split takes the ordinary collision rules, including this one."""
    row = _rows([_SPLIT_CONVERGENT, _SPLIT_CONVERGENT_END], _SPLIT_CONVERGENT)
    assert "successor already in file" in row and "[review]" in row, row
    assert "split; pieces rejoined as one gene" in row, row


def test_a_convergent_split_row_says_the_pieces_rejoined():
    row = _rows([_SPLIT_CONVERGENT], _SPLIT_CONVERGENT)
    assert "split; pieces rejoined as one gene" in row and "[rename]" in row, row


def test_a_suffixed_spelling_of_an_allowed_gene_is_versioned_whatever_the_table_says(monkeypatch):
    """40 table identifiers were retired after the allowed set's release and are
    still allowed. Written with a suffix, one is a suffix problem, not a retirement."""
    from hca_schema_validator import validator as v

    monkeypatch.setattr(v, "_gene_id_events", lambda: ({_CURRENT: v.GeneEvent("retired", (), None)}, {}))
    row = _rows([f"{_CURRENT}.2"], f"{_CURRENT}.2")
    assert "version suffix" in row and "[strip suffix]" in row, row
    assert "[drop]" not in row and "retired" not in row, row


def test_a_feature_that_only_starts_like_an_ensembl_id_is_not_classified():
    """Matched whole, not by prefix: ENSG00000141510.beta is a custom feature, not TP53."""
    warnings, _ = check_retired_feature_ids(_retired_adata(["ENSG00000141510.beta", _RENAMED]))
    details = _finding(warnings, "Details:")
    assert _RENAMED in details and "beta" not in details, details
    assert "1 gene ID is not in" in warnings[0], warnings[0]


def test_an_identifier_only_in_raw_var_is_classified():
    """The population is both dataframes, not var alone."""
    adata = _retired_adata([_CURRENT])
    adata.raw = _retired_adata([_CURRENT, _RENAMED])
    row = _rows_of(adata, _RENAMED)
    assert "[rename]" in row, row


def test_never_retired_classes_turn_on_the_allowed_set_release(monkeypatch):
    """First issued at r114 is excluded (it was there and the set left it out);
    at r115 it is newer; gone before the table's end with no event is unclassified."""
    from hca_schema_validator import validator as v

    gene = "ENSG00000000005"
    monkeypatch.setattr(v, "_gene_id_events", lambda: ({}, {}))
    for runs, expected in (([(114, 116)], "excluded"), ([(115, 116)], "newer"), ([(80, 100)], "unclassified")):
        monkeypatch.setattr(v, "_gene_release_intervals", lambda runs=runs: ({gene: runs}, 76, 116))
        assert v._never_retired_class(gene) == expected, (runs, expected)


def test_rows_that_disagree_on_an_identifier_are_refused(monkeypatch, tmp_path):
    """Two rows for one old id with different events is not the generator's output."""
    import gzip

    from hca_schema_validator import validator as v

    path = tmp_path / "events.csv.gz"
    with gzip.open(path, "wt") as fh:
        fh.write("# test\n")
        fh.write(
            "old_id,new_id,event,old_chrom,old_start,old_end,old_strand,old_release,new_chrom,new_start,new_end,new_strand\n"
        )
        fh.write("ENSG00000000001,ENSG00000000002,merged,1,10,20,1,100,1,10,30,1\n")
        fh.write("ENSG00000000001,ENSG00000000003,split,1,10,20,1,100,1,40,50,1\n")
    monkeypatch.setattr(v, "_EVENTS_PATH", path)
    with pytest.raises(ValueError, match="disagree"):
        v._gene_id_events.__wrapped__()


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (("1", 10, 20, 1), ("2", 10, 20, 1), "disjoint"),  # other chromosome, same coordinates
        (("1", 10, 20, 1), ("1", 10, 20, -1), "disjoint"),  # opposite strand, same coordinates
        (("1", 10, 20, 1), ("1", 20, 30, 1), "overlap"),  # touching at one base is shared
        (("1", 10, 20, 1), ("1", 21, 30, 1), "disjoint"),  # adjacent is not
        (("1", 10, 20, 1), ("1", 5, 25, 1), "new contains old"),
        (("1", 10, 20, 1), ("1", 12, 18, 1), "old contains new"),
    ],
)
def test_compare_spans_is_geometry_only(old, new, expected):
    from hca_schema_validator import validator as v

    assert v._compare_spans(old, new) == expected


def test_a_split_with_one_surviving_and_one_dead_branch_stays_a_split(monkeypatch):
    """One allowed terminal does not prove convergence.

    No identifier in the shipped table has this shape, so it is built: A split
    into B and C, B renamed to the allowed gene D, C retired. A rename to D
    would hand C's counts to D; this stays a split.
    """
    from hca_schema_validator import validator as v

    table = {
        "ENSG00000000001": v.GeneEvent("split", ("ENSG00000000002", "ENSG00000000003"), None),
        "ENSG00000000002": v.GeneEvent("renamed", (_CURRENT,), None),
        "ENSG00000000003": v.GeneEvent("retired", (), None),
    }
    monkeypatch.setattr(v, "_gene_id_events", lambda: (table, {}))
    warnings, _ = v.check_retired_feature_ids(_retired_adata(["ENSG00000000001"]))
    details = _finding(warnings, "Details:")
    row = next(line for line in details.splitlines() if "ENSG00000000001" in line)
    assert "split" in row and "[drop or re-align]" in row, row
    assert "[rename]" not in row, row


def test_a_dead_branch_below_a_split_piece_still_blocks_the_collapse(monkeypatch):
    """Convergence is asked of every branch at every depth, not of the endpoints.

    A split into B and C; B split again into the allowed gene D and a retired
    gene; C renamed to D. Every allowed terminal is D, so a test on terminals
    alone would collapse A to a rename and hand the retired branch's counts to
    D. Built, because no identifier in the shipped table has the shape.
    """
    from hca_schema_validator import validator as v

    table = {
        "ENSG00000000001": v.GeneEvent("split", ("ENSG00000000002", "ENSG00000000003"), None),
        "ENSG00000000002": v.GeneEvent("split", (_CURRENT, "ENSG00000000004"), None),
        "ENSG00000000003": v.GeneEvent("renamed", (_CURRENT,), None),
        "ENSG00000000004": v.GeneEvent("retired", (), None),
    }
    monkeypatch.setattr(v, "_gene_id_events", lambda: (table, {}))
    warnings, _ = v.check_retired_feature_ids(_retired_adata(["ENSG00000000001"]))
    row = next(line for line in _finding(warnings, "Details:").splitlines() if "ENSG00000000001" in line)
    assert f"split into {_CURRENT}" in row and "[drop or re-align]" in row, row
    assert "[rename]" not in row, row


def test_a_branch_ending_at_a_gene_off_the_allowed_set_also_blocks_the_collapse(monkeypatch):
    """A leaf that is alive but outside the allowed set is not the target either."""
    from hca_schema_validator import validator as v

    table = {
        "ENSG00000000001": v.GeneEvent("split", ("ENSG00000000002", "ENSG00000000003"), None),
        "ENSG00000000002": v.GeneEvent("renamed", (_CURRENT,), None),
        "ENSG00000000003": v.GeneEvent("renamed", ("ENSG00000000009",), None),  # alive, not allowed
    }
    monkeypatch.setattr(v, "_gene_id_events", lambda: (table, {}))
    warnings, _ = v.check_retired_feature_ids(_retired_adata(["ENSG00000000001"]))
    row = next(line for line in _finding(warnings, "Details:").splitlines() if "ENSG00000000001" in line)
    assert "split" in row and "[rename]" not in row, row


def test_a_nested_split_reaches_every_terminal():
    """Pieces that split again are followed to the genes they finally become.

    Stopping at the first split reported six dead ends; one level down, a single
    survivor. Only walking every branch finds the six current genes.
    """
    row = _rows([_SPLIT_NESTED], _SPLIT_NESTED)
    assert f"split into {', '.join(_SPLIT_NESTED_ENDS)}  [drop or re-align]" in row, row


def test_a_split_with_no_usable_pieces_is_dropped():
    """38 of the table's 94 splits reach nothing in the allowed gene set at any depth."""
    row = _rows([_SPLIT_OFF_REFERENCE], _SPLIT_OFF_REFERENCE)
    assert "split into ENSG" in row and "; none in the allowed set" in row and "[drop]" in row, row
    assert "->" not in row, row


def test_a_retired_id_is_named_as_the_file_writes_it():
    """A file writing ENSG00000112096.3 has no column called ENSG00000112096."""
    written = f"{_RENAMED}.3"
    assert written in _rows([written], written)


def test_a_version_suffix_is_its_own_class():
    row = _rows([f"{_CURRENT}.17"], f"{_CURRENT}.17")
    assert "version suffix" in row and "[strip suffix]" in row, row


def test_both_spellings_present_is_a_collision_not_a_strip():
    """Stripping the suffix would leave two columns under one name."""
    written = f"{_CURRENT}.17"
    row = _rows([_CURRENT, written], written)
    assert "bare ID also in file" in row and "[review]" in row, row


def test_two_suffixed_spellings_collide_with_each_other():
    """ENSG...17 and ENSG...18 with no bare form both strip to one name."""
    a, b = f"{_CURRENT}.17", f"{_CURRENT}.18"
    for written in (a, b):
        row = _rows([a, b], written)
        assert "other spellings in file" in row and "[review]" in row, row


def test_two_suffixed_spellings_of_a_newer_gene_collide_too():
    """The collision pass covers every class a suffixed feature can land in."""
    a, b = f"{_NEWER_THAN_REFERENCE}.1", f"{_NEWER_THAN_REFERENCE}.2"
    for written in (a, b):
        row = _rows([a, b], written)
        assert "other spellings in file" in row and "[review]" in row, row


def test_a_suffixed_newer_gene_is_never_told_nothing_to_do():
    """The gene is newer than the allowed set; the suffix is still a defect."""
    written = f"{_NEWER_THAN_REFERENCE}.2"
    row = _rows([written], written)
    assert "version suffix" in row and "[strip suffix]" in row, row
    assert "[none]" not in _summary([written]), _summary([written])


def test_an_identifier_outside_the_event_history_is_asked_about():
    row = _rows(["ENSG99999999999"], "ENSG99999999999")
    assert "no event recorded" in row and "[ask]" in row, row


def test_a_gene_the_allowed_set_excludes_is_not_called_unknown():
    """Alive in Ensembl since r83, absent from the allowed set: a patch-region gene.

    3,231 of these are in the prod corpus, across eight files.
    """
    row = _rows([_PATCH_GENE], _PATCH_GENE)
    assert "not on primary assembly" in row and "[drop]" in row, row


def test_a_gene_newer_than_the_allowed_set_needs_no_change():
    row = _rows([_NEWER_THAN_REFERENCE], _NEWER_THAN_REFERENCE)
    assert "issued after" in row and "[none]" in row, row


def test_non_human_features_are_left_to_the_base_validator():
    assert check_retired_feature_ids(_retired_adata([_CURRENT, "ERCC-00002", "ENSMUSG00000051951"])) == ([], [])


def test_coordinates_refute_a_claimed_replacement():
    """chr8:107.25Mb becoming chr8:123.35Mb is not the same locus."""
    assert "disjoint" in _rows([_REFUTED], _REFUTED)


def test_containment_is_named_by_direction():
    """The successor is the smaller span: said as geometry, not as a verdict."""
    row = _rows([_OLD_CONTAINS_NEW], _OLD_CONTAINS_NEW)
    assert "old contains new" in row, row
    assert "overlap" not in row and "disjoint" not in row, row


def test_a_redrawn_boundary_is_not_a_contradiction():
    """ENSG00000231255 starts 4 bases before its successor and is otherwise inside it."""
    row = _rows([_REDRAWN], _REDRAWN)
    assert "overlap" in row, row
    assert "disjoint" not in row, row


def test_the_summary_counts_each_class():
    summary = _summary([_RENAMED, _NO_SUCCESSOR, _SPLIT])
    assert "1  replaced; successor not in file" in summary and "[rename]" in summary, summary
    assert "retired; no successor" in summary and "[drop]" in summary, summary


def test_counts_are_over_identifiers_and_warnings_separately():
    """1,482 becomes 741 because var and raw.var hold the same identifiers."""
    warnings, _ = check_retired_feature_ids(_retired_adata([_RENAMED, _NO_SUCCESSOR], raw=True))
    assert "2 gene IDs are not in" in warnings[0], warnings[0]
    assert warnings[0].count("\n") == 0, warnings[0]


def test_only_the_actions_a_file_produces_are_defined():
    actions = _finding(check_retired_feature_ids(_retired_adata([_RENAMED]))[0], "Actions:")
    assert "[rename]" in actions, actions
    assert "[ask]" not in actions, actions


def test_the_report_is_a_few_blocks_however_many_identifiers():
    many = [f"ENSG0000000{n:04d}" for n in range(200)]
    warnings, _ = check_retired_feature_ids(_retired_adata([*many, _RENAMED, _NO_SUCCESSOR]))
    assert len(warnings) <= 4, [w[:60] for w in warnings]


def test_classified_identifiers_are_the_ones_with_a_details_row():
    """Every identifier in the Details block, and nothing else, is reported back."""
    warnings, _, classified = _retired_findings(_retired_adata([_RENAMED, _NO_SUCCESSOR], raw=True))
    assert classified == {_RENAMED, _NO_SUCCESSOR}
    details = _finding(warnings, "Details:")
    assert all(g in details for g in classified), details


def test_a_classified_warning_is_dropped_and_an_unclassified_one_kept():
    """A transgene warns for its own reasons and this check has no row for it."""
    pile = [
        f"Feature ID '{_RENAMED}' in 'var' not found in GENCODE v48 (Ensembl 114).",
        "Feature ID 'GFP' in 'var' not found in GENCODE v48 (Ensembl 114).",
        f"Feature ID '{_RENAMED}' in 'raw.var' not found in GENCODE v48 (Ensembl 114).",
        "Some other warning.",
    ]
    from hca_schema_validator import validator as v

    kept = v._drop_classified_warnings(pile, {_RENAMED})
    assert kept == [pile[1], pile[3]], kept


def test_the_findings_do_not_collide_with_the_annotation_version_routing():
    """/curate-h5ad routes gene_annotation_version findings by "are not in the
    declared release", and these print directly beside those."""
    warnings, _ = check_retired_feature_ids(_retired_adata([_RENAMED, _NO_SUCCESSOR]))
    # the phrase that routes there is "are not in the declared release"; the intro
    # says "are not in GENCODE v48", which is close enough to be worth pinning
    assert not [w for w in warnings if "are not in the declared" in w], warnings
    assert not [w for w in warnings if "did not exist in" in w], warnings


def test_the_findings_are_not_swept_up_with_the_pile():
    """validate_adata moves per-identifier warnings last by matching "Feature ID '"."""
    warnings, _ = check_retired_feature_ids(_retired_adata([_RENAMED, _NO_SUCCESSOR, _SPLIT]))
    assert warnings
    assert not [w for w in warnings if "Feature ID '" in w], warnings
