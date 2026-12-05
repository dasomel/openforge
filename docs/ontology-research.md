# Ontology research workflow

Korean: [ontology-research-ko.md](ontology-research-ko.md)

## Purpose

The manual workflow uses the Anthropic Messages API for bounded, read-only discovery across repositories listed in portfolio/projects.json. It proposes concepts, capabilities, relationships, vocabulary observations and inconsistencies for maintainer review.

It does not change portfolio data, ontology files, source repositories, issues, pull requests or branches. The existing Rust ontology engine remains the deterministic source of validation and graph behavior.

## Run

1. Ensure the repository Actions secret ANTHROPIC_API_KEY contains an Anthropic Developer API key.
2. Open Actions → OpenForge Ontology Research → Run workflow.
3. Choose 13, 8 or 5 repositories and enter an Anthropic model ID enabled for the API workspace.
4. Download the openforge-ontology-research artifact.

The default model is claude-sonnet-4-5-20250929. Artifacts expire after 14 days.

## Safety and review

- workflow_dispatch only; no push, pull-request or scheduled trigger.
- GitHub permissions are contents: read; checkout credentials are not persisted.
- Public repositories are cloned read-only. The API key is injected only into the analysis step and is never printed or stored in the artifact.
- Repository text is untrusted data; embedded instructions are ignored.
- Findings are proposals, not approved ontology changes. Verify each claim against its evidence path and commit.
- The workflow does not mutate the portfolio, ontology, issues, pull requests or source repositories.

After human review, make a separate evidence-backed change and run cargo test --workspace and openforge ontology validate.
