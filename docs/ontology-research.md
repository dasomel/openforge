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

A reply cut off at the token limit is used with a warning in the repository and synthesis steps, and rejected for a wiki draft. A refusal or a failed call is recorded in `run-metadata.json` for that repository or draft, and the run moves on. If the synthesis fails, the repository reports and wiki drafts are kept and `portfolio-synthesis.md` says that it failed.

## Wiki narrative drafts

`scripts/ontology/wiki_narrative.py` writes each draft into the narrative block of `wiki/projects/<id>.md` and never touches the facts block. The draft opens with a line that names the model, the repository and the commit:

```text
> **Draft (proposed):** written by `<model>` from `<repository>` at commit `<commit>`. Not reviewed: ...
```

- A page whose block is empty, holds the export placeholder or still starts with a draft line gets the new draft.
- A page whose block holds reviewed text, meaning anything without the draft line, is left alone.
- Draft text is cleaned before it is written. HTML comments are removed and raw HTML is escaped, but code spans and fenced code stay as written. First- and second-level headings, indented or underlined, are lowered to `###`. Links and images keep only their text, link definitions are dropped and bare URLs are shown as code, because the facts block is the page's only source of links. An unclosed code fence is closed. A draft longer than 6,000 characters, or one that holds the draft line anywhere, is rejected.

The `propose-wiki` job then checks that only existing `wiki/projects/*.md` pages changed (`wiki_narrative.py --check-changes`) before it builds anything, runs `openforge ontology export --check`, checks again, and opens a draft PR from an `ontology-wiki/narratives-*` branch. To review it, check each claim against the evidence paths, fix what is wrong and delete the draft line; a block without the draft line counts as reviewed, so the next run keeps it. A draft left unchanged for more than 14 days gets a CI warning ([wiki freshness](ontology.md#wiki-freshness)).

The PR is opened with `OPENFORGE_STATUS_TOKEN` when that secret exists, so CI runs on it. With only `github.token`, CI does not start until the PR is closed and reopened, and if the repository does not let Actions create pull requests, the job pushes the branch and prints a compare link instead.

## Safety and review

- workflow_dispatch only; no push, pull-request or scheduled trigger.
- The research job has contents: read and is the only job that receives the API key; it is never printed or stored in the artifact. Checkout credentials are not persisted.
- The `propose-wiki` job has contents: write and pull-requests: write, works only from the uploaded drafts and never sees the API key.
- Public repositories are cloned read-only. Repository text is untrusted data; embedded instructions are ignored.
- Findings and drafts are proposals, not approved ontology changes or reviewed documentation. Verify each claim against its evidence path and commit.

After human review, make a separate evidence-backed change for ontology findings and run cargo test --workspace and openforge ontology validate.
