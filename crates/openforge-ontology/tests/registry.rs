//! The real registry and ontology files: inventory, semantics of every relation type, schemas and the derived output.
//! Expected values are hand-derived from the requirements and the registry (see the comments).

mod support;

use std::collections::BTreeSet;
use std::fs;

use openforge_ontology::common::schema_definition_errors;
use openforge_ontology::graph;
use openforge_ontology::validate;
use serde_json::{Value as Json, json};
use support::*;

const ACTIVE: [&str; 5] = [
    "consumes",
    "provides",
    "reference-implementation",
    "shared-contract",
    "standardizes",
];

/// (vocabulary, term IRI, match)
type Alignment = (String, String, String);

fn read(rel: &str) -> Json {
    serde_json::from_str(&fs::read_to_string(repo().join(rel)).unwrap()).unwrap()
}

fn ids(items: &[Json]) -> BTreeSet<String> {
    items.iter().map(|r| r.s("id").to_string()).collect()
}

fn strings(items: &[&str]) -> BTreeSet<String> {
    items.iter().map(|s| s.to_string()).collect()
}

fn real_validate() -> Json {
    j(validate::validate(&repo(), &repo().join("ontology"), today()).unwrap())
}

fn real_graph() -> Json {
    j(graph::check(&repo(), &repo().join("ontology"), today()).unwrap())
}

// --- validator on the real registry --------------------------------------------------------

#[test]
fn real_registry_counts_per_rule_and_inventory() {
    let result = real_validate();
    assert_eq!(
        result["rules"],
        json!({
            "ownership-contradiction": {"new": 0, "baselined": 2},
            "vocabulary-leak": {"new": 0, "baselined": 3}
        })
    );
    assert_eq!(result["summary"]["concepts"], 20); // R2 initial concept list
    assert_eq!(
        read("ontology/vocabularies/domain.json")
            .list("terms")
            .len(),
        39
    ); // R3: all 39 current domains
    let text = validate::render_text(
        &validate::validate(&repo(), &repo().join("ontology"), today()).unwrap(),
    );
    assert!(
        text.contains("vocabulary-leak: new=0 baselined=3"),
        "{text}"
    );
    assert!(text.contains("ownership-contradiction: new=0 baselined=2"));
    assert!(!text.contains("ownership-edge-gap")); // graph entries are not stale for the validator
}

/// D10: only a maintainer certifies, in a reviewed pull request (`scripts/ontology/certify_terms.py`
/// does the typing). A proposed entry names nobody; a certified one names who and when.
fn assert_certification(cert: &Json, id: &str) {
    match cert["status"].as_str() {
        Some("proposed") => {
            assert!(cert["by"].is_null(), "{id}: proposed with `by`");
            assert!(cert["date"].is_null(), "{id}: proposed with `date`");
        }
        Some("certified") => {
            let by = cert["by"].as_str().unwrap_or_default();
            assert!(!by.trim().is_empty(), "{id}: certified without `by`");
            let date = cert["date"].as_str().unwrap_or_default();
            let digits = |r: std::ops::Range<usize>| date[r].bytes().all(|b| b.is_ascii_digit());
            assert!(
                date.len() == 10
                    && &date[4..5] == "-"
                    && &date[7..8] == "-"
                    && digits(0..4)
                    && digits(5..7)
                    && digits(8..10),
                "{id}: certified without a YYYY-MM-DD `date`"
            );
        }
        other => panic!("{id}: unexpected certification status {other:?}"),
    }
}

#[test]
fn certification_is_proposed_or_attributed() {
    let mut items: Vec<Json> = read("ontology/concepts.json").list("concepts").to_vec();
    items.extend(read("ontology/relations.json").list("relations").to_vec());
    for entry in fs::read_dir(repo().join("ontology/vocabularies"))
        .unwrap()
        .flatten()
    {
        let doc: Json = serde_json::from_str(&fs::read_to_string(entry.path()).unwrap()).unwrap();
        items.extend(doc.list("terms").to_vec());
    }
    for item in items {
        assert_certification(&item["certification"], item.s("id"));
    }
}

#[test]
fn schemas_use_only_supported_keywords_and_the_certification_enum_is_the_requirement() {
    for entry in fs::read_dir(repo().join("ontology/schemas"))
        .unwrap()
        .flatten()
    {
        let schema: Json =
            serde_json::from_str(&fs::read_to_string(entry.path()).unwrap()).unwrap();
        assert!(
            schema_definition_errors(&schema, "$").is_empty(),
            "{:?}",
            entry.path()
        );
    }
    for name in ["concepts.schema.json", "vocabulary.schema.json"] {
        let schema = read(&format!("ontology/schemas/{name}"));
        let mut enum_: Vec<&str> = schema["$defs"]["certification"]["properties"]["status"]["enum"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        enum_.sort_unstable();
        assert_eq!(enum_, ["certified", "deprecated", "proposed"], "{name}");
    }
}

#[test]
fn every_alignment_is_defensible_and_proposed() {
    let concepts = read("ontology/concepts.json");
    let found: Vec<(String, Vec<Alignment>)> = concepts
        .list("concepts")
        .iter()
        .filter(|c| c.get("alignments").is_some())
        .map(|c| {
            let rows = c.list("alignments").iter().map(|a| {
                (
                    a.s("vocabulary").into(),
                    a.s("term_iri").into(),
                    a.s("match").into(),
                )
            });
            (c.s("id").to_string(), rows.collect())
        })
        .collect();
    let t = |v: &str, iri: &str, m: &str| (v.to_string(), iri.to_string(), m.to_string());
    let prov = |m: &str| t("prov-o", "http://www.w3.org/ns/prov#Entity", m);
    let want = vec![
        ("Decision".to_string(), vec![prov("broader")]),
        ("LegacyEvidence".to_string(), vec![prov("broader")]),
        (
            "Maintainer".to_string(),
            vec![
                t("foaf", "http://xmlns.com/foaf/0.1/Agent", "broader"),
                t("prov-o", "http://www.w3.org/ns/prov#Agent", "broader"),
            ],
        ),
        (
            "Project".to_string(),
            vec![
                t("doap", "http://usefulinc.com/ns/doap#Project", "close"),
                t(
                    "schema.org",
                    "https://schema.org/SoftwareSourceCode",
                    "related",
                ),
            ],
        ),
        ("SecurityFinding".to_string(), vec![prov("broader")]),
        (
            "SecuritySignal".to_string(),
            vec![t("earl", "http://www.w3.org/ns/earl#TestResult", "close")],
        ),
        (
            "Standard".to_string(),
            vec![t("dcterms", "http://purl.org/dc/terms/Standard", "close")],
        ),
    ];
    let mut found = found;
    found.sort();
    assert_eq!(found, want);
}

// --- relation semantics (R6) ---------------------------------------------------------------

#[test]
fn relations_cover_every_type_with_the_required_semantics() {
    let relations = read("ontology/relations.json");
    let relations = relations.list("relations");
    let registry = read("portfolio/relationships.json");
    let registry: BTreeSet<String> = registry
        .list("relationship_types")
        .iter()
        .map(|t| t.as_str().unwrap().to_string())
        .collect();
    assert_eq!(ids(relations), registry);
    let active: Vec<Json> = relations
        .iter()
        .filter(|r| r["usage"] == "active")
        .cloned()
        .collect();
    assert_eq!(ids(&active), strings(&ACTIVE));
    let symmetric: Vec<Json> = relations
        .iter()
        .filter(|r| r["symmetric"] == true)
        .cloned()
        .collect();
    assert_eq!(ids(&symmetric), strings(&["shared-contract"]));
    for r in relations {
        let id = r.s("id");
        assert_certification(&r["certification"], id);
        assert!(
            !r.s("direction").is_empty() && !r.s("inverse").is_empty(),
            "{id}"
        );
        assert_eq!(
            (&r["source_concepts"], &r["target_concepts"]),
            (&json!(["Project"]), &json!(["Project"])),
            "{id}"
        );
    }
}

#[test]
fn current_relations_are_consistent_and_axioms_are_grounded() {
    let relations = read("ontology/relations.json");
    let relations = relations.list("relations");
    // every type is irreflexive; asymmetric where the reverse edge would contradict the meaning (D28)
    assert!(relations.iter().all(|r| r["irreflexive"] == true));
    let asymmetric: Vec<Json> = relations
        .iter()
        .filter(|r| r["asymmetric"] == true)
        .cloned()
        .collect();
    let want = [
        "consumes",
        "provides",
        "standardizes",
        "reference-implementation",
        "depends-on",
        "implements",
    ];
    assert_eq!(ids(&asymmetric), strings(&want));
    assert!(real_validate()["warnings"].as_array().unwrap().is_empty());
    // no self-loop, no A->B plus B->A, no cycle in the 23 edges, and no axiom entry in the baseline
    let graph = real_graph();
    assert!(ok(&graph));
    assert!(
        graph["rules"]
            .as_object()
            .unwrap()
            .keys()
            .all(|r| !r.starts_with("axiom-"))
    );
    let issues = read("ontology/known-issues.json");
    assert!(
        issues
            .list("issues")
            .iter()
            .all(|i| !i.s("rule").starts_with("axiom-"))
    );
}

/// id -> (inverse, impact reaches the target when the source changes, impact reaches the source when the target changes)
const ACTIVE_DIRECTIONS: [(&str, &str, bool, bool); 5] = [
    ("consumes", "provides", false, true), // a consumer is affected by its provider
    ("provides", "consumes", true, false),
    ("standardizes", "standardized-by", true, false),
    (
        "reference-implementation",
        "has-reference-implementation",
        true,
        false,
    ),
    ("shared-contract", "shared-contract", true, true),
];
const RESERVED_DIRECTIONS: [(&str, bool, bool); 4] = [
    ("depends-on", false, true),
    ("implements", false, true),
    ("security-impact", true, false),
    ("control-surface", false, true),
];

fn reached(ws: &Workspace, from: &str) -> Vec<String> {
    ws.impact(from, "low")
        .into_iter()
        .map(|(p, ..)| p)
        .collect()
}

fn assert_directions(ws: &Workspace, edge_type: &str, forward: bool, backward: bool) {
    ws.set_edges(&[("cka-lab", "kairos", edge_type, "medium")]);
    assert_eq!(
        reached(ws, "cka-lab"),
        if forward { vec!["kairos"] } else { vec![] },
        "{edge_type}"
    );
    assert_eq!(
        reached(ws, "kairos"),
        if backward { vec!["cka-lab"] } else { vec![] },
        "{edge_type}"
    );
}

#[test]
fn active_types_have_direction_and_inverse() {
    for (edge_type, inverse, forward, backward) in ACTIVE_DIRECTIONS {
        let ws = Workspace::new();
        assert_directions(&ws, edge_type, forward, backward);
        assert_eq!(
            ws.graph()["inverse_edges"],
            json!([{"source": "kairos", "target": "cka-lab", "type": inverse, "derived": true, "via": edge_type,
                    "premises": [format!("cka-lab->kairos:{edge_type}")], "impact": "medium"}]),
            "{edge_type}"
        );
    }
}

#[test]
fn reserved_types_have_direction() {
    let registry = read("portfolio/relationships.json");
    let all: BTreeSet<String> = registry
        .list("relationship_types")
        .iter()
        .map(|t| t.as_str().unwrap().to_string())
        .collect();
    let covered: BTreeSet<String> = RESERVED_DIRECTIONS
        .iter()
        .map(|d| d.0.to_string())
        .chain(ACTIVE.map(String::from))
        .collect();
    assert_eq!(covered, all);
    for (edge_type, forward, backward) in RESERVED_DIRECTIONS {
        assert_directions(&Workspace::new(), edge_type, forward, backward);
    }
}

// --- the real graph -------------------------------------------------------------------------

#[test]
fn real_graph_informational_sections_and_text() {
    let result = real_graph();
    let info = &result["informational"];
    assert_eq!(info["isolated_projects"], json!(["cka-lab", "kairos"]));
    assert_eq!(
        info["ownership_pairs_reported_by_ownership_contradiction"],
        json!(["kubemetal->beluga", "nfs-quota-agent->beluga"])
    );
    // edges whose project pair is not an owner->consumer pair in capability-ownership.json
    assert_eq!(
        info["edges_without_ownership"],
        json!([
            "clusterdeck->narwhal:consumes",
            "dasomel-github-io->openforge:consumes",
            "kube-ready-box->kubemetal:provides",
            "kubemetal->kube-ready-box:consumes",
            "narwhal->beluga:shared-contract",
            "openforge->dasomel-github-io:standardizes",
            "openforge->oss-agent-toolkit:standardizes",
            "oss-agent-toolkit->openforge:consumes"
        ])
    );
    assert_eq!(
        (&result["new"], &result["stale"], &result["expired"]),
        (&json!([]), &json!([]), &json!([]))
    );
    let report = graph::check(&repo(), &repo().join("ontology"), today()).unwrap();
    assert!(graph::render_check(&report).contains("ownership-edge-gap: new=0 baselined=4"));
}

#[test]
fn derived_edges_on_the_real_registry_are_all_explained() {
    // 7 consumes + 4 provides edges; 8 have their inverse asserted. The 17 derived edges all carry a premise and a via.
    let result = real_graph();
    let derived = result["inverse_edges"].as_array().unwrap();
    assert_eq!(derived.len(), 17);
    assert!(
        derived.iter().all(|e| e["derived"] == true
            && !e.list("premises").is_empty()
            && !e.s("via").is_empty())
    );
}

#[test]
fn impact_marks_derived_hops_and_text_names_the_path() {
    let at = |project: &str| {
        j(graph::impact(&repo(), &repo().join("ontology"), project, "low").unwrap())
    };
    let derived = |result: &Json, project: &str| -> Vec<bool> {
        let row = result
            .list("affected")
            .iter()
            .find(|r| r.s("project") == project)
            .unwrap();
        row.list("path")
            .iter()
            .map(|h| h["derived"].as_bool().unwrap())
            .collect()
    };
    // `clusterdeck consumes narwhal` is followed backwards and nothing asserts `narwhal provides clusterdeck`
    let narwhal = at("narwhal");
    assert_eq!(derived(&narwhal, "clusterdeck"), [true]);
    assert_eq!(derived(&narwhal, "openforge"), [false]); // reference-implementation runs in its stored direction
    // `kube-ready-box provides narwhal` is asserted, so reading `narwhal consumes kube-ready-box` backwards is not derived
    assert_eq!(derived(&at("kube-ready-box"), "narwhal"), [false]);
    let text = graph::render_impact(
        &graph::impact(&repo(), &repo().join("ontology"), "narwhal", "low").unwrap(),
    );
    assert!(
        text.contains("narwhal -[reference-implementation:high]-> openforge"),
        "{text}"
    );
    assert!(text.contains('*') && !text.contains("siqoq"));
}

#[test]
fn impact_json_is_deterministic_with_sorted_keys() {
    let render = || {
        let report = graph::impact(&repo(), &repo().join("ontology"), "narwhal", "low").unwrap();
        serde_json::to_string_pretty(&j(report)).unwrap()
    };
    assert_eq!(render(), render());
    let parsed: Json = serde_json::from_str(&render()).unwrap();
    let top: Vec<&String> = parsed.as_object().unwrap().keys().collect();
    assert_eq!(top, ["affected", "min_impact", "project"]);
}
