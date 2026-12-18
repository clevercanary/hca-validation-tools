"""Tests for HCACellAnnotationValidator (Phase 1 structural checks)."""

from __future__ import annotations

import anndata as ad
import h5py
import numpy as np
import pytest

from hca_schema_validator import HCACellAnnotationValidator
from hca_schema_validator.cell_annotation_validator import (
    LEGACY_LAYOUT_ERROR,
    NO_SETS_ERROR,
)
from hca_schema_validator.testing import create_cap_annotated_h5ad


@pytest.fixture
def cap_h5ad(tmp_path):
    return create_cap_annotated_h5ad(tmp_path / "cap.h5ad")


def _rewrite(path, mutate):
    adata = ad.read_h5ad(path)
    mutate(adata)
    adata.write_h5ad(path)
    return path


def _mutate_cap(adata, fn):
    """Apply ``fn`` to a copy of uns['cap_metadata'] and reassign it.

    Reassigning (rather than mutating in place) guarantees the change persists
    through ``write_h5ad``.
    """
    cap = dict(adata.uns["cap_metadata"])
    fn(cap)
    adata.uns["cap_metadata"] = cap


def test_happy_path(cap_h5ad):
    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is True
    assert v.errors == []
    assert v.warnings == []


def test_no_cellannotation_metadata_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(adata, lambda cap: cap.pop("cellannotation_metadata"))

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert NO_SETS_ERROR in v.errors


def test_legacy_toplevel_layout_errors(cap_h5ad):
    # Downgrade to the deprecated top-level layout: lift cap_metadata's keys to
    # the top level of uns and drop the wrapper.
    def mutate(adata):
        cap = dict(adata.uns.pop("cap_metadata"))
        for key, value in cap.items():
            adata.uns[key] = value

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert LEGACY_LAYOUT_ERROR in v.errors


def test_mixed_layout_errors(cap_h5ad):
    # A mixed file (nested cap_metadata AND a deprecated top-level key) is
    # rejected — the deprecated key must not slip through.
    def mutate(adata):
        adata.uns["cellannotation_schema_version"] = "1.0.0"

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert LEGACY_LAYOUT_ERROR in v.errors


def test_missing_cap_metadata_errors(tmp_path):
    # A file with no CAP at all gets NO_SETS_ERROR, not the legacy message.
    from hca_schema_validator.testing import create_labelable_h5ad

    path = create_labelable_h5ad(tmp_path / "no_cap.h5ad")
    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(path)) is False
    assert NO_SETS_ERROR in v.errors


def test_empty_metadata_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(adata, lambda cap: cap.update(cellannotation_metadata={}))

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert NO_SETS_ERROR in v.errors


def test_metadata_wrong_type_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(adata, lambda cap: cap.update(cellannotation_metadata="not-a-dict"))

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert any("must be a dict" in e for e in v.errors)


def test_missing_schema_version_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(adata, lambda cap: cap.pop("cellannotation_schema_version"))

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert any("cellannotation_schema_version" in e and "missing" in e for e in v.errors)


def test_malformed_schema_version_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(adata, lambda cap: cap.update(cellannotation_schema_version="not-a-version"))

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert any("semver" in e for e in v.errors)


def test_set_metadata_wrong_type_errors(cap_h5ad):
    def mutate(adata):
        _mutate_cap(
            adata,
            lambda cap: cap.update(cellannotation_metadata={"author_annotation": "not-a-dict"}),
        )

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert any("author_annotation" in e and "must be a dict" in e for e in v.errors)


def test_missing_required_obs_column_errors(cap_h5ad):
    def mutate(adata):
        adata.obs.drop(columns=["author_annotation--rationale"], inplace=True)

    _rewrite(cap_h5ad, mutate)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert any("author_annotation" in e and "author_annotation--rationale" in e for e in v.errors)


def test_validate_adata_resets_state(cap_h5ad, tmp_path):
    bad_path = tmp_path / "bad.h5ad"
    create_cap_annotated_h5ad(bad_path)
    _rewrite(bad_path, lambda a: _mutate_cap(a, lambda cap: cap.pop("cellannotation_metadata")))

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(bad_path)) is False
    assert v.errors

    assert v.validate_adata(str(cap_h5ad)) is True
    assert v.errors == []


def test_unreadable_file_errors(tmp_path):
    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(tmp_path / "nonexistent.h5ad")) is False
    assert any("Unable to read h5ad file" in e for e in v.errors)


def _add_layer(adata):
    adata.layers["counts"] = adata.X.copy()


def test_reads_no_matrix(cap_h5ad):
    _rewrite(cap_h5ad, _add_layer)
    # Each matrix becomes a group that claims csr_matrix and holds no arrays,
    # so reading the values of any of them raises.
    with h5py.File(cap_h5ad, "a") as f:
        for name in ("X", "raw/X", "layers/counts"):
            attrs = dict(f[name].attrs)
            del f[name]
            f.create_group(name).attrs.update(attrs)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is True
    assert v.errors == []


def _truncate(path):
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])


def _delete_obs(path):
    with h5py.File(path, "a") as f:
        del f["obs"]


def _store_uns_as_a_dataset(path):
    with h5py.File(path, "a") as f:
        del f["uns"]
        f.create_dataset("uns", data=np.arange(3)).attrs.update({"encoding-type": "array", "encoding-version": "0.2.0"})


@pytest.mark.parametrize("damage", [_truncate, _delete_obs, _store_uns_as_a_dataset])
def test_file_the_validator_cannot_read_errors(cap_h5ad, damage):
    damage(cap_h5ad)

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert len(v.errors) == 1
    assert v.errors[0].startswith("Unable to read h5ad file: ")


def test_file_without_uns_has_no_annotation_sets(cap_h5ad):
    with h5py.File(cap_h5ad, "a") as f:
        del f["uns"]

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert v.errors == [NO_SETS_ERROR]


def test_fixed_length_column_names_are_read(cap_h5ad):
    with h5py.File(cap_h5ad, "a") as f:
        names = list(f["obs"].attrs["column-order"])
        f["obs"].attrs["column-order"] = np.array(names, dtype="S")

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is True
    assert v.errors == []


def test_old_layout_obs_index_is_not_a_column(cap_h5ad):
    # anndata before 0.7 stored obs as one compound dataset whose first field is the index.
    with h5py.File(cap_h5ad, "a") as f:
        names = [name for name in f["obs"].attrs["column-order"] if name.startswith("author_annotation--")]
        del f["obs"]
        obs = np.zeros(4, dtype=[(name, "S8") for name in names])
        obs[names[0]] = np.arange(4).astype("S8")
        f.create_dataset("obs", data=obs)
        f.attrs.clear()
    with pytest.warns(ad.OldFormatWarning):
        assert names[0] not in ad.read_h5ad(cap_h5ad).obs.columns

    v = HCACellAnnotationValidator()
    assert v.validate_adata(str(cap_h5ad)) is False
    assert v.errors == [f"Annotation set 'author_annotation' is missing required obs column '{names[0]}'."]
