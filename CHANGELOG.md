# Changelog

All notable changes to the project will be documented here.

## [Unreleased]

- Add the portfolio version matrix (`portfolio/version-matrix.json`), its offline checker `templates/scripts/check-version-matrix.py` (warn-only in `ci.yml`, strict in the weekly `version-matrix-freshness.yml`) and the bilingual [Portfolio Upgrade System](docs/upgrade-system.md) procedure.
- Cargo.lock cooling check: an expired `--allow` now fails only while its version is still younger than the minimum, and only warns once the version has matured. The `pin-project-lite 0.2.19` exception stays through 2026-12-16.
- Commit `Cargo.lock`, build and test Rust with `--locked`, add a Dependabot `cargo` entry with a 14-day cooldown, and add `scripts/check-cargo-cooling.py` to enforce release-age cooling on the lockfile.
- Add an experimental, non-normative agent harness evaluation dataset, neutral comparison CLI, tests, and bilingual pilot protocol.
- Add risk-scaled Change Packages with requirements, acceptance scenarios, task traceability, verification planning and short-lived lifecycle guidance.
- Initial OpenForge standards and templates.
