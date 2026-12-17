# Ontology research workflow

Korean: [ontology-research-ko.md](ontology-research-ko.md)

## Purpose

The manual workflow uses the Anthropic Messages API for bounded, read-only discovery across repositories listed in portfolio/projects.json. It proposes concepts, capabilities, relationships, vocabulary observations and inconsistencies for maintainer review. With `propose_wiki` on, it also drafts the narrative block of each analyzed project's [wiki](../wiki/README.md) page and opens a draft pull request for review.

It never changes portfolio data, ontology files, source repositories, issues or the generated facts of the wiki. The existing Rust ontology engine remains the deterministic source of validation, graph behavior and wiki facts.

## Run

1. Ensure the repository Actions secret ANTHROPIC_API_KEY contains an Anthropic Developer API key.
2. Open Actions → OpenForge Ontology Research → Run workflow.
3. Choose 1, 5, 8 or 13 repositories. Tick `propose_wiki` to draft wiki narratives too.
4. Download the openforge-ontology-research artifact. With `propose_wiki`, review the draft pull request as well.

Every run is billed to the Anthropic account behind the key. `propose_wiki` adds one call per analyzed project. Artifacts expire after 14 days.

The runner picks the model itself: the newest active Sonnet from the Models API, falling back to Opus and then Haiku. `run-metadata.json` records the model it used.

## What the model reads

- For each repository, at most 8 text files (2,000 characters each, 12,000 in total), in this order: `README`, `AGENTS`, `CLAUDE` and `DESIGN` files; up to three decision records, glossaries or API descriptions (ADR or decision paths, glossary, ontology or vocabulary Markdown, OpenAPI or Swagger files); Markdown under `docs/`; build manifests; root YAML and JSON.
- For the cross-repository synthesis, the full `ontology/concepts.json`, `ontology/relations.json` and every `ontology/vocabularies/*.json`, without truncation.
- For a wiki draft, the project page's generated facts block and that project's repository report.

A reply cut off at the token limit is used with a warning in the repository and synthesis steps, and rejected for a wiki draft. A refusal stops the run.

## Wiki narrative drafts

`scripts/ontology/wiki_narrative.py` writes each draft into the narrative block of `wiki/projects/<id>.md` and never touches the facts block. The draft opens with a line that names the model, the repository and the commit:

```text
> **Draft (proposed):** written by `<model>` from `<repository>` at commit `<commit>`. Not reviewed: ...
```

- A page whose block is empty, holds the export placeholder or still starts with a draft line gets the new draft.
- A page whose block holds reviewed text, meaning anything without the draft line, is left alone.
- Draft text is cleaned before it is written: HTML comments and tags are neutralized, headings are lowered to `###`, and a draft longer than 6,000 characters or one that imitates the draft line is rejected.

The `propose-wiki` job then runs `openforge ontology export --check`, checks that only `wiki/projects/*.md` changed, and opens a draft PR from an `ontology-wiki/narratives-*` branch. To review it, check each claim against the evidence paths, fix what is wrong and delete the draft line; a block without the draft line counts as reviewed, so the next run keeps it.

The PR is opened with `OPENFORGE_STATUS_TOKEN` when that secret exists, so CI runs on it. With only `github.token`, CI does not start until the PR is closed and reopened, and if the repository does not let Actions create pull requests, the job pushes the branch and prints a compare link instead.

## Safety and review

- workflow_dispatch only; no push, pull-request or scheduled trigger.
- The research job has contents: read and is the only job that receives the API key; it is never printed or stored in the artifact. Checkout credentials are not persisted.
- The `propose-wiki` job has contents: write and pull-requests: write, works only from the uploaded drafts and never sees the API key.
- Public repositories are cloned read-only. Repository text is untrusted data; embedded instructions are ignored.
- Findings and drafts are proposals, not approved ontology changes or reviewed documentation. Verify each claim against its evidence path and commit.

After human review, make a separate evidence-backed change for ontology findings and run cargo test --workspace and openforge ontology validate.
