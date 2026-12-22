# OpenForge ontology

Portfolio concepts, controlled vocabularies, relation semantics and the Rust engine (`crates/openforge-ontology`) that checks them against the registry. Self-contained so it can later move to its own repository.

- Documentation: [docs/ontology.md](../docs/ontology.md) (Korean: [docs/ontology-ko.md](../docs/ontology-ko.md))
- Validate: `openforge ontology validate` (add `--format json`, `--today YYYY-MM-DD`, `--source-root <dir>`, `--ontology-dir <dir>`)
- Graph: `openforge ontology graph`; impact: `openforge ontology impact <project> [--min-impact low|medium|high]` (add `--format json`)
- Wiki: `openforge ontology export [--out <dir>] [--check]` writes Markdown pages (generated facts plus a kept narrative block) to `wiki/` (D43); the pages are committed and CI checks they are current
- Data: `concepts.json`, `vocabularies/*.json`, `relations.json`, `known-issues.json`; contracts in `schemas/*.schema.json`
