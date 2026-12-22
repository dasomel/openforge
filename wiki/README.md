# Portfolio wiki

[한국어](README-ko.md)

Markdown pages generated from the portfolio ontology by `openforge ontology export`. Start at [index.md](index.md), then open only the pages a question needs. The JSON in `portfolio/` and `ontology/` stays the source of truth; see [Wiki export](../docs/ontology.md#wiki-export) (D43).

- `projects/`, `capabilities/`, `relations/`, `concepts/`: one page per entry.
- **Facts block**: generated. Do not edit it by hand; the next export overwrites it.
- **Narrative block**: free text under `## Narrative`, kept by every export. Edit it in a normal pull request. A block that starts with `> **Draft (proposed):**` is an unreviewed draft from the [ontology research workflow](../docs/ontology-research.md#wiki-narrative-drafts); check it against the evidence and delete that line when it is right, or the next run replaces it.
- **Freshness**: CI warns, without failing, when a draft waits more than 14 days, when the facts change after a reviewed narrative, or when a reviewed narrative is unchanged for 180 days. Any edit inside the narrative block clears the warning; see [Wiki freshness](../docs/ontology.md#wiki-freshness).

When a change touches `portfolio/` or `ontology/`, regenerate the wiki in the same change:

```sh
cargo run --locked -q -- ontology export
```

CI runs `ontology export --check` and fails when a page would change or a page has no matching entry. Delete a stale page by hand; the export never deletes files.
