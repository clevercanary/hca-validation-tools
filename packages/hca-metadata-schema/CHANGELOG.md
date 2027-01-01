# Changelog

## [0.5.3](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.5.2...hca-metadata-schema-v0.5.3) (2027-01-01)


### Build System

* require Python 3.11, because Python 3.10 has reached its end of life ([#1034](https://github.com/clevercanary/hca-validation-tools/issues/1034)) ([#1035](https://github.com/clevercanary/hca-validation-tools/issues/1035)) ([eaf0260](https://github.com/clevercanary/hca-validation-tools/commit/eaf0260d3390d8b936df8ae7c7670d8a6a2cf141))

## [0.5.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.5.1...hca-metadata-schema-v0.5.2) (2026-12-17)


### Bug Fixes

* **schema:** write every Tier 2 blood test title one way, and split joined words in titles ([#997](https://github.com/clevercanary/hca-validation-tools/issues/997)) ([b61936c](https://github.com/clevercanary/hca-validation-tools/commit/b61936cc339f236596291e902b6e20685eba4cb4))

## [0.5.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.5.0...hca-metadata-schema-v0.5.1) (2026-12-17)


### Bug Fixes

* **schema:** fix five Tier 1 field texts that display wrongly on the portal ([#987](https://github.com/clevercanary/hca-validation-tools/issues/987)) ([b983359](https://github.com/clevercanary/hca-validation-tools/commit/b983359b28137825d5b97a0e580618088deec89e))
* **schema:** write every Tier 2 field title in Title Case ([#989](https://github.com/clevercanary/hca-validation-tools/issues/989)) ([6725cc2](https://github.com/clevercanary/hca-validation-tools/commit/6725cc2a598e53c7a3d4c4ba39b1f2722abb0870))

## [0.5.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.4.1...hca-metadata-schema-v0.5.0) (2026-12-16)


### ⚠ BREAKING CHANGES

* **schema:** encode every network's Tier 2 fields (v1), and rename, merge or narrow released musculoskeletal and genetic-diversity fields, as listed in `docs/tier-2-metadata-contract.md` §10.1 ([#978](https://github.com/clevercanary/hca-validation-tools/issues/978))

### Features

* **schema:** encode every network's Tier 2 fields (v1), and rename, merge or narrow released musculoskeletal and genetic-diversity fields, as listed in `docs/tier-2-metadata-contract.md` §10.1 ([#978](https://github.com/clevercanary/hca-validation-tools/issues/978)) ([015348a](https://github.com/clevercanary/hca-validation-tools/commit/015348a35b309ef2adc28a7633ca2683e9c321be))


### Build System

* **deps-dev:** require pytest 9.0.3 or later ([#962](https://github.com/clevercanary/hca-validation-tools/issues/962)) ([#977](https://github.com/clevercanary/hca-validation-tools/issues/977)) ([e7d068e](https://github.com/clevercanary/hca-validation-tools/commit/e7d068ea16664521e9812b98bd67dad3e4698108))

## [0.4.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.4.0...hca-metadata-schema-v0.4.1) (2026-12-16)


### Features

* **shared:** name the Tier 1 `desouped_counts` row without its `layers` location ([#980](https://github.com/clevercanary/hca-validation-tools/issues/980)) ([3c3b722](https://github.com/clevercanary/hca-validation-tools/commit/3c3b72266d3d26a30496b6504c5d7fbf587dde5a))

## [0.4.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.3.2...hca-metadata-schema-v0.4.0) (2026-12-13)


### ⚠ BREAKING CHANGES

* **schema:** make `ambient_count_correction` a required `AmbientCountCorrection` enum on `Cell` ([#971](https://github.com/clevercanary/hca-validation-tools/issues/971))

### Features

* **schema:** encode the portal's 64 musculoskeletal and genetic-diversity Tier 2 fields in a Tier 2 LinkML schema, and generate the Tier 2 data dictionary ([#790](https://github.com/clevercanary/hca-validation-tools/issues/790)) ([#918](https://github.com/clevercanary/hca-validation-tools/issues/918)) ([a2278ed](https://github.com/clevercanary/hca-validation-tools/commit/a2278edd18ffcf1a894a6954aa776b033ac05e9a))
* **schema:** make `ambient_count_correction` a required `AmbientCountCorrection` enum on `Cell` ([#971](https://github.com/clevercanary/hca-validation-tools/issues/971)) ([3163bd6](https://github.com/clevercanary/hca-validation-tools/commit/3163bd6128c5712d6284751dc693ad26c633ec22))
* **shared:** add a `layers['desouped_counts']` row to the Tier 1 Matrix Layers section ([#973](https://github.com/clevercanary/hca-validation-tools/issues/973)) ([1c230a4](https://github.com/clevercanary/hca-validation-tools/commit/1c230a4292cd3b1a1b2902d4d338fac52d4bb15f))

## [0.3.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.3.1...hca-metadata-schema-v0.3.2) (2026-11-18)


### Features

* **shared:** publish `entrySheetRequired` in the core data dictionary, so the Tracker can tell a field's entry-sheet requirement from its h5ad requirement ([#914](https://github.com/clevercanary/hca-validation-tools/issues/914)) ([#916](https://github.com/clevercanary/hca-validation-tools/issues/916)) ([9970d96](https://github.com/clevercanary/hca-validation-tools/commit/9970d96eb8a0cb7c4e8a6e96fa96369770602714))

## [0.3.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.3.0...hca-metadata-schema-v0.3.1) (2026-11-16)


### Features

* publish the data dictionaries to npm as `hca-metadata-schema`, released with the PyPI package at one version ([#881](https://github.com/clevercanary/hca-validation-tools/issues/881)) ([#891](https://github.com/clevercanary/hca-validation-tools/issues/891)) ([b58d2f3](https://github.com/clevercanary/hca-validation-tools/commit/b58d2f3cb72cf09ce1b2478305b2600fce659ba8))
* **shared:** generate the portal's Tier 1 data dictionary from `dictionary.yaml`, matching its sections, fields and order ([#760](https://github.com/clevercanary/hca-validation-tools/issues/760)) ([#861](https://github.com/clevercanary/hca-validation-tools/issues/861)) ([28fc01f](https://github.com/clevercanary/hca-validation-tools/commit/28fc01f0a8695c3e341dd4666d3aa0cb4048b1a7))


### Bug Fixes

* **hca-metadata-schema:** point `sequencing_platform`'s EFO link at OLS4, and serve the Cell Ontology links over HTTPS ([#860](https://github.com/clevercanary/hca-validation-tools/issues/860)) ([#862](https://github.com/clevercanary/hca-validation-tools/issues/862)) ([1cbb493](https://github.com/clevercanary/hca-validation-tools/commit/1cbb493bc42d2ecb50286efd9f38b98bd7cfbdf9))

## [0.3.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-metadata-schema-v0.2.0...hca-metadata-schema-v0.3.0) (2026-11-11)


### ⚠ BREAKING CHANGES

* **hca-metadata-schema:** make Dataset title required for h5ad files, but not entry sheets ([#836](https://github.com/clevercanary/hca-validation-tools/issues/836)) (#852)

### Features

* **data-dictionary:** emit bioNetworks and fold bionetwork subclass fields into their base class ([#759](https://github.com/clevercanary/hca-validation-tools/issues/759)) ([#800](https://github.com/clevercanary/hca-validation-tools/issues/800)) ([a9d0c3c](https://github.com/clevercanary/hca-validation-tools/commit/a9d0c3cd87cd37b6ba98157603d03144190a851e))
* **hca-metadata-schema:** give dissociation_protocol (AdiposeSample, GutSample) and radial_tissue_term (GutSample) annDataLocation obs and tier Tier 1 ([#824](https://github.com/clevercanary/hca-validation-tools/issues/824)) ([#825](https://github.com/clevercanary/hca-validation-tools/issues/825)) ([1f95db6](https://github.com/clevercanary/hca-validation-tools/commit/1f95db635a1ad2858459e66b612281c186c34137))
* **hca-metadata-schema:** give the eight unlocated slots annDataLocation obs ([#604](https://github.com/clevercanary/hca-validation-tools/issues/604)) ([#819](https://github.com/clevercanary/hca-validation-tools/issues/819)) ([3b353ba](https://github.com/clevercanary/hca-validation-tools/commit/3b353ba4a95b8b2d3d50fc77b726f36aba482a20))
* **hca-metadata-schema:** make Dataset title required for h5ad files, but not entry sheets ([#836](https://github.com/clevercanary/hca-validation-tools/issues/836)) ([#852](https://github.com/clevercanary/hca-validation-tools/issues/852)) ([d6498e4](https://github.com/clevercanary/hca-validation-tools/commit/d6498e48160b38f5e1cd7fe6d8869b8c468cb5b5))
* **hca-metadata-schema:** make library_preparation_batch and library_sequencing_run strongly recommended, and emit "strongly recommended" in the data dictionary ([#761](https://github.com/clevercanary/hca-validation-tools/issues/761)) ([#842](https://github.com/clevercanary/hca-validation-tools/issues/842)) ([626d8f2](https://github.com/clevercanary/hca-validation-tools/commit/626d8f20de44644c2da4cfb4d1411c3d1300cbd3))


### Bug Fixes

* **hca-metadata-schema:** back-port the portal's field text into the schema ([#762](https://github.com/clevercanary/hca-validation-tools/issues/762)) ([#858](https://github.com/clevercanary/hca-validation-tools/issues/858)) ([f0f9947](https://github.com/clevercanary/hca-validation-tools/commit/f0f99473819533a6fd34319b8d7db996e6711d22))


### Miscellaneous Chores

* **schema:** fix the 27 LinkML lint errors and run validate and lint in CI ([#546](https://github.com/clevercanary/hca-validation-tools/issues/546)) ([#816](https://github.com/clevercanary/hca-validation-tools/issues/816)) ([8d122cf](https://github.com/clevercanary/hca-validation-tools/commit/8d122cf568119a4f958178d3b68754d59f353a4d))


### Continuous Integration

* measure test coverage in CI with a floor per project, and test generate_dictionary ([#548](https://github.com/clevercanary/hca-validation-tools/issues/548)) ([#817](https://github.com/clevercanary/hca-validation-tools/issues/817)) ([bf8d382](https://github.com/clevercanary/hca-validation-tools/commit/bf8d3829ee85d70b46d3ca17ca92d7c73b42e645))

## [0.2.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-v0.1.0...hca-schema-v0.2.0) (2026-10-28)


### Features

* add 10th and 11th decade development stages ([#202](https://github.com/clevercanary/hca-validation-tools/issues/202)) ([775091e](https://github.com/clevercanary/hca-validation-tools/commit/775091ebff3033f526e5d434fd9da3f0cce5dc0c))
* add musculoskeletal dataset schema ([#172](https://github.com/clevercanary/hca-validation-tools/issues/172)) ([#173](https://github.com/clevercanary/hca-validation-tools/issues/173)) ([4ff848b](https://github.com/clevercanary/hca-validation-tools/commit/4ff848b1b63db0da66558c852544e6ff96809fa1))
* move ambient_count_correction and doublet_detection from uns to obs ([#349](https://github.com/clevercanary/hca-validation-tools/issues/349)) ([90b2b0b](https://github.com/clevercanary/hca-validation-tools/commit/90b2b0bea36500f7bb9a54961fd3dfc3f74c9cf9))
* **schema:** give the LinkML schema its own version, bumped by release-please ([#537](https://github.com/clevercanary/hca-validation-tools/issues/537)) ([#803](https://github.com/clevercanary/hca-validation-tools/issues/803)) ([d016fa3](https://github.com/clevercanary/hca-validation-tools/commit/d016fa3a4e14abe9d99fadfe2d3c8164f7d85b96))


### Bug Fixes

* **schema:** make three obs columns visible to annDataLocation discovery ([#545](https://github.com/clevercanary/hca-validation-tools/issues/545)) ([2f4679b](https://github.com/clevercanary/hca-validation-tools/commit/2f4679b87424e3c2c6ea0c5f408106c466843b36))


### Code Refactoring

* update file structure to support multiple independent services ([#124](https://github.com/clevercanary/hca-validation-tools/issues/124)) ([ef1782a](https://github.com/clevercanary/hca-validation-tools/commit/ef1782a247af1fe9f562a12256b8ebc8e3ff657f))

## 0.1.0 (unversioned baseline)

`0.1.0` does not name one fixed schema. The schema was first given this version in
August 2025 (#124) and changed many times afterwards without a bump, including the
musculoskeletal bionetwork schema (December 2025) and the `Cell` class (#538). A file
or report that says `0.1.0` was checked against some schema from that period, but which
one cannot be told from the version alone.

From 0.2.0 on, `core.yaml`'s `version:` is bumped by release-please according to
`docs/schema-version-contract.md`, and every change is listed here (#537). The 0.2.0 entry
also lists the earlier, unversioned changes, since no release marked where they ended.
