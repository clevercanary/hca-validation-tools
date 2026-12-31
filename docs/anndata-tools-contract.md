# Contract: hca-anndata-tools / MCP / skills

**Status:** Draft — principles under discussion
**Date:** 2026-08-26
**Prompted by:** PR #642 review (issues #637, #638, #641). The review found the code sound where a rule existed and wrong exactly where no rule had been written down. This document is that rule set.

## Problem

The package grew one hand-rolled h5py read per tool, so one upstream encoding
(`nullable-string-array`) produced six different opaque failures. The fix
(#637/#642) centralized reads — and the review of that fix showed the same
pattern one layer up: callers of the new readers each improvised their own
policy for what the readers now return, and the write boundary was guarded
tool-by-tool. Every finding traced to a missing contract, not to a wrong line.

This document states the contract once. Code review checks changes against it;
the skills reference it instead of enumerating per-tool behavior that drifts.

## The one-line contract

**Read wide, write narrow.** We read everything anndata reads; we write only
the **CellxGENE-compatible profile**. For strings that means anndata's plain
`string-array` encoding, never `nullable-string-array` (pandas `StringDtype`'s
values + mask serialization): a tool that touches one converts it to plain
strings or refuses by name; it never emits it. The *numeric* nullable
encodings (`nullable-integer` / `nullable-boolean`, from pandas `Int64` /
`boolean`) are **inside** the profile: anndata — cellxgene-schema's own pin —
reads and writes them ungated, so the CxG toolchain itself produces and
accepts them, and refusing them would block files nothing downstream
rejects.

## Scope: the files we operate on

**We operate on files anndata can read.** A file
`open_h5ad(path, backed="r")` cannot open is out of scope — refused, not
repaired, not partially processed. That open uses anndata's own readers
("What the gate's open reads", below), so this document maintains no list of
failure modes: whatever the open raises on is out, by definition.

**We are not in the diagnosis business.** A file anndata cannot open gets
anndata's own error and nothing else. We do not inspect it, report on its
storage layer, describe what is wrong with it, or partially process it.
That makes the gate unconditional: the storage-layer readers are gated too,
even though they are how one might otherwise ask *why* a file will not open.
Wanting to know why is a diagnosis need, and a tool of ours reporting
confidently on a file anndata rejected is the failure this rule removes.

**Enforced by `_io.gate_h5ad_paths` (#661)**, which opens every parameter
named in `GATED_PATH_PARAMS` through anndata before the tool body runs. The
gate is per *path*, not per tool: `copy_cap_annotations` opened its source
through anndata and read its target with raw h5py, so a per-tool audit passed
it while an unopenable target was still snapshotted and written.

The gate opens the file the tool will read. For most tools that is the path's
latest edit snapshot. `compare_h5ad` reads the two files named, so it carries
`_io.gate_named_h5ad_paths`, which opens each path as given.

**What the gate's open reads.** `open_h5ad(path, backed="r")` reads every
element that `ad.read_h5ad(path, backed="r")` reads, with anndata's readers,
except the values of a layer in an encoding anndata 0.8 or later writes:

- For a layer encoded `csr_matrix`, `csc_matrix` or `array`, the open reads
  the encoding and checks the stored shape against `obs` and `var`. The
  values stay on disk, as anndata leaves the values of `X` and `raw.X`.
- So a damaged value inside `X`, `raw.X` or a layer passes the gate, and so
  does a sparse one that lacks its `data`, `indices` or `indptr`. The tool
  that reads that matrix meets it.
- A file in a layout older than anndata 0.8 (`_io._has_old_layout`) is
  opened by `ad.read_h5ad(path, backed="r")` itself, layers included.

The reason is memory. A layer read whole can be larger than the machine's
memory, and the gate opens the file before each gated tool runs.

**CAP is the system of record for its exports; we never write to one.** A
CAP export is a copy of a record CAP owns. Editing it does not update that
record — it forks it, leaving a divergent file that CAP will overwrite or
contradict on its next export, and no way to tell which one a downstream
reader has. The intended predicate is a file that declares a CellxGENE schema
version *or* carries the legacy CAP layout: two ways the same kind of export
announces itself, and the same reasoning covers a CellxGENE export (#533,
#596).

What we may do with a CAP export is *read* it: `copy_cap_annotations` copies
its annotations into an HCA file, and `convert_cellxgene_to_hca` produces a
new HCA file from it. Both write somewhere else.

**The enforcement is partial and inconsistent — a gap, not a design (#665).**
Enumerated rather than asserted, because "every writer refuses it" was the
obvious sentence and it is false twice over:

| Writer | Refuses a schema-version export | Refuses a legacy-layout export |
|---|---|---|
| `rename_cell_ids` | yes | yes |
| `set_source_dataset` | yes | yes |
| `set_obs` | yes | yes |
| `drop_obs_columns` | **no** | yes |
| `merge_obs_categories` | **no** | yes |
| `backfill_obs_from_source` | **no** | yes |
| `rename_obs_column` | **no** | yes |
| `strip_forbidden_obs_columns` | yes | **no** |
| `strip_cap_annotations` | yes | **no** |
| `copy_matrix_from_file` (target) | yes | yes |
| `set_uns`, `replace_placeholder_values`, `set_producer_uns`, `compress_h5ad`, `normalize_raw`, `copy_cap_annotations` (target) | **no** | **no** |

Only `rename_cell_ids`, `set_source_dataset`, `set_obs` and `copy_matrix_from_file` implement the rule as stated, and `set_source_dataset` also refuses a file not named as a tracker download, since a CAP export named by its title may carry neither marker (#776). The other three would accept such an export. Per principle 8, ten
hand-rolled preflights with four different predicates is the smell that the
chokepoint is missing.

One consequence is worth stating, because it looks like an inconsistency and
is not: **under this rule a CAP export carries none of our `-edit-`
snapshots**, because nothing of ours writes one. So `resolve_latest` on a CAP
source is identity, and that is why `copy_cap_annotations` resolves its
`target_path` — an HCA file, versioned like every other writer's output — and
leaves `source_path` alone. The asymmetry is the rule showing through, not an
oversight.

That is what the rule buys, not what the code currently guarantees: the gaps
below can still fork a CAP export, and `compress_h5ad` on one has been
observed writing a `cap-edit-<ts>.h5ad` beside it. In that state
`copy_cap_annotations`' gate resolves the source while its body does not, so
the two look at different files. The state is off-spec on arrival — a forked
record is a worse problem than the mismatch — and closing #665 removes it at
the source. Worth knowing about; not worth a guard here.

**We do not support `/` in a name, and will not.** h5py resolves a member
name as a *path*, not a literal key: `obs["sub/col"]` walks into a subgroup
and `obs["/uns/title"]` leaves `obs` altogether — `"/uns/title" in obs` is
`True`. So a `/` in an obs `column-order` entry turns `del obs[name]` into a
delete somewhere else in the file (#623). We refuse such a file rather than
resolve, quote or escape the name; there is no reading of a `/` name we want
to be right about.

Note this is *not* covered by the anndata gate above, and cannot be. A
dangling `/` entry makes the file unopenable, so the gate catches that one by
accident — but a `/` entry that **resolves** opens perfectly cleanly, and it
is the dangerous one, because it is the one where the delete finds something
to delete. `guards.is_malformed_name` is what refuses it, checked against
every `column-order` entry rather than the first few the message would name.

**A load failure should reach the user as anndata's, not as ours** —
principles 11 and 15 say how, and #657 is the work: today the tool handlers
flatten it to `str(e)`, losing the type and the traceback. What we add on
top is what anndata cannot know: that the file is out of scope for these
tools, and that the fix belongs upstream with whoever produced it.

**The boundary stops at the MCP wrapper.** This contract governs
`hca-anndata-tools` and `hca-anndata-mcp`. `hca-schema-validator` is a
separate published package with its own conventions — where it flattens a
load failure (`cell_annotation_validator.py`, "Unable to read h5ad
file: …"), the fix belongs in the MCP tool that wraps it, not in the
vendored validator. An MCP tool that wraps a validator carries the gate
above, unless the validator opens the file with anndata's own readers.
`validate_cell_annotation` carries it: its validator reads only `uns` and
the `obs` column names. `validate_schema` does not: its validator reads the
file with anndata's readers.

*Closed by #661.* This was a known deviation for as long as the rule was
documented but unenforced: `rename_cell_ids` read its selector column,
`backfill_obs_from_source` its source side, and `validate_marker_genes` its
gene names, all with raw h5py, and so ran to completion on a file nobody can
open — the writers leaving a snapshot behind and reporting success. Fifteen
tools were in that state by the time anyone counted. The gate above is the
enforcement.

The evidence that shaped it is worth keeping, because it is also why the test
suite carries exactly one unopenable fixture. The rule holds for *any*
unopenable file, not for one exotic shape. The corpus
carries a real instance: of the 223 files scanned (809 GB), one is a
truncated download (#658). A truncated h5ad arrives by ordinary means — an
interrupted transfer — and every read above proceeds on it identically.

The shape that *prompted* this rule, a categorical whose `categories` child
is masked ("Categorical categories cannot be null"), is a footnote by
comparison, and enumerating such shapes in fixtures is the mistake #651 was
closed for: **0 of the 223** hold it, and on the pinned versions nothing but
raw h5py can produce one. Checkable in three lines — pandas 2.3.3 raises
`Categorical categories cannot be null` for a list, an `Index` and a
`StringDtype` array alike, and anndata 0.11.4 refuses to write the
nullable-string encoding at all (`allow_write_nullable_strings` is False).
Re-run it when the anndata pin moves; it is on the list in "The anndata pin,
precisely".

**Reopen when** a tool is found reaching a file it did not open through
anndata. #661 carried the enforcement and closed the deviation; #657 still
carries the reporting rule (the type and traceback, not the message).

## Worked example: the liver obs index

Every principle below has a concrete face in this file. In the liver
integrated objects, the obs index is not a dataset of strings — it is a group:

```
/obs/_index                (Group, encoding-type = "nullable-string-array")
    values   (Dataset: 8811 strings, gzip, chunked)
    mask     (Dataset: 8811 bools — True means "this cell has no ID")
```

This is how anndata serializes a pandas `StringDtype` column. Strings have no
in-band "missing" the way floats have NaN — any sentinel (`""`, `"NA"`) is
also a legitimate value — so missingness moves out of band: `mask[i] == True`
means `values[i]` is meaningless fill and the entry is `pd.NA`. The encoding
is *more* faithful than a plain string array, not less; the files are not
malformed.

We still do not write it, for two independent reasons:

1. **Compatibility (the load-bearing one).** Our output must ingest at
   CellxGENE and CAP, so we deliberately emit the non-nullable profile —
   plain string arrays. The environment enforces this by default: anndata
   0.11.4's `allow_write_nullable_strings` ships False and raises on
   `StringArray`. Writing the nullable encoding would produce files our own
   downstream refuses, even where technically easy.
2. **Mechanics.** The in-place surgical writer (`replace_string_dataset` →
   `storage_like`) mirrors the chunking and compression of an existing
   Dataset; a Group has neither. `is_writable_element` tests exactly that.

And the conversion to the profile splits cleanly on the mask:

- **mask all zero** (every liver file we hold): flattening to a plain string
  array is provably lossless — this is the #641 write path.
- **any mask bit set**: there is no faithful conversion — a masked cell *has
  no ID*, every fill fabricates one, `str(pd.NA)` collapses all masked rows
  to the same `"<NA>"`, and pandas joins NA to NA, so the fabrication then
  silently *matches things*. This is a data problem to refuse by name, not
  an encoding problem to paper over. One shape sits outside even the
  read-wide guarantee: a *categorical* whose **categories** are masked is a
  file anndata itself cannot read ("Categorical categories cannot be
  null"), so principle 2 does not apply to it — the file is out of scope
  (see Scope, above). The naming lives in the shared readers (`open_h5ad`
  for columns, `read_index` for indexes), and since #661 every tool reaches
  them: the gate opens each path through anndata before the tool body runs,
  so a masked-categories file is named the same way whichever tool met it.
  A masked *index* is a different shape with a different answer — anndata
  reads it and hands back `pd.NA`, so no gate sees it and `read_index`'s
  refusal is what protects identifiers.

## The anndata pin, precisely

Where the version constraint actually lives matters for maintenance:

- `hca-anndata-tools` declares `anndata>=0.11,<0.12` — capped below 0.12 so
  CI, which resolves fresh (package locks are gitignored), tests the writer
  this profile is defined against; the cap moves when cellxgene-schema's
  pin moves. (0.12 already serializes some encodings differently — its
  first CI run failed the encoding-matrix tests on exactly that.)
- `hca-schema-validator` declares `anndata==0.11.4`, and its pyproject says
  why: these are **cellxgene-schema 7.0.0's pins (unchanged in 7.0.1), not
  ours** — the vendored validator must reproduce that environment to behave
  identically, so they must not be relaxed to suit another package.
- `hca-anndata-mcp` depends on both siblings, so the environment every MCP
  tool actually runs in resolves anndata to **0.11.4** via the validator.
  `hca-anndata-tools`' own lock resolves 0.11.4 today as well.

Consequences: (a) do not upgrade anndata to chase writer features — the pin
follows cellxgene-schema, and moves only when the vendored validator moves;
(b) anndata 0.11.4 is the writer the profile is defined against — its
`allow_write_nullable_strings=False` default and its `StringArray` refusal
are the versioned facts behind principle 5; (c) when cellxgene-schema does
bump anndata someday, this document's write-profile claims are the checklist
of behaviors to re-verify; (d) `_io._read_backed` reads the elements that
anndata 0.11's `read_h5ad_backed` reads, so compare the two again when the
pin moves; (e) `write._write_backed` repeats the steps that anndata 0.11's
`write_h5ad` runs before it writes, and its `_copy_sparse_in_pieces` writes an
on-disk sparse matrix with the arrays and attributes that
`write_sparse_dataset` and `write_sparse_compressed` write, so compare each
pair again as well. For a file with no `X`, `_write_backed` names each other
element that anndata's `write_anndata` writes, so compare those lists too. Tests
write a file through both paths, with and without `X`, and require the two
outputs to compare equal.

## The tool taxonomy

Every tool belongs to exactly one class, and its class — not its name —
determines what files it must accept.

| Class | What it does | Examples | Must accept |
|---|---|---|---|
| **Read-only** | Reads, never writes | `get_summary`, `view_data`, `get_storage_info`, `compare_h5ad`, `validate_*` | Anything anndata reads. No exceptions. |
| **Copy-and-transplant** | Reads source, writes a *fresh* file through anndata, moves elements between files | `convert_cellxgene_to_hca` | Anything anndata reads on the source side; the file it writes contains only profile encodings |
| **In-place surgical** | Snapshots, then rewrites *specific elements* preserving the rest byte-for-byte | `rename_cell_ids`, `merge_obs_categories`, `backfill_obs_from_source` (target side), `copy_matrix_from_file` (target side), `replace_placeholder_values`, `set_obs` | Reads anything anndata reads; normalizes the elements it rewrites (#641); refuses **before the snapshot** only for masked values it would have to keep |
| **Full rewrite** | Writes the whole file through anndata's writer. `normalize_raw` loads the file whole first; the others leave each matrix on disk and copy it in pieces | `compress_h5ad`, `set_uns`, `populate_labels`, `label_h5ad`, `normalize_raw` | Reads anything anndata reads; the file it writes contains only profile encodings (nullable input: #641 normalize-on-write) |

A tool's *read* side is never allowed to be stricter than its class requires.
Concretely: a surgical tool's read-only **source** (backfill's source file, a
selector column) must accept everything anndata reads, even when its write
target is constrained.

## Principles

### Reading

1. **Read through anndata's registry.** Every read of a stamped element must
   go through `anndata.io.read_elem` (via `_io.read_element` / `read_index`).
   Reading an element through the registry is not the same as opening the
   file through anndata: `read_elem` on a masked `categories` *child*
   returns `pd.NA` without complaint (which is why `read_index` preflights
   ahead of it — on the categorical *group* `read_elem` does raise, unnamed).
   Since #661 no read proceeds on a file its own open rejects. The fifteen
   tools that had no open at all get one from `gate_h5ad_paths`; the ten that
   already opened through `open_h5ad` keep their own mode, which reads at
   least as much, so nothing slips past either. The gate's open, and a tool's
   own `open_h5ad(path, backed="r")`, both leave layer values on disk (Scope).
   A raw h5py read is permitted only where the job is the storage layer
   itself — inspecting or preserving chunking, compression, dtype, attrs —
   and the reason must be stated at the site. "It seemed simpler" is not a
   reason; that is how six divergent failures happened.

2. **We read everything anndata reads.** If `ad.read_h5ad` accepts a file,
   our readers accept it. "Cannot read" is never a valid failure for such a
   file — the only valid refusals are semantic (principle 4), write-side
   (principles 5–6), or out of scope (anndata cannot read the file at all).

3. **`pd.NA` is a legal reader output, and each caller must name its policy.**
   Readers pass masked values through as `pd.NA`; they do not stringify,
   fill, or drop them. Each caller must do exactly one of:
   - **refuse by name** — identifiers and join keys (`read_index` refuses a
     masked index: `str(pd.NA)` is `"<NA>"` and NA joins NA, silently);
   - **skip** — aggregations where absence is ordinary (a masked
     placeholder value is simply not a placeholder match);
   - **propagate** — when the consumer is NA-aware (pandas factorize).

   Translation is never on the menu: where the HCA schema defines a spelling
   for "unknown" (an `unknown` ontology term, a categorical NaN), writing that
   spelling is a curator decision made with schema knowledge — never a
   read-time default a tool applies silently.

   `str(value)`, `value.lower()`, `sorted(set_containing_values)` on reader
   output without an NA check are each a bug by definition — the three shapes
   the #642 review caught.

4. **Semantic refusals stay with the caller that owns the remedy.** Duplicate
   IDs, masked indexes, missing columns — these are data problems with
   caller-specific remedies, and two refusals with different remedies must
   not be flattened into one (rename distinguishes "duplicates already
   exist: repair the file" from "the rename would create them: change the
   arguments"). Readers detect only what makes the *read itself* unsafe.

### Writing

5. **We write one profile: CellxGENE-compatible, with strings plain.**
   Output compatibility is the deliberate design center, not a limitation:
   whatever we emit must ingest at CellxGENE and CAP. Nullable *string*
   encodings are legal input and never output — a tool that rewrites one
   either converts it to plain strings losslessly (mask all zero — #641's
   normalize-on-write) or refuses by name (any mask set: the data has no
   faithful plain representation). No tool silently emits a nullable string,
   and no tool "supports" writing them — that would be a bug against this
   principle, not a feature. The boundary is drawn where the evidence is:
   anndata 0.11.4 gates exactly nullable strings
   (`allow_write_nullable_strings`) and nothing else, so nullable
   integer/boolean columns pass through untouched and unflagged.

6. **One predicate judges in-place writability, and nothing else does.**
   `is_writable_element` — container, not encoding name — is the only code
   allowed to decide whether an element can be rewritten in place today. No
   tool may carry its own encoding check or hardcoded encoding refusal.
   (Backfill's hand-rolled "nullable-dtype layout" check was the violation:
   it refused readable source files and leaked h5py internals on the liver
   shape.)

7. **Refuse before expensive work — and only for data problems.** A tool
   that will fail must fail before its multi-gigabyte snapshot or stream,
   naming the element and the problem (principle 11). Since #641 encodings are never a reason to refuse: **every
   write normalizes what it touches, in its own path** — the funnel
   in-memory, `replace_string_dataset` as it rewrites an element, convert
   over its whole copy — so no tool depends on a side effect of another
   tool. What remains refusable is data: masked (null) string values, which
   no rewrite may flatten.

8. **Enforcement lives at the chokepoint; per-tool preflights are a courtesy.**
   The write boundary is enforced once, at the funnel every full rewrite
   passes through (`write_h5ad`), so a new **full-rewrite** tool inherits it
   without a guard of its own. Surgical, copy-and-transplant and read-only
   tools do not pass through that funnel and inherit nothing from it — read
   the class before assuming a chokepoint reaches a tool.
   Per-tool preflights (rename, merge) exist to fail *earlier*, before the
   snapshot — they are an optimization on top of the chokepoint, never a
   substitute for it. A guard added tool-by-tool is the smell that the
   chokepoint is missing.

9. **A failed write leaves no plausible artifact.** If a write fails partway,
   the partial output is removed (or written to a name the lineage resolver
   ignores). A truncated file matching the `-edit-<timestamp>` snapshot
   pattern is indistinguishable from a good snapshot, which is worse than no
   file.

### Agreement

10. **Inspection tells the truth about what writes will do.** Since #641
    no tool refuses an encoding, so the report's `unsupported` list is
    informational: the nullable-string elements a write would normalize.
    A file it calls clean is written byte-compatibly; a flagged file is
    normalized element-by-element as writes touch it. Where inspection
    sees less than the writers reach (varm and uns are normalized but not
    inspected), the report's docs say so. Masked string values remain the
    one refusal, enforced at the shared readers and at every write path.
    A tool that reaches an element without either does not check — Scope
    records those reads.

### Errors

11. **Every refusal a user sees is one we wrote.** A refusal is a decision
    we made — a data problem, a semantic conflict, an out-of-profile write —
    and it carries our words, never an h5py or anndata internal
    (`'Group' object has no attribute 'dtype'`) leaked as if it were one.
    That is a rule about *refusals*, not about every string a tool can
    return: an exception nobody decided is not a refusal, and principle 15
    says what happens to it.

    **The scope gate is the one deliberate exception, and it proves the
    rule.** "This file is out of scope" is not a decision we made about the
    file's contents — anndata made it, and we have nothing to add, because we
    are not in the diagnosis business (see Scope). So `gate_h5ad_paths`
    passes anndata's message through verbatim rather than wrapping it. The
    single place we do add words is `open_h5ad`'s masked-categories rename,
    where pandas names no column and a caller cannot act on the message
    without one; the original is chained.

    The trade is real and worth naming: a tool's own refusal was often more
    specific than anndata's. `get_storage_info` used to report an unstamped
    obs index as `unstamped`, which is exactly what a curator wants to know,
    and now returns anndata's `IORegistryError` instead. That is the price of
    the rule, paid deliberately.

12. **No guards against things that cannot happen.** No runtime isinstance
    checks on internal paths whose callers are all statically known and
    guarded; no defensive handling for states an upstream refusal already
    excludes. Every guard must name a reachable input. (Standing answer to
    the recurring Copilot suggestion on `_io.py`'s Group-typed parameters:
    the module docstring declares it the narrowing boundary — that is the
    contract, not a gap.)

### Change discipline

13. **Library-first, minimal diff.** Prefer deleting our code in favor of
    anndata/pandas/numpy over adding to it. Keep hand-rolled code only where
    it does something the library will not (layout-preserving writes), and
    record the reason next to it.

14. **A reader or writer change is never local.** Widening what a reader
    accepts widens the value domain of its callers; the caller audit is part
    of the same change, not a follow-up. (#642's read fix was correct and
    still produced five caller bugs — the audit was the missing half.)

### MCP layer

15. **A refusal is a return; anything that reaches the handler is not ours.**
    Semantic refusals carry a message and no traceback because they are
    `return {"error": ...}` — there is no exception, so there is none to
    withhold. An exception that reaches a tool's broad `except` is something
    that happened to us, not something we chose: a load failure, a disk full
    mid-write, a bug of our own. It should be returned whole, chained and
    tracebacked, because summarizing it to `str(e)` destroys the only thing
    that would explain it. It travels as two keys: a one-line `error` naming
    the exception type and its message, and the frames beside it under
    `traceback` — an MCP client renders the first, an agent diagnosing the
    failure reads the second. Both are bounded, so a single failure cannot
    fill a caller's context.

    **The line is drawn by origin, not by mechanism.** A refusal is ours
    whether it was returned or raised, so the ones that travel by the stack
    carry `_errors.Refusal` and a handler reports them verbatim. `_io`'s null
    index, the corrupt-nullable-group message, `convert`'s "Refusing to
    convert", and the two mutating-write refusals are all of this kind; they
    read as decisions, and a traceback would dress a retry instruction up as
    a crash. `_errors.failure_result` makes that call once, for every
    handler — a per-site judgement gets it wrong eventually, silently, since
    a refusal wearing a traceback still returns under `error` and the tests
    assert on substrings.

    **`copy_cap_annotations` is the only tool doing this so far** (#669);
    every other broad handler still ends `return {"error": str(e)}`, which is
    what #657 finishes by replacing each with `return failure_result(e)`. The
    audit is `return {"error": str(e)}` (the handler bodies still to change)
    against `return {"error": f"` (the refusals, which are already right).
    An edit either fully applies or leaves the file untouched. Every
    mutation lands in the edit log. Tools guarantee a *coherent* file, not a
    valid one — `validate_schema` owns the verdict.

### Skills layer

16. **Skills state the boundary by class, not by tool list.** The gate in
    curate/evaluate speaks in the taxonomy's terms ("a file anndata cannot
    open is out of scope; in-place surgical tools refuse masked values up
    front; full rewrites normalize at the write funnel") rather
    than naming tools one by one, so a new tool does not silently fall out of
    the prose. Any specific behavioral claim a skill does make about a tool
    must be pinned by a test.

### Testing

17. **Fixtures are independent of the code under test** (a fixture built
    through the reader it exercises hides the reader's bugs), **boundaries
    are pinned at both ends** (one test that X is accepted, one that Y is
    refused), and **the suite passes with zero warnings**.

## How writing works

Two write paths, one safety model. The model: **a destination name is
written only after an O_EXCL claim creates it** (`_try_claim` /
`_claim_snapshot_path` in `write.py`) — a same-second timestamp collision
waits out the boundary and regenerates; a claim that still fails refuses
(`SameSecondSnapshotError`), and an explicitly supplied output name that is
already taken is refused outright. Because the claim *created* the file, whatever
sits at that name afterwards is ours, so **failure cleanup unlinks it
unconditionally and can never delete pre-existing data** — and no partial
file is ever left wearing the `-edit-<timestamp>` name `resolve_latest`
selects by. Success then retires the previous snapshot
(`cleanup_previous_version`), keeping original + latest on disk.

| Path | Used by | Mechanism |
|---|---|---|
| **Copy-and-patch** | in-place surgical tools (rename, merge, backfill, replace_placeholder, copy_cap, copy_matrix, set_obs) | `snapshot_copy` / `snapshot_copy_hashed`: claim → streamed copy (digest inline) → h5py-patch the copy → unlink the claim on any failure. (convert's transplant additionally normalizes the copy's remaining nullable-string elements — `normalize_file_string_encodings`.) |
| **Full rewrite** | anndata-based tools (compress, normalize, set_uns, populate_labels, label) | `write_h5ad`: the masked-string refusal runs first — before `adata` is touched and before the source is hashed → profile normalization (`normalize_nullable_strings` — mask-0 nullable strings flattened to plain, dtype-only and value-identical) → entry validation + source hash (a validation failure after this point leaves only the value-identical normalization applied) → edit log stamped → claim → `adata.write_h5ad` for an in-memory AnnData, which only `normalize_raw` passes; for a backed one, anndata's `write_dispatched`, with each on-disk sparse matrix copied a piece at a time → unlink the claim on any failure |

Any destination h5ad — a snapshot or a converted output — is named and
written through one of these two functions (scratch files in temp dirs are
exempt) —
hand-rolling output-path handling around either is how `write_h5ad` itself
accumulated three data-loss hazards before adopting the claim (the #642
review rounds). The edit log is written into the output as part of the same
operation, so a snapshot and its provenance can never disagree.

Each edit-log entry the tools write in `uns['provenance']['edit_history']` is
built by `make_edit_entry` and records `timestamp`, `tool`, `tool_version`,
`hca_metadata_schema_version`, `operation`, `description` and `details`;
the write adds `source_file` and `source_sha256`.
`hca_metadata_schema_version` (#802) is the version of the `hca-metadata-schema`
package installed when the tool ran, so the log shows the schema behind every
edit. It does not claim the file satisfies that schema; only a validator says
that. `build_edit_log` requires only the five original keys, so an entry a
caller builds by hand can omit it. Entries written
before #802 lack it. Nothing is written to `uns['schema_version']`, which marks
a file that has been through CELLxGENE's `add-labels`.

## The two spellings of "missing"

The schema layer defines how a missing value is spelled, and the answer is
opposite in the two column families — which is the concrete reason principle
3 forbids tools from translating NA silently:

| Column family | Missing is spelled | NaN is | Defined by |
|---|---|---|---|
| Controlled ontology columns (`cell_type_ontology_term_id`, `sex_...`, `development_stage_...`, …) | the in-band token `"unknown"` (`"na"` in named special cases) | an **error** — "must not contain NaN values" (`_vendored/.../validate.py:731`) | cellxgene schema; HCA inherits it unchanged |
| Free-text producer columns (`library_id`, `library_preparation_batch`, `library_sequencing_run`) | **NaN / blank** (categorical code -1) | a warning with a count (`strongly_recommended`) | HCA only — the `placeholder_blocklist` in `hca_schema_definition.yaml` |

For the second family the blocklist makes `"unknown"`, `"na"`, `"n/a"`,
`"none"`, … an **error**, and the validator's message commands the blank
spelling outright: "Placeholder values are not allowed. Leave the value
missing (NaN/None) if not known" (`validator.py`). The rationale: in a
controlled vocabulary, `unknown` is an unambiguous schema token; in a
free-text ID column any word is indistinguishable from a real identifier —
`"unknown"` as a library ID silently becomes *a batch* in downstream
grouping. Out-of-band blank is the only spelling that cannot be mistaken for
data.

`backfill_obs_from_source` copies a source's placeholder into a blank cell as
it is, in either family, because it assumes the source is right. In the object,
a placeholder counts as a value, and only a real source value replaces it. Two
different placeholders are reported as a conflict, because they can differ in
meaning: in `manner_of_death`, `"not applicable"` means the donor is alive. A
wrong placeholder is fixed in the source first.

`DEFAULT_PLACEHOLDERS` in `_io.py` is the same list as the yaml blocklist:
`replace_placeholder_values` is the mechanical remedy for the family-2 error,
which is why the curate skill restricts it to those columns and routes every
other placeholder-looking value through curator-reviewed mappings.

## Decisions (2026-08-26)

1. **The `write_h5ad` chokepoint guard lands in #642**, together with
   principle 9's remove-partial-output-on-failure. In #642 the guard only
   *refuses* (named message, #641 reference); #641 then upgrades the same
   chokepoint from refusal to normalize-on-write. The only argument for
   deferring was diff minimality, and the partial-artifact hazard outweighs
   it.

2. **Backfill's refusal is fixed in #642.** In plain terms: backfill copies
   values from a *source* file into a *target* file. The source is only ever
   read — but one shared code path serves both sides and carries a
   hand-rolled "nullable-dtype layout is not supported" refusal. So today it
   wrongly refuses a source file the readers handle fine, and on the target
   side it refuses for the right reason but with its own message instead of
   the shared predicate's. Fix: the source side just reads; the target side
   refuses through `unwritable_element_reason` like every other surgical
   tool. In scope for #642 because the branch's own SKILL.md already claims
   backfill works on these files. (Superseded by Decision 4: #641 deleted
   `unwritable_element_reason` — the target side now normalizes what it
   rewrites, and only masked values refuse.) (Amended 2026-08-29: the source
   side reads with raw h5py rather than through the shared readers, so on a
   file anndata cannot open it used to report cells as `source_missing`
   instead of refusing. Closed by #661 — both sides are now gated, and the
   source side refuses with anndata's own message.)

3. **NA policy: tools never translate; they refuse, skip, or propagate.**
   - *Refuse* = stop the whole operation with a named error, because one
     missing value poisons the result — identifiers and join keys
     (`read_index`).
   - *Skip* = that entry contributes nothing and the operation continues —
     aggregations (`validate_marker_genes`: a masked evidence value simply
     yields no genes; report the skip count).
   - *Propagate* = hand the NA to machinery that natively understands it
     (pandas factorize in backfill).
   Converting an NA into a schema spelling of "unknown" is real work the
   schema sometimes defines — and it is *curator* work, done deliberately
   per column, never a tool's silent default (principle 3).
   `replace_placeholder_values` on a categorical whose *categories* are
   masked: refuse by name (a masked category has no value a rewrite could
   keep — Decision 4).

4. **#641 is normalize-on-write — implemented 2026-08-27.** Flatten
   nullable → plain where the mask is all zero (covers every liver file we
   hold); refuse by name where any mask bit is set. Not "nullable write
   support" — principle 5 rules that out as a goal. Implementation:
   `write.normalize_nullable_strings` (the funnel, in-memory),
   `_io.normalize_file_string_encodings` (convert's h5py pass), and
   `_io.replace_string_dataset` (in-place tools normalize the elements they
   rewrite); full-rewrite results carry `encodings_normalized`. Amended
   same day: normalization happens in **every** write path — no tool
   refuses an encoding or relies on another tool's write as the remedy.

5. **"Leave blank → becomes NaN" in the curation instructions is correct,
   and profile-compatible — for the columns it governs.** The mechanism:
   `replace_placeholder_values` works on *categorical* columns, and blanking
   sets the category code to **-1** — the categorical encoding's own in-band
   missing marker, which pandas reads back as NaN. A categorical with -1
   codes is still a plain codes+categories pair: no mask, no nullable
   encoding, fully inside the profile. Float columns likewise carry NaN
   in-band. The one shape with **no** in-band missing is a plain
   (non-categorical) *string* dataset — strings have no NaN, which is
   exactly why pandas invented the values+mask nullable encoding. So the
   write-side rule for a genuine NA is by column type:
   | Column type | Missing on disk | In profile? |
   |---|---|---|
   | categorical | code -1 | yes |
   | float | NaN | yes |
   | plain string | *(none exists)* | no — convert the column to categorical, or refuse |
