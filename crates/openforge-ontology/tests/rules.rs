//! One test per rule, plus the hand-derived impact sets (RR5). Expected values come from the requirements and the
//! registry files (see the derivations), never from running the code under test.

use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

use chrono::NaiveDate;
use openforge_ontology::common::REMEDIES;
use openforge_ontology::graph;
use openforge_ontology::validate;
use openforge_ontology::value::Value;
use serde_json::{Value as Json, json};

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

fn today() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 12, 4).unwrap()
}

/// Temp copy of the ontology plus the registry data it reads (layout of the repository root).
struct Workspace {
    root: PathBuf,
}

impl Workspace {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let root = std::env::temp_dir().join(format!(
            "ontology-rs-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::SeqCst)
        ));
        for rel in [
            "ontology",
            "portfolio",
            "docs/adr",
            "templates/portfolio.example.yml",
            "templates/scripts/audit-portfolio.py",
        ] {
            copy(&repo().join(rel), &root.join(rel));
        }
        Workspace { root }
    }

    fn edit(&self, rel: &str, f: impl FnOnce(&mut Json)) {
        let path = self.root.join(rel);
        let mut doc: Json = serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
        f(&mut doc);
        fs::write(path, serde_json::to_string_pretty(&doc).unwrap()).unwrap();
    }

    fn relation(&self, id: &str, fields: Json) {
        self.edit("ontology/relations.json", |d| {
            let rel = d["relations"]
                .as_array_mut()
                .unwrap()
                .iter_mut()
                .find(|r| r["id"] == id)
                .unwrap();
            for (k, v) in fields.as_object().unwrap() {
                rel[k] = v.clone();
            }
        });
    }

    /// Replace the edges; the ownership pairs and baseline go too, so `ownership-edge-gap` does not drown the finding.
    fn set_edges(&self, edges: &[(&str, &str, &str, &str)]) {
        let rows: Vec<Json> = edges.iter().map(|(s, t, ty, i)| json!({"source": s, "target": t, "type": ty, "impact": i, "scope": "test"})).collect();
        self.edit("portfolio/relationships.json", |d| {
            d["relationships"] = Json::Array(rows)
        });
        self.edit("portfolio/capability-ownership.json", |d| {
            d["capabilities"] = json!([])
        });
        self.edit("ontology/known-issues.json", |d| d["issues"] = json!([]));
    }

    fn validate(&self) -> Value {
        validate::validate(&self.root, &self.root.join("ontology"), today()).unwrap()
    }

    fn graph(&self) -> Value {
        graph::check(&self.root, &self.root.join("ontology"), today()).unwrap()
    }

    fn impact(&self, project: &str, min: &str) -> Vec<(String, String, usize, Vec<String>)> {
        impact_rows(&graph::impact(&self.root, &self.root.join("ontology"), project, min).unwrap())
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn copy(from: &Path, to: &Path) {
    if from.is_dir() {
        fs::create_dir_all(to).unwrap();
        for entry in fs::read_dir(from).unwrap().flatten() {
            copy(&entry.path(), &to.join(entry.file_name()));
        }
    } else {
        fs::create_dir_all(to.parent().unwrap()).unwrap();
        fs::copy(from, to).unwrap();
    }
}

fn keys(result: &Value, bucket: &str) -> Vec<String> {
    let mut keys: Vec<String> = result
        .list(bucket)
        .iter()
        .map(|r| r.s("key").to_string())
        .collect();
    keys.sort();
    keys
}

fn new_keys(result: &Value) -> Vec<String> {
    keys(result, "new")
}

fn ok(result: &Value) -> bool {
    matches!(result.get("ok"), Some(Value::Bool(true)))
}

fn impact_rows(result: &Value) -> Vec<(String, String, usize, Vec<String>)> {
    result
        .list("affected")
        .iter()
        .map(|r| {
            let hops = match r.get("hops") {
                Some(Value::Int(n)) => *n as usize,
                _ => panic!("hops"),
            };
            (
                r.s("project").to_string(),
                r.s("strength").to_string(),
                hops,
                r.list("path")
                    .iter()
                    .map(|h| h.s("type").to_string())
                    .collect(),
            )
        })
        .collect()
}

fn row(
    project: &str,
    strength: &str,
    hops: usize,
    types: &[&str],
) -> (String, String, usize, Vec<String>) {
    (
        project.into(),
        strength.into(),
        hops,
        types.iter().map(|t| t.to_string()).collect(),
    )
}

// Hand-derived from portfolio/projects.json (beluga status.proposed_relationships) and
// portfolio/capability-ownership.json (beluga is a consumer of kubemetal's and nfs-quota-agent's capabilities).
const BASELINE_KEYS: [&str; 5] = [
    "ownership-contradiction:beluga->kubemetal:unavailable",
    "ownership-contradiction:beluga->nfs-quota-agent:not-applicable",
    "vocabulary-leak:beluga->kubemetal:unavailable",
    "vocabulary-leak:beluga->narwhal:peer",
    "vocabulary-leak:beluga->nfs-quota-agent:not-applicable",
];
const GAP_KEYS: [&str; 4] = [
    "ownership-edge-gap:kube-ready-box->beluga",
    "ownership-edge-gap:kubemetal->siqoq",
    "ownership-edge-gap:ldapium->beluga",
    "ownership-edge-gap:narwhal->kubemetal",
];

// --- the real registry ---------------------------------------------------------------

#[test]
fn real_registry_validates_with_the_exact_baseline() {
    let result = validate::validate(&repo(), &repo().join("ontology"), today()).unwrap();
    assert!(ok(&result));
    assert_eq!(keys(&result, "baselined"), BASELINE_KEYS);
    assert!(result.list("new").is_empty());
}

#[test]
fn real_graph_passes_with_the_exact_gap_baseline() {
    // 18 owner->consumer pairs; four have no dependency-implying edge (see tests/test_ontology_graph.py for the derivation).
    let result = graph::check(&repo(), &repo().join("ontology"), today()).unwrap();
    assert!(ok(&result));
    assert_eq!(keys(&result, "baselined"), GAP_KEYS);
    let summary = result.get("summary").unwrap();
    assert_eq!(
        (summary.get("ownership_pairs"), summary.get("edges")),
        (Some(&Value::Int(18)), Some(&Value::Int(23)))
    );
    assert_eq!(
        (
            summary.get("derived_suppressed"),
            summary.get("inverse_edges")
        ),
        (Some(&Value::Int(8)), Some(&Value::Int(15)))
    );
}

// --- impact (hand-derived, D16/D20-D22) -----------------------------------------------

#[test]
fn impact_of_narwhal_reaches_four_projects_in_one_hop() {
    // reference-implementation -> openforge (high); shared-contract -> kubemetal, beluga (medium); clusterdeck consumes narwhal (low,
    // derived). Non-transitive edges end the path, so openforge's own adopters are not reached.
    let result = graph::impact(&repo(), &repo().join("ontology"), "narwhal", "low").unwrap();
    assert_eq!(
        impact_rows(&result),
        [
            row("openforge", "high", 1, &["reference-implementation"]),
            row("beluga", "medium", 1, &["shared-contract"]),
            row("kubemetal", "medium", 1, &["shared-contract"]),
            row("clusterdeck", "low", 1, &["consumes"]),
        ]
    );
    let clusterdeck = result
        .list("affected")
        .iter()
        .find(|r| r.s("project") == "clusterdeck")
        .unwrap();
    assert_eq!(
        clusterdeck.list("path")[0].get("derived"),
        Some(&Value::Bool(true))
    );
}

#[test]
fn impact_of_kubemetal_is_narwhal_only() {
    // Only `narwhal shared-contract kubemetal` (medium, both ways) leaves kubemetal; narwhal is a non-transitive end.
    let result = graph::impact(&repo(), &repo().join("ontology"), "kubemetal", "low").unwrap();
    assert_eq!(
        impact_rows(&result),
        [row("narwhal", "medium", 1, &["shared-contract"])]
    );
}

#[test]
fn min_impact_filters_narwhal_paths() {
    let rows = |min| {
        impact_rows(&graph::impact(&repo(), &repo().join("ontology"), "narwhal", min).unwrap())
    };
    assert_eq!(rows("medium").len(), 3);
    assert_eq!(
        rows("high"),
        [row("openforge", "high", 1, &["reference-implementation"])]
    );
}

#[test]
fn impact_rejects_unknown_projects_and_inconsistent_ontologies() {
    let err = graph::impact(&repo(), &repo().join("ontology"), "ghost", "low").unwrap_err();
    assert!(err.downcast_ref::<graph::Unusable>().is_some());
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"asymmetric": true}));
    let err = graph::impact(&ws.root, &ws.root.join("ontology"), "narwhal", "low").unwrap_err();
    assert!(err.to_string().starts_with("ontology-inconsistent:"));
}

#[test]
fn impact_path_rules_follow_d21_and_d22() {
    let ws = Workspace::new();
    // A non-transitive edge cannot be followed by another hop.
    ws.set_edges(&[
        ("cka-lab", "kairos", "standardizes", "high"),
        ("kairos", "siqoq", "provides", "high"),
    ]);
    assert_eq!(
        ws.impact("cka-lab", "low"),
        [row("kairos", "high", 1, &["standardizes"])]
    );
    // As the last hop it is allowed.
    ws.set_edges(&[
        ("cka-lab", "kairos", "provides", "high"),
        ("kairos", "siqoq", "standardizes", "high"),
        ("siqoq", "beluga", "provides", "high"),
    ]);
    assert_eq!(
        ws.impact("cka-lab", "low"),
        [
            row("kairos", "high", 1, &["provides"]),
            row("siqoq", "high", 2, &["provides", "standardizes"])
        ]
    );
    // Strength is the weakest edge; D22 prefers the stronger path over the shorter one.
    ws.set_edges(&[
        ("cka-lab", "kairos", "provides", "high"),
        ("kairos", "siqoq", "provides", "low"),
        ("cka-lab", "ldapium", "provides", "medium"),
        ("cka-lab", "beluga", "provides", "low"),
        ("ldapium", "beluga", "provides", "medium"),
    ]);
    assert_eq!(
        ws.impact("cka-lab", "low"),
        [
            row("kairos", "high", 1, &["provides"]),
            row("ldapium", "medium", 1, &["provides"]),
            row("beluga", "medium", 2, &["provides", "provides"]),
            row("siqoq", "low", 2, &["provides", "provides"]),
        ]
    );
    assert_eq!(
        ws.impact("cka-lab", "high"),
        [row("kairos", "high", 1, &["provides"])]
    );
}

/// (name, edit that breaks the workspace, the violation key it must produce)
type SchemaCase = (&'static str, Box<dyn Fn(&Workspace)>, &'static str);

// --- validator rules -------------------------------------------------------------------

#[test]
fn schema_rule_reports_keywords_types_required_enum_pattern_date_and_extra_properties() {
    let cases: Vec<SchemaCase> = vec![
        (
            "unsupported keyword",
            Box::new(|ws| {
                ws.edit("ontology/schemas/concepts.schema.json", |d| {
                    d["minimum"] = json!(1)
                })
            }),
            "schema:schemas/concepts.schema.json:$.minimum",
        ),
        (
            "object additionalProperties",
            Box::new(|ws| {
                ws.edit("ontology/schemas/concepts.schema.json", |d| {
                    d["additionalProperties"] = json!({"type": "string"})
                })
            }),
            "schema:schemas/concepts.schema.json:$.additionalProperties",
        ),
        (
            "unknown type",
            Box::new(|ws| {
                ws.edit("ontology/schemas/concepts.schema.json", |d| {
                    d["properties"]["version"]["type"] = json!("integer")
                })
            }),
            "schema:schemas/concepts.schema.json:$.properties.version.type",
        ),
        (
            "missing required",
            Box::new(|ws| {
                ws.edit("ontology/concepts.json", |d| {
                    d["concepts"][0]
                        .as_object_mut()
                        .unwrap()
                        .remove("definition");
                })
            }),
            "schema:concepts.json:$.concepts[0]",
        ),
        (
            "enum",
            Box::new(|ws| {
                ws.edit("ontology/concepts.json", |d| {
                    d["concepts"][0]["certification"]["status"] = json!("approved")
                })
            }),
            "schema:concepts.json:$.concepts[0].certification.status",
        ),
        (
            "pattern",
            Box::new(|ws| {
                ws.edit("ontology/vocabularies/domain.json", |d| {
                    d["concept"] = json!("not a concept")
                })
            }),
            "schema:vocabularies/domain.json:$.concept",
        ),
        (
            "date",
            Box::new(|ws| {
                ws.edit("ontology/known-issues.json", |d| {
                    d["issues"][0]["review_by"] = json!("2027-13-40")
                })
            }),
            "schema:known-issues.json:$.issues[0].review_by",
        ),
        (
            "extra property",
            Box::new(|ws| {
                ws.edit("ontology/known-issues.json", |d| {
                    d["issues"][0]["extra"] = json!(1)
                })
            }),
            "schema:known-issues.json:$.issues[0]",
        ),
        (
            "const",
            Box::new(|ws| ws.edit("ontology/concepts.json", |d| d["version"] = json!("v0"))),
            "schema:concepts.json:$.version",
        ),
        (
            "type",
            Box::new(|ws| {
                ws.edit("ontology/concepts.json", |d| {
                    d["concepts"][0]["synonyms"] = json!("x")
                })
            }),
            "schema:concepts.json:$.concepts[0].synonyms",
        ),
        (
            "unreadable",
            Box::new(|ws| fs::remove_file(ws.root.join("ontology/known-issues.json")).unwrap()),
            "schema:known-issues.json",
        ),
    ];
    for (name, build, expected) in cases {
        let ws = Workspace::new();
        build(&ws);
        let result = ws.validate();
        assert!(!ok(&result), "{name}");
        assert!(
            new_keys(&result).iter().any(|k| k == expected),
            "{name}: {:?}",
            new_keys(&result)
        );
    }
}

#[test]
fn ontology_ref_and_vocab_extends_and_unmapped_source() {
    let ws = Workspace::new();
    ws.edit("ontology/concepts.json", |d| {
        d["concepts"][0]["mappings"][0]["vocabulary"] = json!("ghost-vocab")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        ["ontology-ref:Capability.mapping:ghost-vocab"]
    );
    let ws = Workspace::new();
    ws.edit("ontology/vocabularies/domain.json", |d| {
        d["extends"] = json!("ghost-vocab")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        ["ontology-ref:domain.extends:ghost-vocab"]
    );
    let ws = Workspace::new();
    ws.edit("ontology/vocabularies/domain.json", |d| {
        d["extends"] = json!("milestone-status")
    });
    assert!(
        new_keys(&ws.validate())
            .iter()
            .all(|k| k.starts_with("vocab-extends:domain:"))
    );
    let ws = Workspace::new();
    ws.edit("ontology/concepts.json", |d| {
        for c in d["concepts"].as_array_mut().unwrap() {
            c["mappings"]
                .as_array_mut()
                .unwrap()
                .retain(|m| m["source"] != "docs/adr");
        }
    });
    assert!(
        new_keys(&ws.validate()).contains(&"ontology-ref:unmapped-source:docs/adr".to_string())
    );
}

#[test]
fn mapping_rules_escape_missing_and_unresolved() {
    for source in ["../outside.json", "/etc/hosts"] {
        let ws = Workspace::new();
        ws.edit("ontology/concepts.json", |d| {
            d["concepts"][0]["mappings"][0]["source"] = json!(source)
        });
        assert_eq!(
            new_keys(&ws.validate()),
            [format!("mapping-source-escape:Capability:{source}")]
        );
    }
    let ws = Workspace::new();
    fs::remove_file(ws.root.join("templates/portfolio.example.yml")).unwrap();
    assert!(new_keys(&ws.validate()).contains(
        &"mapping-source-missing:DesignArchetype:templates/portfolio.example.yml".to_string()
    ));
    let ws = Workspace::new();
    ws.edit("ontology/concepts.json", |d| {
        d["concepts"][0]["mappings"][0]["path"] = json!("$.nothing[*].here")
    });
    assert!(
        new_keys(&ws.validate())
            .iter()
            .any(|k| k.starts_with("mapping-unresolved:Capability:"))
    );
}

#[test]
fn unknown_term_dangling_project_and_vocabulary_leak() {
    let ws = Workspace::new();
    ws.edit("portfolio/projects.json", |d| {
        d["projects"][0]["domains"]
            .as_array_mut()
            .unwrap()
            .push(json!("unknown-domain"))
    });
    let result = ws.validate();
    assert_eq!(
        new_keys(&result),
        ["unknown-term:openforge:domain=unknown-domain"]
    );
    assert!(
        result.list("new")[0]
            .s("message")
            .starts_with("portfolio/projects.json:$.projects[0].domains[5]: 'unknown-domain'")
    );
    let ws = Workspace::new();
    ws.edit("portfolio/relationships.json", |d| {
        d["relationships"].as_array_mut().unwrap().push(json!({"source": "openforge", "target": "ghost", "type": "bogus-type", "impact": "low", "scope": "x"}))
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [
            "dangling-project:openforge->ghost:ghost",
            "unknown-term:openforge->ghost:relationship-type=bogus-type"
        ]
    );
    // Without the baseline, exactly the five known keys are new: the leaks are vocabulary-leak, not unknown-term (D6).
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| d["issues"] = json!([]));
    assert_eq!(new_keys(&ws.validate()), BASELINE_KEYS);
}

#[test]
fn vocab_parity_and_usage_mismatch_and_relations_parity() {
    let ws = Workspace::new();
    ws.edit("portfolio/relationships.json", |d| {
        d["relationship_types"]
            .as_array_mut()
            .unwrap()
            .push(json!("new-type"))
    });
    ws.edit("portfolio/milestones.json", |d| {
        d["allowed_statuses"]
            .as_array_mut()
            .unwrap()
            .retain(|s| s != "blocked")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [
            "vocab-parity:milestone-status:blocked:missing-from-registry",
            "vocab-parity:relationship-type:new-type:missing-from-ontology"
        ]
    );
    // consumes is used by edges; implements is not.
    let ws = Workspace::new();
    ws.edit("ontology/vocabularies/relationship-type.json", |d| {
        for t in d["terms"].as_array_mut().unwrap() {
            if t["id"] == "consumes" {
                t["usage"] = json!("reserved");
            }
            if t["id"] == "implements" {
                t["usage"] = json!("active");
            }
        }
    });
    assert_eq!(
        new_keys(&ws.validate()),
        [
            "relations-parity:consumes:usage",
            "relations-parity:implements:usage",
            "usage-mismatch:relationship-type:consumes",
            "usage-mismatch:relationship-type:implements"
        ]
    );
    let ws = Workspace::new();
    ws.edit("ontology/relations.json", |d| {
        d["relations"]
            .as_array_mut()
            .unwrap()
            .retain(|r| r["id"] != "provides")
    });
    assert_eq!(
        new_keys(&ws.validate()),
        ["relations-parity:provides:missing-from-relations"]
    );
    let ws = Workspace::new();
    ws.edit("ontology/relations.json", |d| {
        let mut extra = d["relations"][0].clone();
        extra["id"] = json!("bogus");
        d["relations"].as_array_mut().unwrap().push(extra);
    });
    // the copied definition names an inverse that does not name it back, so ontology-inconsistent fires as well
    assert!(
        new_keys(&ws.validate())
            .contains(&"relations-parity:bogus:missing-from-vocabulary".to_string())
    );
}

#[test]
fn decision_unresolved_ignores_korean_twins_and_trusts_downstream() {
    let ws = Workspace::new();
    let adr = ws.root.join("docs/adr");
    fs::write(adr.join("0099-only-korean-ko.md"), "x").unwrap();
    fs::write(adr.join("0098-has-english.md"), "x").unwrap();
    fs::write(adr.join("0098-has-english-ko.md"), "x").unwrap();
    ws.edit("portfolio/relationships.json", |d| {
        let standards = d["standards"].as_array_mut().unwrap();
        standards.push(
            json!({"id": "adr-0099-only-korean", "source": "openforge", "affected_projects": []}),
        );
        standards.push(
            json!({"id": "adr-0098-has-english", "source": "openforge", "affected_projects": []}),
        );
        standards
            .push(json!({"id": "adr-0001-anything", "source": "narwhal", "affected_projects": []}));
    });
    let result = ws.validate();
    assert_eq!(
        new_keys(&result),
        ["decision-unresolved:openforge:ADR-0099"]
    );
    let decisions = result.get("summary").unwrap().get("decisions").unwrap();
    assert_eq!(decisions.get("openforge_adrs"), Some(&Value::Int(16))); // 15 existing English ADRs + 0098
    assert_eq!(decisions.get("unverified_external"), Some(&Value::Int(1)));
}

#[test]
fn certification_needs_attribution_when_certified() {
    let ws = Workspace::new();
    ws.edit("ontology/concepts.json", |d| {
        d["concepts"][0]["certification"]["status"] = json!("certified")
    });
    assert_eq!(new_keys(&ws.validate()).len(), 1);
    assert!(new_keys(&ws.validate())[0].starts_with("certification:concepts:"));
    ws.edit("ontology/concepts.json", |d| {
        d["concepts"][0]["certification"]["by"] = json!("dasomel");
        d["concepts"][0]["certification"]["date"] = json!("2026-12-04");
    });
    let result = ws.validate();
    assert!(ok(&result));
    assert_eq!(
        result
            .get("summary")
            .unwrap()
            .get("certification")
            .unwrap()
            .get("concepts")
            .unwrap()
            .get("certified"),
        Some(&Value::Int(1))
    );
}

#[test]
fn baseline_key_stale_expired_and_expiring() {
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| {
        d["issues"][0]["id"] = json!("made-up-id")
    });
    assert!(new_keys(&ws.validate()).contains(&"baseline-key:made-up-id".to_string()));
    // stale: an entry that no longer reproduces fails and is not reported as expired
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| {
        d["issues"].as_array_mut().unwrap().push(json!({"id": "unknown-term:ghost:domain=zzz", "rule": "unknown-term", "subject": "ghost:domain=zzz", "owner": "dasomel", "reason": "t", "review_by": "2027-03-04"}))
    });
    let result = ws.validate();
    assert!(!ok(&result));
    assert_eq!(
        (keys(&result, "stale"), result.list("expired").len()),
        (vec!["unknown-term:ghost:domain=zzz".to_string()], 0)
    );
    // expired while it still reproduces
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| {
        let issue = d["issues"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|i| i["id"] == BASELINE_KEYS[0])
            .unwrap();
        issue["review_by"] = json!("2026-12-01");
    });
    let result = ws.validate();
    assert_eq!(
        (ok(&result), keys(&result, "expired")),
        (false, vec![BASELINE_KEYS[0].to_string()])
    );
    // today is injectable: 14 days before review_by warns, 15 does not, the day itself is valid, the day after expires (5 entries)
    let at = |d: u32, m: u32, y: i32| {
        validate::validate(
            &repo(),
            &repo().join("ontology"),
            NaiveDate::from_ymd_opt(y, m, d).unwrap(),
        )
        .unwrap()
    };
    assert_eq!(
        (ok(&at(18, 2, 2027)), at(18, 2, 2027).list("expiring").len()),
        (true, 5)
    );
    assert_eq!(at(17, 2, 2027).list("expiring").len(), 0);
    assert_eq!(
        (ok(&at(4, 3, 2027)), at(4, 3, 2027).list("expired").len()),
        (true, 0)
    );
    assert_eq!(
        (ok(&at(5, 3, 2027)), at(5, 3, 2027).list("expired").len()),
        (false, 5)
    );
}

#[test]
fn ownership_contradiction_comes_from_the_registry() {
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| d["issues"] = json!([]));
    let keys = new_keys(&ws.validate());
    assert!(keys.contains(&"ownership-contradiction:beluga->kubemetal:unavailable".to_string()));
    assert!(
        keys.contains(
            &"ownership-contradiction:beluga->nfs-quota-agent:not-applicable".to_string()
        )
    );
}

// --- relation axioms (A1, D24) ------------------------------------------------------------

#[test]
fn ontology_inconsistent_definitions_and_the_self_inverse_warning() {
    let cases = [
        (
            "shared-contract",
            json!({"asymmetric": true}),
            "symmetric+asymmetric",
        ),
        (
            "consumes",
            json!({"symmetric": true, "propagates_impact": "reverse", "inverse": "consumes"}),
            "symmetric-impact",
        ),
        (
            "consumes",
            json!({"inverse": "standardizes"}),
            "inverse-not-mutual",
        ),
        (
            "shared-contract",
            json!({"symmetric": false, "asymmetric": true}),
            "self-inverse+asymmetric",
        ),
        (
            "shared-contract",
            json!({"inverse": "consumes"}),
            "symmetric-inverse",
        ),
    ];
    for (rid, fields, what) in cases {
        let ws = Workspace::new();
        ws.relation(rid, fields);
        let result = ws.validate();
        assert!(!ok(&result), "{what}");
        assert!(
            new_keys(&result).contains(&format!("ontology-inconsistent:{rid}:{what}")),
            "{what}: {:?}",
            new_keys(&result)
        );
    }
    // symmetric + asymmetric + self-inverse is reported once, not three times
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"asymmetric": true}));
    let mine: Vec<_> = new_keys(&ws.validate())
        .into_iter()
        .filter(|k| k.starts_with("ontology-inconsistent:shared-contract:"))
        .collect();
    assert_eq!(
        mine,
        ["ontology-inconsistent:shared-contract:symmetric+asymmetric"]
    );
    // self-inverse without symmetric is a warning, not a failure
    let ws = Workspace::new();
    ws.relation(
        "standardizes",
        json!({"inverse": "standardizes", "asymmetric": false}),
    );
    let result = ws.validate();
    assert!(ok(&result));
    let warning = &result.list("warnings")[0];
    assert_eq!(
        (warning.s("rule"), warning.s("subject"), warning.s("remedy")),
        ("self-inverse-not-symmetric", "standardizes", "fix-ontology")
    );
}

#[test]
fn ontology_inconsistent_cannot_be_baselined_and_stops_the_graph() {
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"asymmetric": true}));
    ws.edit("ontology/known-issues.json", |d| {
        d["issues"].as_array_mut().unwrap().push(json!({"id": "ontology-inconsistent:shared-contract:symmetric+asymmetric", "rule": "ontology-inconsistent",
            "subject": "shared-contract:symmetric+asymmetric", "owner": "dasomel", "reason": "t", "review_by": "2027-03-04"}))
    });
    assert!(new_keys(&ws.validate()).contains(
        &"baseline-key:ontology-inconsistent:shared-contract:symmetric+asymmetric".to_string()
    ));
    ws.set_edges(&[("cka-lab", "cka-lab", "consumes", "medium")]);
    let graph = ws.graph();
    assert_eq!(graph.s("stopped"), "ontology-inconsistent");
    assert!(!ok(&graph));
    assert!(!new_keys(&graph).iter().any(|k| k.starts_with("axiom-")));
}

// --- graph rules --------------------------------------------------------------------------------

#[test]
fn edge_rules_type_endpoint_concept_and_impact() {
    let add = |ws: &Workspace, edge: Json| {
        ws.edit("portfolio/relationships.json", |d| {
            d["relationships"].as_array_mut().unwrap().push(edge)
        })
    };
    let base = json!({"source": "openforge", "target": "narwhal", "type": "standardizes", "impact": "low", "scope": "x"});
    let with = |k: &str, v: Json| {
        let mut e = base.clone();
        e[k] = v;
        e
    };
    let ws = Workspace::new();
    add(&ws, with("type", json!("bogus")));
    assert_eq!(
        new_keys(&ws.graph()),
        ["edge-type-undefined:openforge->narwhal:bogus"]
    );
    let ws = Workspace::new();
    add(&ws, with("target", json!("ghost")));
    assert_eq!(
        new_keys(&ws.graph()),
        ["edge-endpoint-unknown:openforge->ghost:standardizes:ghost"]
    );
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"source_concepts": ["Standard"]}));
    assert_eq!(
        new_keys(&ws.graph()),
        [
            "edge-endpoint-concept:narwhal->beluga:shared-contract:source",
            "edge-endpoint-concept:narwhal->kubemetal:shared-contract:source"
        ]
    );
    for impact in [None, Some(json!("critical"))] {
        let ws = Workspace::new();
        let mut edge = base.clone();
        match impact {
            Some(v) => edge["impact"] = v,
            None => {
                edge.as_object_mut().unwrap().remove("impact");
            }
        }
        add(&ws, edge);
        let graph = ws.graph();
        assert!(
            new_keys(&graph)
                .contains(&"edge-impact-invalid:openforge-standardizes->narwhal".to_string())
        );
        // an edge with an invalid impact is not derived from
        assert!(
            graph
                .list("inverse_edges")
                .iter()
                .all(|e| ["high", "medium", "low"].contains(&e.s("impact")))
        );
    }
}

#[test]
fn invalid_relations_file_is_unusable_input() {
    let ws = Workspace::new();
    ws.edit("ontology/relations.json", |d| {
        d["relations"][0]["propagates_impact"] = json!("sideways")
    });
    let err = graph::check(&ws.root, &ws.root.join("ontology"), today()).unwrap_err();
    assert!(err.downcast_ref::<graph::Unusable>().is_some());
}

#[test]
fn ownership_edge_gap_baseline_stale_and_closing_edge() {
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| d["issues"] = json!([]));
    let result = ws.graph();
    assert_eq!(new_keys(&result), GAP_KEYS);
    let message = |key: &str| {
        result
            .list("new")
            .iter()
            .find(|r| r.s("key") == key)
            .unwrap()
            .s("message")
            .to_string()
    };
    assert!(message("ownership-edge-gap:narwhal->kubemetal").contains("only shared-contract"));
    assert!(message("ownership-edge-gap:kubemetal->siqoq").contains("no edge of any type"));
    // a dependency edge closes the gap and makes its baseline entry stale
    let ws = Workspace::new();
    ws.edit("portfolio/relationships.json", |d| {
        d["relationships"].as_array_mut().unwrap().push(json!({"source": "siqoq", "target": "kubemetal", "type": "consumes", "impact": "low", "scope": "x"}))
    });
    let result = ws.graph();
    assert_eq!(
        keys(&result, "stale"),
        ["ownership-edge-gap:kubemetal->siqoq"]
    );
    // shared-contract alone does not close a gap
    let ws = Workspace::new();
    ws.edit("portfolio/relationships.json", |d| {
        d["relationships"].as_array_mut().unwrap().push(json!({"source": "kubemetal", "target": "siqoq", "type": "shared-contract", "impact": "low", "scope": "x"}))
    });
    let result = ws.graph();
    assert!(ok(&result));
    assert_eq!(keys(&result, "baselined"), GAP_KEYS);
}

#[test]
fn graph_baseline_expiry() {
    let ws = Workspace::new();
    ws.edit("ontology/known-issues.json", |d| {
        let issue = d["issues"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|i| i["id"] == GAP_KEYS[1])
            .unwrap();
        issue["review_by"] = json!("2026-12-01");
    });
    let result = ws.graph();
    assert_eq!(
        (ok(&result), keys(&result, "expired")),
        (false, vec![GAP_KEYS[1].to_string()])
    );
    let before = graph::check(
        &ws.root,
        &ws.root.join("ontology"),
        NaiveDate::from_ymd_opt(2026, 11, 30).unwrap(),
    )
    .unwrap();
    assert!(ok(&before));
    // 12 days before review_by 2027-03-04: the four graph entries only warn
    let soon = graph::check(
        &repo(),
        &repo().join("ontology"),
        NaiveDate::from_ymd_opt(2027, 2, 20).unwrap(),
    )
    .unwrap();
    assert_eq!((ok(&soon), soon.list("expiring").len()), (true, 4));
}

#[test]
fn data_axioms_self_loop_asymmetry_and_transitive_cycle() {
    let ws = Workspace::new();
    ws.set_edges(&[
        ("cka-lab", "cka-lab", "standardizes", "medium"),
        ("openforge", "narwhal", "standardizes", "medium"),
        ("narwhal", "openforge", "standardizes", "medium"),
        ("kairos", "beluga", "depends-on", "medium"),
        ("beluga", "ldapium", "depends-on", "medium"),
        ("ldapium", "kairos", "depends-on", "medium"),
    ]);
    // One finding per group: the self-loop is not a cycle (D26) and the asymmetric pair is not also a 2-cycle.
    assert_eq!(
        new_keys(&ws.graph()),
        [
            "axiom-asymmetry:standardizes:narwhal<->openforge",
            "axiom-self-loop:standardizes:cka-lab",
            "axiom-transitive-cycle:depends-on:beluga,kairos,ldapium"
        ]
    );
    let ws = Workspace::new();
    ws.set_edges(&[
        ("kairos", "beluga", "consumes", "medium"),
        ("beluga", "kairos", "consumes", "medium"),
    ]);
    assert_eq!(
        new_keys(&ws.graph()),
        ["axiom-asymmetry:consumes:beluga<->kairos"]
    );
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
    assert!(ok(&result) && new_keys(&result).is_empty());
}

#[test]
fn axiom_findings_can_be_baselined() {
    let ws = Workspace::new();
    ws.set_edges(&[("cka-lab", "cka-lab", "standardizes", "medium")]);
    ws.edit("ontology/known-issues.json", |d| {
        d["issues"] = json!([{"id": "axiom-self-loop:standardizes:cka-lab", "rule": "axiom-self-loop", "subject": "standardizes:cka-lab", "owner": "dasomel",
            "reason": "t", "review_by": "2027-03-04"}])
    });
    let result = ws.graph();
    assert!(ok(&result));
    assert_eq!(
        keys(&result, "baselined"),
        ["axiom-self-loop:standardizes:cka-lab"]
    );
    // the validator ignores graph-rule entries (D19): they are not stale for it
    assert!(
        ws.validate()
            .list("stale")
            .iter()
            .all(|e| !e.s("id").starts_with("axiom-"))
    );
}

#[test]
fn derived_edges_carry_via_and_premises_and_asserted_wins() {
    let ws = Workspace::new();
    ws.set_edges(&[
        ("kairos", "beluga", "consumes", "low"), // derives beluga provides kairos, but that is asserted below
        ("beluga", "kairos", "provides", "high"), // asserted; its inverse (consumes) is asserted too
        ("cka-lab", "ldapium", "shared-contract", "medium"),
        ("openforge", "narwhal", "standardizes", "low"),
        ("openforge", "narwhal", "standardizes", "high"), // the same fact twice: one derived edge, both premises, strongest impact
    ]);
    let result = ws.graph();
    assert!(ok(&result));
    assert_eq!(
        result.get("summary").unwrap().get("derived_suppressed"),
        Some(&Value::Int(2))
    );
    let derived: Vec<(String, String, String, String, String)> = result
        .list("inverse_edges")
        .iter()
        .map(|e| {
            (
                e.s("source").into(),
                e.s("target").into(),
                e.s("type").into(),
                e.s("via").into(),
                e.s("impact").into(),
            )
        })
        .collect();
    let want = |a: &str, b: &str, c: &str, d: &str, e: &str| {
        (
            a.to_string(),
            b.to_string(),
            c.to_string(),
            d.to_string(),
            e.to_string(),
        )
    };
    assert_eq!(
        derived,
        [
            want(
                "ldapium",
                "cka-lab",
                "shared-contract",
                "shared-contract",
                "medium"
            ),
            want(
                "narwhal",
                "openforge",
                "standardized-by",
                "standardizes",
                "high"
            )
        ]
    );
    // the two asserted edges state the same fact, so they share one premise label
    assert_eq!(
        result.list("inverse_edges")[1].list("premises"),
        [Value::from("openforge->narwhal:standardizes")]
    );
}

#[test]
fn shared_contract_is_symmetric_on_the_real_registry() {
    // relationships.json stores narwhal -> kubemetal (shared-contract) only; the reverse is derived, not stored.
    let result = graph::check(&repo(), &repo().join("ontology"), today()).unwrap();
    let reverse = result.list("inverse_edges").iter().find(|e| {
        e.s("source") == "kubemetal"
            && e.s("target") == "narwhal"
            && e.s("type") == "shared-contract"
    });
    let reverse = reverse.expect("derived reverse edge");
    assert_eq!(reverse.s("via"), "shared-contract");
    assert_eq!(
        reverse.list("premises")[0],
        Value::from("narwhal->kubemetal:shared-contract")
    );
}

// --- contract of the crate itself -----------------------------------------------------------------

#[test]
fn every_rule_the_crate_raises_has_a_remedy_and_every_remedy_a_rule() {
    let mut raised: BTreeSet<String> = BTreeSet::new();
    for source in [
        include_str!("../src/validate.rs"),
        include_str!("../src/graph.rs"),
    ] {
        let mut rest = source;
        while let Some(at) = rest.find("Violation::new(") {
            rest = &rest[at + "Violation::new(".len()..];
            let after = rest.trim_start();
            if let Some(body) = after.strip_prefix('"') {
                raised.insert(body[..body.find('"').unwrap()].to_string());
            }
        }
    }
    let declared: BTreeSet<String> = REMEDIES.iter().map(|(r, _, _)| r.to_string()).collect();
    assert!(raised.contains("axiom-asymmetry"));
    assert_eq!(
        raised.difference(&declared).collect::<Vec<_>>(),
        Vec::<&String>::new()
    );
    assert_eq!(
        declared.difference(&raised).collect::<Vec<_>>(),
        Vec::<&String>::new()
    );
}

#[test]
fn json_output_is_deterministic_and_python_formatted() {
    let a = openforge_ontology::value::dumps(
        &graph::check(&repo(), &repo().join("ontology"), today()).unwrap(),
        true,
    );
    let b = openforge_ontology::value::dumps(
        &graph::check(&repo(), &repo().join("ontology"), today()).unwrap(),
        true,
    );
    assert_eq!(a, b);
    let parsed: Json = serde_json::from_str(&a).unwrap();
    assert_eq!(parsed["ok"], true);
}
