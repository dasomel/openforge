# Changelog

All notable changes to the project will be documented here.

## [Unreleased]

- Retire the `pin-project-lite 0.2.19` Cargo.lock cooling exception: the version reached the 14-day minimum on 2026-12-16, so CI runs the cooling check with no `--allow`.
- Commit `Cargo.lock`, build and test Rust with `--locked`, add a Dependabot `cargo` entry with a 14-day cooldown, and add `scripts/check-cargo-cooling.py` to enforce release-age cooling on the lockfile.
- Add an experimental, non-normative agent harness evaluation dataset, neutral comparison CLI, tests, and bilingual pilot protocol.
- Add risk-scaled Change Packages with requirements, acceptance scenarios, task traceability, verification planning and short-lived lifecycle guidance.
- Initial OpenForge standards and templates.
