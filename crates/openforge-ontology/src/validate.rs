//! Port of `ontology/scripts/validate_ontology.py`: ontology files against their schemas, cross references, mapped
//! registry values against vocabularies, parity, relation axiom consistency and the known-issue baseline.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;

use anyhow::Result;
use chrono::NaiveDate;

use crate::common::{
    GRAPH_RULES, Hit, Relation, Violation, apply_baseline, load_json, relation_map, remedy_for,
    resolve_json_path, resolve_mapping, schema_definition_errors, schema_errors, source_escapes,
};
use crate::value::{OMap, Value, dumps, obj};

pub const OWN_PROJECT: &str = "openforge"; // D9: ADRs under docs/adr/ belong to this project id
pub const PROJECTS: &str = "portfolio/projects.json";
pub const OWNERSHIP: &str = "portfolio/capability-ownership.json";
pub const RELATIONSHIPS: &str = "portfolio/relationships.json";
pub const ADR_DIR: &str = "docs/adr";

type Terms = HashMap<String, BTreeSet<String>>;

fn vocab_terms(vocabularies: &OMap<Value>) -> Terms {
    vocabularies
        .iter()
        .map(|(vid, v)| {
            (
                vid.clone(),
                v.list("terms")
                    .iter()
                    .map(|t| t.s("id").to_string())
                    .collect(),
            )
        })
        .collect()
}

/// Stable human label for a hit's owner: `a->b` for edges, else the nearest id.
fn label(hit: &Hit) -> String {
    if let Some(parent) = &hit.parent {
        if let Some(Value::Str(target)) = &parent.target {
            let source = match &parent.source {
                Some(s) if s.is_truthy() => s.py_str(),
                _ => hit.ctx.clone().unwrap_or_else(|| "None".to_string()),
            };
            return format!("{source}->{target}");
        }
    }
    hit.ctx.clone().unwrap_or_default()
}

pub struct Loaded {
    pub concepts: OMap<Value>,
    pub vocabularies: OMap<Value>,
    pub issues: Vec<Value>,
    pub relations: OMap<Relation>,
    pub relations_raw: OMap<Value>,
}

fn keyed(items: &[Value]) -> OMap<Value> {
    let mut map = OMap::new();
    for item in items {
        map.insert(item.s("id").to_string(), item.clone());
    }
    map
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
                out.push(Violation::new(
                    "schema",
                    &rel,
                    format!("ontology/{rel}: cannot load: {exc}"),
                ));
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
    let mut vocabularies = OMap::new();
    for (rel, v) in &loaded {
        if rel.starts_with("vocabularies/") {
            vocabularies.insert(v.s("id").to_string(), v.clone());
        }
    }
    let relations_raw = keyed(relations.list("relations"));
    Ok(Some(Loaded {
        concepts: keyed(concepts.list("concepts")),
        vocabularies,
        issues: known.list("issues").to_vec(),
        relations: relation_map(relations.list("relations"))?,
        relations_raw,
    }))
}

fn check_references(concepts: &OMap<Value>, vocabularies: &OMap<Value>, out: &mut Vec<Violation>) {
    let mut bad = |subject: String, message: String| {
        out.push(Violation::new("ontology-ref", subject, message))
    };
    for (cid, concept) in concepts.iter() {
        for field in ["broader", "narrower", "related"] {
            for r in concept.list(field) {
                if !r.as_str().is_some_and(|s| concepts.contains_key(s)) {
                    let r = r.py_str();
                    bad(
                        format!("{cid}.{field}:{r}"),
                        format!("concept {cid}: {field} refers to unknown concept '{r}'"),
                    );
                }
            }
        }
        for mapping in concept.list("mappings") {
            let vocab = mapping.get("vocabulary").filter(|v| v.is_truthy());
            if let Some(vocab) = vocab {
                if !vocab.as_str().is_some_and(|v| vocabularies.contains_key(v)) {
                    let v = vocab.py_str();
                    bad(
                        format!("{cid}.mapping:{v}"),
                        format!(
                            "concept {cid}: mapping {} {} names unknown vocabulary '{v}'",
                            mapping.s("source"),
                            mapping.s("path")
                        ),
                    );
                }
            }
            if mapping.get("parity").is_some_and(Value::is_truthy) && vocab.is_none() {
                bad(
                    format!("{cid}.parity:{}", mapping.s("path")),
                    format!(
                        "concept {cid}: parity mapping {} needs a vocabulary",
                        mapping.s("path")
                    ),
                );
            }
        }
    }
    for (vid, vocab) in vocabularies.iter() {
        let concept = vocab.s("concept");
        if !concepts.contains_key(concept) {
            bad(
                format!("{vid}.concept:{concept}"),
                format!("vocabulary {vid}: concept '{concept}' is not defined"),
            );
        }
        if let Some(ext) = vocab.get("extends").filter(|e| e.is_truthy()) {
            if !ext.as_str().is_some_and(|e| vocabularies.contains_key(e)) {
                let e = ext.py_str();
                bad(
                    format!("{vid}.extends:{e}"),
                    format!("vocabulary {vid}: extends unknown vocabulary '{e}'"),
                );
            }
        }
        let mut seen: HashSet<&str> = HashSet::new();
        for term in vocab.list("terms") {
            if !seen.insert(term.s("id")) {
                bad(
                    format!("{vid}.duplicate:{}", term.s("id")),
                    format!("vocabulary {vid}: duplicate term '{}'", term.s("id")),
                );
            }
        }
        for term in vocab.list("terms") {
            for field in ["broader", "related"] {
                for r in term.list(field) {
                    if !r.as_str().is_some_and(|s| seen.contains(s)) {
                        let (id, r) = (term.s("id"), r.py_str());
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
    concepts: &OMap<Value>,
    vocabularies: &OMap<Value>,
    relations: &OMap<Relation>,
    out: &mut Vec<Violation>,
) {
    let vocab: OMap<Value> = vocabularies
        .get("relationship-type")
        .map_or_else(OMap::new, |v| keyed(v.list("terms")));
    let rel_ids: BTreeSet<&String> = relations.iter().map(|(k, _)| k).collect();
    let vocab_ids: BTreeSet<&String> = vocab.iter().map(|(k, _)| k).collect();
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
    let mut sorted: Vec<(&String, &Relation)> = relations.iter().collect();
    sorted.sort_by_key(|(id, _)| *id);
    for (rid, rel) in sorted {
        if let Some(term) = vocab.get(rid) {
            let usage = term.get("usage");
            if usage.and_then(Value::as_str) != Some(rel.usage.as_str()) {
                out.push(Violation::new(
                    "relations-parity",
                    format!("{rid}:usage"),
                    format!(
                        "relations.json '{rid}' usage={} but vocabulary says {}",
                        rel.usage,
                        usage.map_or("None".to_string(), Value::py_str)
                    ),
                ));
            }
        }
        for field in ["source_concepts", "target_concepts"] {
            let refs = if field == "source_concepts" {
                &rel.source_concepts
            } else {
                &rel.target_concepts
            };
            for r in refs {
                if !concepts.contains_key(r) {
                    out.push(Violation::new(
                        "ontology-ref",
                        format!("relations.{rid}.{field}:{r}"),
                        format!("relations.json {rid}: {field} refers to unknown concept '{r}'"),
                    ));
                }
            }
        }
    }
}

/// A1 (D24): a contradictory ontology makes every data finding suspect, so these run before any data check.
/// Returns (errors, warnings).
///
/// Only flags that exist are checked: there is no functional-style flag today, so `transitive` + functional is not tested.
// Definition-consistency idea from deeplethe/utopia (Apache-2.0): ideas reimplemented, no code copied; see docs/ontology.md "Influences and attribution".
pub fn check_relation_axioms(relations: &OMap<Relation>) -> (Vec<Violation>, Vec<Violation>) {
    let (mut errors, mut warnings) = (Vec::new(), Vec::new());
    let mut sorted: Vec<(&String, &Relation)> = relations.iter().collect();
    sorted.sort_by_key(|(id, _)| *id);
    for (rid, rel) in sorted {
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
fn check_certification(loaded: &Loaded, out: &mut Vec<Violation>) -> Value {
    let mut items: Vec<(&str, String, &Value)> = Vec::new();
    for (cid, c) in loaded.concepts.iter() {
        items.push((
            "concepts",
            cid.clone(),
            c.get("certification").unwrap_or(&Value::Null),
        ));
    }
    for (vid, v) in loaded.vocabularies.iter() {
        for t in v.list("terms") {
            items.push((
                "terms",
                format!("{vid}/{}", t.s("id")),
                t.get("certification").unwrap_or(&Value::Null),
            ));
        }
    }
    for (rid, r) in loaded.relations_raw.iter() {
        items.push((
            "relations",
            rid.clone(),
            r.get("certification").unwrap_or(&Value::Null),
        ));
    }
    let mut counts: [OMap<Value>; 3] = Default::default();
    for (scope, name, cert) in items {
        let slot = ["concepts", "terms", "relations"]
            .iter()
            .position(|s| *s == scope)
            .unwrap_or(0);
        let status = cert.s("status").to_string();
        let n = match counts[slot].get(&status) {
            Some(Value::Int(n)) => *n + 1,
            _ => 1,
        };
        counts[slot].insert(status.clone(), Value::Int(n));
        if status == "certified"
            && !(cert.get("by").is_some_and(Value::is_truthy)
                && cert.get("date").is_some_and(Value::is_truthy))
        {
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
    let [concepts, terms, relations] = counts;
    obj([
        ("concepts", Value::Dict(concepts)),
        ("terms", Value::Dict(terms)),
        ("relations", Value::Dict(relations)),
    ])
}

fn unknown_term(hit: &Hit, vocab: &str, terms: &Terms) -> Violation {
    let owner = label(hit);
    let value = hit.value.py_str();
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

/// `^adr-(\d{4})-.+$` with Python's `$` (end, or before one trailing newline).
fn standard_id(text: &str) -> Option<&str> {
    let rest = text.strip_prefix("adr-")?;
    let digits = rest
        .get(..4)
        .filter(|d| d.bytes().all(|b| b.is_ascii_digit()))?;
    let slug = rest[4..].strip_prefix('-')?;
    let body = slug.strip_suffix('\n').unwrap_or(slug);
    (!body.is_empty() && !body.contains('\n')).then_some(digits)
}

/// Same English-file rule as generate-portfolio.py (R8'): `^\d{4}-.+(?<!-ko)\.md$`; duplicated on purpose (D1).
fn adr_filename(name: &str) -> bool {
    let Some(stem) = name.strip_suffix(".md") else {
        return false;
    };
    let (head, rest) = (stem.get(..4), stem.get(4..));
    head.is_some_and(|h| h.bytes().all(|b| b.is_ascii_digit()))
        && rest
            .and_then(|r| r.strip_prefix('-'))
            .is_some_and(|body| !body.is_empty() && !body.contains('\n'))
        && !stem.ends_with("-ko")
}

/// R8/R8': `adr-NNNN-slug` -> `<source>:ADR-NNNN`. Only this repository's ADRs are verifiable locally.
fn check_decision(
    hit: &Hit,
    own_adrs: &HashSet<String>,
    decisions: &mut [usize; 2],
    out: &mut Vec<Violation>,
) {
    let text = hit.value.py_str();
    let source = match &hit.parent {
        Some(parent) => parent
            .source
            .as_ref()
            .map_or(OWN_PROJECT.to_string(), Value::py_str),
        None => OWN_PROJECT.to_string(),
    };
    let Some(digits) = standard_id(&text) else {
        out.push(Violation::new(
            "decision-unresolved",
            text.clone(),
            format!(
                "{}: '{text}' is not of the form adr-<NNNN>-<slug>",
                hit.path
            ),
        ));
        return;
    };
    let decision = format!("{source}:ADR-{digits}");
    if source != OWN_PROJECT {
        decisions[1] += 1;
    } else if own_adrs.contains(&decision) {
        decisions[0] += 1;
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
    concepts: &OMap<Value>,
    vocabularies: &OMap<Value>,
    out: &mut Vec<Violation>,
) -> Result<Value> {
    let terms = vocab_terms(vocabularies);
    let mapped: HashSet<&str> = concepts
        .iter()
        .flat_map(|(_, c)| c.list("mappings").iter().map(|m| m.s("source")))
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
    let mut decisions = [0usize; 2]; // resolved, unverified
    let mut project_ids: HashSet<String> = HashSet::new();
    let ids = load_json(&root.join(PROJECTS))
        .map_err(|e| e.to_string())
        .and_then(|doc| {
            let projects = doc.get("projects").ok_or("'projects'".to_string())?;
            projects
                .as_list()
                .unwrap_or(&[])
                .iter()
                .map(|p| p.get("id").map(Value::py_str).ok_or("'id'".to_string()))
                .collect::<Result<Vec<_>, _>>()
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
                .filter(|n| n.ends_with(".md") && adr_filename(n))
                .map(|n| format!("{OWN_PROJECT}:ADR-{}", &n[..4]))
                .collect()
        })
        .unwrap_or_default();

    let mut sorted: Vec<(&String, &Value)> = concepts.iter().collect();
    sorted.sort_by_key(|(cid, _)| *cid);
    for (cid, concept) in sorted {
        for mapping in concept.list("mappings") {
            let (source, path) = (mapping.s("source"), mapping.s("path"));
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
            let refs = mapping.get("references").and_then(Value::as_str);
            // an unknown vocabulary is already an ontology-ref violation; skip the value checks
            let vocab = mapping
                .get("vocabulary")
                .and_then(Value::as_str)
                .filter(|v| terms.contains_key(*v));
            if let (Some(vocab), true) =
                (vocab, mapping.get("parity").is_some_and(Value::is_truthy))
            {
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
    Ok(obj([
        ("openforge_adrs", own_adrs.len().into()),
        ("resolved", decisions[0].into()),
        ("unverified_external", decisions[1].into()),
    ]))
}

fn check_extends_and_usage(root: &Path, vocabularies: &OMap<Value>, out: &mut Vec<Violation>) {
    let mut sorted: Vec<(&String, &Value)> = vocabularies.iter().collect();
    sorted.sort_by_key(|(vid, _)| *vid);
    for (vid, vocab) in sorted {
        if let Some(base) = vocab
            .get("extends")
            .and_then(Value::as_str)
            .and_then(|e| vocabularies.get(e))
        {
            let have: HashSet<&str> = vocab.list("terms").iter().map(|t| t.s("id")).collect();
            let missing: BTreeSet<&str> = base
                .list("terms")
                .iter()
                .map(|t| t.s("id"))
                .filter(|id| !have.contains(id))
                .collect();
            for term in missing {
                out.push(Violation::new(
                    "vocab-extends",
                    format!("{vid}:{term}"),
                    format!(
                        "vocabulary {vid} extends {} but lacks '{term}'",
                        vocab.s("extends")
                    ),
                ));
            }
        }
        if vocab.s("concept") != "RelationshipType" {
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
        for term in vocab.list("terms") {
            let id = term.s("id");
            match term.get("usage") {
                None | Some(Value::Null) => out.push(Violation::new(
                    "usage-mismatch",
                    format!("{vid}:{id}"),
                    format!("relationship type '{id}' needs usage active|reserved"),
                )),
                Some(usage) => {
                    let is_used = used.contains(id);
                    if (usage.as_str() == Some("active")) != is_used {
                        out.push(Violation::new(
                            "usage-mismatch",
                            format!("{vid}:{id}"),
                            format!("relationship type '{id}' is usage={} but {} used in {RELATIONSHIPS}", usage.py_str(), if is_used { "is" } else { "is not" }),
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
    let load = |rel: &str, key: &str| {
        load_json(&root.join(rel))
            .ok()
            .and_then(|d| d.get(key).cloned())
    };
    let (Some(projects), Some(capabilities)) =
        (load(PROJECTS, "projects"), load(OWNERSHIP, "capabilities"))
    else {
        return;
    };
    let ids: HashSet<&str> = availability
        .map(|a| a.list("terms").iter().map(|t| t.s("id")).collect())
        .unwrap_or_default();
    for project in projects.as_list().unwrap_or(&[]) {
        let status = project.get("status").filter(|s| s.is_truthy());
        for rel in status.map_or(&[][..], |s| s.list("proposed_relationships")) {
            if !rel
                .get("type")
                .and_then(Value::as_str)
                .is_some_and(|t| ids.contains(t))
            {
                continue;
            }
            for cap in capabilities.as_list().unwrap_or(&[]) {
                let (Some(target), Some(pid)) = (rel.get("target"), project.get("id")) else {
                    continue;
                };
                if cap.get("owner") == Some(target) && cap.list("consumers").contains(pid) {
                    let (pid, target, rtype) = (pid.py_str(), target.py_str(), rel.s("type"));
                    out.push(Violation::new(
                        "ownership-contradiction",
                        format!("{pid}->{target}:{rtype}"),
                        format!("{PROJECTS}: {pid} declares '{rtype}' for {target} but {OWNERSHIP} lists it as a consumer of {}", cap.get("id").map_or("None".to_string(), Value::py_str)),
                    ));
                }
            }
        }
    }
}

pub fn validate(root: &Path, ontology_dir: &Path, today: NaiveDate) -> Result<Value> {
    let mut violations: Vec<Violation> = Vec::new();
    let loaded = check_ontology_files(ontology_dir, &mut violations)?;
    let mut warnings: Vec<Violation> = Vec::new();
    let mut summary = obj([
        ("concepts", 0usize.into()),
        ("vocabularies", 0usize.into()),
        ("terms", 0usize.into()),
        ("certification", obj([])),
        ("decisions", obj([])),
    ]);
    let mut issues: Vec<Value> = Vec::new();
    if let Some(loaded) = loaded {
        let Value::Dict(s) = &mut summary else {
            unreachable!()
        };
        s.insert("concepts".into(), loaded.concepts.len().into());
        s.insert("vocabularies".into(), loaded.vocabularies.len().into());
        s.insert(
            "terms".into(),
            loaded
                .vocabularies
                .iter()
                .map(|(_, v)| v.list("terms").len())
                .sum::<usize>()
                .into(),
        );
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
        s.insert(
            "certification".into(),
            check_certification(&loaded, &mut violations),
        );
        s.insert(
            "decisions".into(),
            check_mappings(
                root,
                &loaded.concepts,
                &loaded.vocabularies,
                &mut violations,
            )?,
        );
        check_extends_and_usage(root, &loaded.vocabularies, &mut violations);
        check_ownership_contradictions(
            root,
            loaded.vocabularies.get("capability-availability"),
            &mut violations,
        );
        let mut seen: HashSet<String> = HashSet::new();
        for issue in &loaded.issues {
            let key = format!("{}:{}", issue.s("rule"), issue.s("subject"));
            let id = issue.s("id");
            if id != key || !seen.insert(key.clone()) {
                violations.push(Violation::new(
                    "baseline-key",
                    id,
                    format!(
                        "known-issues entry '{id}' must be unique and equal rule:subject ('{key}')"
                    ),
                ));
            }
            if issue.s("rule") == "ontology-inconsistent" {
                violations.push(Violation::new("baseline-key", id, format!("known-issues entry '{id}': ontology-inconsistent cannot be baselined, fix relations.json")));
            }
        }
        issues = loaded.issues;
    }
    let own: Vec<&Value> = issues
        .iter()
        .filter(|i| !GRAPH_RULES.contains(&i.s("rule")))
        .collect();
    let result = apply_baseline(&violations, &own, today)?;
    let rules = result.rules();
    let ok = result.is_ok();
    let warning_rows = warnings
        .iter()
        .map(|w| {
            let (remedy, hint) = remedy_for(&w.rule);
            obj([
                ("rule", w.rule.as_str().into()),
                ("subject", w.subject.as_str().into()),
                ("message", w.message.as_str().into()),
                ("remedy", remedy.into()),
                ("hint", hint.into()),
            ])
        })
        .collect::<Vec<_>>();
    let mut map = OMap::new();
    map.insert("ok".into(), ok.into());
    map.insert("today".into(), today.to_string().into());
    map.insert("summary".into(), summary);
    map.insert("rules".into(), rules);
    result.put_into(&mut map);
    map.insert("warnings".into(), warning_rows.into());
    Ok(Value::Dict(map))
}

/// Shared by both text renderers: `[rule] message  (key)` plus the remedy line.
pub fn finding_lines(rows: &[Value]) -> Vec<String> {
    rows.iter()
        .map(|v| {
            format!(
                "  [{}] {}  ({})\n      remedy: {} - {}",
                v.s("rule"),
                v.s("message"),
                v.s("key"),
                v.s("remedy"),
                v.s("hint")
            )
        })
        .collect()
}

/// Shared baseline-entry sections (stale, expired, expiring).
pub fn baseline_entry_lines(result: &Value) -> Vec<String> {
    let mut lines = Vec::new();
    for (title, bucket) in [
        ("STALE baseline entries (no longer reproduce)", "stale"),
        ("EXPIRED baseline entries (review_by passed)", "expired"),
        ("warning: baseline entries expiring soon", "expiring"),
    ] {
        let rows = result.list(bucket);
        if !rows.is_empty() {
            lines.push(format!("{title}:"));
            lines.extend(rows.iter().map(|e| {
                format!(
                    "  {} owner={} review_by={}",
                    e.s("id"),
                    e.s("owner"),
                    e.s("review_by")
                )
            }));
        }
    }
    lines
}

pub fn rule_count_lines(result: &Value) -> Vec<String> {
    let mut lines: Vec<String> = result
        .get("rules")
        .and_then(Value::as_dict)
        .map(|rules| {
            let mut names: Vec<&String> = rules.iter().map(|(k, _)| k).collect();
            names.sort();
            names
                .into_iter()
                .map(|rule| {
                    let c = rules.get(rule);
                    let n = |k: &str| {
                        c.and_then(|c| c.get(k))
                            .map_or("0".to_string(), Value::py_str)
                    };
                    format!("  {rule}: new={} baselined={}", n("new"), n("baselined"))
                })
                .collect()
        })
        .unwrap_or_default();
    if lines.is_empty() {
        lines.push("  (none)".into());
    }
    lines
}

pub fn render_text(result: &Value) -> String {
    let s = result.get("summary").unwrap_or(&Value::Null);
    let n = |k: &str| s.get(k).map_or("0".to_string(), Value::py_str);
    let ok = matches!(result.get("ok"), Some(Value::Bool(true)));
    let dump = |k: &str| dumps(s.get(k).unwrap_or(&Value::Null), false);
    let mut lines = vec![
        format!(
            "ontology validation: {} (today {})",
            if ok { "PASS" } else { "FAIL" },
            result.s("today")
        ),
        format!(
            "concepts={} vocabularies={} terms={}",
            n("concepts"),
            n("vocabularies"),
            n("terms")
        ),
        format!("certification: {}", dump("certification")),
        format!("decisions: {}", dump("decisions")),
        "violations per rule:".to_string(),
    ];
    lines.extend(rule_count_lines(result));
    for (title, bucket) in [
        ("NEW violations", "new"),
        ("baselined violations", "baselined"),
    ] {
        let rows = result.list(bucket);
        if !rows.is_empty() {
            lines.push(format!("{title}:"));
            lines.extend(finding_lines(rows));
        }
    }
    let warnings = result.list("warnings");
    if !warnings.is_empty() {
        lines.push("warnings (do not fail):".to_string());
        lines.extend(warnings.iter().map(|w| {
            format!(
                "  [{}] {}\n      remedy: {} - {}",
                w.s("rule"),
                w.s("message"),
                w.s("remedy"),
                w.s("hint")
            )
        }));
    }
    lines.extend(baseline_entry_lines(result));
    lines.join("\n")
}
