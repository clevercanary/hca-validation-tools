"""
Tests for data dictionary generation: the folding of bionetwork subclass slots into their base class with a
`bioNetworks` annotation, and (#548) how a slot maps to an attribute, pinned against a small fixed schema.
"""

import json
import re
import textwrap
from collections import Counter

import pytest
from hca_metadata_schema import TIER_2_SCHEMA_PATH
from linkml.validator import Validator
from linkml.validator.plugins import JsonschemaValidationPlugin
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model import Example, SlotDefinition

from hca_validation.data_dictionary.generate_dictionary import (
    TIER_2_LAYOUT_PATH,
    generate_dictionary,
    generate_tier_1_dictionary,
    generate_tier_2_dictionary,
    load_layout,
    load_schemas,
    slot_to_attribute,
    transform_layout_to_data_dictionary,
    transform_schema_to_data_dictionary,
)
from hca_validation.schema_utils.schema_utils import (
    _annotation_value,
    get_bionetwork_keys,
    get_bionetwork_subclasses,
    get_entry_sheet_optional_slots,
)

_CXG = "https://example.org/cxg"


@pytest.fixture(scope="module")
def data_dictionary(schemaview):
    return transform_schema_to_data_dictionary(schemaview, _CXG)


def _attribute(data_dictionary, class_name, attribute_name):
    entity_class = next(c for c in data_dictionary["classes"] if c["name"] == class_name)
    return next(a for a in entity_class["attributes"] if a["name"] == attribute_name)


def _schemaview(tmp_path, classes):
    """Build a SchemaView for a small schema with a Dataset base class and the given subclasses."""
    schema = textwrap.dedent(
        """
        id: https://example.org/test
        name: test
        prefixes:
          linkml: https://w3id.org/linkml/
        default_range: string
        imports:
          - linkml:types
        enums:
          BioNetwork:
            permissible_values:
              gut: {}
              heart: {}
              lung: {}
        slots:
          title:
            required: true
          shared_field:
            required: true
          gut_field: {}
        classes:
          Dataset:
            slots:
              - title
        """
    ) + textwrap.indent(textwrap.dedent(classes), "  ")
    path = tmp_path / "schema.yaml"
    path.write_text(schema)
    return SchemaView(str(path))


# The three slots only bionetwork subclasses add, as the HCA Data Portal's tier-1.json scopes them.
@pytest.mark.parametrize(
    ("class_name", "attribute_name", "networks"),
    [
        ("dataset", "doublet_detection", ["adipose", "gut", "musculoskeletal"]),
        ("sample", "radial_tissue_term", ["gut"]),
        ("sample", "dissociation_protocol", ["adipose", "gut"]),
    ],
)
@pytest.mark.parametrize("dictionary", ["data_dictionary", "tier_1_dictionary"])
def test_bionetwork_slots_are_folded(request, dictionary, class_name, attribute_name, networks):
    attribute = _attribute(request.getfixturevalue(dictionary), class_name, attribute_name)
    assert attribute["annotations"]["bioNetworks"] == networks
    assert attribute["annotations"]["annDataLocation"] == "obs"
    assert attribute["annotations"]["tier"] == "Tier 1"
    assert attribute["required"] is True


@pytest.mark.parametrize("dictionary", ["data_dictionary", "tier_1_dictionary"])
def test_ambient_count_correction_is_a_required_cell_field_for_every_network(schemaview, request, dictionary):
    # #839: per cell, on Cell, so every network requires it. The networks' deprecated dataset-sheet column is not shown.
    entries = request.getfixturevalue(dictionary)
    attribute = _attribute(entries, "cell", "ambient_count_correction")
    assert attribute["required"] is True
    assert attribute["annotations"]["annDataLocation"] == "obs"
    assert attribute["annotations"]["bioNetworks"] == list(get_bionetwork_keys(schemaview))
    assert attribute["values"] == "none; soupx; cellbender; decontx; other; unknown"
    dataset = next(c for c in entries["classes"] if c["name"] == "dataset")
    assert "ambient_count_correction" not in {a["name"] for a in dataset["attributes"]}


@pytest.mark.parametrize("attribute_name", ["library_preparation_batch", "library_sequencing_run"])
def test_library_slots_are_strongly_recommended(data_dictionary, attribute_name):
    # The only two fields the portal's tier-1.json marks strongly recommended, as the h5ad validator does (#761).
    assert _attribute(data_dictionary, "sample", attribute_name)["required"] == "strongly recommended"


def test_title_is_required_with_entry_sheet_relaxation(data_dictionary):
    # #836: h5ad files require title; entry sheets may leave it blank, which the core dictionary says (#914).
    title = _attribute(data_dictionary, "dataset", "title")
    assert title["required"] is True
    assert title["annotations"]["tier"] == "Tier 1"
    assert title["annotations"]["entrySheetRequired"] is False


def test_core_marks_exactly_the_slots_entry_sheets_relax(schemaview, data_dictionary):
    for class_name in ["Dataset", "Donor", "Sample", "Cell"]:
        marked = {
            name: a["annotations"]["entrySheetRequired"]
            for name, a in _attributes(data_dictionary, class_name).items()
            if "entrySheetRequired" in a["annotations"]
        }
        relaxed = get_entry_sheet_optional_slots(schemaview, class_name).union(
            *(
                get_entry_sheet_optional_slots(schemaview, sub)
                for sub in get_bionetwork_subclasses(schemaview, class_name)
            )
        )
        assert marked == dict.fromkeys(relaxed, False), class_name


def test_tier_1_never_carries_entry_sheet_relaxation(tier_1_dictionary):
    # The portal shows the `required` level only.
    assert not [
        a["name"]
        for c in tier_1_dictionary["classes"]
        for a in c["attributes"]
        if "entrySheetRequired" in a["annotations"]
    ]


def test_real_schema_shows_display_ranges(schemaview, data_dictionary):
    # #762: the portal shows `string` for enums and classes, and `decimal` for cell_viability_percentage.
    assert _attribute(data_dictionary, "sample", "cell_viability_percentage")["range"] == "decimal"
    assert _attribute(data_dictionary, "dataset", "contact_email")["range"] == "string"
    named = set(schemaview.all_enums()) | set(schemaview.all_classes())
    assert not [a["name"] for c in data_dictionary["classes"] for a in c["attributes"] if a["range"] in named]


def test_no_schema_text_ends_in_whitespace(schemaview):
    # Checks the YAML rather than the dictionary, whose generator strips it; a block scalar written `|` or `>` keeps
    # a trailing newline that the generated models carry too (#762).
    padded = []
    for class_name in schemaview.all_classes():
        for slot in schemaview.class_induced_slots(class_name):
            texts = [slot.title, slot.description, *slot.comments, *slot.notes, *(e.value for e in slot.examples)]
            if any(text is not None and text != text.rstrip() for text in texts):
                padded.append(f"{class_name}.{slot.name}")
    assert not padded, f"trailing whitespace: {', '.join(padded)}"


def test_core_slots_have_every_network(data_dictionary):
    networks = _attribute(data_dictionary, "dataset", "title")["annotations"]["bioNetworks"]
    assert len(networks) == 18
    assert "oral-and-craniofacial" in networks
    assert networks == sorted(networks)


def test_every_attribute_has_bionetworks(data_dictionary):
    for entity_class in data_dictionary["classes"]:
        for attribute in entity_class["attributes"]:
            assert attribute["annotations"]["bioNetworks"], f"{entity_class['name']}.{attribute['name']}"


# Fields the dictionary may emit without an annDataLocation: dataset_id is Dataset's identifier
# and Donor's and Sample's foreign key, and the tracker supplies it rather than the h5ad
_UNLOCATED_ATTRIBUTES = {"dataset_id"}


def test_every_attribute_has_anndata_location(data_dictionary):
    missing = [
        f"{entity_class['name']}.{attribute['name']}"
        for entity_class in data_dictionary["classes"]
        for attribute in entity_class["attributes"]
        if attribute["name"] not in _UNLOCATED_ATTRIBUTES
        and attribute["annotations"].get("annDataLocation") not in {"obs", "uns"}
    ]
    assert not missing, f"no annDataLocation of obs or uns: {', '.join(missing)}"


def test_attributes_stay_sorted_by_name(data_dictionary):
    for entity_class in data_dictionary["classes"]:
        names = [attribute["name"] for attribute in entity_class["attributes"]]
        assert names == sorted(names), entity_class["name"]


def test_slot_added_by_several_subclasses_is_folded_once(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        LungDataset:
          is_a: Dataset
          annotations:
            bioNetwork: lung
          slots:
            - shared_field
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slots:
            - shared_field
            - gut_field
        """,
    )
    (dataset,) = transform_schema_to_data_dictionary(schemaview, _CXG)["classes"]
    by_name = {attribute["name"]: attribute for attribute in dataset["attributes"]}

    assert list(by_name) == ["gut_field", "shared_field", "title"]
    assert by_name["shared_field"]["annotations"]["bioNetworks"] == ["gut", "lung"]
    assert by_name["shared_field"]["required"] is True
    assert by_name["gut_field"]["annotations"]["bioNetworks"] == ["gut"]
    assert by_name["title"]["annotations"]["bioNetworks"] == ["gut", "heart", "lung"]


def test_another_class_listing_a_network_slot_does_not_count(tmp_path):
    # GutDataset adds gut_field to Dataset; listing it under another class's section doesn't list it for Dataset.
    _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slots:
            - gut_field
        Other:
          slots:
            - gut_field
        """,
    )
    layout = _layout(
        tmp_path,
        "DatasetSection:\n  mixins: [Dataset]\n  slots: [title]\n"
        "OtherSection:\n  mixins: [Other]\n  slots: [gut_field]\n",
    )
    with pytest.raises(ValueError, match="No section lists gut_field, which networks add to Dataset"):
        transform_layout_to_data_dictionary(*load_schemas(tmp_path / "schema.yaml", layout))


def test_layout_leaving_out_a_network_slot_is_refused(tmp_path):
    # A network's field the layout forgets would otherwise vanish from the dictionary.
    _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slots:
            - gut_field
        """,
    )
    layout = _layout(tmp_path, "DatasetSection:\n  mixins: [Dataset]\n  slots: [title]\n")
    with pytest.raises(ValueError, match="No section lists gut_field, which networks add to Dataset"):
        transform_layout_to_data_dictionary(*load_schemas(tmp_path / "schema.yaml", layout))


def test_unknown_bionetwork_key_is_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: guts
          slots:
            - gut_field
        """,
    )
    with pytest.raises(ValueError, match="'guts', which is not in the BioNetwork enum"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


def test_subclass_without_bionetwork_is_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          slots:
            - gut_field
        """,
    )
    with pytest.raises(ValueError, match="GutDataset extends Dataset but has no bioNetwork annotation"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


def test_conflicting_definitions_are_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        LungDataset:
          is_a: Dataset
          annotations:
            bioNetwork: lung
          slots:
            - gut_field
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slots:
            - gut_field
          slot_usage:
            gut_field:
              required: true
        """,
    )
    with pytest.raises(ValueError, match="define 'gut_field' differently"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


def test_subclass_relaxing_a_base_slot_is_refused(tmp_path):
    # One attribute can't say "optional on gut entry sheets, required elsewhere" (#914).
    schemaview = _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slot_usage:
            title:
              annotations:
                entrySheetRequired: false
        """,
    )
    with pytest.raises(ValueError, match="GutDataset changes Dataset's 'title'"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


_RELAXED_GUT_FIELD = """
GutDataset:
  is_a: Dataset
  annotations:
    bioNetwork: gut
  slots:
    - shared_field
  slot_usage:
    shared_field:
      annotations:
        entrySheetRequired: false
"""


def test_slot_a_subclass_adds_keeps_its_relaxation(tmp_path):
    schemaview = _schemaview(tmp_path, _RELAXED_GUT_FIELD)
    shared_field = _attribute(transform_schema_to_data_dictionary(schemaview, _CXG), "dataset", "shared_field")
    assert shared_field["annotations"] == {"entrySheetRequired": False, "bioNetworks": ["gut"]}


def test_tier_1_drops_a_folded_slots_relaxation(tmp_path):
    _schemaview(tmp_path, _RELAXED_GUT_FIELD)
    layout = _layout(tmp_path, "DatasetSection:\n  mixins: [Dataset]\n  slots: [shared_field]\n")
    tier_1 = transform_layout_to_data_dictionary(*load_schemas(tmp_path / "schema.yaml", layout))
    assert _attribute(tier_1, "dataset", "shared_field")["annotations"] == {"bioNetworks": ["gut"]}


def test_subclasses_disagreeing_on_a_relaxation_are_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        _RELAXED_GUT_FIELD
        + """
LungDataset:
  is_a: Dataset
  annotations:
    bioNetwork: lung
  slots:
    - shared_field
""",
    )
    with pytest.raises(ValueError, match="define 'shared_field' differently"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


def test_changed_base_slot_is_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slot_usage:
            title:
              required: false
        """,
    )
    with pytest.raises(ValueError, match="GutDataset changes Dataset's 'title'"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


# The dictionary doesn't show `pattern`, so these differences are invisible in its output and must still be refused
def test_base_slot_pattern_change_is_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slot_usage:
            title:
              pattern: "^G"
        """,
    )
    with pytest.raises(ValueError, match="GutDataset changes Dataset's 'title'"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


def test_conflicting_patterns_are_refused(tmp_path):
    schemaview = _schemaview(
        tmp_path,
        """
        LungDataset:
          is_a: Dataset
          annotations:
            bioNetwork: lung
          slots:
            - gut_field
        GutDataset:
          is_a: Dataset
          annotations:
            bioNetwork: gut
          slots:
            - gut_field
          slot_usage:
            gut_field:
              pattern: "^G"
        """,
    )
    with pytest.raises(ValueError, match="define 'gut_field' differently"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


@pytest.mark.parametrize(
    "classes",
    [
        pytest.param(
            """
            NetworkDataset:
              is_a: Dataset
              abstract: true
            GutDataset:
              is_a: NetworkDataset
              annotations:
                bioNetwork: gut
              slots:
                - gut_field
            """,
            id="abstract-intermediate",
        ),
        pytest.param(
            """
            GutDataset:
              is_a: Dataset
              annotations:
                bioNetwork: gut
            GutPediatricDataset:
              is_a: GutDataset
              annotations:
                bioNetwork: gut
              slots:
                - gut_field
            """,
            id="grandchild",
        ),
    ],
)
def test_indirect_subclass_is_refused(tmp_path, classes):
    schemaview = _schemaview(tmp_path, classes)
    with pytest.raises(ValueError, match="is not a direct, concrete subclass of Dataset"):
        transform_schema_to_data_dictionary(schemaview, _CXG)


# Slot-to-attribute mapping (#548). These run against a small schema written to a temporary directory rather
# than core.yaml, so they pin the generator's behaviour and do not move when the real schema changes. That the
# committed dictionary matches core.yaml is CI's generated-schema job.

_MAPPING_SCHEMA = """
id: https://example.org/dictionary-test
name: dictionary_test
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types

enums:
  BioNetwork:
    permissible_values:
      gut:
      heart:
  Colour:
    permissible_values:
      red:
      blue:
  Shade:
    permissible_values:
      light:
      dark:

types:
  Email:
    typeof: string

slots:
  title:
    title: Title
    description: The dataset title.
    required: true
    examples:
      - value: first example
      - value: "second; example"
    annotations:
      annDataLocation: uns
      cxg: title
  rationale_slot:
    comments:
      - First comment.
      - Second comment.
    notes:
      - First note.
      - Second note.
  bare:
  # Block scalars end in a newline, which must not reach any joined text (#762).
  colour:
    range: Colour
    notes:
      - |
        Pick a colour.
  shade:
    range: Shade
    notes:
      - 'Pick a shade: `light` or "dark".'
  padded:
    description: |
      A padded description.
    comments:
      - |
        A padded comment.
  email:
    range: Email
  owner:
    range: Donor
  count:
    range: integer
  decimal_or_text:
    any_of:
      - range: decimal
      - range: string
  donor_id:
    multivalued: true
  sheet_optional:
    required: true
    annotations:
      tier: Tier 1
      entrySheetRequired: false
  # Dataset's slot_usage sets another annotation, which drops this tag from the induced slot (linkml#2805).
  sheet_optional_by_usage:
    required: true
    annotations:
      entrySheetRequired: false
  recommended_slot:
    recommended: true
  required_and_recommended:
    required: true
    recommended: true
  unlisted_slot:

classes:
  Dataset:
    description: A dataset.
    slots:
      - title
      - rationale_slot
      - bare
      - colour
      - shade
      - padded
      - email
      - owner
      - count
      - decimal_or_text
      - recommended_slot
      - required_and_recommended
      - sheet_optional
      - sheet_optional_by_usage
      - unlisted_slot
    slot_usage:
      sheet_optional_by_usage:
        annotations:
          tier: Tier 1
  Donor:
    slots:
      - donor_id
    slot_usage:
      donor_id:
        required: true
  Base:
    abstract: true
    slots:
      - bare
  # Sample and Cell are included classes, so an abstract one must still be skipped.
  Sample:
    abstract: true
    slots:
      - bare
  Unlisted:
    slots:
      - bare
"""

_ALL_NETWORKS = ["gut", "heart"]


@pytest.fixture(scope="module")
def mapping_schema_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("schema") / "dictionary_test.yaml"
    path.write_text(_MAPPING_SCHEMA)
    return path


@pytest.fixture(scope="module")
def mapping_dictionary(mapping_schema_path):
    return transform_schema_to_data_dictionary(SchemaView(str(mapping_schema_path), merge_imports=True), _CXG)


def _class_entry(dictionary, class_name):
    [entry] = [c for c in dictionary["classes"] if c["title"] == class_name]
    return entry


def _attributes(dictionary, class_name):
    return {a["name"]: a for a in _class_entry(dictionary, class_name)["attributes"]}


def test_only_included_concrete_classes_are_emitted(mapping_dictionary):
    # Base and Unlisted are not in the included set; Sample is, but is abstract.
    assert [c["title"] for c in mapping_dictionary["classes"]] == ["Dataset", "Donor"]


def test_class_entry(mapping_dictionary):
    dataset = _class_entry(mapping_dictionary, "Dataset")
    assert dataset["name"] == "dataset"
    assert dataset["description"] == "A dataset."
    assert _class_entry(mapping_dictionary, "Donor")["description"] == ""


def test_list_comments_and_notes_are_joined_with_newlines(mapping_dictionary):
    slot = _attributes(mapping_dictionary, "Dataset")["rationale_slot"]
    assert slot["rationale"] == "First comment.\nSecond comment."
    assert slot["values"] == "First note.\nSecond note."


def test_enum_values_follow_the_notes(mapping_dictionary):
    # #762: a slot with an enum range and notes keeps both, the notes first.
    assert _attributes(mapping_dictionary, "Dataset")["colour"]["values"] == "Pick a colour.\n\nred; blue"


def test_enum_values_already_named_in_the_notes_are_not_repeated(mapping_dictionary):
    # #984: notes that quote every value, in backticks or double quotes, are the whole list.
    assert _attributes(mapping_dictionary, "Dataset")["shade"]["values"] == 'Pick a shade: `light` or "dark".'


def test_description_and_rationale_drop_trailing_whitespace(mapping_dictionary):
    padded = _attributes(mapping_dictionary, "Dataset")["padded"]
    assert (padded["description"], padded["rationale"]) == ("A padded description.", "A padded comment.")


@pytest.mark.parametrize(
    ("attribute_name", "expected"),
    [
        ("colour", "string"),  # enum
        ("owner", "string"),  # class
        ("email", "string"),  # custom type, shown as its built-in type
        ("count", "integer"),  # built-in type, unchanged
        ("decimal_or_text", "decimal"),  # any_of shows its first member
        ("bare", "string"),  # no range
    ],
)
def test_display_ranges(mapping_dictionary, attribute_name, expected):
    assert _attributes(mapping_dictionary, "Dataset")[attribute_name]["range"] == expected


def test_populated_slot(mapping_dictionary):
    assert _attributes(mapping_dictionary, "Dataset")["title"] == {
        "name": "title",
        "title": "Title",
        "description": "The dataset title.",
        "range": "string",
        "required": True,
        "multivalued": False,
        "examples": ["first example", "second; example"],
        "annotations": {"annDataLocation": "uns", "cxg": "title", "bioNetworks": _ALL_NETWORKS},
    }


def test_example_without_a_value_is_refused(schemaview):
    slot = SlotDefinition(name="title", examples=[Example(description="any free text")])
    with pytest.raises(ValueError, match="'title' has an example with no value"):
        slot_to_attribute(schemaview, slot, set())


def test_bare_slot_gets_defaults_and_only_bionetworks(mapping_dictionary):
    assert _attributes(mapping_dictionary, "Dataset")["bare"] == {
        "name": "bare",
        "title": "bare",
        "description": "",
        "range": "string",
        "required": False,
        "multivalued": False,
        "annotations": {"bioNetworks": _ALL_NETWORKS},
    }


@pytest.mark.parametrize(
    ("attribute_name", "required"),
    [("recommended_slot", "strongly recommended"), ("required_and_recommended", True)],
)
def test_requirement_levels(mapping_dictionary, attribute_name, required):
    # The portal's three levels (#761): LinkML's `recommended` metaslot is "strongly recommended", and `required` wins.
    assert _attributes(mapping_dictionary, "Dataset")[attribute_name]["required"] == required


@pytest.mark.parametrize("attribute_name", ["sheet_optional", "sheet_optional_by_usage"])
def test_core_publishes_the_entry_sheet_relaxation(mapping_dictionary, attribute_name):
    attribute = _attributes(mapping_dictionary, "Dataset")[attribute_name]
    assert attribute["required"] is True
    assert attribute["annotations"] == {"tier": "Tier 1", "entrySheetRequired": False, "bioNetworks": _ALL_NETWORKS}


def test_multivalued(mapping_dictionary):
    assert _attributes(mapping_dictionary, "Donor")["donor_id"]["multivalued"] is True


def test_generate_dictionary_writes_json(mapping_schema_path, mapping_layout, mapping_dictionary, tmp_path):
    output = tmp_path / "out.json"
    generate_dictionary(output, mapping_schema_path, mapping_layout)
    assert json.loads(output.read_text()) == mapping_dictionary


# The HCA Data Portal's Tier 1 dictionary, laid out by dictionary.yaml (#760)


@pytest.fixture(scope="module")
def tier_1_dictionary():
    return transform_layout_to_data_dictionary(*load_schemas())


def test_every_cellxgene_link_names_the_layouts_schema_version(schemaview, tier_1_dictionary):
    # #859: the matrix layers note links CELLxGENE's schema in full, so a version bump to the layout's `cxg` prefix
    # must reach those links too.
    cxg_reference = load_layout().prefixes["cxg"].prefix_reference
    linked = json.dumps([tier_1_dictionary, transform_schema_to_data_dictionary(schemaview, cxg_reference)])
    version = re.compile(r"single-cell-curation/blob/main/schema/([^/]+)/")
    assert set(version.findall(linked)) == set(version.findall(cxg_reference))


# The HCA Data Portal's tier-1.json, which shows fields in file order
_PORTAL_LAYOUT = {
    "dataset": [
        "study_pi", "batch_condition", "default_embedding", "sequencing_platform", "assay_ontology_term_id",
        "reference_genome", "alignment_software", "intron_inclusion", "sequenced_fragment", "gene_annotation_version",
        "comments", "protocol_url", "title", "doublet_detection", "X_{suffix}",
    ],
    "donor": ["donor_id", "organism_ontology_term_id", "manner_of_death", "sex_ontology_term_id"],
    "sample": [
        "sample_id", "tissue_ontology_term_id", "tissue_free_text", "sample_source", "sample_collection_method",
        "tissue_type", "sampled_site_condition", "disease_ontology_term_id", "sample_preservation_method",
        "suspension_type", "is_primary_data", "development_stage_ontology_term_id", "radial_tissue_term",
        "dissociation_protocol", "cell_enrichment", "sample_collection_year", "sample_collection_site",
        "sample_collection_relative_time_point", "cell_number_loaded", "cell_viability_percentage", "institute",
        "author_batch_notes",
    ],
    "library": ["library_id", "library_id_repository", "library_preparation_batch", "library_sequencing_run"],
    "cell": ["author_cell_type", "cell_type_ontology_term_id", "ambient_count_correction"],
    "feature": ["index of pandas.DataFrame", "feature_is_filtered"],
    "matrixLayers": ["X; raw.X", "desouped_counts"],
}  # fmt: skip


def test_tier_1_sections_and_fields_match_the_portal(tier_1_dictionary):
    layout = {c["name"]: [a["name"] for a in c["attributes"]] for c in tier_1_dictionary["classes"]}
    assert list(layout.items()) == list(_PORTAL_LAYOUT.items())


def test_tier_1_matrix_layers_carry_the_hca_desouped_counts_rule(tier_1_dictionary):
    # #972: HCA's rule for the count matrices comes before CELLxGENE's text, as its own paragraph.
    rows = _attributes(tier_1_dictionary, "Matrix Layers")
    desouped = rows["desouped_counts"]
    assert desouped["required"] is False
    assert desouped["annotations"]["annDataLocation"] == "layers"
    assert desouped["range"] == "oneOf(numpy.ndarray, scipy.sparse.csr_matrix)"
    assert "`ambient_count_correction`" in desouped["description"]
    assert desouped["description"].endswith("Cells marked `none` or `unknown` hold their `raw.X` counts.")
    assert rows["X; raw.X"]["values"].startswith(
        "HCA: `AnnData.raw.X` holds the uncorrected counts, and `AnnData.X` is normalized from "
        "`layers['desouped_counts']` when that layer is present.\n\n"
    )


def test_tier_1_fields_are_the_tier_1_slots(schemaview, tier_1_dictionary):
    # A field is shown only when a section lists it, so a new Tier 1 slot left out of dictionary.yaml fails here.
    attributes = {a["name"]: a for c in tier_1_dictionary["classes"] for a in c["attributes"]}
    untiered = [name for name, a in attributes.items() if a["annotations"].get("tier") != "Tier 1"]
    assert not untiered, f"shown but not Tier 1: {', '.join(untiered)}"
    tier_1 = {
        slot.name
        for class_name in schemaview.all_classes()
        for slot in schemaview.class_induced_slots(class_name)
        if _annotation_value(slot, "tier") == "Tier 1"
    }
    missing = tier_1 - set(attributes)
    assert not missing, f"Tier 1 but in no section: {', '.join(sorted(missing))}"


def test_tier_1_fields_have_anndata_locations_and_networks(tier_1_dictionary):
    for entity_class in tier_1_dictionary["classes"]:
        for attribute in entity_class["attributes"]:
            assert attribute["annotations"]["annDataLocation"], f"{entity_class['name']}.{attribute['name']}"
            assert attribute["annotations"]["bioNetworks"], f"{entity_class['name']}.{attribute['name']}"


def test_tier_1_keeps_the_library_fields_strongly_recommended(tier_1_dictionary):
    required = {a["name"]: a["required"] for a in _class_entry(tier_1_dictionary, "Library")["attributes"]}
    assert required["library_preparation_batch"] == required["library_sequencing_run"] == "strongly recommended"


# The Tier 2 dictionary, laid out by tier_2_dictionary.yaml and generated from the Tier 2 review (#790)

_TIER_2_NETWORKS = [
    "adipose",
    "breast",
    "development",
    "eye",
    "genetic-diversity",
    "gut",
    "heart",
    "immune",
    "kidney",
    "liver",
    "lung",
    "musculoskeletal",
    "nervous-system",
    "oral-and-craniofacial",
    "pancreas",
    "reproduction",
    "skin",
]
_TIER_2_SAMPLE_NETWORKS = set(_TIER_2_NETWORKS) - {"genetic-diversity", "oral-and-craniofacial", "pancreas"}
_TIER_2_LIBRARY_FIELDS = [
    "cell_suspension_storage_time",
    "cell_suspension_storage_time_unit",
    "library_prep_relative_time_point",
    "library_prep_relative_time_unit",
    "nuclei_yield",
    "processing_time",
]


@pytest.fixture(scope="module")
def tier_2_dictionary():
    return transform_layout_to_data_dictionary(*load_schemas(TIER_2_SCHEMA_PATH, TIER_2_LAYOUT_PATH))


@pytest.fixture(scope="module")
def tier_2_attributes(tier_2_dictionary):
    return {a["name"]: a for c in tier_2_dictionary["classes"] for a in c["attributes"]}


@pytest.fixture(scope="module")
def tier_2_validator():
    return Validator(str(TIER_2_SCHEMA_PATH), validation_plugins=[JsonschemaValidationPlugin(closed=True)])


# Contract rule 7.7: Tier 2 titles are in Title Case, abbreviations in their usual form (#986).
_TITLE_SMALL_WORDS = frozenset([
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "over", "per", "the", "to", "vs", "with",
])  # fmt: skip
_CAPITAL_ABBREVIATIONS = [
    "ABE", "AMD", "ANA", "ANCA", "BD", "BMI", "BOP", "BRCA", "CAL", "CAT", "CMV", "COPD", "COVID", "CPI", "DHEA", "DHT",
    "DLCO", "DMFS", "DMFT", "DOI", "EBV", "ECG", "ER", "FAC", "FEV1", "FFA", "FRC", "FSH", "FVC", "GAD", "GBM", "GI",
    "GOLD", "HDL", "HIV", "HLA", "HOMA", "IA2", "IAA", "IC", "ICDAS", "ID", "IR", "IVCD", "KCO", "LA", "LAV", "LBBB",
    "LDL", "LGE", "LH", "LV", "LVEDV", "LVEF", "LVESV", "MASH", "MPS", "MRI", "NICU", "PFT", "PI", "PPD", "PR", "PW",
    "QRS", "QT", "RBBB", "RV", "RVSP", "SHBG", "T1D", "TAPSE", "WHO", "ZNT8",
]  # fmt: skip
_MIXED_CASE = [
    "mMRC", "hs", "kPa", "mmol", "min", "L", "uACR", "uPCR", "pH", "HbA1c", "IgA", "IgG", "IgM", "C1q", "HBcAg",
    "HBeAg", "HBsAb", "HBsAg", "HCvAb", "NTproBNP",
]  # fmt: skip
_USUAL_FORM = {word.lower(): word for word in _CAPITAL_ABBREVIATIONS + _MIXED_CASE}


def _title_case_breaks(title):
    breaks = ["(S)"] if "(S)" in title else []
    words = [w for w in re.split(r"[\s\-/(),]+", title.replace("(s)", "")) if w and not w[0].isdigit()]
    for position, word in enumerate(words):
        if word.lower() in _USUAL_FORM:
            ok = word == _USUAL_FORM[word.lower()]
        elif position > 0 and word.lower() in _TITLE_SMALL_WORDS:
            ok = word.islower()
        else:
            ok = word == word[0].upper() + word[1:].lower()
        if not ok:
            breaks.append(word)
    return breaks


@pytest.mark.parametrize(
    ("title", "breaks"),
    [
        ("Peri-implantitis Bop", ["implantitis", "Bop"]),
        ("Age at pft", ["pft"]),
        ("Cause Of Death", ["Of"]),
        ("Gold Stage", ["Gold"]),
        ("Mri - Lvef", ["Mri", "Lvef"]),
        ("Blood Test - Hba1c", ["Hba1c"]),
        ("Igg Distribution", ["Igg"]),
        ("Periodontal Tooth Number(S)", ["(S)"]),
        ("Receptor Status (Er/PR)", ["Er"]),
        ("Blood TeST - Alanine Aminotransferase", ["TeST"]),
        ("Blood TEST - Alanine Aminotransferase", ["TEST"]),
        ("Known sample disease(s)", ["sample", "disease"]),
        ("Peri-Implantitis BOP", []),
        ("Age at PFT", []),
        ("Cause of Death", []),
        ("GOLD Stage", []),
        ("MRI - LVEF", []),
        ("Known Sample Disease(s)", []),
        ("Blood Test - hs Troponin I", []),
    ],
)
def test_title_case_breaks(title, breaks):
    assert _title_case_breaks(title) == breaks


def test_tier_2_titles_are_unique(tier_2_attributes):
    # #986: the portal shows each title as a field's heading, so no two fields share one.
    titles = Counter(a["title"] for a in tier_2_attributes.values())
    assert {title: count for title, count in titles.items() if count > 1} == {}


def test_tier_2_titles_are_title_case(tier_2_attributes):
    breaking = {name: _title_case_breaks(a["title"]) for name, a in tier_2_attributes.items()}
    assert {name: words for name, words in breaking.items() if words} == {}


_BLOOD_TEST_PREFIXES = ("Blood Test - ", "Hep B Infection Status - ", "Hep C - ", "HIV - ")


def test_tier_2_blood_test_titles(tier_2_attributes):
    # Contract rule 7.8: one prefix for every blood test, and a unit title is its value title plus " Unit" (#996).
    blood = {name: a["title"] for name, a in tier_2_attributes.items() if name.startswith("bloodtest_")}
    assert {n: t for n, t in blood.items() if not t.startswith(_BLOOD_TEST_PREFIXES) or "Serum" in t} == {}
    units = {n.removesuffix("_unit"): t for n, t in blood.items() if n.endswith("_unit")}
    assert {v: t for v, t in units.items() if v in blood and t != blood[v] + " Unit"} == {}


def test_tier_2_titles_have_no_joined_words(tier_2_attributes):
    joined = ("Freetext", "Currentresidence", "Collectionsite", "Timepoint", "Datatype")
    assert {n: a["title"] for n, a in tier_2_attributes.items() if any(w in a["title"] for w in joined)} == {}


def _tier_2_errors(validator, target_class, record):
    return [result.message for result in validator.validate(record, target_class).results]


def test_tier_2_has_donor_sample_and_library_sections(tier_2_dictionary):
    sections = {c["name"]: [a["name"] for a in c["attributes"]] for c in tier_2_dictionary["classes"]}
    assert list(sections) == ["donor", "sample", "library"]
    assert [len(names) for names in sections.values()] == [374, 43, 6]
    # Tier 1 has no library record: library fields are sample fields, shown in their own section
    assert sorted(sections["library"]) == _TIER_2_LIBRARY_FIELDS
    assert not set(_TIER_2_LIBRARY_FIELDS) & set(sections["sample"])


def test_tier_2_networks_extend_the_tier_2_classes():
    tier_2 = SchemaView(str(TIER_2_SCHEMA_PATH), merge_imports=True)
    assert sorted(get_bionetwork_subclasses(tier_2, "Tier2Donor").values()) == _TIER_2_NETWORKS
    assert set(get_bionetwork_subclasses(tier_2, "Tier2Sample").values()) == _TIER_2_SAMPLE_NETWORKS
    # Organoid has no Tier 2 Sheet, so no Tier 2 class
    assert not any("Organoid" in name for name in tier_2.all_classes())


def test_tier_2_fields_are_tier_2_and_scoped_to_their_networks(tier_2_attributes):
    for name, attribute in tier_2_attributes.items():
        assert set(attribute["annotations"]) == {"tier", "bioNetworks"}, name
        assert attribute["annotations"]["tier"] == "Tier 2", name
    assert tier_2_attributes["age_value"]["annotations"]["bioNetworks"] == sorted(set(_TIER_2_NETWORKS) - {"skin"})
    assert tier_2_attributes["cat_score"]["annotations"]["bioNetworks"] == ["lung"]


def test_tier_2_levels_follow_the_networks_majority(tier_2_attributes):
    levels = Counter(a["required"] for a in tier_2_attributes.values())
    assert levels == {"strongly recommended": 216, False: 207}
    # Adipose prioritised it, heart recommended it: a tie is recommended
    assert tier_2_attributes["bloodtest_hba1c"]["required"] is False
    # Thirteen networks prioritised it, kidney recommended it
    assert tier_2_attributes["diet_meat_consumption"]["required"] == "strongly recommended"
    # Breast and reproduction prioritised it, twelve networks recommended it
    assert tier_2_attributes["parity"]["required"] is False


def test_tier_2_multivalued_fields(tier_2_attributes):
    assert sum(a["multivalued"] for a in tier_2_attributes.values()) == 31
    assert tier_2_attributes["comorbidity_ontology_term_id"]["multivalued"] is True
    assert tier_2_attributes["amd_grade"]["multivalued"] is False


def test_tier_2_ontology_fields_name_their_ontology(tier_2_attributes):
    medication = tier_2_attributes["medication"]
    assert medication["range"] == "string"
    assert medication["values"] == "This must be an NCIT term."


def test_tier_2_mixed_fields_show_their_type_and_words(tier_2_attributes):
    assert tier_2_attributes["digestion_temperature"]["range"] == "decimal"
    assert "cold" in tier_2_attributes["digestion_temperature"]["values"]
    assert tier_2_attributes["collection_time"]["range"] == "datetime"
    assert "not_shareable" in tier_2_attributes["collection_time"]["values"]


def test_tier_2_number_fields(tier_2_attributes):
    ranges = Counter(a["range"] for a in tier_2_attributes.values())
    assert ranges == {"string": 242, "decimal": 106, "integer": 72, "datetime": 3}
    assert tier_2_attributes["fev1_fvc_ratio_prebd"]["range"] == "decimal"
    assert tier_2_attributes["cat_score"]["range"] == "integer"


def test_tier_2_released_fields_renamed_or_merged(tier_2_attributes):
    for old, new in [
        ("menarche_age", "age_at_menarche"),
        ("reproductive_menopause", "menopausal_status"),
        ("reproductive_number_children", "parity"),
        ("reproductive_number_pregnancies", "gravidity"),
        ("ethnicity_selfreported_freetext", "ethnicity_selfreported_free_text"),
        ("medical_test_results", "medical_test_result"),
        ("comorbidities", "comorbidity_ontology_term_id"),
        ("physical_activity_physical_exposure", "physical_activity"),
    ]:
        assert old not in tier_2_attributes and new in tier_2_attributes, old


@pytest.mark.parametrize(
    "value, valid",
    [(37.5, True), ("cold", True), ("warm", False)],
)
def test_tier_2_digestion_temperature_is_a_decimal_or_cold(tier_2_validator, value, valid):
    record = {"sample_id": "S1", "digestion_temperature": value}
    assert (not _tier_2_errors(tier_2_validator, "MusculoskeletalTier2Sample", record)) is valid


@pytest.mark.parametrize(
    "value, valid",
    [("2022-10-29", True), ("2016-01-21T00:00:00Z", True), ("not_shareable", True), ("2016-01", False)],
)
def test_tier_2_collection_time_is_a_date_or_an_exception(tier_2_validator, value, valid):
    record = {"sample_id": "S1", "collection_time": value}
    assert (not _tier_2_errors(tier_2_validator, "AdiposeTier2Sample", record)) is valid


def test_tier_2_unknown_only_where_a_field_lists_it(tier_2_validator):
    assert _tier_2_errors(tier_2_validator, "EyeTier2Sample", {"sample_id": "S1", "amd_grade": "unknown"})
    assert not _tier_2_errors(tier_2_validator, "ImmuneTier2Sample", {"sample_id": "S1", "covid_fever": "unknown"})


@pytest.mark.parametrize("value, valid", [("2", True), ("28", False)])
def test_tier_2_menstrual_frequency_is_one_of_its_codes(tier_2_validator, value, valid):
    record = {"donor_id": "D1", "menstrual_frequency": value}
    assert (not _tier_2_errors(tier_2_validator, "ReproductionTier2Donor", record)) is valid


@pytest.mark.parametrize("value, valid", [("no", True), ("maybe", False)])
def test_tier_2_yes_no_field_takes_tier_1_yes_no(tier_2_validator, value, valid):
    record = {"donor_id": "D1", "cardioplegia": value}
    assert (not _tier_2_errors(tier_2_validator, "HeartTier2Donor", record)) is valid


def test_tier_1_schema_has_no_tier_2_class_or_slot(schemaview):
    # Tier 2 has its own root: the validators' schema, and the Tier 1 and core dictionaries, never see it.
    tier_2 = SchemaView(str(TIER_2_SCHEMA_PATH), merge_imports=True)
    tier_2_only = {name for name in tier_2.all_classes() if "Tier2" in name}
    assert tier_2_only and not tier_2_only & set(schemaview.all_classes())
    assert "bmi" in tier_2.all_slots() and "bmi" not in schemaview.all_slots()


def test_generate_tier_2_dictionary_writes_json(tier_2_dictionary, tmp_path):
    output = tmp_path / "out.json"
    generate_tier_2_dictionary(output)
    assert json.loads(output.read_text()) == tier_2_dictionary


def _layout(tmp_path, sections, slots=""):
    """Write a dictionary layout with a minimal header, the given section classes and slots, and return its path."""
    layout = (
        textwrap.dedent(
            """
        id: https://example.org/layout
        name: test_dictionary
        title: Test Dictionary
        prefixes:
          linkml: https://w3id.org/linkml/
          cxg: https://example.org/cxg
        annotations:
          cxg: CELLxGENE Schema
        imports:
          - linkml:types
        classes:
        """
        )
        + textwrap.indent(textwrap.dedent(sections), "  ")
        + textwrap.dedent(slots)
    )
    path = tmp_path / "layout.yaml"
    path.write_text(layout)
    return path


# Lists Dataset's slots in an order of their own, leaves out unlisted_slot, and adds a section of structure rows
_MAPPING_SECTIONS = """
DatasetSection:
  title: Dataset
  description: The dataset section.
  mixins:
    - Dataset
  slots:
    - sheet_optional
    - title
    - bare
DonorSection:
  title: Donor
  mixins:
    - Donor
  slots:
    - donor_id
StructureSection:
  title: Structure
  slots:
    - structure_row
"""

_STRUCTURE_SLOTS = """
slots:
  structure_row:
    alias: "X; raw.X"
    annotations:
      displayRange: numpy.ndarray
      tier: Tier 1
"""


@pytest.fixture(scope="module")
def mapping_layout(tmp_path_factory):
    return _layout(tmp_path_factory.mktemp("layout"), _MAPPING_SECTIONS, _STRUCTURE_SLOTS)


@pytest.fixture(scope="module")
def mapping_tier_1(mapping_schema_path, mapping_layout):
    return transform_layout_to_data_dictionary(*load_schemas(mapping_schema_path, mapping_layout))


def test_only_sections_are_emitted_in_layout_order(mapping_tier_1):
    assert [(c["name"], c["title"], c["description"]) for c in mapping_tier_1["classes"]] == [
        ("dataset", "Dataset", "The dataset section."),
        ("donor", "Donor", ""),
        ("structure", "Structure", ""),
    ]


def test_fields_follow_the_layout_order(mapping_tier_1):
    assert list(_attributes(mapping_tier_1, "Dataset")) == ["sheet_optional", "title", "bare"]


def test_tier_1_leaves_out_the_entry_sheet_relaxation(mapping_tier_1):
    attribute = _attributes(mapping_tier_1, "Dataset")["sheet_optional"]
    assert attribute["annotations"] == {"tier": "Tier 1", "bioNetworks": _ALL_NETWORKS}


def test_mixin_supplies_slot_usage(mapping_tier_1):
    assert _attributes(mapping_tier_1, "Donor")["donor_id"]["required"] is True


def test_section_field_matches_the_full_export(mapping_tier_1, mapping_dictionary):
    assert _attributes(mapping_tier_1, "Dataset")["title"] == _attributes(mapping_dictionary, "Dataset")["title"]


def test_alias_names_the_field_and_display_range_overrides_the_range(mapping_tier_1):
    row = _attributes(mapping_tier_1, "Structure")["X; raw.X"]
    assert row["range"] == "numpy.ndarray"
    assert row["annotations"] == {"tier": "Tier 1", "bioNetworks": _ALL_NETWORKS}


def test_core_header_uses_the_given_cxg_reference(mapping_dictionary):
    assert mapping_dictionary["prefixes"] == {"cxg": _CXG}


def test_header_comes_from_the_layout(mapping_tier_1):
    assert {k: v for k, v in mapping_tier_1.items() if k != "classes"} == {
        "name": "test_dictionary",
        "title": "Test Dictionary",
        "description": "",
        "prefixes": {"cxg": _CXG},
        "annotations": {"cxg": "CELLxGENE Schema"},
    }


@pytest.mark.parametrize(
    ("sections", "slots", "match"),
    [
        ("Dataset2:\n  mixins: [Dataset]\n  slots: [title]\n", "", "'Dataset2' must end in 'Section'"),
        ("BothSection:\n  mixins: [Dataset, Donor]\n  slots: [title]\n", "", "mixes in 2 classes"),
        ("DatasetSection:\n  mixins: [Dataset]\n  slots: [donor_id]\n", "", "lists 'donor_id', which is not a slot"),
        ("LooseSection:\n  slots: [title]\n", "", "lists 'title', which is not a slot"),
        ("TitleSection:\n  slots: [title]\n", "slots:\n  title: {}\n", "redefines schema elements: title"),
    ],
    ids=["no-suffix", "two-mixins", "other-class-slot", "no-mixin", "collision"],
)
def test_bad_layouts_are_refused(tmp_path, mapping_schema_path, sections, slots, match):
    with pytest.raises(ValueError, match=match):
        transform_layout_to_data_dictionary(*load_schemas(mapping_schema_path, _layout(tmp_path, sections, slots)))


def test_generate_tier_1_dictionary_writes_json(mapping_schema_path, mapping_layout, mapping_tier_1, tmp_path):
    output = tmp_path / "out.json"
    generate_tier_1_dictionary(output, mapping_schema_path, mapping_layout)
    assert json.loads(output.read_text()) == mapping_tier_1


def test_tier_1_texts_display_as_markdown(tier_1_dictionary):
    # #984: five Tier 1 texts the portal rendered wrongly.
    fields = {a["name"]: a for c in tier_1_dictionary["classes"] for a in c["attributes"]}
    development_stage = fields["development_stage_ontology_term_id"]["values"]
    assert "\n- `HsapDv:0000237`: third decade stage (20-29 years)\n" in development_stage
    assert development_stage.endswith("\n- `unknown`: not known")
    organism = fields["organism_ontology_term_id"]["values"]
    assert organism == '"NCBITaxon:9606" for Homo sapiens or "NCBITaxon:10090" for Mus musculus.'
    assert "cell; nucleus; na" not in fields["suspension_type"]["values"]
    assert "most accurate child.\n\nRecommended:\n- 10x" in fields["assay_ontology_term_id"]["values"]
    link = "[`cell_type_ontology_term_id`](#cell_type_ontology_term_id)"
    assert link in fields["author_cell_type"]["description"]
    assert fields["gene_annotation_version"]["description"].endswith(
        "include:\n\n- GRCh38.p12 = GCF_000001405.38\n- GRCh38.p13 = GCF_000001405.39\n- GRCh38.p14 = GCF_000001405.40"
    )


def test_development_stage_note_lists_exactly_the_enum_values(schemaview):
    # #984: the note's labelled list is written by hand, so it must name the enum's values, no more and no fewer.
    notes = "\n".join(schemaview.get_slot("development_stage_ontology_term_id").notes)
    listed = set(re.findall(r"^- `([^`]+)`:", notes, re.MULTILINE))
    assert listed == set(schemaview.get_enum("DevelopmentStage").permissible_values)
