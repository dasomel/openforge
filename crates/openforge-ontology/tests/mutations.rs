//! Mutation tests: break one thing in a temp copy of the registry or the ontology and expect exactly that finding.
//! Expected keys come from the requirements and the registry files, never from running the code under test.

mod support;

use std::fs;

use openforge_ontology::graph;
use serde_json::{Value as Json, json};
use support::*;

fn concept_edit(ws: &Workspace, f: impl FnOnce(&mut Json)) {
    ws.edit("ontology/concepts.json", |d| f(&mut d["concepts"][0]));
}

// --- registry values and references (AC-002, R4) ---------------------------------------

#[test]
fn capability_owner_and_consumer_must_be_projects() {
    let ws = Workspace::new();
    ws.edit("portfolio/capability-ownership.json", |d| {
        d["capabilities"][0]["owner"] = json!("ghost-owner");
        let consumers = d["capabilities"][0]["consumers"].as_array_mut().unwrap();
        consumers.push(json!("ghost-consumer"));
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [
            "dangling-project:portfolio-engineering-governance:ghost-consumer",
            "dangling-project:portfolio-engineering-governance:ghost-owner"
        ]
    );
}

#[test]
fn unknown_capability_standard_and_design_archetype() {
    let ws = Workspace::new();
    ws.edit("portfolio/projects.json", |d| {
        d["projects"][3]["status"]["capabilities"]["stream-iceberg"]["standard"] =
            json!("openforge/nonexistent");
    });
    let yml = ws.root.join("templates/portfolio.example.yml");
    let text = fs::read_to_string(&yml).unwrap();
    fs::write(
        &yml,
        text.replacen("archetype: Admin Console", "archetype: Bogus Archetype", 1),
    )
    .unwrap();
    let keys = new_keys(&ws.validate());
    assert!(keys.contains(
        &"unknown-term:beluga.stream-iceberg:standard=openforge/nonexistent".to_string()
    ));
    assert!(
        keys.iter()
            .any(|k| k.ends_with("design-archetype=Bogus Archetype")),
        "{keys:?}"
    );
}

#[test]
fn milestone_statuses_per_project_and_per_milestone() {
    // D5': design-adopted is valid per project (the registry's allowed_statuses stay untouched) but not for a milestone.
    let milestones: Json = serde_json::from_str(
        &fs::read_to_string(repo().join("portfolio/milestones.json")).unwrap(),
    )
    .unwrap();
    assert!(
        !milestones["allowed_statuses"]
            .as_array()
            .unwrap()
            .contains(&json!("design-adopted"))
    );
    assert_eq!(
        milestones["milestones"][1]["projects"]["narwhal"],
        "design-adopted"
    );
    let real =
        j(
            openforge_ontology::validate::validate(&repo(), &repo().join("ontology"), today())
                .unwrap(),
        );
    let all: Vec<String> = keys(&real, "new")
        .into_iter()
        .chain(keys(&real, "baselined"))
        .collect();
    assert!(all.iter().all(|k| !k.contains("milestone")), "{all:?}");

    let ws = Workspace::new();
    ws.edit("portfolio/milestones.json", |d| {
        d["milestones"][1]["projects"]["narwhal"] = json!("half-adopted")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [
            "unknown-term:agent-execution-security-rollout.narwhal:milestone-project-status=half-adopted"
        ]
    );
    let ws = Workspace::new();
    ws.edit("portfolio/milestones.json", |d| {
        d["milestones"][0]["status"] = json!("design-adopted")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        ["unknown-term:portfolio-adoption-m2:milestone-status=design-adopted"]
    );
}

#[test]
fn parity_reads_python_sets_and_the_status_schema() {
    // the python-set reader: dropping a member of VALID_ARCHETYPES in audit-portfolio.py is drift
    let ws = Workspace::new();
    let audit = ws.root.join("templates/scripts/audit-portfolio.py");
    let text = fs::read_to_string(&audit).unwrap();
    fs::write(&audit, text.replacen("    \"Admin Console\",\n", "", 1)).unwrap();
    assert_eq!(
        new_keys(&ws.validate()),
        ["vocab-parity:design-archetype:Admin Console:missing-from-registry"]
    );
    // a mapped path the reader cannot find is unresolved, not silently empty
    let ws = Workspace::new();
    let audit = ws.root.join("templates/scripts/audit-portfolio.py");
    let text = fs::read_to_string(&audit).unwrap();
    fs::write(
        &audit,
        text.replace("VALID_ARCHETYPES", "RENAMED_ARCHETYPES"),
    )
    .unwrap();
    let keys = new_keys(&ws.validate());
    assert!(
        keys.iter()
            .any(|k| k.starts_with("mapping-unresolved:DesignArchetype:")),
        "{keys:?}"
    );
    // the status.schema.json enum is mapped too
    let ws = Workspace::new();
    ws.edit("portfolio/status.schema.json", |d| {
        let status = &mut d["properties"]["development"]["properties"]["status"]["enum"];
        status.as_array_mut().unwrap().push(json!("paused"));
    });
    assert_eq!(
        new_keys(&ws.validate()),
        ["vocab-parity:project-status:paused:missing-from-ontology"]
    );
}

// --- malformed ontology: structured findings, never a crash -------------------------------

#[test]
fn dangling_and_duplicate_references_inside_the_ontology() {
    let ws = Workspace::new();
    let mut cid = String::new();
    concept_edit(&ws, |c| {
        cid = c["id"].as_str().unwrap().to_string();
        c["related"].as_array_mut().unwrap().push(json!("Ghost"));
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [format!("ontology-ref:{cid}.related:Ghost")]
    );

    let ws = Workspace::new();
    let mut tid = String::new();
    ws.edit("ontology/vocabularies/domain.json", |d| {
        tid = d["terms"][0]["id"].as_str().unwrap().to_string();
        let copy = d["terms"][0].clone();
        d["terms"].as_array_mut().unwrap().push(copy);
    });
    assert!(new_keys(&ws.validate()).contains(&format!("ontology-ref:domain.duplicate:{tid}")));

    let ws = Workspace::new();
    ws.edit("ontology/vocabularies/domain.json", |d| {
        tid = d["terms"][0]["id"].as_str().unwrap().to_string();
        let related = d["terms"][0]["related"].as_array_mut().unwrap();
        related.push(json!("ghost-term"));
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [format!("ontology-ref:domain.{tid}.related:ghost-term")]
    );
}

#[test]
fn required_fields_are_enforced_one_by_one() {
    for field in ["id", "definition", "mappings", "certification"] {
        let ws = Workspace::new();
        concept_edit(&ws, |c| {
            c.as_object_mut().unwrap().remove(field);
        });
        let result = ws.validate();
        let wanted = format!("missing required property '{field}'");
        let hit = result
            .list("new")
            .iter()
            .any(|v| v.s("message").contains(&wanted));
        assert!(hit, "{field}: {:?}", new_keys(&result));
    }
}

#[test]
fn bad_alignments_fail_and_a_good_one_passes() {
    let good = json!({"vocabulary": "doap", "term_iri": "http://usefulinc.com/ns/doap#Project", "match": "close", "note": "n"});
    let with = |k: &str, v: Json| {
        let mut a = good.clone();
        a[k] = v;
        a
    };
    let mut without_note = good.clone();
    without_note.as_object_mut().unwrap().remove("note");
    let bad = [
        ("match", with("match", json!("same"))),
        ("iri", with("term_iri", json!("not an iri"))),
        ("ftp", with("term_iri", json!("ftp://x.org/a"))),
        ("missing note", without_note),
        ("extra field", with("weight", json!(1))),
    ];
    let set = |ws: &Workspace, alignment: &Json| {
        ws.edit("ontology/concepts.json", |d| {
            let concept = d["concepts"]
                .as_array_mut()
                .unwrap()
                .iter_mut()
                .find(|c| c["id"] == "Project")
                .unwrap();
            concept["alignments"] = json!([alignment]);
        })
    };
    for (name, alignment) in bad {
        let ws = Workspace::new();
        set(&ws, &alignment);
        let result = ws.validate();
        assert!(!ok(&result), "{name}");
        let schema_on_alignments = result
            .list("new")
            .iter()
            .any(|v| v.s("rule") == "schema" && v.s("key").contains("alignments"));
        assert!(schema_on_alignments, "{name}: {:?}", new_keys(&result));
    }
    let ws = Workspace::new();
    set(&ws, &good);
    assert!(ok(&ws.validate()));
}

// --- graph: data axioms and impact paths ---------------------------------------------------

#[test]
fn transitive_pairs_and_cycles_are_one_finding_each() {
    // a transitive and asymmetric pair is an asymmetry finding, not also a 2-cycle
    let ws = Workspace::new();
    ws.set_edges(&[
        ("kairos", "beluga", "consumes", "medium"),
        ("beluga", "kairos", "consumes", "medium"),
    ]);
    assert_eq!(
        new_keys(&ws.graph()),
        ["axiom-asymmetry:consumes:beluga<->kairos"]
    );
    // without asymmetry the 2-cycle fires
    ws.relation("consumes", json!({"asymmetric": false}));
    assert_eq!(
        new_keys(&ws.graph()),
        ["axiom-transitive-cycle:consumes:beluga,kairos"]
    );
    // cycles do not cross types, and chains are not cycles
    let ws = Workspace::new();
    ws.set_edges(&[
        ("kairos", "beluga", "consumes", "medium"),
        ("beluga", "ldapium", "provides", "medium"),
        ("ldapium", "kairos", "consumes", "medium"),
        ("narwhal", "kairos", "consumes", "medium"),
        ("kairos", "openforge", "consumes", "medium"),
    ]);
    let result = ws.graph();
    assert!(ok(&result), "{:?}", new_keys(&result));
    assert!(new_keys(&result).is_empty());
}

#[test]
fn a_node_reached_two_ways_keeps_the_fewest_hops_at_the_best_strength() {
    let ws = Workspace::new();
    // siqoq directly through a non-transitive edge and through a transitive chain, then onward to beluga
    ws.set_edges(&[
        ("cka-lab", "siqoq", "standardizes", "high"),
        ("cka-lab", "kairos", "provides", "high"),
        ("kairos", "siqoq", "provides", "high"),
        ("siqoq", "beluga", "provides", "high"),
    ]);
    assert_eq!(
        ws.impact("cka-lab", "low"),
        [
            row("kairos", "high", 1, &["provides"]),
            row("siqoq", "high", 1, &["standardizes"]),
            row("beluga", "high", 3, &["provides", "provides", "provides"]),
        ]
    );
}

#[test]
fn min_impact_medium_drops_paths_through_a_low_edge() {
    let ws = Workspace::new();
    ws.set_edges(&[
        ("cka-lab", "kairos", "provides", "high"),
        ("kairos", "siqoq", "provides", "low"),
        ("cka-lab", "ldapium", "provides", "medium"),
        ("cka-lab", "beluga", "provides", "low"),
        ("ldapium", "beluga", "provides", "medium"),
    ]);
    let rows: Vec<_> = ws
        .impact("cka-lab", "medium")
        .into_iter()
        .map(|(p, s, h, _)| (p, s, h))
        .collect();
    let want = [
        ("kairos", "high", 1),
        ("ldapium", "medium", 1),
        ("beluga", "medium", 2),
    ];
    assert_eq!(
        rows,
        want.map(|(p, s, h)| (p.to_string(), s.to_string(), h))
    );
}

#[test]
fn findings_carry_their_remedy_in_json_and_text() {
    let ws = Workspace::new();
    ws.set_edges(&[("cka-lab", "cka-lab", "standardizes", "medium")]);
    let result = ws.graph();
    let rows: Vec<_> = result
        .list("new")
        .iter()
        .map(|v| (v.s("rule"), v.s("remedy")))
        .collect();
    assert_eq!(rows, [("axiom-self-loop", "fix-data")]);
    assert!(result.list("new").iter().all(|v| !v.s("hint").is_empty()));
    let report = graph::check(&ws.root, &ws.root.join("ontology"), today()).unwrap();
    assert!(graph::render_check(&report).contains("remedy: fix-data"));
}

#[test]
fn an_edge_with_an_invalid_impact_does_not_break_the_impact_query() {
    let ws = Workspace::new();
    ws.edit("portfolio/relationships.json", |d| {
        let edge = json!({"source": "openforge", "target": "narwhal", "type": "standardizes", "scope": "x"});
        d["relationships"].as_array_mut().unwrap().push(edge);
    });
    assert!(!ws.impact("openforge", "low").is_empty());
}

#[cfg(unix)]
#[test]
fn a_symlink_cannot_smuggle_a_source_out_of_the_root() {
    let ws = Workspace::new();
    let outside = std::env::temp_dir().join(format!("ontology-outside-{}", std::process::id()));
    fs::create_dir_all(&outside).unwrap();
    std::os::unix::fs::symlink(&outside, ws.root.join("escape")).unwrap();
    ws.edit("ontology/concepts.json", |d| {
        d["concepts"][0]["mappings"][0]["source"] = json!("escape/projects.json")
    });
    let found = new_keys(&ws.validate());
    fs::remove_dir_all(&outside).unwrap();
    assert_eq!(
        found,
        ["mapping-source-escape:Capability:escape/projects.json"]
    );
}
