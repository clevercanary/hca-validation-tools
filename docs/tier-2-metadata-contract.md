# Contract: Tier 2 metadata fields, and how each one is written

**Status:** Draft — for review by the schema owners
**Date:** 2026-12-08
**Prompted by:** #790 (encode the networks' Tier 2 Sheets in the schema). The field-by-field decisions are in the
Tier 2 Field Decisions review; this document records the rules those decisions follow. Questions only the
networks can answer are in `tier-2-network-questions.md` (Q01–Q141), cited here by number.

A contributor fills in Tier 2 from the dictionary alone, so every field must say what it holds, in one way, the
same way across networks.

---

## 1. Scope and records

1.1 Tier 2 is donor and sample metadata collected under managed access and kept apart from Tier 1. A Tier 2
    record is joined to its Tier 1 record by ID: `Tier2Donor` by `donor_id`, `Tier2Sample` by `sample_id`.

1.2 A network's Tier 2 fields come from its Tier 2 Sheet. A network with no Sheet has no Tier 2 fields until it
    has one (organoid).

1.3 Every field belongs to one record: donor or sample. A field a Sheet says is recorded per library is a sample
    field, shown in the dictionary's Library section, as Tier 1 does with `library_id` (decided 2026-12-09). There
    is no Tier 2 library record.

1.4 Fields with the same meaning in several networks are one shared field, with one name, one description, one
    type and one set of allowed values.

1.5 The Core Tier 2 Sheet is the starting point for the core set of fields, not the core set itself. The core
    set is agreed with the networks.

1.6 A Sheet field that Tier 1 already collects, or that can be worked out from fields Tier 1 and Tier 2
    already collect, is not repeated in Tier 2 (development's `donor_organism.sex` is recorded in
    `sex_ontology_term_id`, `hardy_scale` in `manner_of_death`, `organ_parts` in `tissue_ontology_term_id` and
    `tissue_free_text`; gut's `radial_tissue_term` in Tier 1's `radial_tissue_term`; gut's
    `known_gut_related_disease` is the gut diseases among `disease_ontology_term_id` and
    `comorbidity_ontology_term_id`). Where Tier 1's allowed values can't hold the network's values, the network
    is asked (Q107).

## 2. Requirement levels

2.1 A Sheet's **PRIORITISED** is **strongly recommended** (LinkML `recommended: true`, shown as "Strongly
    Recommended"). A Sheet's **RECOMMENDED** is **recommended** (`required: false`, shown as "Recommended").

2.2 A core field has the same level in every network, and that level is strongly recommended.

2.3 A field every network's Sheet leaves without a level is recommended until a network says otherwise. A blank
    level is not counted in 2.5.

2.4 In this version a field has one level, the same in every network, as a Tier 1 field does (decided
    2026-12-09). The core set isn't agreed yet (1.5), so no field is made strongly recommended for being core.

2.5 That level is the one most of the networks that gave a level chose. A tie goes to recommended. A network whose
    own level differs, or whose Sheet gave none, is asked to agree (Q120–Q130).

## 3. Field names

3.1 A field name is lower case, with words joined by `_`.

3.2 A field name uses American spelling (`hematocrit`, `hemoglobin`, `ischemic`, `edema`).

3.3 A field name is singular, including a field that takes more than one value (`dental_care_type`,
    `viral_serology`). `treatments` and `treatments_history` keep their names (3.6).

3.4 A free-text companion to a coded field ends in `_free_text`, following Tier 1's `tissue_free_text`.

3.5 A value whose unit varies is recorded with a companion field named `<field>_unit`, described as
    "`<Field>` unit." (`bloodtest_fasting_glucose` and `bloodtest_fasting_glucose_unit`). A unit field is added
    only for a network whose Sheet gives one; where a Sheet gives no unit, a network question asks (Q12, Q134).

3.6 Fields about the donor's past keep the names the networks gave them: `previous_disease_ontology_term_id`,
    `previous_surgery`, `treatments_history`, `history_of_injury_type`, `breast_cancer_history`. Family history
    keeps `disease_family_history` and `family_history_breast_cancer`. No single naming pattern is imposed
    (decided 2026-12-08).

3.7 A misspelt name is corrected (`antral_follicle_count`, `glomerular_filtration_rate`, `node_involvement`,
    `menstrual_cycle_stage_assessment_method`).

## 4. Types

4.1 A duration with a companion `_unit` field is an integer.

4.2 A point in time (`collection_time`, `time_of_death`) is a datetime. A date alone is allowed; a partial date
    (a year, or a year and month) is not. The exceptions are `unknown` and `not_shareable`.

4.3 A field keeps the type its network gave it unless the review changed it. `endometrium_thickness` and
    `ovarian_volume` stay integers in this version although ultrasound often reports a decimal (decided
    2026-12-08; Q21 asks reproduction what precision it records).

4.4 A field that takes a value of one type or one of a few words (`digestion_temperature`: a decimal or `cold`;
    4.2's points in time) accepts only that type or those words: `any_of` the type and an enum of the words. This is
    stricter than Tier 1's `cell_viability_percentage`, whose `any_of` [decimal, string] accepts any text (decided
    2026-12-09). Under review: see Open.

## 5. Allowed values

5.1 Allowed values are written like Tier 1's: lower case, words separated by spaces, not underscores. Capitals
    are kept only for codes and proper names (`LBBB`, `BRCA1`, `high CRP`). A comma inside a value is kept (6.1).

5.2 A field that allows a missing value spells it `unknown` or `not applicable`, and lists it among its values; a
    field that doesn't list them doesn't accept them, as in Tier 1 (decided 2026-12-09). `not_shareable` is
    allowed only where a field says so.

5.3 A field whose value is an ontology term takes that term's ID, or one of the exceptions the field lists
    (`unknown`, `not_shareable`), as Tier 1's `sex_ontology_term_id` does. As in Tier 1, the schema states the
    ontology and the exceptions in the field's notes ("This must be an NCIT term, or "unknown".") with `range:
    string`, and sets no pattern (decided 2026-12-09).

5.4 A field that records whether the donor does something now, did it before, or never did takes `active`,
    `former` or `never` (plus `unknown` where the field allows it). This covers `smoking_status`,
    `alcohol_status`, `substance_status`, `marijuana_inhaled_status`, `vaping_status`,
    `hormonal_contraceptive_use` and `lactation_status` (decided 2026-12-08).

5.5 Only a coded value carries a per-value definition in its description (`icdas_score`, `manner_of_death`). A
    numeric field carries no interpretation bands.

## 6. More than one value

6.1 A field that takes more than one value is marked `multivalued: true`, and its values are joined with
    `" || "`, as CELLxGENE and the HCA validator's Tier 1 `disease_ontology_term_id` do. Commas, semicolons and
    single pipes appear inside real values, so none of them is a separator.

6.2 Multiple values are not sorted. They keep the contributor's order, which keeps paired fields aligned by
    position (`caries_tooth_number` `21 || 4` with `decay_type` `enamel || dentin`).

6.3 No requirement to sort multiple values is stated or enforced anywhere (decided 2026-12-07).

6.4 The separator is this rule, not part of any field's description.

## 7. Descriptions

7.1 A description says what the field holds, as a statement, not a question.

7.2 A description gives no entry instructions: no format, separator, unit-entry or `not_shareable` guidance.
    How to fill a field in is shown by its allowed values and examples.

7.3 A description gives no rationale or interpretation ("Drives secretory differentiation…", "Longer lactation =
    …").

7.4 A title, description or example uses American spelling, as a name does (3.2, 3.7): a misspelling is corrected
    (`Glomerulal` becomes `Glomerular`, `patern` becomes `pattern`), and a British spelling becomes American
    (`haemoglobin` becomes `hemoglobin`, `hospitalised` becomes `hospitalized`, `aluminium` becomes `aluminum`). The
    wording is otherwise left as the network wrote it, except as 7.7 and 7.8 allow for titles.

7.5 A description that names another field uses its Tier 2 name (`collection_time`, not
    `sample_collection_time_point`; `pft_time_point`, not `PFT_time_point`).

7.6 A field whose Sheet gives no description gets one written from its name, its values and the wording of related
    fields, and its network is asked to confirm it.

7.7 A title is in Title Case, as Tier 1's are: every word is capitalized, except that a, an, and, as, at, by, for,
    from, in, of, on, or, over, per, the, to, vs and with are lowercase after the first word (`Age at First
    Pregnancy`, `Cause of Death`). An abbreviation keeps its usual form: in capitals (`PFT`, `BOP`, `ER/PR`) or in its
    own mixed case (`HbA1c`, `IgG`, `uACR`, `mMRC`, `hs`, `kPa`, `pH`). A plural suffix stays lowercase (`Disease(s)`). A
    title's abbreviation may be written out or hyphenated, and a title may follow its sibling fields' pattern
    (`postbd` becomes `Post-BD`; `US_endometrial thickness` becomes `Ultrasound - Endometrial Thickness`, as
    `Ultrasound - Ovarian Volume`). Words a Sheet ran together are split (`Freetext` becomes `Free Text`).

7.8 A blood test's title starts with `Blood Test - `, or with its disease where the network groups tests by one (`Hep
    B Infection Status - HBsAg`, `Hep C - HCvAb`, `HIV - Viral Load`), and doesn't say `Serum` (`Serum FSH` becomes
    `Blood Test - FSH`). A blood test unit field's title is its value field's title plus ` Unit` (`Blood Test -
    Platelet Count`, `Blood Test - Platelet Count Unit`).

## 8. Examples

8.1 Examples are what the networks supplied. They are corrected to match the field's decided values and type,
    and never invented. A field with no examples in its Sheet has none until the network gives some.

8.2 Example answers are separated by `"; "`. Values within one answer are joined by `" || "`. A multi-value
    field shows single-value answers beside the multi-value one (`12; 2 || 4; 21`).

8.3 An example for an ontology-valued field is a term ID, checked in the EBI Ontology Lookup Service. An example
    with no matching ID is dropped.

8.4 A range is not an example. A Sheet's range is replaced by its end points (`2-16` becomes `2; 16`).

8.5 Brackets in a value or example stay only when they are part of the value's name or its real wording
    (`maturity onset diabetes of the young (MODY)`, `prescription drugs (non-medical use)`, a survey question quoted as
    asked). Brackets that explain or instruct are dropped (`Collected after diagnosis (i.e. PCR test)` becomes
    `diagnosis`). An explanation that is needed belongs in the description, and only for a field with a fixed
    list of values (5.5).

8.6 Examples from several networks are combined only where they add something new: a different kind of value,
    unit or format. More values of the same kind are not added (`geography_currentresidence_duration` keeps `20;
    37; 45; 65`).

8.7 A unit written with "micro" uses the micro sign `µ` (U+00B5), not the Greek letter `μ` (U+03BC), which looks
    the same (`cells/µL`, `µmol/L`).

8.8 A unit, in an example or a description, is written as the SI Brochure (BIPM, 9th edition) writes its symbol,
    and, where the SI allows a choice, as the IFCC-IUPAC recommendations for clinical laboratory units write it.
    Prefixes are SI symbols, not words (`µmol/L`, not `micromol/L`). The litre is `L`, which both allow and
    IFCC-IUPAC uses (`pg/mL`, not `pg/ml`). A power of ten is part of the unit and has no multiplication sign, which
    belongs to the value (`10^9/L`, not `x10^9/L`). An exponent is written with `^` (`m^2`). Where two networks
    spell one unit differently, the field gives it once.

## 9. References

9.1 A decision about a field's values, name or type is checked against, in order: CELLxGENE and Tier 1 (with the
    HCA validator); LinkML community value sets; GA4GH Phenopackets and HPO; HL7 FHIR and SNOMED CT.

9.2 An ontology that fits a field is offered as an option, not assumed. Plain values may be chosen over an
    available ontology (`side_of_tissue_collected`).

## 10. Fields already released

10.1 #918 released 64 Tier 2 fields for genetic-diversity and musculoskeletal. Encoding this review changes some
     of them in ways `schema-version-contract.md` §3.2 calls breaking:
     - **Renamed:** `ethnicity_selfreported_freetext`, `ethnicity_parents_selfreported_freetext` (both to
       `_free_text`), `menarche_age` (`age_at_menarche`), `reproductive_menopause` (`menopausal_status`),
       `reproductive_number_children` (`parity`), `reproductive_number_pregnancies` (`gravidity`),
       `medical_test_results` (`medical_test_result`).
     - **Merged into another field:** `comorbidities` (`comorbidity_ontology_term_id`),
       `physical_activity_physical_exposure` (`physical_activity`).
     - **Narrowed from free text to fixed values or an ontology rule:** `age_unit`, `diet_meat_consumption`,
       `alcohol_status`, `alcohol_type`, `smoking_status`, `nutritional_state`, `handedness`,
       `geography_currentresidence_urbanrural`, `geography_placeofbirth_urbanrural`, `menopausal_status`,
       `side_of_tissue_collected`, `sample_storage_method`, `medication`, `occupation`, and the six time-unit
       fields (`previous_surgery_`, `history_of_injury_type_`, `sample_storage_`, `sample_dissociation_` and
       `library_prep_relative_time_unit`, `cell_suspension_storage_time_unit`).
     - **Range narrowed:** `digestion_temperature`, from any text to a decimal or `cold`.
     - **Same name, new meaning:** `alcohol_usage_duration` (Q100). A file that passed still passes, but its
       values mean something else.
     - **Moved to another field:** musculoskeletal's `treatments` (`treatments_history`, which keeps its meaning:
       treatments before sample collection). `treatments` now means treatments at the time of collection (Q102).
     - **One value became several:** `medication`, `previous_surgery`, `previous_surgery_relative_time_point`,
       `previous_surgery_relative_time_unit` and `treatments` now take several values, joined with `" || "`.
     - **Moved to the dictionary's Library section:** `cell_suspension_storage_time`,
       `cell_suspension_storage_time_unit`, `library_prep_relative_time_point` and `library_prep_relative_time_unit`,
       from the Sample section. They are still sample fields.

10.2 The release that encodes this review is therefore a breaking release of `hca-metadata-schema`: a minor
     version bump, with `!` in the pull request title, and the fields in 10.1 listed in the pull request description.
     A `BREAKING CHANGE:` footer would not reach `main`: the repository squash-merges with a blank body
     (`schema-version-contract.md` §2.2).

10.3 A released name is kept unless the review decided to change it. `microanatomical_region` keeps its released
     name (decided 2026-12-08).

10.4 Musculoskeletal's four library fields stay on `MusculoskeletalTier2Sample`, where #918 released them (1.3).

---

## What is not true yet

- **Descriptions still carry instructions and rationale** (7.2, 7.3); for example `hormonal_contraceptive_type`
  ("If hormonal_contraceptive_use is current or former, specify the type. Route and formulation affect…") and
  `menopausal_hormone_therapy` ("…(WHI trial)"). The clean-up is deferred to a later version (below).
- **`menopausal_hormone_therapy` still uses `current`** (5.4). It was kept as one field mixing status and type
  (decided 2026-12-08), and its values were not changed.
- **Time frame is not settled for every field.** Whether a type field paired with a status field
  (`alcohol_type`, `smoking_product_type`, `substance_type`, `hormonal_contraceptive_type`) covers former use,
  and the time frame of `skin_care`, `sun_exposure` and the steroid fields, wait on Q02–Q07. Breast's hormonal
  contraception pair and reproduction's `contraception_type` stay separate (decided 2026-12-08; Q08). The review
  tags these fields with two follow-up groups, "Status and type fields" and "Past and history fields", so they can
  be revisited together.
- **Not every multi-value field shows a multi-value example** (8.2). A field shows an example joined with
  `" || "` only where a network's Sheet wrote one, as `ancestry_genetic`'s, `hla_typing`'s, `caries_tooth_number`'s
  and `periodontal_tooth_number`'s do. Joining answers that a network gave separately would invent an example (8.1),
  so the other multi-value fields show the answers as the networks gave them, among them the paired
  `previous_surgery` fields, `treatments_history`, `pregnancy_birth_complication`, `diet_specific`, `pft_method`,
  `dental_treatment_type`, `dental_care_type`, `dental_preventive_measure`, `decay_type`, `digestion_solution`,
  `skin_care`, `comorbidity_ontology_term_id` and `medication` (decided 2026-12-15).
- **38 fields have neither allowed values nor examples** (8.1). The networks are asked for real examples
  (Q41–Q57); Q132 asks adipose whether `bloodtest_homa_ir_unit` is needed.
- **Durations with a fixed unit are a mix of integer and decimal** (4.1 covers only durations with a `_unit`
  field). Hours, days and years each appear as both (Q59).
- **Units appear in names three ways**: at the end (`breastfeeding_duration_months`), at the start
  (`years_since_smoking_cessation`, `days_on_ventilator`), or in a `_unit` field (3.5) (Q61).
- **Six unit fields don't follow 3.5's `<field>_unit` name**: `age_unit` (for `age_value`) and the five
  `*_relative_time_unit` fields (for `previous_surgery_`, `history_of_injury_type_`, `sample_storage_`,
  `sample_dissociation_` and `library_prep_relative_time_point`). Each replaces the value field's last word with
  `_unit`. All six were released in #918, so renaming them would be breaking (10.1); Q62 asks how relative time
  points are recorded.
- **Most unit fields aren't described as 3.5 says.** 42 of the 52 `_unit` fields have a longer description,
  such as `bloodtest_hba1c_unit` ("Hemoglobin A1c (HbA1c) unit from the donor's last blood test prior to biopsy
  collection.") or heart's "… unit used in the last blood test of the donor before collection." The review chose
  these descriptions on 2026-12-02, before 3.5 was written. They will be rewritten in the description clean-up
  (below).
- **Fields that hold ontology term IDs are named two ways.** `comorbidity_ontology_term_id` and
  `previous_disease_ontology_term_id` end in `_ontology_term_id`, as Tier 1's fields do; `medication`,
  `occupation`, `medication_within_last_month_pre_sample`, `covid_treatment` and `disease_family_history` don't.
  No naming rule is set.
- **A sample with more than one library holds one value for each library field** (1.3). Six fields are recorded
  per library: musculoskeletal's `cell_suspension_storage_time` and `library_prep_relative_time_point` (each with
  its `_unit` field), and adipose's `nuclei_yield` and `processing_time`. Q119 asks whether either network has
  samples whose libraries differ.
- **Titles don't follow one pattern.** Every title is in Title Case (7.7), and blood test titles follow 7.8, but the
  other titles' wording is each network's own (`Geography Current Residence Duration`, `Language Donor Primary
  Language`). Only titles that misdescribe a field are reworded (liver's AST, Q141; `gross_description`, Q28). A pass
  over their wording is deferred until the network review is done.
- **Blood tests don't all say when the test was taken, or say it one way.** 36 of the 57 tests say "in the last
  blood test of the donor before collection"; others say "prior to biopsy collection" or "most recent blood test".
  `bloodtest_fsh` and `bloodtest_c_peptide` say nothing about timing, and kidney's four tests that no
  other network shares say "at the time of sample collection" (Q103).
- **The levels are not enforced.** The h5ad validator keeps its own requirement levels and needs updating to
  match 2.1–2.5.
- **Ontology terms are not checked** (5.3). The schema accepts any text in an ontology-valued field; nothing yet
  checks that a value is a term ID, or that the term exists, for `comorbidity_ontology_term_id`,
  `previous_disease_ontology_term_id`, `disease_family_history`, `medication`, `covid_treatment`,
  `medication_within_last_month_pre_sample` and `occupation`. In Tier 1 the HCA validator does this; for Tier 2 it
  waits on the local validator (#791).
- **Tier 1's dictionary disagrees with 6.1**: `disease_ontology_term_id` is marked single-valued with no mention
  of `" || "`, and `protocol_url` says to list multiple protocols with no separator.

## Deferred to a later version

Work that is agreed but will not be done in this version of the schema.

- **Description clean-up** (7.2, 7.3, decided 2026-12-08). Descriptions that give entry instructions or
  rationale, and unit-field descriptions that aren't "`<Field>` unit." (3.5), are published as they are in this
  version and rewritten in a later one.
  `tier-2-network-questions.md` tells the networks the wording will change.

## Open

Each item waits on the networks' answers; the decision follows once they reply.

- Whether the networks accept one level per field (2.4, 2.5; Q120–Q130). If a network needs a different level
  from the others, the fallback is the review's earlier decision: each network sets its own level, and the
  dictionary shows "Strongly Recommended (N)" with the networks in a tooltip, the way Tier 1 shows "Required (N)".
  That needs the dictionary generator to accept a field defined differently by two networks (it refuses one
  today) and a change to the portal.

- How durations are named (`_duration` or `_time`), how relative time points are recorded, and whether
  `alcohol_usage_duration` becomes `alcohol_use_duration` (Q60, Q62, Q63).
- Whether number-or-word fields stay strict (4.4). `digestion_temperature`, `collection_time`, `time_of_death`
  and `pft_time_point` accept only their type or their listed words, through `range: Any` and an `any_of` of the
  type and an enum of the words. Tier 1's `cell_viability_percentage` accepts any text. If a network needs a word
  that isn't listed (Q77, Q78), we add the word to the enum, or follow Tier 1 with `any_of` [decimal, string] and
  drop `Any`.
- New names for `use_of_steroids_administration` / `use_of_steroids_time`, `cmv_serology` / `ebv_serology`
  and `viral_serology` (Q64, Q58, Q71).
- Whether `smoking_product_type` keeps e-cigarettes beside `vaping_status` (Q04).
- Fields that may be one field: `dissociation_description` and `protocol_tissue_dissociation_free_text`;
  `disease_condition_definition` and `experimental_condition`; `processing_time` and
  `library_prep_relative_time_point`; `periimplantitis_pocket_depth` and `_probing_depth`; `dental_care_type`
  and `dental_preventive_measure`; the `geography_*_location_region` and `_country_state` fields (Q65–Q70).
- Whether other networks use `disease_free_text`, and whether every network follows `age_value`'s unit rule
  (Q73, Q74).
- Which fields move from plain values to ontology terms or standard codes (MONDO, HPO, UBERON, NCIT, ChEBI,
  NCBITaxon, HGNC, HANCESTRO, ISO 3166, UCUM and others), and how the language fields are encoded (BCP 47 tags,
  as HL7 FHIR uses, or free text) (Q82–Q98). No term has been checked yet (9.2).
- Whether fields now recorded per donor move to the sample, because one donor's samples can differ: kidney's
  histology fields, heart's ischemic times, microscopic findings and cardioplegia, `gross_description`,
  `microanatomical_region` and `skin_layer` (Q109–Q113).
