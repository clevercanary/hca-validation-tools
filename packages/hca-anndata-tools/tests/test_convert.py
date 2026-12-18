"""Tests for convert_cellxgene_to_hca."""

import json
import shutil
from pathlib import Path

import anndata as ad
import h5py

from hca_anndata_tools._io import encoding_of, obs_index_name
from hca_anndata_tools.convert import _slugify, convert_cellxgene_to_hca
from hca_anndata_tools.edit import set_uns
from hca_anndata_tools.inspect import check_schema_type
from hca_anndata_tools.sources import tracker_name
from hca_anndata_tools.testing import (
    create_cellxgene_h5ad,
    make_nullable_index,
    make_nullable_string_array,
    make_plain_string_column,
)
from hca_anndata_tools.write import EDIT_LOG_KEY, _compute_sha256, _is_timestamped

# --- _slugify ---


def test_slugify_basic():
    assert _slugify("Human Retina - RGC Subset") == "human-retina-rgc-subset"


def test_slugify_special_chars():
    assert _slugify("snRNA-seq (v3) of Human Retina") == "snrna-seq-v3-of-human-retina"


def test_slugify_truncates():
    long_title = "A" * 200
    result = _slugify(long_title, max_length=80)
    assert len(result) <= 80


def test_slugify_empty():
    assert _slugify("") == "untitled"


# --- convert_cellxgene_to_hca ---


def test_convert_basic(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    assert "error" not in result
    assert "output_path" in result
    assert "conversions" in result


def test_convert_provenance_cellxgene_preserved(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert "provenance" in written.uns
    assert "cellxgene" in written.uns["provenance"]
    source = written.uns["provenance"]["cellxgene"]
    assert source["schema_version"] == "7.1.0"
    assert "schema_reference" in source
    assert "citation" in source


def test_convert_reserved_keys_removed_from_uns(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert "schema_version" not in written.uns
    assert "schema_reference" not in written.uns
    assert "citation" not in written.uns


def test_convert_organism_broadcast_to_obs(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert "organism_ontology_term_id" in written.obs.columns
    assert "organism" in written.obs.columns
    assert (written.obs["organism_ontology_term_id"] == "NCBITaxon:9606").all()
    assert (written.obs["organism"] == "Homo sapiens").all()


def test_convert_organism_removed_from_uns(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert "organism_ontology_term_id" not in written.uns
    assert "organism" not in written.uns


def test_convert_label_columns_preserved(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    # obs labels
    assert "cell_type" in written.obs.columns
    assert "assay" in written.obs.columns
    assert "tissue" in written.obs.columns
    assert "observation_joinid" in written.obs.columns

    # var labels
    assert "feature_name" in written.var.columns
    assert "feature_reference" in written.var.columns


SLUG = "snrna-seq-of-human-retina-test-subset"


def _sha256(path: Path) -> str:
    return _compute_sha256(str(path))


def _edit_and_check(converted: str, edit_path: str | None = None) -> str:
    """Set study_pi through ``edit_path`` (default: the converted file); return the edit's path."""
    result = set_uns(edit_path or converted, "study_pi", ["Smith,John,A."])
    assert "error" not in result, result.get("error")
    assert result["editing"] == Path(converted).name
    log = json.loads(ad.read_h5ad(result["output_path"]).uns["provenance"][EDIT_LOG_KEY])
    assert [e["operation"] for e in log] == ["import_cellxgene", "set_uns"]
    return result["output_path"]


def _tracker_download(cellxgene_h5ad: Path, directory: Path) -> Path:
    directory.mkdir()
    path = directory / "example-r1-wip-1.h5ad"
    shutil.copy2(cellxgene_h5ad, path)
    return path


def test_convert_names_a_cellxgene_download_after_its_title_and_it_can_be_edited(cellxgene_h5ad):
    source_sha = _sha256(cellxgene_h5ad)
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert "error" not in result, result.get("error")
    assert result["output_path"] == str(cellxgene_h5ad.parent / f"{SLUG}.h5ad")
    edit = _edit_and_check(result["output_path"])
    assert Path(edit).name.startswith(f"{SLUG}-edit-")
    assert _sha256(cellxgene_h5ad) == source_sha


def test_convert_names_a_tracker_download_as_its_edit(cellxgene_h5ad, tmp_path):
    source = _tracker_download(cellxgene_h5ad, tmp_path / "tracker")
    source_sha = _sha256(source)
    result = convert_cellxgene_to_hca(str(source))

    assert "error" not in result, result.get("error")
    output = Path(result["output_path"])
    assert output.parent == source.parent
    assert output.name.startswith("example-r1-wip-1-edit-")
    assert _is_timestamped(str(output))

    edit = _edit_and_check(str(output), edit_path=str(source))
    assert check_schema_type(edit)["schema"] == "hca"
    assert tracker_name(Path(edit).name) == "example"
    assert _sha256(source) == source_sha


def test_convert_names_a_file_named_after_its_title_as_its_edit(cellxgene_h5ad):
    source = cellxgene_h5ad.rename(cellxgene_h5ad.parent / f"{SLUG}.h5ad")
    source_sha = _sha256(source)
    result = convert_cellxgene_to_hca(str(source))

    assert "error" not in result, result.get("error")
    assert Path(result["output_path"]).name.startswith(f"{SLUG}-edit-")
    _edit_and_check(result["output_path"])
    assert _sha256(source) == source_sha


def test_convert_strips_the_edit_suffix_before_comparing_with_the_title(cellxgene_h5ad):
    root = cellxgene_h5ad.parent / f"{SLUG}.h5ad"
    shutil.copy2(cellxgene_h5ad, root)
    source = cellxgene_h5ad.rename(cellxgene_h5ad.parent / f"{SLUG}-edit-2026-01-01-00-00-00.h5ad")

    result = convert_cellxgene_to_hca(str(source))

    assert "error" not in result, result.get("error")
    assert Path(result["output_path"]).name.startswith(f"{SLUG}-edit-")
    assert Path(result["output_path"]) != source


def test_convert_names_a_tracker_download_after_its_title_in_another_folder(cellxgene_h5ad, tmp_path):
    source = _tracker_download(cellxgene_h5ad, tmp_path / "tracker")
    out_dir = tmp_path / "converted"
    out_dir.mkdir()
    result = convert_cellxgene_to_hca(str(source), output_dir=str(out_dir))

    assert "error" not in result, result.get("error")
    assert result["output_path"] == str(out_dir / f"{SLUG}.h5ad")
    _edit_and_check(result["output_path"])


def test_convert_refuses_a_cellxgene_download_that_already_has_a_newer_edit(cellxgene_h5ad):
    """An edit of the download itself would be left out of ``<slug>.h5ad``."""
    edit = set_uns(str(cellxgene_h5ad), "study_pi", ["Smith,John,A."])
    assert "error" not in edit, edit.get("error")
    before = set(cellxgene_h5ad.parent.iterdir())

    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert result["error"].startswith("Refusing to convert:")
    assert Path(edit["output_path"]).name in result["error"]
    assert set(cellxgene_h5ad.parent.iterdir()) == before


def test_convert_treats_the_sources_own_folder_as_no_output_dir(cellxgene_h5ad, tmp_path):
    source = _tracker_download(cellxgene_h5ad, tmp_path / "tracker")
    same_folder = source.parent.parent / ".." / source.parent.parent.name / source.parent.name
    result = convert_cellxgene_to_hca(str(source), output_dir=str(same_folder))

    assert "error" not in result, result.get("error")
    assert Path(result["output_path"]).name.startswith("example-r1-wip-1-edit-")


def test_convert_refuses_when_the_title_file_exists(cellxgene_h5ad):
    existing = cellxgene_h5ad.parent / f"{SLUG}.h5ad"
    existing.write_bytes(b"not an h5ad, and must stay that way")
    existing_sha = _sha256(existing)
    before = set(cellxgene_h5ad.parent.iterdir())

    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert result["error"].startswith("Refusing to convert:")
    assert f"{SLUG}.h5ad already exists" in result["error"]
    assert "retry" not in result["error"]
    assert _sha256(existing) == existing_sha
    assert set(cellxgene_h5ad.parent.iterdir()) == before


def test_convert_refuses_a_converted_lineage_as_an_existing_title_file(cellxgene_h5ad):
    """``<slug>.h5ad`` with edits beside it is a lineage, not a leftover: the message says it exists."""
    first = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    assert "error" not in first, first.get("error")
    _edit_and_check(first["output_path"])

    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert f"{SLUG}.h5ad already exists" in result["error"]


def test_convert_refuses_a_second_conversion_of_one_download(cellxgene_h5ad, monkeypatch):
    """The title name is claimed with O_EXCL, so even a conversion racing past
    the up-front check cannot overwrite a finished one."""
    first = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    assert "error" not in first, first.get("error")
    first_sha = _sha256(Path(first["output_path"]))
    monkeypatch.setattr("hca_anndata_tools.convert._naming_error", lambda *_: None)

    second = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert f"{SLUG}.h5ad already exists" in second["error"]
    assert _sha256(Path(first["output_path"])) == first_sha


def test_convert_refuses_a_leftover_edit_of_the_title_file(cellxgene_h5ad):
    leftover = cellxgene_h5ad.parent / f"{SLUG}-edit-2026-04-07-08-20-50.h5ad"
    shutil.copy2(cellxgene_h5ad, leftover)
    before = set(cellxgene_h5ad.parent.iterdir())

    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))

    assert result["error"].startswith("Refusing to convert:")
    assert leftover.name in result["error"]
    assert set(cellxgene_h5ad.parent.iterdir()) == before


def test_convert_refuses_a_tracker_download_that_already_has_a_newer_edit(cellxgene_h5ad, tmp_path):
    source = _tracker_download(cellxgene_h5ad, tmp_path / "tracker")
    converted = convert_cellxgene_to_hca(str(source))
    assert "error" not in converted, converted.get("error")
    edit = _edit_and_check(converted["output_path"])
    before = set(source.parent.iterdir())

    result = convert_cellxgene_to_hca(str(source))

    assert result["error"].startswith("Refusing to convert:")
    assert Path(edit).name in result["error"]
    assert set(source.parent.iterdir()) == before


def test_convert_edit_log(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    assert len(log) == 1
    assert log[0]["operation"] == "import_cellxgene"
    assert "CellxGENE" in log[0]["description"]
    assert "conversions" in log[0]["details"]
    assert log[0]["details"]["source_schema_version"] == "7.1.0"


def test_convert_strips_sre_columns(cellxgene_h5ad):
    # Both columns exist in the CXG fixture per create_cellxgene_h5ad; HCA
    # forbids them (privacy — #370). The converter must drop them so the
    # output passes HCA validation. See #410.
    original = ad.read_h5ad(str(cellxgene_h5ad))
    assert "self_reported_ethnicity_ontology_term_id" in original.obs.columns
    assert "self_reported_ethnicity" in original.obs.columns

    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert "self_reported_ethnicity_ontology_term_id" not in written.obs.columns
    assert "self_reported_ethnicity" not in written.obs.columns


def test_convert_edit_log_records_sre_strip(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    log = json.loads(written.uns["provenance"][EDIT_LOG_KEY])
    details = log[0]["details"]
    # Set-equality so the test doesn't pin the iteration order of
    # _OBS_COLUMNS_TO_STRIP — coverage is "both columns recorded", not
    # "recorded in this specific order".
    assert set(details["obs_columns_stripped"]) == {
        "self_reported_ethnicity_ontology_term_id",
        "self_reported_ethnicity",
    }
    # Strip is also called out in the human-readable conversions list.
    assert any("HCA-forbidden obs columns" in c for c in details["conversions"])


def test_convert_expression_unchanged(cellxgene_h5ad):
    original = ad.read_h5ad(str(cellxgene_h5ad))
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert written.X.shape == original.X.shape
    assert written.n_obs == original.n_obs
    assert written.n_vars == original.n_vars


def test_convert_title_preserved_in_uns(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    written = ad.read_h5ad(result["output_path"])

    assert written.uns["title"] == "snRNA-seq of Human Retina - Test Subset"


def test_convert_bad_path():
    result = convert_cellxgene_to_hca("/nonexistent/file.h5ad")
    assert "error" in result


def test_convert_rejects_non_cellxgene(sample_h5ad_for_write):
    """Non-cellxgene file (no schema_version in uns) is rejected."""
    adata = ad.read_h5ad(str(sample_h5ad_for_write))
    del adata.uns["schema_version"]
    no_sv_path = sample_h5ad_for_write.parent / "no-schema-version.h5ad"
    adata.write_h5ad(no_sv_path)

    result = convert_cellxgene_to_hca(str(no_sv_path))
    assert "error" in result
    assert "CellxGENE" in result["error"]


def test_convert_rejects_old_cellxgene_schema(cellxgene_h5ad):
    """CellxGENE schema < 6.0 is rejected."""
    adata = ad.read_h5ad(str(cellxgene_h5ad))
    adata.uns["schema_version"] = "5.1.0"
    old_path = cellxgene_h5ad.parent / "old-schema.h5ad"
    adata.write_h5ad(old_path)

    result = convert_cellxgene_to_hca(str(old_path))
    assert "error" in result
    assert "6.0+" in result["error"]


def test_convert_missing_title(cellxgene_h5ad):
    """File without a title in uns returns an error."""
    adata = ad.read_h5ad(str(cellxgene_h5ad))
    del adata.uns["title"]
    no_title_path = cellxgene_h5ad.parent / "no-title.h5ad"
    adata.write_h5ad(no_title_path)

    result = convert_cellxgene_to_hca(str(no_title_path))
    assert "error" in result
    assert "title" in result["error"].lower()


def test_convert_returns_source_and_title(cellxgene_h5ad):
    result = convert_cellxgene_to_hca(str(cellxgene_h5ad))
    assert result["source"] == cellxgene_h5ad.name
    assert result["title"] == "snRNA-seq of Human Retina - Test Subset"


def test_convert_normalizes_a_nullable_string_array_file(tmp_path):
    """The encoding that used to kill this tool at its first step.

    convert copies the source and transplants changed elements, so the
    source's nullable elements survive the copy — and since #641 they are
    normalized to plain string-array on the way out, per the contract's
    copy-and-transplant row: the file it writes contains only profile
    encodings.
    """
    path = create_cellxgene_h5ad(tmp_path / "cxg.h5ad")
    make_nullable_index(path)

    result = convert_cellxgene_to_hca(str(path))

    assert "error" not in result, result.get("error")
    assert Path(result["output_path"]).exists()
    assert "obs/_index" in result["encodings_normalized"]
    with h5py.File(result["output_path"]) as f:
        obs = f["obs"]
        idx = obs[obs_index_name(obs)]
        assert isinstance(idx, h5py.Dataset)
        assert encoding_of(idx) == "string-array"


def test_convert_refuses_a_masked_element_and_leaves_no_output(tmp_path):
    """A masked string has no plain representation — the normalization pass
    refuses by name, and the claimed output is removed, not left as a
    partially normalized file wearing the -edit- name."""
    path = create_cellxgene_h5ad(tmp_path / "cxg_masked.h5ad")
    with h5py.File(path, "r+") as f:
        n = f["obs"][f["obs"].attrs.get("_index", "_index")].shape[0]
        make_plain_string_column(f["obs"], "batch", ["b1"] * n)
        make_nullable_string_array(f["obs"], "batch", masked=1)

    before = set(tmp_path.iterdir())
    result = convert_cellxgene_to_hca(str(path))

    assert "error" in result
    assert "masked (null) string value" in result["error"]
    assert "obs/batch" in result["error"]
    assert set(tmp_path.iterdir()) == before


def test_convert_ignores_a_masked_column_it_strips_anyway(tmp_path):
    """The pre-copy masked scan must not be stricter than the pipeline it
    fronts for: a masked value in a column the SRE strip deletes never
    reaches the output, so it must not refuse the convert."""
    path = create_cellxgene_h5ad(tmp_path / "cxg_masked_sre.h5ad")
    with h5py.File(path, "r+") as f:
        n = f["obs"][f["obs"].attrs.get("_index", "_index")].shape[0]
        make_plain_string_column(f["obs"], "self_reported_ethnicity_ontology_term_id", ["e1"] * n)
        make_nullable_string_array(f["obs"], "self_reported_ethnicity_ontology_term_id", masked=1)

    result = convert_cellxgene_to_hca(str(path))

    assert "error" not in result, result.get("error")
    with h5py.File(result["output_path"]) as f:
        assert "self_reported_ethnicity_ontology_term_id" not in f["obs"]


def test_convert_ignores_a_masked_column_the_uns_broadcast_overwrites(tmp_path):
    """The transplant overwrites the _UNS_TO_OBS broadcast columns wholesale
    (organism, organism_ontology_term_id), so a masked value in one never
    reaches the output and must not refuse the convert — the preflight is
    never stricter than the pipeline it fronts for."""
    path = create_cellxgene_h5ad(tmp_path / "cxg_masked_organism.h5ad")
    with h5py.File(path, "r+") as f:
        n = f["obs"][f["obs"].attrs.get("_index", "_index")].shape[0]
        make_plain_string_column(f["obs"], "organism", ["Homo sapiens"] * n)
        make_nullable_string_array(f["obs"], "organism", masked=1)

    result = convert_cellxgene_to_hca(str(path))

    assert "error" not in result, result.get("error")
    with h5py.File(result["output_path"]) as f:
        organism = f["obs/organism"]
        assert isinstance(organism, h5py.Group) and "categories" in organism  # the broadcast categorical


def test_convert_refuses_a_masked_broadcast_column_before_the_copy(tmp_path, monkeypatch):
    """The broadcast overwrite only covers uns keys actually present: with
    uns['organism'] absent, a masked obs['organism'] survives the copy
    untouched, so the preflight must refuse before the multi-gigabyte copy
    is paid for (contract principle 7) — not at the post-copy backstop."""
    path = create_cellxgene_h5ad(tmp_path / "cxg_masked_orphan_organism.h5ad")
    with h5py.File(path, "r+") as f:
        del f["uns/organism"]
        n = f["obs"][obs_index_name(f["obs"])].shape[0]
        make_plain_string_column(f["obs"], "organism", ["Homo sapiens"] * n)
        make_nullable_string_array(f["obs"], "organism", masked=1)

    copies: list[tuple] = []
    real_copy2 = shutil.copy2
    monkeypatch.setattr(
        "hca_anndata_tools.convert.shutil.copy2",
        lambda *args, **kwargs: copies.append(args) or real_copy2(*args, **kwargs),
    )

    result = convert_cellxgene_to_hca(str(path))

    assert "obs/organism" in result.get("error", ""), result
    assert "masked" in result["error"]
    assert copies == []
