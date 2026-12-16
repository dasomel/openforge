# Changelog

All notable changes to the project will be documented here.

## [Unreleased]

- Commit the generated portfolio wiki in `wiki/` (53 pages, with a bilingual README) and add `ontology export --check` to the `rust-quality` CI job, so a registry or ontology change must regenerate the wiki in the same change; `publish-project-status.yml` regenerates it for automated status PRs.
- Add `openforge ontology export [--out <dir>] [--check]`: generates the portfolio wiki pages (one per project, capability, relation type and concept, plus `index.md`) from the ontology, the graph and impact queries; each page keeps a narrative block that the export never overwrites (D43).
- Add the portfolio version matrix (`portfolio/version-matrix.json`), its offline checker `templates/scripts/check-version-matrix.py` (warn-only in `ci.yml`, strict in the weekly `version-matrix-freshness.yml`) and the bilingual [Portfolio Upgrade System](docs/upgrade-system.md) procedure.
- Dependencies (2026-12 refresh): `Cargo.lock` minor/patch updates held to the 14-day cooling window and the 1.85 MSRV (anyhow 1.0.105, clap 4.6.10, http 1.6.0, hyper 1.13.0, cc 1.12.0 and others); Actions pins `anthropics/claude-code-action` v1.0.291, `actions/upload-artifact` v7.0.2 in `ontology-research.yml`, `actions/setup-go` v7.1.0.
- Cargo.lock cooling check: an expired `--allow` now fails only while its version is still younger than the minimum, and only warns once the version has matured. The `pin-project-lite 0.2.19` exception stays through 2026-12-16.
- Commit `Cargo.lock`, build and test Rust with `--locked`, add a Dependabot `cargo` entry with a 14-day cooldown, and add `scripts/check-cargo-cooling.py` to enforce release-age cooling on the lockfile.
- Add an experimental, non-normative agent harness evaluation dataset, neutral comparison CLI, tests, and bilingual pilot protocol.
- Add risk-scaled Change Packages with requirements, acceptance scenarios, task traceability, verification planning and short-lived lifecycle guidance.
- Initial OpenForge standards and templates.
