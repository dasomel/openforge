# Portfolio Ontology

Korean: [ontology-ko.md](ontology-ko.md)

The ontology gives the OpenForge portfolio registry a shared meaning: which concepts exist, which values each field may take, what each value means, and how registry fields map to concepts. It lives in `ontology/` as an independent area with its own data and schemas, and the Rust engine (`crates/openforge-ontology`) validates it in CI.

Status: Phase 1 (vocabulary, schema validation, baseline), Phase 2 (relation semantics, graph check, impact query) and the axiom work (relation axioms, data-axiom rules, derived-edge provenance, remedy hints, external alignment) are implemented. Phases 3-4 are a roadmap and are **not implemented** (see below). Tracking: [#207](https://github.com/dasomel/openforge/issues/207), [#210](https://github.com/dasomel/openforge/issues/210).

## Purpose and boundary

- OpenForge is the source of truth for portfolio-level meaning. The ontology reads `portfolio/*.json` and never rewrites it.
- It manages meaning and links only. Downstream repositories keep their own domain models; for example kubemetal's glossary entities are not merged in.
- It is not RDF/OWL, JSON-LD or a graph database. It is JSON plus JSON Schema.
- Concepts, mappings, relationships and human certification are borrowed from NVIDIA Auto Ontology. Metric and lineage ideas are deferred. The axiom work borrows ideas from deeplethe/utopia (see Influences and attribution).

## Files

| Path | Role |
|------|------|
| `ontology/concepts.json` | The concepts, with definitions, links, mappings and certification |
| `ontology/vocabularies/*.json` | One controlled vocabulary per value set, each term with a definition |
| `ontology/relations.json` | Semantics of each relationship type (direction, inverse, impact) |
| `ontology/known-issues.json` | Baseline of accepted current violations |
| `ontology/schemas/*.schema.json` | Published contracts for the four file kinds |
| `crates/openforge-ontology/src/` | The engine: validator, graph check, impact query and wiki export (`wiki.rs`); `common.rs` holds the schema interpreter, mapping readers and baseline |
| `crates/openforge-ontology/tests/` | Tests (`rules.rs`, `mutations.rs`, `registry.rs`, `cli.rs`, `wiki.rs`); expected values are hand-derived from the requirements |

The engine never depends on the root `openforge` crate. Registry files are read only through paths declared in concept mappings, relative to `--source-root` (default: the current directory).

## The model

| Concept | Meaning | Registry data it maps |
|---------|---------|-----------------------|
| Project | A repository in the portfolio | `projects.json` `id`, `repository` |
| Capability | Cross-project ability with one owner | `capability-ownership.json` |
| CapabilityAvailability | `peer`, `unavailable`, `not-applicable`; not a relationship type | beluga `status.proposed_relationships[].type` |
| Domain | Topic tag from a controlled vocabulary | `projects.json` `domains[]` |
| Role | Part a project plays | `projects.json` `role` |
| PortfolioArchetype | Portfolio classification | `projects.json` `archetype` |
| DesignArchetype | Product UI archetype from DESIGN.md | `templates/portfolio.example.yml` `archetype`, `VALID_ARCHETYPES` in `audit-portfolio.py` |
| Category | Subject-area grouping | `projects.json` `category` |
| Relationship | Typed directed edge | `relationships.json` `relationships[]` |
| RelationshipType | Kind of edge | `relationships.json` `relationship_types` |
| Standard | Named OpenForge standard | capability `standard` in `projects.json` `status` |
| Decision | ADR, id `<project>:ADR-<NNNN>` | `docs/adr/`, `relationships.json` `standards[]` |
| SecuritySignal | One security-readiness category | `portfolio/security-readiness/*.json` |
| SecurityFinding | Observation inside a signal | same |
| LegacyEvidence | Catalogued pre-existing evidence | `legacy-evidence-catalog.json` |
| ExternalContribution | Recorded outside contribution | `external-contributions.json` |
| Milestone | Portfolio milestone | `milestones.json` |
| MilestoneStatus | Lifecycle state, per milestone and per project | `milestones.json` |
| ProjectStatus | Development state of a project | `projects.json` `development_status` |
| Maintainer | Person accountable for a project | `maintenance.json` |

`archetype` names two different concepts: PortfolioArchetype and DesignArchetype (D4). They disagree for most projects because they are not the same thing.

## Mapping

A mapping is `{source, path, meaning}` plus optional fields that turn it into a check:

- `vocabulary`: every value found must be a term of that vocabulary.
- `references`: `project` values must exist in `projects.json`; `decision` values (`adr-NNNN-slug`) resolve to `<source>:ADR-NNNN`.
- `parity`: the registry's value set and the vocabulary must be equal in both directions.
- `kind`: `json` (default JSONPath-like subset: `name`, `[*]`, `*`, `{keys}`), `yaml-key` (simple `key: value` line parse), `python-set` (a literal set assigned to a module variable), `adr-dir`.

## Relation semantics

`ontology/relations.json` (schema `relations.schema.json`) says what each relationship type means. It must list exactly the `relationship-type` vocabulary terms, with the same `usage`; drift fails as `relations-parity`. Every entry is `proposed`. Endpoints are always Projects.

| Type | Direction (source to target) | Inverse | Impact reaches | Sym. | Trans. | Counts as dependency | Usage |
|------|------------------------------|---------|----------------|------|--------|----------------------|-------|
| `consumes` | source uses a capability the target provides | `provides` | source (reverse) | no | yes | yes | active |
| `provides` | source exposes a capability the target consumes | `consumes` | target (forward) | no | yes | yes | active |
| `standardizes` | source publishes a rule expected to influence the target | `standardized-by` | target (forward) | no | no | yes | active |
| `reference-implementation` | source's experience feeds a reusable rule of the target standard | `has-reference-implementation` | target (forward) | no | no | no | active |
| `shared-contract` | portable contract shared without a hard dependency | `shared-contract` | both | yes | no | no | active |
| `depends-on` | hard build or runtime dependency | `required-by` | source (reverse) | no | yes | yes | reserved |
| `implements` | source conforms to a contract the target publishes and builds its own implementation | `implemented-by` | source (reverse) | no | no | yes | reserved |
| `security-impact` | source change may alter a trust boundary of the target | `security-impacted-by` | target (forward) | no | no | no | reserved |
| `control-surface` | source is the UI, CLI or console people use to inspect or change the target | `controlled-via` | source (reverse) | no | no | yes | reserved |

The semantics are grounded in the `scope` text of the 23 edges. For example, `provides` and `consumes` are the same relation seen from both ends (`narwhal consumes ldapium` and `ldapium provides narwhal` both mean "ldapium capability, narwhal uses it"), so impact always flows from provider to consumer. `propagates_impact` is `none|forward|reverse|both`. `transitive` decides whether an impact path may continue past an edge of that type (D22).

## Graph check

`openforge ontology graph` (also `--format json`, `--today`, `--source-root`) builds the graph from `relationships.json` edges and `capability-ownership.json` owner-to-consumer pairs. Inverse edges are derived from `inverse`, not stored, and listed under `inverse_edges` in the JSON output.

| Rule | Fails when |
|------|------------|
| `edge-type-undefined` | an edge type is not in `relations.json` |
| `edge-endpoint-unknown` | an edge endpoint is not in `projects.json` |
| `edge-endpoint-concept` | the endpoint's concept (Project) is not allowed for that type |
| `edge-impact-invalid` | an edge has no `impact` or one outside high|medium|low (the edge is skipped by inverse derivation and impact queries) |
| `ownership-edge-gap` | a consumer of a capability has no edge, in either direction, whose type counts as a dependency with the owner (D17) |
| `axiom-self-loop`, `axiom-asymmetry`, `axiom-transitive-cycle` | an edge breaks a declared relation axiom (see Relation axioms) |

Informational only (never fail): edges whose project pair has no ownership counterpart, isolated projects (no edge, no ownership pair), and gap pairs that `openforge ontology validate` already reports as `ownership-contradiction` (not reported twice, D18). The baseline works as in Phase 1; `graph` and `validate` each baseline only their own rules (D19). Exit codes: 0 clean, 1 failure, 2 unusable input.

## Impact query

`openforge ontology impact narwhal [--min-impact low|medium|high]` lists the projects a change in `narwhal` can reach through impact-propagating edges, following the declared direction. Each row shows the path and its strength: the weakest edge impact on the path, because a chain is only as strong as its weakest link (D21). Edges below `--min-impact` (default `low`, all edges) are skipped, so a path containing a weaker edge is excluded. A path may continue past an edge only if its type is `transitive`; a non-transitive edge may appear only as the last hop (D22). Each project is reported once, by the valid path with the highest strength, then the fewest hops; rows are ranked by strength, then hops, then name. Unknown project: exit 2. Ownership pairs carry no impact value, so they do not take part.

## Wiki export

`openforge ontology export [--out <dir>] [--check]` writes the portfolio wiki: Markdown pages an agent or a person reads instead of the JSON files (D43). Default `--out` is `<source-root>/wiki`. One page per project (`projects/`), capability (`capabilities/`), relation type (`relations/`) and concept (`concepts/`), plus `index.md`, which lists them all with a one-line summary and the certification count.

Each page has YAML front matter (`id`, `kind`, `certification` for concepts and relation types, and the `sources` it is generated from) and two blocks:

- **Facts** (between `<!-- BEGIN facts ... -->` and `<!-- END facts -->`): generated from the registry, `graph` (asserted and derived edges with `via` and `premises`) and `impact` (affected projects in the CLI chain notation). Never edited by hand; the next export overwrites it.
- **Narrative** (between `<!-- BEGIN narrative -->` and `<!-- END narrative -->`): prose for people and LLM drafts. `export` copies it from the existing page unchanged (trailing spaces trimmed), so the next export never erases it. A page without exactly one pair of narrative markers is unusable input (exit 2).

Facts carry no dates, commit hashes or volatile registry fields (`status`, `adoption_percent`), so a page changes only when the ontology, the edges, the ownership or a stable project field (name, repository, category, archetype, role, development status, domains) changes. With `--check` nothing is written: exit 1 lists the pages that would change. A `.md` file in one of the four page directories with no matching entry is reported as stale (exit 1 in both modes) and is never deleted. Files elsewhere under `--out`, such as a README, are left alone. An id that is not a plain file name (`[A-Za-z0-9._-]`, not starting with `.`) is unusable input. Exit codes: 0 written or up to date, 1 drift or a stale page, 2 unusable input (including an `ontology-inconsistent` stop).

The generated wiki is committed in [`wiki/`](../wiki/README.md), and `AGENTS.md` (which `CLAUDE.md` imports) tells agents to read `wiki/index.md` first for portfolio questions. CI (`rust-quality`) runs `ontology export --check` after `ontology graph`, so a change to `portfolio/` or `ontology/` must regenerate the wiki in the same change. `publish-project-status.yml` does this for automated status PRs, because a `development_status` change alters the project page and `index.md`.

The [ontology research workflow](ontology-research.md) can draft narratives for project pages (D44). A draft opens with a `> **Draft (proposed):**` line and arrives as a draft pull request; a reviewer checks it against the evidence and deletes that line. The next run replaces only blocks that are empty, hold the export placeholder or still start with the draft line, so reviewed text is never overwritten.

### Wiki freshness

`scripts/ontology/check_wiki_freshness.py` warns about narratives that need a person (D45). Facts carry no dates, so it dates each block by the first-parent commit that last changed it: a merged pull request counts on the day it landed, and an uncommitted change counts as today. A change of whitespace at line ends does not count.

| Narrative block | Warning |
|---|---|
| Starts with the draft line | It has not changed for more than 14 days (`--draft-max-age-days`): the draft is waiting for review. |
| Reviewed text (no draft line) | The facts block changed in a later commit than the narrative: re-read the narrative against the new facts. |
| Reviewed text (no draft line) | It has not changed for more than 180 days (`--review-max-age-days`): re-read it. |
| Empty or the export placeholder | None; the summary counts it. |

Any edit inside the narrative block clears its warnings. When the text is still right, update a last line such as `Reviewed 2026-12-17.`. A new draft from the research workflow also restarts the draft clock. Like `check-version-matrix.py`, the script reads files only (here the git history too), takes `--now YYYY-MM-DD`, and exits 0 when nothing is due, 3 for warnings only and 1 for unusable input: a page without exactly one facts and one narrative block, or a shallow clone. The `portfolio-validation` CI job checks out the full history and runs it with `--warn-only`, so findings are annotations and never fail a pull request.

## Relation axioms

`relations.json` may declare two optional boolean axioms per type, next to `symmetric` and `transitive`: `asymmetric` (A->B rules out B->A) and `irreflexive` (no edge from a project to itself). Absent means `false`.

| Type | `irreflexive` | `asymmetric` | Why |
|------|---------------|--------------|-----|
| `consumes`, `provides` | yes | yes | one relation seen from both ends; a mutual pair is a dependency loop, and none of the 10 edges has one |
| `standardizes` | yes | yes | the `note` says an adopter does not standardize back; none of the 10 edges has a reverse |
| `reference-implementation` | yes | yes | the reverse flow is already `standardizes`; the 1 edge has no reverse |
| `depends-on`, `implements` | yes | yes | reserved, no edges; a mutual hard dependency or implementation is a cycle by meaning |
| `shared-contract` | yes | no | symmetric by definition, so asymmetry would contradict it; a contract with oneself is meaningless |
| `control-surface`, `security-impact` | yes | no | reserved, no edges, and two projects controlling or affecting each other is plausible, so no claim is made (D28) |

Values come from the `scope` and `note` text of the edges, and were measured against `relationships.json` before being declared: current data violates none of them, so no baseline entry was added (D28).

**Definition checks.** `openforge ontology validate` first checks that the definitions do not contradict each other. A contradictory ontology makes every data finding suspect, so any failure is the rule `ontology-inconsistent`, cannot be baselined, and makes `graph` stop before its data checks (and `impact` exit 2) (D24).

| Subject | Fails when |
|---------|------------|
| `<type>:symmetric+asymmetric` | both flags are true |
| `<type>:symmetric-impact` | `symmetric` but `propagates_impact` is not `both` |
| `<type>:self-inverse+asymmetric` | the inverse names the type itself and it is `asymmetric` |
| `<type>:inverse-not-mutual` | the inverse is itself a defined type whose inverse is not this type |

A type whose inverse names itself without being `symmetric` is only a warning (`self-inverse-not-symmetric`, listed under `warnings`, exit code unchanged): the fix is to set `symmetric`. The contradiction between `transitive` and a functional-style flag is not checked because no such flag exists; add the check together with the flag.

## Data-axiom rules

`graph` checks the asserted edges against the declared axioms. Each rule reports one finding per group, in sorted order, with a canonical subject so it can be baselined (D26).

| Rule | Subject | Fires when |
|------|---------|------------|
| `axiom-self-loop` | `<type>:<project>` | source equals target for an `irreflexive` type |
| `axiom-asymmetry` | `<type>:<a><-><b>` (a < b) | both `a->b` and `b->a` exist for an `asymmetric` type |
| `axiom-transitive-cycle` | `<type>:<members, sorted>` | members of one strongly connected group form a cycle of one `transitive` type (depth-first reachability) |

One fault is one finding: a self-loop is not also a cycle, and an asymmetric pair is not also reported as a 2-cycle. Cycles are per type; an edge of another type never closes one.

## Derived-edge provenance

Inverse and symmetric edges are still derived, never stored (D8). Each derived edge in `inverse_edges` now has `derived: true`, `via` (the relation type whose axiom fired) and `premises` (the asserted edges it follows from, as `source->target:type`). If an asserted edge already states the same fact, the derived edge is dropped and counted in `summary.derived_suppressed`: asserted wins. On the current registry 8 of 23 candidates are suppressed (the `consumes`/`provides` pairs) and 15 remain. With several premises for one derived edge, the strongest impact is kept (D25). `--impact` marks a hop followed against the stored edge direction, when the inverse is not asserted, as `derived: true` (`*` in text).

## Remedy hints

Every rule declares where its fix usually lives, shown on each finding in text and JSON as `remedy` and `hint`:

- `fix-data`: the registry is wrong (for example `axiom-self-loop`, `ownership-edge-gap`);
- `fix-ontology`: the ontology definition is wrong (for example `ontology-inconsistent`);
- `either`: decide which side is right (for example `axiom-asymmetry`, where both edges may be real and the axiom wrong).

The table lives in `crates/openforge-ontology/src/common.rs` (`REMEDIES`); a test fails when a rule has no entry (D27).

## External alignment

A concept may carry `alignments[]`: `{vocabulary, term_iri, match, note}`. `vocabulary` is a label for the outside vocabulary (`doap`, `prov-o`), not an id from `ontology/vocabularies/`. `term_iri` must be an `http(s)` IRI; `match` is `exact|close|broader|narrower|related`, read from the concept's side (`broader` means the outside term is wider than the concept); `note` says why. Nothing is fetched and the shape is checked by the schema. Every alignment is `proposed` like everything else (D29).

| Concept | Term | Match |
|---------|------|-------|
| Project | `http://usefulinc.com/ns/doap#Project` | close |
| Project | `https://schema.org/SoftwareSourceCode` | related |
| Maintainer | `http://xmlns.com/foaf/0.1/Agent`, `http://www.w3.org/ns/prov#Agent` | broader |
| Decision, LegacyEvidence, SecurityFinding | `http://www.w3.org/ns/prov#Entity` | broader |
| Standard | `http://purl.org/dc/terms/Standard` | close |
| SecuritySignal | `http://www.w3.org/ns/earl#TestResult` | close |

## Influences and attribution

The axiom work adopts ideas from [deeplethe/utopia](https://github.com/deeplethe/utopia), licensed Apache-2.0, which is compatible with OpenForge's Apache-2.0. The ideas are reimplemented (first in stdlib Python, now in Rust); **no utopia code and no ontology pack data is copied** (schema.org data is CC BY-SA 3.0 and is not imported). Ideas taken: checking the ontology's own consistency before any data (definition contradictions), data-axiom checks with deterministic grouping, derived facts with `via` and `premises` where an asserted fact wins over a derived one, and remedy hints that say whether the fix belongs upstream in the data or in the ontology.

## Deferred designs (Phase 3)

Not implemented; recorded so a later change can start from them.

- **Bitemporal model.** Facts would carry `valid_from`/`valid_to` (when true in the world) and `recorded_at` (when the registry learned it), plus `supersedes`. Corrections are append-only: a wrong fact is closed and superseded, never edited in place.
- **Candidate-term flow.** Values that fail `unknown-term` would be collected as candidates. A maintainer can dismiss one as a flag with a count; nothing is promoted into a term or an axiom automatically.

## Certification

Every concept and term has `certification: {status, by, date, note}`. Everything starts as `proposed` with `by: null`. Only a maintainer moves an entry to `certified`, in a reviewed pull request; no AI lane marks anything certified. The validator reports counts per status and never fails on `proposed`; it does fail on `certified` without `by` and `date`. Certification here means semantic review, not software verification.

`scripts/ontology/certify_terms.py` does the typing for a maintainer who has reviewed the entries; it never commits or opens a pull request. It needs `--by <login>` (no default; bot and AI names are refused), takes `--date` (default today), keeps the hold list (the four reserved relationship types, in `relations.json` and the `relationship-type` vocabulary) and any `--hold SOURCE/ID` proposed, skips entries already certified, and writes nothing unless the count equals `--expect` (default 147, the 2026-12 review list). `--dry-run` prints the list. Afterwards run `cargo run --locked -q -- ontology export` and open the pull request:

```sh
python3 scripts/ontology/certify_terms.py --by <login> --dry-run
python3 scripts/ontology/certify_terms.py --by <login>
cargo run --locked -q -- ontology export
cargo run --locked -q -- ontology validate
```

## How to add a term

1. Confirm the value is real: it appears in a registry file, or the registry change is in the same pull request.
2. Add the term to `ontology/vocabularies/<vocabulary>.json` with a `definition` grounded in how projects use it, `certification.status: "proposed"` and `by: null`. Synonym, `broader` and `related` links are suggestions inside the ontology only; do not edit registry values to match.
3. For a relationship type, also set `usage`: `active` if `relationships.json` uses it, otherwise `reserved`.
4. Run `cargo run -q -- ontology validate` and `cargo test -p openforge-ontology`.

A new registry value that the vocabulary does not know about fails CI as `unknown-term`. Set-equality vocabularies (relationship types, milestone statuses, project statuses, design archetypes) also fail on drift in either direction.

## Baseline policy

`ontology/known-issues.json` lists current violations that are accepted for now. Each entry has `id` (equal to `rule:subject`), `rule`, `subject`, `owner`, `reason`, `review_by` and an optional `tracking` link.

- CI fails on a new violation, on a **stale** entry (no longer reproduces) and on an **expired** entry (`review_by` before today). Stale and expired are reported separately.
- Entries within 14 days of `review_by` produce a warning only.
- `--today YYYY-MM-DD` overrides the system date so results are reproducible.
- When a violation is fixed, delete its entry in the same pull request. Extending `review_by` needs a stated reason.

Current baseline (9 entries, owner `dasomel`, `review_by` 2027-03-04, tracking #207): three `vocabulary-leak` entries (beluga uses `peer`, `unavailable`, `not-applicable` as relationship types) and two `ownership-contradiction` entries (beluga is listed as a consumer of kubemetal's and nfs-quota-agent's capabilities but declares `unavailable` and `not-applicable` for them), and four `ownership-edge-gap` entries: `kube-ready-box->beluga`, `ldapium->beluga` and `kubemetal->siqoq` (no edge of any type) and `narwhal->kubemetal` (only `shared-contract`).

## Extraction criteria

Move `ontology/` to its own repository when any of these holds: a project outside OpenForge consumes it; another organization or maintainer reuses it; it needs a release cycle independent of OpenForge; an API, SDK or MCP server is needed. The move is a directory move plus `--source-root` and `--ontology-dir`; `crates/openforge-ontology/tests/cli.rs` already runs the engine with the ontology directory apart from the registry.

## Engine

Rust is the only ontology engine: the library `crates/openforge-ontology` and the CLI group `openforge ontology validate|graph|impact <project> [--min-impact low|medium|high]|export [--out <dir>] [--check]` (D37, D43). It reads files only (no network); `export` also writes the wiki pages.

```bash
cargo run -q -- ontology validate --today 2026-12-04 --format json
cargo run -q -- ontology graph
cargo run -q -- ontology impact narwhal --min-impact medium
cargo run -q -- ontology export --check
```

Flags: `--source-root` (default: the current directory), `--today YYYY-MM-DD`, `--format text|json`, and `--ontology-dir` (default `<source-root>/ontology`, D34). Exit codes: 0 = pass or query answered, 1 = violations, 2 = usage error or unusable input (including an `ontology-inconsistent` stop for `impact`). JSON output is deterministic: keys are sorted and lists are sorted by the engine (D38). CI runs `validate` and `graph` in the `rust-quality` job after clippy and before `cargo test` (D41).

Behaviour that valid data cannot reach differs from the retired Python scripts only in wording: messages quote values as JSON, and parse errors come from `serde_json` (D38). `pattern` uses `regex-automata` and source globs use `globset` (D39); the one reader of Python source is the `python-set` mapping kind, which reads `VALID_ARCHETYPES` from `templates/scripts/audit-portfolio.py` (D40).

## Decisions

| ID | Decision | Reason | Cost | Escape hatch |
|----|----------|--------|------|--------------|
| D1 | Separate `ontology/` area that never imports portfolio scripts | Extractable; independent semantics | Small helper duplication (for example `ADR_FILENAME`) | Extract when the criteria are met |
| D2 | JSON + JSON Schema 2020-12; no RDF/OWL/JSON-LD | Matches `schemas/`; no RDF consumer | No standard reasoning | JSON-LD export in Phase 4 if a consumer appears |
| D3 | Do not rewrite registry values; record synonym and broader links | Keeps dashboard and downstream contracts stable | Duplicate domains stay in the data | Merge domains in a later PR once certified |
| D4 | `archetype` is two concepts: PortfolioArchetype, DesignArchetype | Different concepts that share a name | None | Rename a field only through a Change Package |
| D5' | `MilestoneProjectStatus` vocabulary (`milestone-project-status`) = `allowed_statuses` plus `design-adopted`; no registry change (replaces D5) | `allowed_statuses` also gates `development_status` and `status.schema.json` | One more vocabulary | Deprecate the term later |
| D6 | Capability availability is its own vocabulary, not a relationship type | Fixes a category error without touching beluga | beluga's leak stays baselined | beluga moves the terms into availability fields |
| D7 | Known-issue baseline with `review_by` expiry | Existing debt does not block CI; new debt is caught | Periodic review | Shorten `review_by` |
| D8 | Derive inverse edges, do not store them (implemented in Phase 2) | No manual inverse upkeep | None | None |
| D9 | Decision ids `<project>:ADR-<NNNN>` | Resolves per-repository collisions without renumbering | None | None |
| D10 | Certification is human-only; `proposed` never fails CI | Review step without blocking | Certification can lag | None |
| D11 | **Superseded by D37.** Validator is stdlib only | CI job installs nothing; extraction needs no dependencies | Hand-written JSON Schema subset | Switch to `jsonschema` if CI gains a dependency step |
| D12 | The engine interprets a JSON Schema subset, so the schemas are the checks (refines D11; the interpreter is now Rust, patterns via D39) | Schema and validator cannot drift; a test fails on any keyword the interpreter ignores | Subset only | Use a full library later |
| D13 | Mappings drive the checks (`vocabulary`, `references`, `parity`, `kind`); vocabularies have `extends` and `usage` | One declared source of truth for what is validated | Mapping syntax to learn | None |
| D14 | `capability-ownership.json` `policy.allowed_relationships` is mapped but not validated | It mixes relationship, availability and ownership terms | One list stays unchecked | Add an ownership-role vocabulary |
| D15 | Baseline key is `rule:subject`; entry `id` must equal it; only validator-derived violations are baselined | Stable under reordering; ownership-edge gaps belong to Phase 2 | Subjects must be canonical | None |
| D16 | `--impact` reports each project once, by the valid path with the highest D21 strength, then the fewest hops (D22), then path text; ranked by strength, hops, name | Direct causes read first; a strong path is never hidden behind a weak shortcut; output is deterministic | A longer strong path can hide a shorter weak one | Add a `--max-hops` option |
| D17 | `ownership-edge-gap` counts only types with `implies_dependency` (`standardizes`, `consumes`, `provides`, `depends-on`, `implements`, `control-surface`); `shared-contract`, `reference-implementation`, `security-impact` do not | A shared contract is by definition not a dependency, so it cannot back a consumer claim | Stricter than "any edge": 4 gaps instead of the 5 pairs with no edge at all (see D18) | Flip the flag in `relations.json` |
| D18 | A pair already reported by `ownership-contradiction` is not reported again as a gap | One root cause, one finding (consumer declares `unavailable`/`not-applicable`) | Two pairs (`kubemetal->beluga`, `nfs-quota-agent->beluga`) show only as informational in `graph` | Remove the skip |
| D19 | `known-issues.json` stays one file; `GRAPH_RULES` in `common.rs` routes entries, and each command baselines only its own rules | One baseline for owners to review; no stale entries in the other tool | A new graph rule must be added to `GRAPH_RULES` | Split the file |
| D20 | `propagates_impact` is `none|forward|reverse|both`; ownership pairs are not impact edges | Direction is needed to traverse; ownership pairs have no impact value | None | None |
| D21 | Path impact is the minimum edge impact along the path; `--min-impact` and ranking use it | A chain is only as strong as its weakest link; the old maximum made a `low` tail look `high` | A path through one weak edge ranks low even if the rest is strong | Show the per-edge impacts (already in the path) |
| D22 | Multi-hop propagation continues only through `transitive: true` types; a non-transitive edge may only be the last hop; among valid paths pick the highest D21 strength, then the fewest hops | A narwhal change must not reach every project OpenForge `standardizes`; standards do not change because a reference implementation did | Reachability is smaller; a missed transitive reading shows as a missing project | Flip `transitive` in `relations.json` |
| D23 | `reference-implementation` propagates forward (reference implementation to OpenForge), non-transitive | The reference's change can prompt a rule review but does not change the rule; the standard-to-implementation flow is already `standardizes` | OpenForge appears in `--impact narwhal` as a review prompt, not a hard break | Change `propagates_impact` |
| D24 | Relation definitions are checked for self-contradiction first (`ontology-inconsistent`); failure is not baselinable and stops `graph` before data checks and `impact` with exit 2. A self-inverse type that is not `symmetric` is a warning, not a failure | A contradictory ontology makes every data finding suspect | A definition error hides data findings until fixed | Allow baselining the rule |
| D25 | Derived edges carry `derived`, `via`, `premises` (replacing `of`, which `via` duplicates); an asserted edge wins and is counted in `derived_suppressed`; several premises keep the strongest impact; `--impact` marks derived hops | Provenance for every derived fact; no duplicate facts; output independent of file order | JSON consumers of `of` must read `via` (none exist yet) | Keep both fields |
| D26 | Data-axiom rules run on asserted edges, one finding per group with a sorted canonical subject; a self-loop is not a cycle and an asymmetric pair is not a 2-cycle | One fault, one finding; stable baseline keys | A two-node loop of an asymmetric transitive type shows only as `axiom-asymmetry` | Report both |
| D27 | Each rule has a `remedy` (`fix-data`, `fix-ontology`, `either`) and a hint in `REMEDIES`, shown on every finding | The reader learns which side to edit; utopia ADR-0017 | A new rule must add an entry (a test enforces it) | None |
| D28 | `irreflexive` on all nine types; `asymmetric` on `consumes`, `provides`, `standardizes`, `reference-implementation`, `depends-on`, `implements`; not declared on `control-surface`, `security-impact` or `shared-contract`. Policy: a violation that shows the axiom is wrong means do not declare the axiom, not baseline it | Values follow the edges' meaning and were measured: no current violation, no baseline entry | Reserved types are declared from meaning, not data | Flip a flag in `relations.json` |
| D29 | `alignments[]` on concepts with a five-level `match`, `http(s)` IRIs only, all `proposed`; only defensible matches, no network fetch, no imported term data | Links to well-known vocabularies without a dependency or a licence question | Some concepts stay unaligned | Add alignments in a reviewed change |
| D30 | **Partly superseded by D37 (the parallel run ended; Rust is the only engine).** Port to Rust as a parallel run: new workspace member `crates/openforge-ontology` (lib), root `[workspace]` with `default-members` listing both, crate added as a path dependency of the root package, `default-run = "openforge"` so `cargo run -- ontology ...` works; Python stays authoritative until PR-R2 (retired by D37) | Extractable crate, single-binary distribution, typed contract, base for Phase 4; a parallel run proves the port before anything is deleted. `default-members` makes the existing `cargo test` and `clippy` CI commands cover the crate | A second implementation to keep in step until PR-R2; the crate has no tie to the root crate, so extraction stays a directory move | Drop the member and the CLI group; Python is unchanged |
| D31 | **Superseded by D38.** The crate has its own JSON model (`value.rs`): insertion-ordered dicts, Python `repr()` and `json.dumps(indent=2, sort_keys=True)` layout. Only `Relation` is a typed struct; no serde and no new dependency | Byte-identical output needs dict order and the Python `repr` that appears in messages; `serde_json::Value` sorts keys and `preserve_order` would pull `indexmap` into the root crate | More code than `serde_json`; the schema interpreter, not the type system, enforces the data contract | Move fixed shapes to serde structs once PR-R2 removes the parity constraint |
| D32 | **Superseded by D37.** Parity method: a unittest runs both engines with the same `--today` on the real data and on the fixtures of the Python tests, and requires equal exit codes and byte-identical stdout (JSON and text); the test is opt-in (`OPENFORGE_ONTOLOGY_PARITY=1`, set by the `rust-quality` CI step) so the default `unittest discover` stays fast; with the variable set a missing `cargo` fails, never skips | The Python output is the spec; a diff is the only proof that does not depend on the author of either engine | About a minute of CI time; both engines run per case | Keep a smaller smoke set after PR-R2 |
| D33 | **Superseded by D39 and D40.** No regex crate is in the tree, so `pattern` runs on a small backtracking matcher (literals, classes, `\d \w \s`, anchors, `? * + {n,m}`), `Path.glob` is limited to `* ? [...]` segments, and the `python-set` reader parses `NAME = {...}`/`[...]`/`(...)` of string literals. Anything outside these subsets fails closed with an error, never a silent pass | No new third-party crate (supply-chain review); the schemas and mappings in use need only these subsets | A new schema pattern or mapping form may need the matcher extended | Add `regex` once a dependency review accepts it |
| D34 | `--source-root` defaults to the current directory and `--ontology-dir` to `<source-root>/ontology` (Python derives both from the script location); `ontology` joins `assess`, `compare`, `calibrate` and `baseline` as a subcommand name | A binary has no script location; the repository root is the normal working directory | A directory literally named `ontology` must now be assessed as `openforge assess ontology` | Pass `--source-root` and `--ontology-dir` explicitly |
| D35 | **Superseded by D37.** Known differences from the Python scripts, none reachable from valid data: JSON parse errors use Python 3.10 wording (newer Pythons word a few differently); a Python traceback (crash) becomes a stderr message with exit 1; JSON nested deeper than 256 levels (D36) is a normal parse failure, a `schema` finding with exit 1, where Python raises `RecursionError` (both fail with exit 1; output is not identical and the gate does not cover it); an unresolvable `$ref` is a `schema` finding instead of a crash; `\d` is ASCII digits only; `repr()` escapes with an approximated printable test (`value.rs` `printable`): code points Python escapes but Rust prints (unassigned such as U+0378, noncharacters such as U+FFFE, astral non-printable such as U+E0001) are printed as is where Python writes `\x`/`\u`/`\U` escapes, so an ontology string holding one prints differently in a message; `Path.glob` `**` is unsupported; a `python-set` source is read with a literal reader instead of a full parse | Matching crash behaviour or the whole Python grammar buys nothing; the gate covers every behaviour that valid data and the Python tests can reach | A malformed input may report slightly different text | Extend the gate with the case, then the code |
| D36 | The JSON parser limits container nesting (256 levels in the retired `value.rs`, 128 since D42); deeper input fails like malformed JSON (`Maximum nesting depth exceeded`, a `schema` finding, exit 1) | The parser is recursive: 5000 nested `[` overflowed the stack (exit 134, no output) | Valid ontology data nests a few levels; legitimate input deeper than 256 is rejected | Raise `MAX_DEPTH` or move the parser to an explicit stack |
| D37 | Rust is the only ontology engine: the Python scripts under `ontology/`, the Python ontology tests and the parity gate are deleted; every Python test case has a `cargo test` equivalent in `crates/openforge-ontology/tests/` (`rules.rs`, `mutations.rs`, `registry.rs`, `cli.rs`). Supersedes D11, D30 (parallel run) and D32 | The parity gate was green on `main` (R1); two engines double the upkeep, and the parity constraint forced the custom JSON model and regex emulation (D31, D33) | The ontology can no longer be run without a Rust toolchain | Restore the scripts from git history |
| D38 | Output is plain `serde_json`: reports are serde structs, printed with `to_string_pretty` over a `serde_json::Value`, so keys are sorted (`BTreeMap`) and the engine sorts lists; values in messages are quoted as JSON (`"x"`), not Python `repr`. Supersedes D31 and the byte-parity part of D35 | Python byte-parity was the only reason for the custom JSON model and `repr` emulation (about 740 lines) | Message text differs from the Python scripts; JSON consumers see the same keys and shapes | None needed |
| D39 | `pattern` runs on `regex-automata` (`meta::Regex`, search semantics, `$` matches only at the end) and `source` globs on `globset` (`*` does not cross `/`; `**` works); both are direct dependencies of the crate and already in the tree through the root crate's `globset`, so `cargo tree` lists no new crate. An invalid pattern or glob is a finding or a missing source, never a silent pass. Supersedes D33 (matcher, glob) | The custom matcher and glob were only needed while no regex crate was acceptable | `\d` and `\s` in a schema pattern are Unicode-aware | Pin the schemas to ASCII classes |
| D40 | The `python-set` mapping kind keeps a minimal reader (about 35 lines): a top-level `NAME = {...}`, `[...]` or `(...)` of plain string literals, with `#` comments; anything else is an error. It reads `VALID_ARCHETYPES` in `templates/scripts/audit-portfolio.py`, which stays Python | The mapping is the parity check between the ontology and the audit script; there is no Python parser in the dependency tree | A new literal form in that file (an f-string, a computed member) needs the reader extended; it fails loudly | Move the set into a data file |
| D41 | CI runs `cargo run -q -- ontology validate` and `ontology graph` in the `rust-quality` job (it already builds), after clippy and before `cargo test`; the `portfolio-validation` job stays Python-only | One toolchain per job; the build is shared | The ontology check waits for fmt and clippy | Move the steps to their own job |
| D42 | The nesting limit of D36 is `serde_json`'s recursion limit (128 levels): deeper input is a load error (`recursion limit exceeded`), a `schema` finding, exit 1. Supersedes the 256 limit of D36 | The parser is the library's; 5000 nested `[` cannot overflow the stack (a test covers it) | Valid ontology data nests a few levels; legitimate input deeper than 128 is rejected | None needed |
| D43 | `openforge ontology export` writes the portfolio wiki (`wiki/` by default): one Markdown page per project, capability, relation type and concept plus `index.md`; each page splits into a generated facts block and a narrative block that `export` copies unchanged; facts hold no dates, commit hashes or volatile registry fields; `--check` writes nothing and exits 1 on drift; stale pages are reported, never deleted | Agents and people read a few small pages instead of the JSON files; the engine stays the single source of facts, and the LLM or a person writes only the narrative, so generated facts and reviewed prose never overwrite each other; a deterministic output makes a CI drift check possible | A registry or ontology change must regenerate the wiki in the same change once CI checks it; a stale page needs a manual delete | Drop the facts block and keep the pages as hand-written docs |
| D44 | The ontology research workflow drafts project narratives on request (`propose_wiki`); `scripts/ontology/wiki_narrative.py` writes a draft only into an empty, placeholder or still-draft narrative block, marks it with a `Draft (proposed)` line naming the model, repository and commit, and a separate job without the API key opens a draft pull request after `ontology export --check` | People get a reviewable first draft instead of an empty page; the marker separates unreviewed model text from reviewed text, so a rerun refreshes drafts without erasing a reviewer's work; the write job never holds the API key, and the facts stay generated | Reviewers must delete the draft line, or the next run replaces their edits; every run costs API usage | Stop passing `propose_wiki`; the narrative blocks stay as written |
| D45 | `scripts/ontology/check_wiki_freshness.py` warns when a draft narrative is unchanged for more than 14 days, when a reviewed narrative is older than the last facts change, or when it is unchanged for more than 180 days; dates come from the first-parent git history, and CI runs it warn-only | Facts stay date-free (D43) yet a reader learns which prose may be stale; drafts do not linger as if reviewed; commit order, not a stored date, needs no upkeep and cannot drift | CI needs the full history; a still-correct narrative needs a small edit, such as a review line, to clear a warning | Raise the limits with the flags, or drop the CI step |

## Roadmap (Phase 2 and the axiom work implemented; Phases 3-4 not yet implemented)

- **Phase 2: typed relationship graph.** Implemented: see Relation semantics, Graph check and Impact query above.
- **Phase 3: evidence and lineage.** Starts only when a concrete question names it. Deferred designs: the bitemporal model and the candidate-term flow (see Deferred designs).
- **Phase 4: AI/MCP semantic query.** Starts only when a consumer exists. The first consumer is the wiki: `export` (D43) gives agents generated pages to read; querying beyond that is not started.
