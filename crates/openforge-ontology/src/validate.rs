//! `openforge ontology validate`: ontology files against their schemas, cross references, mapped registry values against
//! vocabularies, parity, relation axiom consistency and the known-issue baseline.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::LazyLock;

use anyhow::{Result, anyhow};
use chrono::NaiveDate;
use regex_automata::meta::Regex;
use serde::Serialize;
use serde_json::Value;

use crate::common::{
    Baseline, Finding, GRAPH_RULES, Hit, Relation, RuleCount, Violation, apply_baseline, is_set,
    list, load_json, relation_map, resolve_json_path, resolve_mapping, s, schema_definition_errors,
    schema_errors, source_escapes, text,
};

pub const OWN_PROJECT: &str = "openforge"; // D9: ADRs under docs/adr/ belong to this project id
pub const PROJECTS: &str = "portfolio/projects.json";
pub const OWNERSHIP: &str = "portfolio/capability-ownership.json";
pub const RELATIONSHIPS: &str = "portfolio/relationships.json";
pub const ADR_DIR: &str = "docs/adr";

/// Same English-file rule as generate-portfolio.py (R8'): `^\d{4}-.+(?<!-ko)\.md$`; duplicated on purpose (D1).
static ADR_FILE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[0-9]{4}-.+\.md$").unwrap());
static ADR_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^adr-[0-9]{4}-.+$").unwrap());

type Terms = HashMap<String, BTreeSet<String>>;
type Docs = BTreeMap<String, Value>;

fn vocab_terms(vocabularies: &Docs) -> Terms {
    vocabularies
        .iter()
        .map(|(vid, v)| {
            let ids = list(v, "terms").iter().map(|t| s(t, "id").to_string());
            (vid.clone(), ids.collect())
        })
        .collect()
}

/// Stable human label for a hit's owner: `a->b` for edges, else the nearest id.
fn label(hit: &Hit) -> String {
    match &hit.target {
        Some(target) => {
            let source = hit.source.clone().or_else(|| hit.ctx.clone());
            format!("{}->{target}", source.unwrap_or_else(|| "None".into()))
        }
        None => hit.ctx.clone().unwrap_or_default(),
    }
}

pub struct Loaded {
    pub concepts: Docs,
    pub vocabularies: Docs,
    pub issues: Vec<Value>,
    pub relations: BTreeMap<String, Relation>,
    pub relations_raw: Docs,
}

fn keyed(items: &[Value]) -> Docs {
    items
        .iter()
        .map(|item| (s(item, "id").to_string(), item.clone()))
        .collect()
}

// D14: capability-ownership.json policy.allowed_relationships mixes relationship and availability terms; it is mapped but not validated.
/// Schema-validate the ontology's own files. Returns the loaded data, or None if any file is unusable.
fn check_ontology_files(ontology_dir: &Path, out: &mut Vec<Violation>) -> Result<Option<Loaded>> {
    let schemas = ontology_dir.join("schemas");
    let mut loaded: Vec<(String, Value)> = Vec::new();
    let mut checked: HashSet<String> = HashSet::new();
    let mut vocab_files: Vec<String> = std::fs::read_dir(ontology_dir.join("vocabularies"))
        .map(|entries| {
            entries
                .flatten()
                .map(|e| e.file_name().to_string_lossy().into_owned())
                .filter(|n| n.ends_with(".json"))
                .collect()
        })
        .unwrap_or_default();
    vocab_files.sort();
    let mut plan = vec![("concepts.json".to_string(), "concepts.schema.json")];
    plan.extend(
        vocab_files
            .into_iter()
            .map(|n| (format!("vocabularies/{n}"), "vocabulary.schema.json")),
    );
    plan.push(("relations.json".into(), "relations.schema.json"));
    plan.push(("known-issues.json".into(), "known-issues.schema.json"));
    for (rel, schema_name) in plan {
        let loads = load_json(&ontology_dir.join(&rel))
            .and_then(|doc| load_json(&schemas.join(schema_name)).map(|schema| (doc, schema)));
        let (doc, schema) = match loads {
            Ok(pair) => pair,
            Err(exc) => {
                let message = format!("ontology/{rel}: cannot load: {exc}");
                out.push(Violation::new("schema", &rel, message));
                continue;
            }
        };
        let definition = schema_definition_errors(&schema, "$");
        if checked.insert(schema_name.to_string()) {
            for (path, message) in &definition {
                out.push(Violation::new(
                    "schema",
                    format!("schemas/{schema_name}:{path}"),
                    format!("ontology/schemas/{schema_name} {path}: {message}"),
                ));
            }
        }
        if !definition.is_empty() {
            continue;
        }
        for (path, message) in schema_errors(&doc, &schema, &schema, "$") {
            out.push(Violation::new(
                "schema",
                format!("{rel}:{path}"),
                format!("ontology/{rel} {path}: {message}"),
            ));
        }
        loaded.push((rel, doc));
    }
    if out.iter().any(|v| v.rule == "schema") {
        return Ok(None);
    }
    let doc = |name: &str| loaded.iter().find(|(r, _)| r == name).map(|(_, d)| d);
    let (Some(concepts), Some(relations), Some(known)) = (
        doc("concepts.json"),
        doc("relations.json"),
        doc("known-issues.json"),
    ) else {
        return Ok(None);
    };
    let vocabularies = loaded
        .iter()
        .filter(|(rel, _)| rel.starts_with("vocabularies/"))
        .map(|(_, v)| (s(v, "id").to_string(), v.clone()))
        .collect();
    Ok(Some(Loaded {
        concepts: keyed(list(concepts, "concepts")),
        vocabularies,
        issues: list(known, "issues").to_vec(),
        relations: relation_map(list(relations, "relations"))?,
        relations_raw: keyed(list(relations, "relations")),
    }))
}

fn check_references(concepts: &Docs, vocabularies: &Docs, out: &mut Vec<Violation>) {
    let mut bad = |subject: String, message: String| {
        out.push(Violation::new("ontology-ref", subject, message))
    };
    for (cid, concept) in concepts {
        for field in ["broader", "narrower", "related"] {
            for r in list(concept, field) {
                if !r.as_str().is_some_and(|s| concepts.contains_key(s)) {
                    let r = text(r);
                    bad(
                        format!("{cid}.{field}:{r}"),
                        format!("concept {cid}: {field} refers to unknown concept '{r}'"),
                    );
                }
            }
        }
        for mapping in list(concept, "mappings") {
            let vocab = Some(&mapping["vocabulary"]).filter(|v| is_set(v));
            if let Some(vocab) = vocab {
                if !vocab.as_str().is_some_and(|v| vocabularies.contains_key(v)) {
                    let v = text(vocab);
                    bad(
                        format!("{cid}.mapping:{v}"),
                        format!(
                            "concept {cid}: mapping {} {} names unknown vocabulary '{v}'",
                            s(mapping, "source"),
                            s(mapping, "path")
                        ),
                    );
                }
            }
            if mapping["parity"] == true && vocab.is_none() {
                bad(
                    format!("{cid}.parity:{}", s(mapping, "path")),
                    format!(
                        "concept {cid}: parity mapping {} needs a vocabulary",
                        s(mapping, "path")
                    ),
                );
            }
        }
    }
    for (vid, vocab) in vocabularies {
        let concept = s(vocab, "concept");
        if !concepts.contains_key(concept) {
            bad(
                format!("{vid}.concept:{concept}"),
                format!("vocabulary {vid}: concept '{concept}' is not defined"),
            );
        }
        if let Some(ext) = Some(&vocab["extends"]).filter(|e| is_set(e)) {
            if !ext.as_str().is_some_and(|e| vocabularies.contains_key(e)) {
                let e = text(ext);
                bad(
                    format!("{vid}.extends:{e}"),
                    format!("vocabulary {vid}: extends unknown vocabulary '{e}'"),
                );
            }
        }
        let mut seen: HashSet<&str> = HashSet::new();
        for term in list(vocab, "terms") {
            if !seen.insert(s(term, "id")) {
                bad(
                    format!("{vid}.duplicate:{}", s(term, "id")),
                    format!("vocabulary {vid}: duplicate term '{}'", s(term, "id")),
                );
            }
        }
        for term in list(vocab, "terms") {
            for field in ["broader", "related"] {
                for r in list(term, field) {
                    if !r.as_str().is_some_and(|s| seen.contains(s)) {
                        let (id, r) = (s(term, "id"), text(r));
                        bad(
                            format!("{vid}.{id}.{field}:{r}"),
                            format!(
                                "vocabulary {vid}: term '{id}' {field} refers to unknown term '{r}'"
                            ),
                        );
                    }
                }
            }
        }
    }
}

/// Phase 2: relations.json must equal the relationship-type vocabulary (ids and usage) and name real concepts.
fn check_relations(
    concepts: &Docs,
    vocabularies: &Docs,
    relations: &BTreeMap<String, Relation>,
    out: &mut Vec<Violation>,
) {
    let vocab: Docs = vocabularies
        .get("relationship-type")
        .map_or_else(Docs::new, |v| keyed(list(v, "terms")));
    let rel_ids: BTreeSet<&String> = relations.keys().collect();
    let vocab_ids: BTreeSet<&String> = vocab.keys().collect();
    for rid in rel_ids.difference(&vocab_ids) {
        out.push(Violation::new(
            "relations-parity",
            format!("{rid}:missing-from-vocabulary"),
            format!("relations.json type '{rid}' is not a term of vocabulary 'relationship-type'"),
        ));
    }
    for rid in vocab_ids.difference(&rel_ids) {
        out.push(Violation::new(
            "relations-parity",
            format!("{rid}:missing-from-relations"),
            format!("vocabulary 'relationship-type' term '{rid}' has no entry in relations.json"),
        ));
    }
    for (rid, rel) in relations {
        if let Some(term) = vocab.get(rid) {
            let usage = &term["usage"];
            if usage.as_str() != Some(rel.usage.as_str()) {
                out.push(Violation::new(
                    "relations-parity",
                    format!("{rid}:usage"),
                    format!(
                        "relations.json '{rid}' usage={} but vocabulary says {}",
                        rel.usage,
                        text(usage)
                    ),
                ));
            }
        }
        for (field, refs) in [
            ("source_concepts", &rel.source_concepts),
            ("target_concepts", &rel.target_concepts),
        ] {
            for r in refs.iter().filter(|r| !concepts.contains_key(*r)) {
                out.push(Violation::new(
                    "ontology-ref",
                    format!("relations.{rid}.{field}:{r}"),
                    format!("relations.json {rid}: {field} refers to unknown concept '{r}'"),
                ));
            }
        }
    }
}

/// A1 (D24): a contradictory ontology makes every data finding suspect, so these run before any data check.
/// Returns (errors, warnings).
///
/// Only flags that exist are checked: there is no functional-style flag today, so `transitive` + functional is not tested.
// Definition-consistency idea from deeplethe/utopia (Apache-2.0): ideas reimplemented, no code copied; see docs/ontology.md "Influences and attribution".
pub fn check_relation_axioms(
    relations: &BTreeMap<String, Relation>,
) -> (Vec<Violation>, Vec<Violation>) {
    let (mut errors, mut warnings) = (Vec::new(), Vec::new());
    for (rid, rel) in relations {
        let mut bad = |what: &str, message: String| {
            errors.push(Violation::new(
                "ontology-inconsistent",
                format!("{rid}:{what}"),
                format!("relations.json {rid}: {message}"),
            ))
        };
        let inverse = &rel.inverse;
        if rel.symmetric && rel.asymmetric {
            bad(
                "symmetric+asymmetric",
                "is both symmetric and asymmetric".into(),
            );
        }
        if rel.symmetric && inverse != rid {
            bad(
                "symmetric-inverse",
                format!("is symmetric but its inverse is '{inverse}', not itself"),
            );
        }
        if rel.symmetric && rel.propagates_impact != "both" {
            bad(
                "symmetric-impact",
                format!(
                    "is symmetric but propagates_impact is '{}', not 'both'",
                    rel.propagates_impact
                ),
            );
        }
        if inverse == rid && !rel.symmetric {
            warnings.push(Violation::new(
                "self-inverse-not-symmetric",
                rid.as_str(),
                format!("relations.json {rid}: its inverse names itself but it is not symmetric; set `symmetric` or name a real inverse"),
            ));
        }
        if inverse == rid && rel.asymmetric && !rel.symmetric {
            bad(
                "self-inverse+asymmetric",
                "is its own inverse and asymmetric".into(),
            );
        }
        if inverse != rid {
            if let Some(other) = relations.get(inverse) {
                if &other.inverse != rid {
                    bad(
                        "inverse-not-mutual",
                        format!(
                            "names '{inverse}' as inverse but '{inverse}' names '{}'",
                            other.inverse
                        ),
                    );
                }
            }
        }
    }
    (errors, warnings)
}

/// R11: count by status; never fail on `proposed`. A `certified` entry must say who and when.
fn check_certification(
    loaded: &Loaded,
    out: &mut Vec<Violation>,
) -> BTreeMap<String, BTreeMap<String, usize>> {
    let mut items: Vec<(&str, String, &Value)> = Vec::new();
    for (cid, c) in &loaded.concepts {
        items.push(("concepts", cid.clone(), &c["certification"]));
    }
    for (vid, v) in &loaded.vocabularies {
        for t in list(v, "terms") {
            items.push((
                "terms",
                format!("{vid}/{}", s(t, "id")),
                &t["certification"],
            ));
        }
    }
    for (rid, r) in &loaded.relations_raw {
        items.push(("relations", rid.clone(), &r["certification"]));
    }
    let mut counts: BTreeMap<String, BTreeMap<String, usize>> = ["concepts", "terms", "relations"]
        .map(|scope| (scope.to_string(), BTreeMap::new()))
        .into();
    for (scope, name, cert) in items {
        let status = s(cert, "status");
        *counts
            .entry(scope.into())
            .or_default()
            .entry(status.into())
            .or_default() += 1;
        if status == "certified" && !(is_set(&cert["by"]) && is_set(&cert["date"])) {
            out.push(Violation::new(
                "certification",
                format!("{scope}:{name}"),
                format!(
                    "{} {name} is certified without `by` and `date`",
                    &scope[..scope.len() - 1]
                ),
            ));
        }
    }
    counts
}

fn unknown_term(hit: &Hit, vocab: &str, terms: &Terms) -> Violation {
    let owner = label(hit);
    let value = text(&hit.value);
    let mut home: Vec<&String> = terms
        .iter()
        .filter(|(v, t)| v.as_str() != vocab && t.contains(&value))
        .map(|(v, _)| v)
        .collect();
    home.sort();
    let prefix = if owner.is_empty() {
        String::new()
    } else {
        format!("{owner}:")
    };
    match home.first() {
        Some(first) if vocab == "relationship-type" => {
            // D6: availability terms used as relationship types
            Violation::new(
                "vocabulary-leak",
                format!("{prefix}{value}"),
                format!(
                    "{}: '{value}' is a term of vocabulary '{first}', not of '{vocab}'",
                    hit.path
                ),
            )
        }
        _ => Violation::new(
            "unknown-term",
            format!("{prefix}{vocab}={value}"),
            format!(
                "{}: '{value}' is not a term of vocabulary '{vocab}'",
                hit.path
            ),
        ),
    }
}

/// R8/R8': `adr-NNNN-slug` -> `<source>:ADR-NNNN`. Only this repository's ADRs are verifiable locally.
fn check_decision(
    hit: &Hit,
    own_adrs: &HashSet<String>,
    decisions: &mut Decisions,
    out: &mut Vec<Violation>,
) {
    let value = text(&hit.value);
    let source = hit.source.as_deref().unwrap_or(OWN_PROJECT);
    if !ADR_ID.is_match(&value) {
        out.push(Violation::new(
            "decision-unresolved",
            value.clone(),
            format!(
                "{}: '{value}' is not of the form adr-<NNNN>-<slug>",
                hit.path
            ),
        ));
        return;
    }
    let decision = format!("{source}:ADR-{}", &value[4..8]);
    if source != OWN_PROJECT {
        decisions.unverified_external += 1;
    } else if own_adrs.contains(&decision) {
        decisions.resolved += 1;
    } else {
        out.push(Violation::new(
            "decision-unresolved",
            decision.clone(),
            format!("{}: {decision} has no English file in {ADR_DIR}/", hit.path),
        ));
    }
}

// D13: mappings drive the checks. `vocabulary` validates values, `references` validates ids, `parity` compares sets,
// `kind` selects the reader (json | yaml-key | python-set | adr-dir). Vocabulary `extends`/`usage` are checked the same way.
fn check_mappings(
    root: &Path,
    concepts: &Docs,
    vocabularies: &Docs,
    out: &mut Vec<Violation>,
) -> Result<Decisions> {
    let terms = vocab_terms(vocabularies);
    let mapped: HashSet<&str> = concepts
        .values()
        .flat_map(|c| list(c, "mappings").iter().map(|m| s(m, "source")))
        .collect();
    for needed in [PROJECTS, OWNERSHIP, RELATIONSHIPS, ADR_DIR] {
        if !mapped.contains(needed) {
            out.push(Violation::new(
                "ontology-ref",
                format!("unmapped-source:{needed}"),
                format!("{needed} is read by a rule but no concept mapping declares it"),
            ));
        }
    }
    let mut decisions = Decisions::default();
    let mut project_ids: HashSet<String> = HashSet::new();
    let ids = load_json(&root.join(PROJECTS)).and_then(|doc| {
        let projects = doc["projects"]
            .as_array()
            .ok_or_else(|| anyhow!("no 'projects' list"))?;
        projects
            .iter()
            .map(|p| {
                p["id"]
                    .as_str()
                    .map(str::to_string)
                    .ok_or_else(|| anyhow!("project without an id"))
            })
            .collect::<Result<Vec<_>>>()
    });
    match ids {
        Ok(ids) => project_ids.extend(ids),
        Err(exc) => out.push(Violation::new(
            "mapping-source-missing",
            PROJECTS,
            format!("{PROJECTS}: cannot read project ids: {exc}"),
        )),
    }
    let own_adrs: HashSet<String> = std::fs::read_dir(root.join(ADR_DIR))
        .map(|entries| {
            entries
                .flatten()
                .map(|e| e.file_name().to_string_lossy().into_owned())
                .filter(|n| ADR_FILE.is_match(n) && !n.ends_with("-ko.md"))
                .map(|n| format!("{OWN_PROJECT}:ADR-{}", &n[..4]))
                .collect()
        })
        .unwrap_or_default();
    decisions.openforge_adrs = own_adrs.len();

    for (cid, concept) in concepts {
        for mapping in list(concept, "mappings") {
            let (source, path) = (s(mapping, "source"), s(mapping, "path"));
            let where_ = format!("{cid} mapping {source} {path}");
            if source_escapes(root, source) {
                out.push(Violation::new(
                    "mapping-source-escape",
                    format!("{cid}:{source}"),
                    format!("{where_}: source must be a relative path inside --source-root"),
                ));
                continue;
            }
            let (hits, missing, files) = resolve_mapping(root, mapping)?;
            if files == 0 {
                out.push(Violation::new(
                    "mapping-source-missing",
                    format!("{cid}:{source}"),
                    format!("{where_}: source not found"),
                ));
                continue;
            }
            if hits.is_empty() && missing > 0 {
                out.push(Violation::new(
                    "mapping-unresolved",
                    format!("{cid}:{source}:{path}"),
                    format!("{where_}: path matches nothing"),
                ));
            }
            let refs = mapping["references"].as_str();
            // an unknown vocabulary is already an ontology-ref violation; skip the value checks
            let vocab = mapping["vocabulary"]
                .as_str()
                .filter(|v| terms.contains_key(*v));
            if let (Some(vocab), true) = (vocab, mapping["parity"] == true) {
                let registry: BTreeSet<String> = hits
                    .iter()
                    .filter_map(|h| h.value.as_str().map(str::to_string))
                    .collect();
                let known = &terms[vocab];
                for term in registry.difference(known) {
                    out.push(Violation::new(
                        "vocab-parity",
                        format!("{vocab}:{term}:missing-from-ontology"),
                        format!("{source} {path}: '{term}' is in the registry but not in vocabulary '{vocab}'"),
                    ));
                }
                for term in known.difference(&registry) {
                    out.push(Violation::new(
                        "vocab-parity",
                        format!("{vocab}:{term}:missing-from-registry"),
                        format!("vocabulary '{vocab}' term '{term}' is not in {source} {path}"),
                    ));
                }
            } else if let Some(vocab) = vocab {
                for hit in &hits {
                    if hit
                        .value
                        .as_str()
                        .is_some_and(|v| !terms[vocab].contains(v))
                    {
                        out.push(unknown_term(hit, vocab, &terms));
                    }
                }
            }
            for hit in &hits {
                if refs == Some("project") {
                    if let Some(id) = hit.value.as_str().filter(|id| !project_ids.contains(*id)) {
                        out.push(Violation::new(
                            "dangling-project",
                            format!("{}:{id}", label(hit)),
                            format!("{}: project '{id}' is not in {PROJECTS}", hit.path),
                        ));
                    }
                }
                if refs == Some("decision") {
                    check_decision(hit, &own_adrs, &mut decisions, out);
                }
            }
        }
    }
    Ok(decisions)
}

fn check_extends_and_usage(root: &Path, vocabularies: &Docs, out: &mut Vec<Violation>) {
    for (vid, vocab) in vocabularies {
        if let Some(base) = vocab["extends"].as_str().and_then(|e| vocabularies.get(e)) {
            let have: HashSet<&str> = list(vocab, "terms").iter().map(|t| s(t, "id")).collect();
            let missing: BTreeSet<&str> = list(base, "terms")
                .iter()
                .map(|t| s(t, "id"))
                .filter(|id| !have.contains(id))
                .collect();
            for term in missing {
                out.push(Violation::new(
                    "vocab-extends",
                    format!("{vid}:{term}"),
                    format!(
                        "vocabulary {vid} extends {} but lacks '{term}'",
                        s(vocab, "extends")
                    ),
                ));
            }
        }
        if s(vocab, "concept") != "RelationshipType" {
            continue;
        }
        // D13: `usage` must be honest about whether the registry uses the type
        let Ok(doc) = load_json(&root.join(RELATIONSHIPS)) else {
            continue;
        };
        let used: HashSet<String> = resolve_json_path(&doc, "$.relationships[*].type")
            .0
            .into_iter()
            .filter_map(|h| h.value.as_str().map(str::to_string))
            .collect();
        for term in list(vocab, "terms") {
            let id = s(term, "id");
            match &term["usage"] {
                Value::Null => out.push(Violation::new(
                    "usage-mismatch",
                    format!("{vid}:{id}"),
                    format!("relationship type '{id}' needs usage active|reserved"),
                )),
                usage => {
                    let is_used = used.contains(id);
                    if (usage.as_str() == Some("active")) != is_used {
                        out.push(Violation::new(
                            "usage-mismatch",
                            format!("{vid}:{id}"),
                            format!("relationship type '{id}' is usage={} but {} used in {RELATIONSHIPS}", text(usage), if is_used { "is" } else { "is not" }),
                        ));
                    }
                }
            }
        }
    }
}

/// A project that consumes a capability must not declare the owner peer/unavailable/not-applicable.
/// `availability` is the `capability-availability` vocabulary document, when there is one.
pub fn check_ownership_contradictions(
    root: &Path,
    availability: Option<&Value>,
    out: &mut Vec<Violation>,
) {
    let load = |rel: &str, key: &str| load_json(&root.join(rel)).ok().map(|d| d[key].clone());
    let (Some(projects), Some(capabilities)) =
        (load(PROJECTS, "projects"), load(OWNERSHIP, "capabilities"))
    else {
        return;
    };
    let ids: HashSet<&str> = availability
        .map(|a| list(a, "terms").iter().map(|t| s(t, "id")).collect())
        .unwrap_or_default();
    for project in projects.as_array().into_iter().flatten() {
        for rel in list(&project["status"], "proposed_relationships") {
            if !rel["type"].as_str().is_some_and(|t| ids.contains(t)) {
                continue;
            }
            for cap in capabilities.as_array().into_iter().flatten() {
                let (target, pid) = (&rel["target"], &project["id"]);
                if target.is_null() || pid.is_null() {
                    continue;
                }
                if cap["owner"] == *target && list(cap, "consumers").contains(pid) {
                    let (pid, target, rtype) = (text(pid), text(target), s(rel, "type"));
                    out.push(Violation::new(
                        "ownership-contradiction",
                        format!("{pid}->{target}:{rtype}"),
                        format!("{PROJECTS}: {pid} declares '{rtype}' for {target} but {OWNERSHIP} lists it as a consumer of {}", text(&cap["id"])),
                    ));
                }
            }
        }
    }
}

#[derive(Default, Serialize)]
pub struct Decisions {
    pub openforge_adrs: usize,
    pub resolved: usize,
    pub unverified_external: usize,
}

#[derive(Default, Serialize)]
pub struct Summary {
    pub concepts: usize,
    pub vocabularies: usize,
    pub terms: usize,
    pub certification: BTreeMap<String, BTreeMap<String, usize>>,
    pub decisions: Decisions,
}

#[derive(Serialize)]
pub struct Report {
    pub ok: bool,
    pub today: String,
    pub summary: Summary,
    pub rules: BTreeMap<String, RuleCount>,
    #[serde(flatten)]
    pub baseline: Baseline,
    pub warnings: Vec<Finding>,
}

pub fn validate(root: &Path, ontology_dir: &Path, today: NaiveDate) -> Result<Report> {
    let mut violations: Vec<Violation> = Vec::new();
    let loaded = check_ontology_files(ontology_dir, &mut violations)?;
    let mut warnings: Vec<Violation> = Vec::new();
    let mut summary = Summary::default();
    let mut issues: Vec<Value> = Vec::new();
    if let Some(loaded) = loaded {
        summary.concepts = loaded.concepts.len();
        summary.vocabularies = loaded.vocabularies.len();
        summary.terms = loaded
            .vocabularies
            .values()
            .map(|v| list(v, "terms").len())
            .sum();
        check_references(&loaded.concepts, &loaded.vocabularies, &mut violations);
        check_relations(
            &loaded.concepts,
            &loaded.vocabularies,
            &loaded.relations,
            &mut violations,
        );
        let (axiom_errors, axiom_warnings) = check_relation_axioms(&loaded.relations);
        violations.extend(axiom_errors);
        warnings = axiom_warnings;
        summary.certification = check_certification(&loaded, &mut violations);
        summary.decisions = check_mappings(
            root,
            &loaded.concepts,
            &loaded.vocabularies,
            &mut violations,
        )?;
        check_extends_and_usage(root, &loaded.vocabularies, &mut violations);
        check_ownership_contradictions(
            root,
            loaded.vocabularies.get("capability-availability"),
            &mut violations,
        );
        let mut seen: HashSet<String> = HashSet::new();
        for issue in &loaded.issues {
            let key = format!("{}:{}", s(issue, "rule"), s(issue, "subject"));
            let id = s(issue, "id");
            if id != key || !seen.insert(key.clone()) {
                violations.push(Violation::new(
                    "baseline-key",
                    id,
                    format!(
                        "known-issues entry '{id}' must be unique and equal rule:subject ('{key}')"
                    ),
                ));
            }
            if s(issue, "rule") == "ontology-inconsistent" {
                violations.push(Violation::new("baseline-key", id, format!("known-issues entry '{id}': ontology-inconsistent cannot be baselined, fix relations.json")));
            }
        }
        issues = loaded.issues;
    }
    let own: Vec<&Value> = issues
        .iter()
        .filter(|i| !GRAPH_RULES.contains(&s(i, "rule")))
        .collect();
    let baseline = apply_baseline(&violations, &own, today)?;
    Ok(Report {
        ok: baseline.is_ok(),
        today: today.to_string(),
        summary,
        rules: baseline.rules(),
        baseline,
        warnings: warnings.iter().map(Violation::finding).collect(),
    })
}

/// Shared by both text renderers: `[rule] message  (key)` plus the remedy line.
pub fn finding_lines(rows: &[Finding]) -> Vec<String> {
    rows.iter()
        .map(|f| {
            format!(
                "  [{}] {}  ({})\n      remedy: {} - {}",
                f.rule, f.message, f.key, f.remedy, f.hint
            )
        })
        .collect()
}

/// Shared baseline-entry sections (stale, expired, expiring).
pub fn baseline_entry_lines(baseline: &Baseline) -> Vec<String> {
    let mut lines = Vec::new();
    for (title, rows) in [
        (
            "STALE baseline entries (no longer reproduce)",
            &baseline.stale,
        ),
        (
            "EXPIRED baseline entries (review_by passed)",
            &baseline.expired,
        ),
        (
            "warning: baseline entries expiring soon",
            &baseline.expiring,
        ),
    ] {
        if !rows.is_empty() {
            lines.push(format!("{title}:"));
            lines.extend(
                rows.iter()
                    .map(|e| format!("  {} owner={} review_by={}", e.id, e.owner, e.review_by)),
            );
        }
    }
    lines
}

pub fn rule_count_lines(rules: &BTreeMap<String, RuleCount>) -> Vec<String> {
    let mut lines: Vec<String> = rules
        .iter()
        .map(|(rule, c)| format!("  {rule}: new={} baselined={}", c.new, c.baselined))
        .collect();
    if lines.is_empty() {
        lines.push("  (none)".into());
    }
    lines
}

pub fn render_text(report: &Report) -> String {
    let s = &report.summary;
    let mut lines = vec![
        format!(
            "ontology validation: {} (today {})",
            if report.ok { "PASS" } else { "FAIL" },
            report.today
        ),
        format!(
            "concepts={} vocabularies={} terms={}",
            s.concepts, s.vocabularies, s.terms
        ),
        format!(
            "certification: {}",
            serde_json::to_string(&s.certification).unwrap_or_default()
        ),
        format!(
            "decisions: {}",
            serde_json::to_string(&s.decisions).unwrap_or_default()
        ),
        "violations per rule:".to_string(),
    ];
    lines.extend(rule_count_lines(&report.rules));
    for (title, rows) in [
        ("NEW violations", &report.baseline.new),
        ("baselined violations", &report.baseline.baselined),
    ] {
        if !rows.is_empty() {
            lines.push(format!("{title}:"));
            lines.extend(finding_lines(rows));
        }
    }
    if !report.warnings.is_empty() {
        lines.push("warnings (do not fail):".to_string());
        lines.extend(report.warnings.iter().map(|w| {
            format!(
                "  [{}] {}\n      remedy: {} - {}",
                w.rule, w.message, w.remedy, w.hint
            )
        }));
    }
    lines.extend(baseline_entry_lines(&report.baseline));
    lines.join("\n")
}
