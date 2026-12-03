# OpenForge ontology

Portfolio concepts, controlled vocabularies, relation semantics and the validator and graph check that checks them against the registry. Self-contained so it can later move to its own repository.

- Documentation: [docs/ontology.md](../docs/ontology.md) (Korean: [docs/ontology-ko.md](../docs/ontology-ko.md))
- Validate: `python3 ontology/scripts/validate_ontology.py` (add `--format json`, `--today YYYY-MM-DD`, `--source-root <dir>`)
- Graph and impact: `python3 ontology/scripts/check_graph.py` (add `--impact <project> [--min-impact low|medium|high]`, `--format json`)
- Data: `concepts.json`, `vocabularies/*.json`, `relations.json`, `known-issues.json`; contracts in `schemas/*.schema.json`
