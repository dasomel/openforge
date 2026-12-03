# Portfolio Ontology

Korean: [ontology-ko.md](ontology-ko.md)

The ontology gives the OpenForge portfolio registry a shared meaning: which concepts exist, which values each field may take, what each value means, and how registry fields map to concepts. It lives in `ontology/` as an independent area with its own data, schemas and validator, and it is validated in CI.

Status: Phase 1 (vocabulary, schema validation, baseline) and Phase 2 (relation semantics, graph check, impact query) are implemented. Phases 3-4 are a roadmap and are **not implemented** (see below). Tracking: [#207](https://github.com/dasomel/openforge/issues/207).

## Purpose and boundary

- OpenForge is the source of truth for portfolio-level meaning. The ontology reads `portfolio/*.json` and never rewrites it.
- It manages meaning and links only. Downstream repositories keep their own domain models; for example kubemetal's glossary entities are not merged in.
- It is not RDF/OWL, JSON-LD or a graph database. It is JSON plus JSON Schema.
- Concepts, mappings, relationships and human certification are borrowed from NVIDIA Auto Ontology. Metric and lineage ideas are deferred.

## Files

| Path | Role |
|------|------|
| `ontology/concepts.json` | The concepts, with definitions, links, mappings and certification |
| `ontology/vocabularies/*.json` | One controlled vocabulary per value set, each term with a definition |
| `ontology/relations.json` | Semantics of each relationship type (direction, inverse, impact) |
| `ontology/known-issues.json` | Baseline of accepted current violations |
| `ontology/schemas/*.schema.json` | Published contracts for the four file kinds |
| `ontology/scripts/validate_ontology.py` | The validator (stdlib only); `ontology_common.py` holds shared helpers |
| `ontology/scripts/check_graph.py` | Graph check and `--impact` query (stdlib only) |
| `tests/test_ontology.py`, `tests/test_ontology_graph.py` | Tests; expected values are hand-derived from the requirements |

Scripts never import from `templates/scripts/`. Registry files are read only through paths declared in concept mappings, relative to `--source-root` (default: the repository root).

## The model

| Concept | Meaning | Registry data it maps |
|---------|---------|-----------------------|
| Project | A repository in the portfolio | `projects.json` `id`, `repository` |
| Capability | Cross-project ability with one owner | `capability-ownership.json` |
| CapabilityAvailability | `peer`, `unavailable`, `not-applicable`; not a relationship type | beluga `status.proposed_relationships[].type` |
| Domain | Free-form topic tag | `projects.json` `domains[]` |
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
| `implements` | source implements what the target defines | `implemented-by` | source (reverse) | no | no | yes | reserved |
| `security-impact` | source change may alter a trust boundary of the target | `security-impacted-by` | target (forward) | no | no | no | reserved |
| `control-surface` | source is a control surface for the target | `controlled-via` | source (reverse) | no | no | yes | reserved |

The semantics are grounded in the `scope` text of the 23 edges. For example, `provides` and `consumes` are the same relation seen from both ends (`narwhal consumes ldapium` and `ldapium provides narwhal` both mean "ldapium capability, narwhal uses it"), so impact always flows from provider to consumer. `propagates_impact` is `none|forward|reverse|both`. `transitive` decides whether an impact path may continue past an edge of that type (D22).

## Graph check

`python3 ontology/scripts/check_graph.py` (also `--format json`, `--today`, `--source-root`) builds the graph from `relationships.json` edges and `capability-ownership.json` owner-to-consumer pairs. Inverse edges are derived from `inverse`, not stored, and listed under `inverse_edges` in the JSON output.

| Rule | Fails when |
|------|------------|
| `edge-type-undefined` | an edge type is not in `relations.json` |
| `edge-endpoint-unknown` | an edge endpoint is not in `projects.json` |
| `edge-endpoint-concept` | the endpoint's concept (Project) is not allowed for that type |
| `edge-impact-invalid` | an edge has no `impact` or one outside high|medium|low (the edge is skipped by inverse derivation and impact queries) |
| `ownership-edge-gap` | a consumer of a capability has no edge, in either direction, whose type counts as a dependency with the owner (D17) |

Informational only (never fail): edges whose project pair has no ownership counterpart, isolated projects (no edge, no ownership pair), and gap pairs that `validate_ontology.py` already reports as `ownership-contradiction` (not reported twice, D18). The baseline works as in Phase 1; `check_graph.py` and `validate_ontology.py` each baseline only their own rules (D19). Exit codes: 0 clean, 1 failure, 2 unusable input.

## Impact query

`python3 ontology/scripts/check_graph.py --impact narwhal [--min-impact low|medium|high]` lists the projects a change in `narwhal` can reach through impact-propagating edges, following the declared direction. Each row shows the path and its strength: the weakest edge impact on the path, because a chain is only as strong as its weakest link (D21). Edges below `--min-impact` (default `low`, all edges) are skipped, so a path containing a weaker edge is excluded. A path may continue past an edge only if its type is `transitive`; a non-transitive edge may appear only as the last hop (D22). Each project is reported once, by the valid path with the highest strength, then the fewest hops; rows are ranked by strength, then hops, then name. Unknown project: exit 2. Ownership pairs carry no impact value, so they do not take part.

## Certification

Every concept and term has `certification: {status, by, date, note}`. Everything starts as `proposed` with `by: null`. Only a maintainer moves an entry to `certified`, in a reviewed pull request; no AI lane marks anything certified. The validator reports counts per status and never fails on `proposed`; it does fail on `certified` without `by` and `date`. Certification here means semantic review, not software verification.

## How to add a term

1. Confirm the value is real: it appears in a registry file, or the registry change is in the same pull request.
2. Add the term to `ontology/vocabularies/<vocabulary>.json` with a `definition` grounded in how projects use it, `certification.status: "proposed"` and `by: null`. Synonym, `broader` and `related` links are suggestions inside the ontology only; do not edit registry values to match.
3. For a relationship type, also set `usage`: `active` if `relationships.json` uses it, otherwise `reserved`.
4. Run `python3 ontology/scripts/validate_ontology.py` and `python3 -m unittest discover -s tests`.

A new registry value that the vocabulary does not know about fails CI as `unknown-term`. Set-equality vocabularies (relationship types, milestone statuses, project statuses, design archetypes) also fail on drift in either direction.

## Baseline policy

`ontology/known-issues.json` lists current violations that are accepted for now. Each entry has `id` (equal to `rule:subject`), `rule`, `subject`, `owner`, `reason`, `review_by` and an optional `tracking` link.

- CI fails on a new violation, on a **stale** entry (no longer reproduces) and on an **expired** entry (`review_by` before today). Stale and expired are reported separately.
- Entries within 14 days of `review_by` produce a warning only.
- `--today YYYY-MM-DD` overrides the system date so results are reproducible.
- When a violation is fixed, delete its entry in the same pull request. Extending `review_by` needs a stated reason.

Current baseline (9 entries, owner `dasomel`, `review_by` 2027-03-04, tracking #207): three `vocabulary-leak` entries (beluga uses `peer`, `unavailable`, `not-applicable` as relationship types) and two `ownership-contradiction` entries (beluga is listed as a consumer of kubemetal's and nfs-quota-agent's capabilities but declares `unavailable` and `not-applicable` for them), and four `ownership-edge-gap` entries: `kube-ready-box->beluga`, `ldapium->beluga` and `kubemetal->siqoq` (no edge of any type) and `narwhal->kubemetal` (only `shared-contract`).

## Extraction criteria

Move `ontology/` to its own repository when any of these holds: a project outside OpenForge consumes it; another organization or maintainer reuses it; it needs a release cycle independent of OpenForge; an API, SDK or MCP server is needed. The move is a directory move plus `--source-root`; `tests/test_ontology.py` already runs the validator from a copy of `ontology/` alone.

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
| D11 | Validator is stdlib only | CI job installs nothing; extraction needs no dependencies | Hand-written JSON Schema subset | Switch to `jsonschema` if CI gains a dependency step |
| D12 | The validator interprets a JSON Schema subset, so the schemas are the checks (refines D11) | Schema and validator cannot drift; a test fails on any keyword the interpreter ignores | Subset only | Use a full library later |
| D13 | Mappings drive the checks (`vocabulary`, `references`, `parity`, `kind`); vocabularies have `extends` and `usage` | One declared source of truth for what is validated | Mapping syntax to learn | None |
| D14 | `capability-ownership.json` `policy.allowed_relationships` is mapped but not validated | It mixes relationship, availability and ownership terms | One list stays unchecked | Add an ownership-role vocabulary |
| D15 | Baseline key is `rule:subject`; entry `id` must equal it; only validator-derived violations are baselined | Stable under reordering; ownership-edge gaps belong to Phase 2 | Subjects must be canonical | None |
| D16 | `--impact` reports each project once, by the valid path with the highest D21 strength, then the fewest hops (D22), then path text; ranked by strength, hops, name | Direct causes read first; a strong path is never hidden behind a weak shortcut; output is deterministic | A longer strong path can hide a shorter weak one | Add a `--max-hops` option |
| D17 | `ownership-edge-gap` counts only types with `implies_dependency` (`standardizes`, `consumes`, `provides`, `depends-on`, `implements`, `control-surface`); `shared-contract`, `reference-implementation`, `security-impact` do not | A shared contract is by definition not a dependency, so it cannot back a consumer claim | Stricter than "any edge": 4 gaps instead of the 5 pairs with no edge at all (see D18) | Flip the flag in `relations.json` |
| D18 | A pair already reported by `ownership-contradiction` is not reported again as a gap | One root cause, one finding (consumer declares `unavailable`/`not-applicable`) | Two pairs (`kubemetal->beluga`, `nfs-quota-agent->beluga`) show only as informational in `check_graph.py` | Remove the skip |
| D19 | `known-issues.json` stays one file; `GRAPH_RULES` in `ontology_common.py` routes entries, and each script baselines only its own rules | One baseline for owners to review; no stale entries in the other tool | A new graph rule must be added to `GRAPH_RULES` | Split the file |
| D20 | `propagates_impact` is `none|forward|reverse|both`; ownership pairs are not impact edges | Direction is needed to traverse; ownership pairs have no impact value | None | None |
| D21 | Path impact is the minimum edge impact along the path; `--min-impact` and ranking use it | A chain is only as strong as its weakest link; the old maximum made a `low` tail look `high` | A path through one weak edge ranks low even if the rest is strong | Show the per-edge impacts (already in the path) |
| D22 | Multi-hop propagation continues only through `transitive: true` types; a non-transitive edge may only be the last hop; among valid paths pick the highest D21 strength, then the fewest hops | A narwhal change must not reach every project OpenForge `standardizes`; standards do not change because a reference implementation did | Reachability is smaller; a missed transitive reading shows as a missing project | Flip `transitive` in `relations.json` |
| D23 | `reference-implementation` propagates forward (reference implementation to OpenForge), non-transitive | The reference's change can prompt a rule review but does not change the rule; the standard-to-implementation flow is already `standardizes` | OpenForge appears in `--impact narwhal` as a review prompt, not a hard break | Change `propagates_impact` |

## Roadmap (Phase 2 implemented; Phases 3-4 not yet implemented)

- **Phase 2: typed relationship graph.** Implemented: see Relation semantics, Graph check and Impact query above.
- **Phase 3: evidence and lineage.** Starts only when a concrete question names it.
- **Phase 4: AI/MCP semantic query.** Starts only when a consumer exists.
