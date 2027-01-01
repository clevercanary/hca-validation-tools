# Changelog

## [0.17.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.16.1...hca-schema-validator-v0.17.0) (2027-01-01)


### ⚠ BREAKING CHANGES

* **hca-schema-validator:** require `layers['desouped_counts']` to be stored as float32 ([#1021](https://github.com/clevercanary/hca-validation-tools/issues/1021))
* **hca-schema-validator:** check `layers['desouped_counts']` against `ambient_count_correction`, cell by cell ([#1019](https://github.com/clevercanary/hca-validation-tools/issues/1019))
* **hca-schema-validator:** read every cell in the matrix checks, and judge the cause of a mismatch per cell ([#1017](https://github.com/clevercanary/hca-validation-tools/issues/1017))
* **hca-schema-validator:** require the `ambient_count_correction` obs column, with six allowed values ([#1010](https://github.com/clevercanary/hca-validation-tools/issues/1010))

### Features

* **hca-schema-validator:** check `layers['desouped_counts']` against `ambient_count_correction`, cell by cell ([#1019](https://github.com/clevercanary/hca-validation-tools/issues/1019)) ([573a2fa](https://github.com/clevercanary/hca-validation-tools/commit/573a2fa8b1b36d9d534294f5706ce6a6801008b6))
* **hca-schema-validator:** read every cell in the matrix checks, and judge the cause of a mismatch per cell ([#1017](https://github.com/clevercanary/hca-validation-tools/issues/1017)) ([f857f39](https://github.com/clevercanary/hca-validation-tools/commit/f857f399b6b3aaf488a16c7780dee56288a42be0))
* **hca-schema-validator:** require `layers['desouped_counts']` to be stored as float32 ([#1021](https://github.com/clevercanary/hca-validation-tools/issues/1021)) ([c229d92](https://github.com/clevercanary/hca-validation-tools/commit/c229d9200674bd2f9f73372ef19ab088f89984f6))
* **hca-schema-validator:** require the `ambient_count_correction` obs column, with six allowed values ([#1010](https://github.com/clevercanary/hca-validation-tools/issues/1010)) ([f27570f](https://github.com/clevercanary/hca-validation-tools/commit/f27570f4e3ecea430b2b1672b5706b4c30590e96))


### Build System

* require Python 3.11, because Python 3.10 has reached its end of life ([#1034](https://github.com/clevercanary/hca-validation-tools/issues/1034)) ([#1035](https://github.com/clevercanary/hca-validation-tools/issues/1035)) ([eaf0260](https://github.com/clevercanary/hca-validation-tools/commit/eaf0260d3390d8b936df8ae7c7670d8a6a2cf141))

## [0.16.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.16.0...hca-schema-validator-v0.16.1) (2026-12-21)


### Bug Fixes

* allow `hca-metadata-schema` 0.5 in each package's bound, so the `hca-anndata-tools` 0.8.0 release can publish ([#1003](https://github.com/clevercanary/hca-validation-tools/issues/1003)) ([#1004](https://github.com/clevercanary/hca-validation-tools/issues/1004)) ([099a9b0](https://github.com/clevercanary/hca-validation-tools/commit/099a9b0beeb3671b6f1d4af7edf6e835698e0816))
* read only `uns` and the `obs` column names in the cell annotation validator, and gate `validate_cell_annotation` ([#992](https://github.com/clevercanary/hca-validation-tools/issues/992)) ([#1001](https://github.com/clevercanary/hca-validation-tools/issues/1001)) ([4b4f5c2](https://github.com/clevercanary/hca-validation-tools/commit/4b4f5c26412f90444f489a6ae4943f05e468d0b7))


### Build System

* **deps-dev:** require pytest 9.0.3 or later ([#962](https://github.com/clevercanary/hca-validation-tools/issues/962)) ([#977](https://github.com/clevercanary/hca-validation-tools/issues/977)) ([e7d068e](https://github.com/clevercanary/hca-validation-tools/commit/e7d068ea16664521e9812b98bd67dad3e4698108))

## [0.16.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.15.2...hca-schema-validator-v0.16.0) (2026-11-10)


### ⚠ BREAKING CHANGES

* **hca-schema-validator:** check_gene_annotation_version requires a keyword-only object_kind ("source" or "integrated") and raises ValueError for any other value. HCAValidator passes its own object_kind.
* require object_kind on HCAValidator and the MCP's validate_schema ([#770](https://github.com/clevercanary/hca-validation-tools/issues/770)) (#773)

### Features

* **hca-schema-validator:** classify retired feature IDs using an Ensembl gene-event table ([#728](https://github.com/clevercanary/hca-validation-tools/issues/728)) ([#733](https://github.com/clevercanary/hca-validation-tools/issues/733)) ([0b2d7eb](https://github.com/clevercanary/hca-validation-tools/commit/0b2d7ebf145bed8886373d1139e601f16e8fa479))
* **hca-schema-validator:** date the gene list when gene_annotation_version is not declared ([#734](https://github.com/clevercanary/hca-validation-tools/issues/734)) ([#755](https://github.com/clevercanary/hca-validation-tools/issues/755)) ([bc43206](https://github.com/clevercanary/hca-validation-tools/commit/bc4320631a132f8022ea3fc6b3db6f9f44a3ff6c))
* **hca-schema-validator:** say the one scope sentence the object kind implies ([#774](https://github.com/clevercanary/hca-validation-tools/issues/774)) ([#775](https://github.com/clevercanary/hca-validation-tools/issues/775)) ([7dae7d3](https://github.com/clevercanary/hca-validation-tools/commit/7dae7d3bbb3fbcacabbde1f215ae50638d861500))
* **hca-schema-validator:** stop requiring is_primary_data in obs ([#837](https://github.com/clevercanary/hca-validation-tools/issues/837)) ([#844](https://github.com/clevercanary/hca-validation-tools/issues/844)) ([f69b5e2](https://github.com/clevercanary/hca-validation-tools/commit/f69b5e228049cc46508b598be0c164d07dc3ba31))
* report the validator version and stamp the schema version on every edit-log entry ([#802](https://github.com/clevercanary/hca-validation-tools/issues/802)) ([#833](https://github.com/clevercanary/hca-validation-tools/issues/833)) ([f682944](https://github.com/clevercanary/hca-validation-tools/commit/f68294442dda461ae7ccb5b14affcc26bb2cd18f))
* require object_kind on HCAValidator and the MCP's validate_schema ([#770](https://github.com/clevercanary/hca-validation-tools/issues/770)) ([#773](https://github.com/clevercanary/hca-validation-tools/issues/773)) ([364b086](https://github.com/clevercanary/hca-validation-tools/commit/364b0865cc625e5989abea18e08e8257f9959377))


### Bug Fixes

* **hca-schema-validator:** empty assay or organism values no longer crash validation ([#754](https://github.com/clevercanary/hca-validation-tools/issues/754)) ([#757](https://github.com/clevercanary/hca-validation-tools/issues/757)) ([7e5ec42](https://github.com/clevercanary/hca-validation-tools/commit/7e5ec4282348b346c6cbfd91b3f11452e3bd94f8))
* **hca-schema-validator:** recover the per-cell scale from X's own lattice, not the median against raw.X ([#570](https://github.com/clevercanary/hca-validation-tools/issues/570)) ([#766](https://github.com/clevercanary/hca-validation-tools/issues/766)) ([d860173](https://github.com/clevercanary/hca-validation-tools/commit/d86017337cb0d455e0086be65ad77372b34eba18))
* **hca-schema-validator:** say what object_kind takes when it is missing or wrong ([#784](https://github.com/clevercanary/hca-validation-tools/issues/784)) ([#785](https://github.com/clevercanary/hca-validation-tools/issues/785)) ([4f1b434](https://github.com/clevercanary/hca-validation-tools/commit/4f1b43408150ba267c328c0d80d54a9cae7a4759))


### Documentation

* **hca-schema-validator:** say what the validator checks; move maintainer notes to DEVELOPMENT.md ([#740](https://github.com/clevercanary/hca-validation-tools/issues/740)) ([c87f39c](https://github.com/clevercanary/hca-validation-tools/commit/c87f39c9cdca759e8fe80e7485ef510ff8d5faa1))


### Build System

* publish the LinkML schema to PyPI as hca-metadata-schema ([#350](https://github.com/clevercanary/hca-validation-tools/issues/350)) ([#811](https://github.com/clevercanary/hca-validation-tools/issues/811)) ([0240690](https://github.com/clevercanary/hca-validation-tools/commit/02406900b4e649ba61c37af86de4fe42aa8f67d1))


### Continuous Integration

* measure test coverage in CI with a floor per project, and test generate_dictionary ([#548](https://github.com/clevercanary/hca-validation-tools/issues/548)) ([#817](https://github.com/clevercanary/hca-validation-tools/issues/817)) ([bf8d382](https://github.com/clevercanary/hca-validation-tools/commit/bf8d3829ee85d70b46d3ca17ca92d7c73b42e645))

## [0.15.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.15.1...hca-schema-validator-v0.15.2) (2026-10-05)


### Features

* **hca-schema-validator:** check the declared gene annotation against the file's genes ([#710](https://github.com/clevercanary/hca-validation-tools/issues/710)) ([#720](https://github.com/clevercanary/hca-validation-tools/issues/720)) ([367bb18](https://github.com/clevercanary/hca-validation-tools/commit/367bb18eb44eaf996299851f3e5c1e0268c3e417))

## [0.15.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.15.0...hca-schema-validator-v0.15.1) (2026-09-30)


### Features

* **hca-schema-validator:** donor-level metadata must be constant within a donor_id ([#692](https://github.com/clevercanary/hca-validation-tools/issues/692)) ([3d5202f](https://github.com/clevercanary/hca-validation-tools/commit/3d5202f4a005c9e09afb990752263fe71f246095))

## [0.15.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.14.2...hca-schema-validator-v0.15.0) (2026-08-18)


### ⚠ BREAKING CHANGES

* **hca-schema-validator:** verify X against layers['desouped_counts'] ([#571](https://github.com/clevercanary/hca-validation-tools/issues/571))
* **hca-schema-validator:** check that X holds a normalization of raw.X ([#560](https://github.com/clevercanary/hca-validation-tools/issues/560))

### Features

* **hca-schema-validator:** check that X holds a normalization of raw.X ([#560](https://github.com/clevercanary/hca-validation-tools/issues/560)) ([628394f](https://github.com/clevercanary/hca-validation-tools/commit/628394f04042b13c9709ee9cedd0b8b1f6561d55)), closes [#524](https://github.com/clevercanary/hca-validation-tools/issues/524)
* **hca-schema-validator:** verify X against layers['desouped_counts'] ([#571](https://github.com/clevercanary/hca-validation-tools/issues/571)) ([5f1a7ae](https://github.com/clevercanary/hca-validation-tools/commit/5f1a7ae71a8bb89b7176c89b8e4dad8ff3e95003))


### Bug Fixes

* **populator:** refuse instead of writing an all-NaN label column ([#586](https://github.com/clevercanary/hca-validation-tools/issues/586)) ([26a8539](https://github.com/clevercanary/hca-validation-tools/commit/26a8539223a5e97fe60f44e89e008673db6abb41))


### Documentation

* **curate-h5ad:** label with populate_labels, not label_h5ad ([#577](https://github.com/clevercanary/hca-validation-tools/issues/577)) ([863cd7f](https://github.com/clevercanary/hca-validation-tools/commit/863cd7fde8a841cb6f41921b9b06a5f847dd1758))

## [0.14.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.14.1...hca-schema-validator-v0.14.2) (2026-07-31)


### Styles

* ruff format + lint sweep, enforce in CI ([#313](https://github.com/clevercanary/hca-validation-tools/issues/313)) ([#499](https://github.com/clevercanary/hca-validation-tools/issues/499)) ([d414d30](https://github.com/clevercanary/hca-validation-tools/commit/d414d309117c284a90cb32266d5c4b8036a86b3f))
* **ruff:** enable PTH (pathlib) and migrate os.path → pathlib (closes [#467](https://github.com/clevercanary/hca-validation-tools/issues/467)) ([#509](https://github.com/clevercanary/hca-validation-tools/issues/509)) ([383a5a8](https://github.com/clevercanary/hca-validation-tools/commit/383a5a80b880a92e7e6b2398d1ac0b675e66ac3b))
* **ruff:** enable RET/SIM/C4/PIE/RUF small families ([#503](https://github.com/clevercanary/hca-validation-tools/issues/503)) ([#506](https://github.com/clevercanary/hca-validation-tools/issues/506)) ([52657cf](https://github.com/clevercanary/hca-validation-tools/commit/52657cf97a0315a1cf5bd988fecce42dd04bc207))
* **ruff:** enable UP (pyupgrade) and apply autofixes (part of [#467](https://github.com/clevercanary/hca-validation-tools/issues/467)) ([#508](https://github.com/clevercanary/hca-validation-tools/issues/508)) ([e1f162f](https://github.com/clevercanary/hca-validation-tools/commit/e1f162f01f92b022b55c7e866c7723d1f02146af))


### Build System

* **packages:** stop tracking packages/*/uv.lock ([#483](https://github.com/clevercanary/hca-validation-tools/issues/483)) ([#490](https://github.com/clevercanary/hca-validation-tools/issues/490)) ([021e5ac](https://github.com/clevercanary/hca-validation-tools/commit/021e5accce76677389e60f998e2f743320d93ed7))

## [0.14.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.14.0...hca-schema-validator-v0.14.1) (2026-07-14)


### Build System

* **packages:** migrate to uv and delete the release-please sed hack ([#472](https://github.com/clevercanary/hca-validation-tools/issues/472)) ([#479](https://github.com/clevercanary/hca-validation-tools/issues/479)) ([e695201](https://github.com/clevercanary/hca-validation-tools/commit/e695201005b6a86d0a50e7331fd6b378c9a5bc5b))

## [0.14.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.13.1...hca-schema-validator-v0.14.0) (2026-07-10)


### ⚠ BREAKING CHANGES

* **hca-anndata-mcp:** delete check_cosmetic_labels_h5ad tool ([#455](https://github.com/clevercanary/hca-validation-tools/issues/455))
* **hca-schema-validator:** warn on cosmetic labels only when unverifiable ([#454](https://github.com/clevercanary/hca-validation-tools/issues/454))
* nest CAP metadata under uns['cap_metadata'] ([#453](https://github.com/clevercanary/hca-validation-tools/issues/453))

### Features

* **hca-anndata-mcp:** delete check_cosmetic_labels_h5ad tool ([#455](https://github.com/clevercanary/hca-validation-tools/issues/455)) ([6061c9f](https://github.com/clevercanary/hca-validation-tools/commit/6061c9fe9fe06a5144ed6dc02fae87f7ee48353f))
* **hca-schema-validator:** warn on cosmetic labels only when unverifiable ([#454](https://github.com/clevercanary/hca-validation-tools/issues/454)) ([d1518b1](https://github.com/clevercanary/hca-validation-tools/commit/d1518b1959a98750b4298cf383c259720f42888d))
* nest CAP metadata under uns['cap_metadata'] ([#453](https://github.com/clevercanary/hca-validation-tools/issues/453)) ([99c6ba0](https://github.com/clevercanary/hca-validation-tools/commit/99c6ba01efc18ca852e8996663a746b0d12e67a5))
* populate_labels — per-column fill/verify for HCA-tracker-imported files ([#421](https://github.com/clevercanary/hca-validation-tools/issues/421)) ([#439](https://github.com/clevercanary/hca-validation-tools/issues/439)) ([673e690](https://github.com/clevercanary/hca-validation-tools/commit/673e690a6320d31ce8493657cf06770aa1a4624e))

## [0.13.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.13.0...hca-schema-validator-v0.13.1) (2026-05-26)


### Bug Fixes

* **cell-annotation-validator:** drop bogus per-set title requirement ([#424](https://github.com/clevercanary/hca-validation-tools/issues/424)) ([f9d6d17](https://github.com/clevercanary/hca-validation-tools/commit/f9d6d17c714068e0eb8d2c4a3aff887c29e6351a))

## [0.13.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.12.1...hca-schema-validator-v0.13.0) (2026-05-25)


### ⚠ BREAKING CHANGES

* **hca-schema-validator:** forbid self_reported_ethnicity columns in obs ([#370](https://github.com/clevercanary/hca-validation-tools/issues/370)) (#409)

### Features

* **hca-schema-validator:** forbid self_reported_ethnicity columns in obs ([#370](https://github.com/clevercanary/hca-validation-tools/issues/370)) ([#409](https://github.com/clevercanary/hca-validation-tools/issues/409)) ([53c2fd8](https://github.com/clevercanary/hca-validation-tools/commit/53c2fd808af90611068738675de47fb24596b7c1))

## [0.12.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.12.0...hca-schema-validator-v0.12.1) (2026-05-17)


### Bug Fixes

* **hca-schema-validator:** gate _validate_dataframe per-column sanity loop to schema-defined obs columns ([#400](https://github.com/clevercanary/hca-validation-tools/issues/400)) ([#402](https://github.com/clevercanary/hca-validation-tools/issues/402)) ([134c5ac](https://github.com/clevercanary/hca-validation-tools/commit/134c5ac7c6ddb80ffc7320c315d3b53c3d5e651b))

## [0.12.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.11.0...hca-schema-validator-v0.12.0) (2026-04-24)


### Features

* HCALabeler reserved-column preflight ([#375](https://github.com/clevercanary/hca-validation-tools/issues/375)) ([ad9de18](https://github.com/clevercanary/hca-validation-tools/commit/ad9de18e68df3716b5f6e444aef4437bd17c2aa9))
* validate producer cosmetic obs columns vs ontology_term_id ([#378](https://github.com/clevercanary/hca-validation-tools/issues/378)) ([6e575eb](https://github.com/clevercanary/hca-validation-tools/commit/6e575eb711d96e81bdff4a59f070cd57efa2de4c))

## [0.11.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.10.2...hca-schema-validator-v0.11.0) (2026-04-22)


### Features

* add HCALabeler for post-curate label generation ([#353](https://github.com/clevercanary/hca-validation-tools/issues/353)) ([06c7399](https://github.com/clevercanary/hca-validation-tools/commit/06c7399d76495ab6bda05131e37317e82328ebdc))
* add label_h5ad MCP tool and wire into /curate-h5ad ([#355](https://github.com/clevercanary/hca-validation-tools/issues/355)) ([2fdc6e6](https://github.com/clevercanary/hca-validation-tools/commit/2fdc6e693e9c02b2b7c14455a241c64e45e4e0f0))
* HCA Cell Annotation validator — Phase 1 (structural checks) ([#366](https://github.com/clevercanary/hca-validation-tools/issues/366)) ([872107f](https://github.com/clevercanary/hca-validation-tools/commit/872107fb98fbe365ebab318ae0ca0bf358902bd5))


### Miscellaneous Chores

* add pyright type checker ([#316](https://github.com/clevercanary/hca-validation-tools/issues/316)) ([7814796](https://github.com/clevercanary/hca-validation-tools/commit/78147967a207ffa067fdb79319099c17b5a8ac81))
* add ruff linter, fix unused imports and import sorting ([#312](https://github.com/clevercanary/hca-validation-tools/issues/312)) ([da1fc17](https://github.com/clevercanary/hca-validation-tools/commit/da1fc17f4e760bf904414e4443c9b68acbb43172))

## [0.10.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.10.1...hca-schema-validator-v0.10.2) (2026-04-15)


### Bug Fixes

* change library_id back to required in HCA schema ([#298](https://github.com/clevercanary/hca-validation-tools/issues/298)) ([8df7bbe](https://github.com/clevercanary/hca-validation-tools/commit/8df7bbe4620a7b403646d6b73971e418ac9bb62f))
* make cell_type_ontology_term_id optional ([#300](https://github.com/clevercanary/hca-validation-tools/issues/300)) ([80c8be7](https://github.com/clevercanary/hca-validation-tools/commit/80c8be7ad8eba38899959dd3cf404cb16bed19d7))
* reorder feature ID warnings in Batch service ([#296](https://github.com/clevercanary/hca-validation-tools/issues/296)) ([70edc51](https://github.com/clevercanary/hca-validation-tools/commit/70edc513737184e1c4517cd9e439a7981e73ebb8))

## [0.10.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.10.0...hca-schema-validator-v0.10.1) (2026-04-10)


### Bug Fixes

* reorder warnings so feature ID warnings come last ([#278](https://github.com/clevercanary/hca-validation-tools/issues/278)) ([71d21b1](https://github.com/clevercanary/hca-validation-tools/commit/71d21b1ed3dcc6947c8ede3882c56d8bc0382bef))

## [0.10.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.9.2...hca-schema-validator-v0.10.0) (2026-04-10)


### Features

* add requirement_level and blocklist for library fields ([#269](https://github.com/clevercanary/hca-validation-tools/issues/269)) ([28b329d](https://github.com/clevercanary/hca-validation-tools/commit/28b329d198bc74536d66d673cee7eb2f61590e30))


### Bug Fixes

* improve gene ID warning to include GENCODE version ([#272](https://github.com/clevercanary/hca-validation-tools/issues/272)) ([a31c9f2](https://github.com/clevercanary/hca-validation-tools/commit/a31c9f257effd87904a1a2013ab9fab561a9fe59))

## [0.9.2](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.9.1...hca-schema-validator-v0.9.2) (2026-04-08)


### Bug Fixes

* correct release-please changelog-path to avoid double-nesting ([#250](https://github.com/clevercanary/hca-validation-tools/issues/250)) ([0ec58b7](https://github.com/clevercanary/hca-validation-tools/commit/0ec58b77ca1651cf350d346d04b1058b4a40971b))
* default ignore_labels=True in HCAValidator ([#268](https://github.com/clevercanary/hca-validation-tools/issues/268)) ([4cbcda1](https://github.com/clevercanary/hca-validation-tools/commit/4cbcda12e4814f31c67d1cfa71a478a5eaea7f0b))

## [0.9.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.9.0...hca-schema-validator-v0.9.1) (2026-03-31)


### Bug Fixes

* retry raw validation when skipped due to unrelated errors ([#244](https://github.com/clevercanary/hca-validation-tools/issues/244)) ([bc8d1bf](https://github.com/clevercanary/hca-validation-tools/commit/bc8d1bf9ab2e50f0e674cf709cc64928362870e1))

## [0.9.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.8.1...hca-schema-validator-v0.9.0) (2026-03-18)


### Features

* allow multiple semicolon-separated cell_enrichment values ([#216](https://github.com/clevercanary/hca-validation-tools/issues/216)) ([f00ed75](https://github.com/clevercanary/hca-validation-tools/commit/f00ed7543684273cb62da19b69360c0157b96316))

## [0.8.1](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.8.0...hca-schema-validator-v0.8.1) (2026-03-18)


### Bug Fixes

* initialize error state in HCAValidator.__init__ ([#211](https://github.com/clevercanary/hca-validation-tools/issues/211)) ([28c23dc](https://github.com/clevercanary/hca-validation-tools/commit/28c23dc619a300597be952448daf3953597dbfb6))

## [0.8.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.7.0...hca-schema-validator-v0.8.0) (2026-03-17)


### Features

* allow empty string for manner_of_death regardless of development stage ([#206](https://github.com/clevercanary/hca-validation-tools/issues/206)) ([abc4fc9](https://github.com/clevercanary/hca-validation-tools/commit/abc4fc962fa76f3f6956c4a240633d8483e59ff1))

## [0.7.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.6.0...hca-schema-validator-v0.7.0) (2026-03-03)


### Features

* allow empty manner_of_death for prenatal development stages ([#194](https://github.com/clevercanary/hca-validation-tools/issues/194)) ([9b885a1](https://github.com/clevercanary/hca-validation-tools/commit/9b885a1bb6afa866af7c1cfb6098e5d54b10f164))

## [0.6.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.5.0...hca-schema-validator-v0.6.0) (2026-02-28)


### Features

* bump CL ontology to v2025-12-17 for salivary gland cell types ([#191](https://github.com/clevercanary/hca-validation-tools/issues/191)) ([75bd55c](https://github.com/clevercanary/hca-validation-tools/commit/75bd55c63093af0eecf9a9ebf0c053ad64b6e582))


### Bug Fixes

* batch validator failing on large files ([#188](https://github.com/clevercanary/hca-validation-tools/issues/188)) ([94b19a7](https://github.com/clevercanary/hca-validation-tools/commit/94b19a7ddd9da9f8862825e8d51390042424839f))

## [0.5.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.4.0...hca-schema-validator-v0.5.0) (2026-01-28)


### Features

* human-readable pattern validation errors ([#180](https://github.com/clevercanary/hca-validation-tools/issues/180)) ([861ef0d](https://github.com/clevercanary/hca-validation-tools/commit/861ef0d65fbe486c4b48a0e05ff5b65938a4479b))

## [0.4.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.3.0...hca-schema-validator-v0.4.0) (2026-01-28)


### Features

* add HCA tier-1 validation fields ([#177](https://github.com/clevercanary/hca-validation-tools/issues/177)) ([2af5e2e](https://github.com/clevercanary/hca-validation-tools/commit/2af5e2e86ecb674960144d3f868ba0013111f19e))

## [0.3.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.2.0...hca-schema-validator-v0.3.0) (2025-11-26)


### Features

* make ensembl id mismatches warnings instead of errors ([#167](https://github.com/clevercanary/hca-validation-tools/issues/167)) ([#168](https://github.com/clevercanary/hca-validation-tools/issues/168)) ([a47561e](https://github.com/clevercanary/hca-validation-tools/commit/a47561e07db0401746f811eefe1b76849c2c3c3e))

## [0.2.0](https://github.com/clevercanary/hca-validation-tools/compare/hca-schema-validator-v0.1.0...hca-schema-validator-v0.2.0) (2025-10-28)


### Features

* added hca-schema-validator package ([#152](https://github.com/clevercanary/hca-validation-tools/issues/152)) ([#153](https://github.com/clevercanary/hca-validation-tools/issues/153)) ([3dd9f6b](https://github.com/clevercanary/hca-validation-tools/commit/3dd9f6b7639f80e2968351cc4cc4b9e541c4d1ec))
