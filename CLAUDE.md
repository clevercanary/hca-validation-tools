# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

HCA Validation Tools is a multi-service validation system for Human Cell Atlas (HCA) ingest data. It uses LinkML schemas for data definition and deploys as AWS Lambda (lightweight sheet validation) and AWS Batch (heavy H5AD file validation) services.

## Contracts

Six documents state rules that code review checks changes against, rather than
leaving each caller to improvise. Read the relevant one before changing the code
it governs; none repeats what the code already says.

- **`docs/gene-id-contract.md`** — gene identifiers: what the allowed gene set
  is and what it is not, how the shipped Ensembl tables are generated and why
  they must be byte-reproducible, how retired identifiers are classified, and
  what a finding may say about them. Governs `check_retired_feature_ids`,
  `check_gene_annotation_version`, `scripts/build_gene_*.py` and the committed
  `.csv.gz` artifacts.
- **`docs/anndata-tools-contract.md`** — read wide, write narrow: the encoding
  profile `hca-anndata-tools` emits, the files it operates on, and what it
  refuses. Governs the tools package, the MCP server and the h5ad skills.
- **`docs/curation-workstation-contract.md`** — the instance is built once at
  first boot and replaced rather than changed, and the data volume outlives
  it: the lifecycle, the users, the privilege boundary, where each file lives
  and who writes it, secrets and pinned software. Governs `deployment/curation-workstation/` and the
  `curation-*` make targets.
- **`docs/anndata-mcp-concurrency-contract.md`** — parallel reads, serial
  writes: which tools are reads and which are writes, how reads run in worker
  processes, how a write is kept from overlapping a read inside one server, and
  what a dead or cancelled worker returns. Governs
  `packages/hca-anndata-mcp/src/hca_anndata_mcp/scheduling.py`, `progress.py`
  beside it, and every tool registration in `server.py`.
- **`docs/schema-version-contract.md`** — the LinkML schema version: where it
  lives, how it is bumped, and which schema changes are breaking. Governs every
  change under `packages/hca-metadata-schema/`, including whatever regenerates
  its data dictionaries.
- **`docs/tier-2-metadata-contract.md`** — Tier 2 fields: which record a field
  belongs to, its requirement level, and how its name, type, allowed values,
  multiple values, description and examples are written. Governs
  `packages/hca-metadata-schema/src/hca_metadata_schema/tier_2/` and
  `shared/src/hca_validation/data_dictionary/tier_2_dictionary.yaml`. The
  questions it waits on are in `docs/tier-2-network-questions.md`.

## Build Commands

```bash
# Full build across all services
make build-all              # Build shared lib + containers + run all tests

# Shared library (run from root or shared/)
cd shared && make build     # Validate and lint schemas, generate Python models, generate data dictionary
cd shared && make validate-schema    # Validate LinkML YAML files only (runs in packages/hca-metadata-schema)
cd shared && make lint-schema-errors # LinkML lint, errors only; CI and the pre-commit hook run it too (config: packages/hca-metadata-schema/.linkmllint.yaml)
cd shared && make gen-schema         # Generate Pydantic models from schemas (runs in packages/hca-metadata-schema)
```

## Test Commands

```bash
# Run all tests
make test-all

# Shared library tests
cd shared && uv run pytest tests/ -v
cd shared && uv run pytest tests/test_validator.py -v          # Validator only
cd shared && uv run pytest tests/test_entry_sheet_validator.py -v  # Entry sheet only
cd shared && uv run pytest tests/ -m integration -v            # Integration tests (needs creds)
cd shared && uv run pytest tests/ -m "not integration" -v      # Skip integration tests

# Service-specific tests
cd services/entry-sheet-validator && make test                   # Read-only-HOME import test, no image (CI runs it, with coverage)
cd services/entry-sheet-validator && make test-lambda-container
cd services/dataset-validator && uv run pytest tests/ -v         # Docker smoke tests skip unless RUN_DOCKER_TESTS=1 or CI is set
cd services/dataset-validator && make test-docker                # Docker smoke tests only (sets RUN_DOCKER_TESTS=1)
cd services/cellxgene-validator && uv run pytest tests/ -v
cd services/hca-schema-validator && uv run pytest tests/ -v
```

### Coverage

CI's test matrix measures coverage for every project it tests and fails a project below its floor (#548). Each floor is `fail_under` in that project's `pyproject.toml`, beside `[tool.coverage.run] source`. The numbers are in each test job's section of the CI run's Summary page. Coverage counts branches as well as lines (`branch = true`), so the side of an `if` that no test takes counts as missed. The services (`package = false`) name their source by path (`src/<package>`): a child Python process can't import them by name, so a name source would count nothing that tests run in a subprocess.

```bash
cd packages/hca-anndata-tools && uv run pytest tests/ --cov --cov-report=term-missing   # coverage per file, checked against the floor
```

To reproduce CI's figure, pass the project's `pytest-args` from the test matrix in `.github/workflows/ci.yml` (`shared` passes `-m "not integration"`), install what the matrix's `apt` installs (the tracker packages skip their download tests without `aria2c`), and run on the entry's `python-version` where it sets one (`services/entry-sheet-validator` runs on 3.12). Set a floor from CI's figure, not from a run that skipped tests.

A plain `uv run pytest` does not measure coverage. When a change raises a project's coverage, raise its floor in the same PR, to the new figure rounded down, minus 1. A PR that lowers a floor says why. `hca-schema-validator`'s floor leaves out its vendored cellxgene-schema copy, which CI reports separately with no floor.

## Type Checking

Pyright covers `packages/hca-metadata-schema`, `packages/hca-anndata-tools`, `packages/hca-anndata-mcp`, `packages/hca-schema-validator`, `packages/hca-tracker-client`, `packages/hca-tracker-mcp`, `services/dataset-validator`, and `services/hca-schema-validator`. Config is `pyrightconfig.json` at repo root. Runs one pass per venv since each has a disjoint dep set.

Note: `hca-anndata-tools` and `hca-metadata-schema` don't declare pyright as a dev dep — their files are checked from the `hca-anndata-mcp` venv (which depends on tools, so it's a superset). `hca-tracker-client` is checked the same way, from the `hca-tracker-mcp` venv. This asymmetry persists under uv: the uv migration (#248) deliberately does **not** use a workspace, so each project keeps its own venv rather than sharing one.

```bash
make typecheck
```

A pre-commit hook can run this (plus `ruff --fix` and formatting) on `git commit`, but it is opt-in — it does nothing until you install it: `pip install pre-commit && pre-commit install`.

For Pylance to match in-editor, open the repo via `hca-validation-tools.code-workspace` (File → Open Workspace from File). Each package/service becomes its own root with its own uv `.venv/`, so imports resolve correctly per folder.

## Deployment Commands

```bash
# Lambda (Entry Sheet Validator) - ENV=dev by default, use ENV=prod for production
# The build needs an AWS profile that can fetch the Lambda Extension layer; it
# comes from LAMBDA_PROFILE in .env.make (override with PROFILE=... if needed).
# Deploy and invoke use DEV_LAMBDA_DEPLOY_PROFILE or PROD_LAMBDA_DEPLOY_PROFILE
# from .env.make, per ENV; the Batch targets use DEV_BATCH_PROFILE or
# PROD_BATCH_PROFILE. Each of those targets stops when PROFILE, its own profile
# variable or that variable's DEV_/PROD_ form for the current ENV is set on the
# command line, or in the environment and not in .env.make; AWS_PROFILE is ignored.
make build-lambda-container
make deploy-lambda-container ENV=dev
make invoke-lambda SHEET_ID=<google-sheet-id>

# Batch (Dataset Validator)
make batch-publish-container ENV=dev    # Build, tag, push to ECR, register job def
make batch-publish-container ENV=prod   # Same for production
make batch-submit-job ENV=dev
```

## Release Policy

All four publishable packages (`hca-metadata-schema`, also on npm as its data dictionaries; `hca-schema-validator`, `hca-anndata-tools`, `hca-anndata-mcp`) are pre-1.0 and treated as still iterating. Two flags in `release-please-config.json` shape the bump behavior:

- **`bump-minor-pre-major: true`** — on a 0.x package, `feat!` (BREAKING CHANGE) produces a minor bump (`0.12.1` → `0.13.0`), not release-please's default `0.x` → `1.0.0` promotion.
- **`bump-patch-for-minor-pre-major: true`** — non-breaking `feat:` commits produce a patch bump (`0.12.1` → `0.12.2`), not the default minor. This keeps the minor bump as the explicit "breaking change" signal at 0.x.

Net effect on 0.x packages: `fix:` → patch, `feat:` → patch, `feat!:` → minor. The minor digit is the only signal that a release contains a breaking change; consumers pinning `>=0.12,<0.13` get automatic patches but block on minors.

**Cutting 1.0.0 is a deliberate manual act.** When a package is API-stable enough to graduate, land a commit with `Release-As: 1.0.0` in the footer:

```
chore(<package>): graduate to 1.0.0

Release-As: 1.0.0
```

This is release-please's supported override mechanism — it overrides the auto-computed bump for the package whose path the commit touches. Don't hand-edit `.release-please-manifest.json`: that file is a back-reference to the last released version per path and editing it doesn't reliably cut a release; it can also desync from the git tags release-please uses for compare links.

Before tagging 1.0.0, widen the sibling bounds in `packages/hca-anndata-mcp/pyproject.toml`. They are capped at the next minor (`hca-anndata-tools>=0.6,<0.7`) because at 0.x a minor bump signals a breaking change; once a sibling reaches 1.0 that cap must become `<2`, or the MCP wheel will refuse to install alongside it.

**The data dictionaries' npm package.** `packages/hca-metadata-schema/data_dictionaries/` is published to npm as `hca-metadata-schema` (#881), for the HCA Data Portal and the HCA Atlas Tracker. It is the same package as PyPI's `hca-metadata-schema`: the one release-please component bumps both (`package.json` through `extra-files`), and the npm job publishes after the PyPI publish succeeds, so the two registries carry the same versions. What makes a dictionary change breaking is §4.3 of `docs/schema-version-contract.md`.

**The schema release PR also bumps the service locks** (#907). A service that resolves `hca-metadata-schema` from the checkout (today `dataset-validator` and `entry-sheet-validator`) records its version in its committed `uv.lock`, so the component's `extra-files` rewrites it in every `services/*/uv.lock`. The filter matches only an `editable` entry, so a lock that installs the schema from PyPI keeps its version and hash. It reads `@.name.value`, not `@.name`, because release-please's TOML parser wraps each scalar in an object. If a schema release PR's lint fails on a stale service lock, check that filter, then the release-please run's log: release-please only warns, and leaves a lock unchanged, when the filter matches nothing (as it does for the services that don't use the schema) or a lock fails to parse. A change to this entry reaches a release PR that is already open, because release-please rebuilds it on the next push to `main`.

**Private packages.** `hca-tracker-client` and `hca-tracker-mcp` are deliberately **not** published: they are not in `release-please-config.json` and have no publish job. They are installed from git (`uvx --from "git+https://github.com/clevercanary/hca-validation-tools@main#subdirectory=packages/hca-tracker-mcp" hca-tracker-mcp`) or a local path (`uv tool install ./packages/hca-tracker-mcp`); uv builds `hca-tracker-client` from the same commit via `[tool.uv.sources]`. Their versions are bumped by hand. Don't add them to release-please without deciding to publish.

`scripts/check_sibling_deps.py` runs in the publish workflow and fails the build if a sibling is declared without a bound, as a direct `file://` reference, or with a bound that excludes the sibling's current version. CI's "sibling version bounds" job runs the same check on every pull request and on `main` with `--upper-limits-only`, which ignores a bound's minimum: a PR may raise the minimum to a sibling version whose release PR is still open, so only the publish workflow fails on that (#1005). None of these are visible locally: `[tool.uv.sources]` resolves siblings from the checkout, so `uv sync`, pytest, and pyright all pass regardless of what the bound says.

**Minor-bumping a package means updating the bound in every sibling that depends on it.** release-please bumps a package's own version but has no Python plugin that rewrites dependents' constraints, so it will not do this for you. Concretely: if `hca-anndata-tools` goes `0.6.x` → `0.7.0` while `hca-anndata-mcp` still declares `hca-anndata-tools>=0.6,<0.7`, nothing breaks locally — but CI fails on `main` and on every PR, and `hca-anndata-mcp`'s **next release will fail** at the `check_sibling_deps.py` step, because the wheel would tell consumers to install a version the package was never built against. That failure is intentional; fix it by widening the bound in `packages/hca-anndata-mcp/pyproject.toml`, not by bypassing the check. Widen it before merging the sibling's release PR: an upper limit ahead of the repo passes the check.

**Each component has its own release PR** (`"separate-pull-requests": true` in `release-please-config.json`, #804), and merging one releases only that component. **When `hca-anndata-mcp`'s bounds require sibling versions that are still in open release PRs, merge every one of those siblings' PRs first, and wait for each sibling's PyPI publish job to succeed.** For example, `hca-anndata-mcp` requiring `hca-anndata-tools>=0.7.2` while `hca-anndata-tools` 0.7.2 is an open release PR. Merged the other way round, `hca-anndata-mcp`'s tag is cut but its publish fails at the `check_sibling_deps.py` step, because the bound excludes the sibling version still in the repo. (The check reads sibling versions from the repo, not PyPI, so if a sibling's merge succeeded but its publish failed, it won't catch an MCP wheel that depends on the missing version.) Don't re-run the workflow to recover: a `workflow_dispatch` run builds `main` as it is now, not the tagged commit. Leave that version unpublished, merge the siblings' release PRs, and the next `hca-anndata-mcp` release publishes normally.

**After merging a release PR, wait for the Release Please run on `main` before merging the next one** (#1006). Every release PR changes a line of `.release-please-manifest.json`, so merging one can put the others in conflict. That run rebuilds each open release PR on the new `main` (`"always-update": true`), which clears the conflict.

**CI runs on every release PR because our GitHub App opens it** (#912). GitHub holds the CI run of a PR made with the workflow's default `GITHUB_TOKEN` until someone approves it, so `release-please.yml` uses a token from the App whose Client ID it names. The `clevercanary` organization owns the App, and its owners manage it under the organization's Settings → Developer settings → GitHub Apps. The token can write contents, issues and pull requests, only in the repos the App is installed on, and expires within an hour. **No key is stored anywhere:** the App's workload federation policy gives a token only to a job of this repo's `.github/workflows/release-please.yml` that runs on `main` in the `release-bot` environment. The publish jobs are not in that environment, because they run build tools from PyPI. The policy names the environment by its ID (`environment_node_id`), so a deleted and recreated environment no longer matches. Renaming the file or the branch, or recreating the environment, means updating the policy, or the `release-please` job fails before it does anything, and no package can publish.

**The same order applies one level down: `hca-anndata-tools` depends on `hca-metadata-schema`** (#350). Merge a schema release PR, and wait for its publish, before merging a tools release PR whose bound needs it. A schema **minor** bump (a breaking schema change, `docs/schema-version-contract.md` §3) also means widening `hca-metadata-schema>=0.x,<0.y` in `packages/hca-anndata-tools/pyproject.toml` before merging the schema release PR, as above. `shared` declares the same bound, but nothing enforces it there: `shared` is not published, and its path source overrides the bound locally. `packages/hca-schema-validator` declares it too, in its `dev` group, which is not part of the published package and which a path source also overrides. Widen all three in one change, so that they agree.

## Updating hca-schema-validator in the Batch Service

The Docker image installs from `uv.lock` (via `uv export`), so **the lock is what decides which version ships** — not the constraint in `pyproject.toml`. Which of the two you touch depends on where the new release lands.

**The release workflow does the first case for you** (#911). After a validator release publishes, the `batch-lock` and `batch-lock-pr` jobs in `release-please.yml` open a PR that moves the lock, and CI runs on it. For a release outside the constraint they open an issue instead, and the second case below is yours to do. Do the first case by hand only when one of those jobs failed and a re-run doesn't help, or when the publish was recovered with a `workflow_dispatch` run, which reports no release and so opens nothing.

**A patch release inside the existing constraint** (e.g. `0.14.0` → `0.14.1`, against `>=0.14.0,<0.15.0`):

1. `cd services/hca-schema-validator && uv lock --upgrade-package hca-schema-validator`
2. Commit `uv.lock`

No pin bump is needed — the constraint already admits it. But a bare `uv lock` **will not pick the new version up**: it re-resolves conservatively and keeps the existing locked version. Only `uv lock --upgrade-package <package>` moves the lock. That failure is **silent** — the build succeeds and the image just keeps shipping the old validator.

**A release that crosses the constraint** (e.g. `0.14.x` → `0.15.0`):

1. Bump the version pin in `services/hca-schema-validator/pyproject.toml`
2. `cd services/hca-schema-validator && uv lock`
3. Commit `pyproject.toml` and `uv.lock` together

Here `uv lock` is enough, because the constraint changed.

Either way, confirm the lock actually moved before building:

```bash
grep -A1 'name = "hca-schema-validator"' services/hca-schema-validator/uv.lock
```

### Only build the image from a clean tree

```bash
make batch-publish-container ENV=dev     # then ENV=prod, from main
```

**The image's contents and its tag come from different places.** `docker build` copies from the **working tree**, so it picks up uncommitted edits; the tag is `git rev-parse --short HEAD`, i.e. the **last commit**. Build with a dirty tree and you publish an image whose tag names a commit that does not contain what is inside it — nobody can then tell what is deployed, because checking out that SHA reproduces a *different* image. `make publish-batch` refuses to run from a dirty tree for this reason; do not work around it.

**Dev may be built from a branch.** A clean branch commit is a real commit, so the tag still reproduces the image — that is how a change is validated on dev before it merges. **Prod should be built from `main`**, so that what is running in production is on the mainline and not on a branch that may never land.

## Architecture

**Multi-Service Structure:**
- `shared/` - Core library with Pydantic validation, entry sheet logic and the data dictionary build. All services depend on this via a uv path dependency (`[tool.uv.sources]`).
- `services/entry-sheet-validator/` - AWS Lambda service for Google Sheets validation
- `services/dataset-validator/` - AWS Batch service for H5AD file validation using cap-upload-validator
- `services/hca-schema-validator/` - Service wrapper for the published PyPI package
- `services/cellxgene-validator/` - Wrapper for cellxgene-schema validator
- `packages/hca-schema-validator/` - Publishable PyPI package (automated releases via release-please)
- `packages/hca-metadata-schema/` - The LinkML schema and its generated Pydantic models, published to PyPI (#350), and the generated data dictionaries in `data_dictionaries/`, published to npm at the same version (#881). `shared` and `hca-anndata-tools` depend on it.
- `packages/hca-anndata-tools/`, `packages/hca-anndata-mcp/` - h5ad inspection/editing library and its MCP server
- `packages/hca-tracker-client/`, `packages/hca-tracker-mcp/` - HCA Atlas Tracker listing/download library (downloads run in an aria2 daemon) and its MCP server; private, not published to PyPI
- `deployment/` - Dockerfiles and deployment configs per service

**Schema-Driven Validation:**
- LinkML YAML schemas in `packages/hca-metadata-schema/src/hca_metadata_schema/` define entities (Dataset, Donor, Sample, Cell)
- `make gen-schema` generates Pydantic models to `packages/hca-metadata-schema/src/hca_metadata_schema/generated/core.py`
- Bionetwork-specific schemas (adipose, gut, musculoskeletal) extend the core schema
- Tier 2 metadata has its own schema root, `tier_2/tier_2.yaml`, released at the core schema's version: `Tier2Donor` and `Tier2Sample` hold the ID that joins a record to Tier 1, and each of the 17 networks with a Tier 2 Sheet extends them (`MusculoskeletalTier2Donor` in `tier_2/bionetwork/`), with the fields in `tier_2/slots.yaml` and their allowed values in `tier_2/enums.yaml`. As in Tier 1, a library field is a sample field, shown in the dictionary's Library section. It imports nothing from Tier 1 but its enums (for the `BioNetwork` keys), and `core.yaml` doesn't import it, so the validators and the generated models never see it; only the Tier 2 data dictionary reads it (#790)

**Service Independence:**
- Each service has its own `pyproject.toml` and uv environment (project-local `.venv/`)
- Services that depend on the shared library (`entry-sheet-validator`, `dataset-validator`) declare `hca-validation-shared` in `[project].dependencies`; `[tool.uv.sources] hca-validation-shared = { path = "../../shared", editable = true }` redirects that dependency to the local checkout for development. (`cellxgene-validator` and `hca-schema-validator` don't depend on shared.)
- Different deployment targets allow for different dependency profiles (Lambda is lightweight, Batch has heavy scientific stack)

## Environment Configuration

- `.env` - Google Service Account JSON credentials for Sheets API access, and the HCA Atlas Tracker API token (`HCA_TRACKER_URL`, `HCA_TRACKER_API_TOKEN`) read by `hca-tracker-mcp`
- `.env.make` - AWS deployment settings (account IDs, regions, role ARNs for dev/prod)

**Never read `.env`** (no `cat`, `Read`, `grep`, or sourcing it into a command whose output you see). It holds live credentials, and anything read lands in the transcript. Code that needs a value loads it itself (as `hca_tracker_client.load_config` does); to check one is set, test for the key's presence without printing its value, or ask the user.

## Key Technologies

- uv for dependency management across `packages/`, `shared/`, and `services/` (project-local `.venv/`, its own `uv.lock` per project — no workspace, see #248). Service locks are committed, and CI's lint job fails if one is stale; run `uv lock` in that service to fix it, except on a schema release PR, which bumps them itself (see the Release Policy). Library locks under `packages/` and `shared/` are gitignored (see #483). The Poetry→uv migration (#248) is complete.
- LinkML for schema definition
- Pydantic for runtime validation
- gspread for Google Sheets API
- anndata for H5AD file handling
- Docker multi-stage builds for AWS deployments

## Git Workflow

When starting work on a change:

1. Create a GitHub issue first: `gh issue create --title "..." --body "..."`
2. Create a feature branch using the format: `<github-username>/<issue-number>-<short-description>` (e.g., `noopdog/181-fix-package-publish`)
3. Make changes and commit to the feature branch
4. Push and open a PR linking the issue: `gh pr create --title "..." --body "Closes #<issue-number>"`

## Surprises

You may encounter an environment, tool, dependency, or constraint that the
user never mentioned and that changes your approach. Examples: a conda
environment, an unexpected framework, or a missing credential. When that
happens, STOP and ask before proceeding. Do not work around the surprise
silently.
