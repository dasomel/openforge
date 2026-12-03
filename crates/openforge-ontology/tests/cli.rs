//! Entry points: exit codes (0 pass, 1 findings, 2 unusable input), `--today`, `--source-root`/`--ontology-dir` and the D36 depth limit.

mod support;

use std::fs;
use std::path::PathBuf;

use openforge_ontology::{Format, Options, run_graph, run_impact, run_validate};
use serde_json::json;
use support::*;

fn options(root: &std::path::Path, today: &str) -> Options {
    Options {
        source_root: root.to_path_buf(),
        ontology_dir: None,
        today: Some(today.to_string()),
        format: Format::Json,
    }
}

const TODAY: &str = "2026-12-04";

#[test]
fn the_real_registry_passes_every_command() {
    let opts = options(&repo(), TODAY);
    assert_eq!(run_validate(&opts), 0);
    assert_eq!(run_graph(&opts), 0);
    assert_eq!(run_impact(&opts, "narwhal", "low"), 0);
    let text = Options {
        format: Format::Text,
        ..opts
    };
    assert_eq!((run_validate(&text), run_graph(&text)), (0, 0));
}

#[test]
fn an_invalid_today_is_a_usage_error() {
    for bad in ["04/12/2026", "2026-13-01", ""] {
        let opts = options(&repo(), bad);
        assert_eq!(
            (
                run_validate(&opts),
                run_graph(&opts),
                run_impact(&opts, "narwhal", "low")
            ),
            (2, 2, 2),
            "{bad}"
        );
    }
}

#[test]
fn unknown_project_and_unusable_graph_inputs_exit_2() {
    let ws = Workspace::new();
    let opts = options(&ws.root, TODAY);
    assert_eq!(run_impact(&opts, "ghost", "low"), 2);
    ws.edit("ontology/relations.json", |d| {
        d["relations"][0]["propagates_impact"] = json!("sideways")
    });
    assert_eq!(
        (run_graph(&opts), run_impact(&opts, "narwhal", "low")),
        (2, 2)
    );

    let ws = Workspace::new();
    fs::remove_file(ws.root.join("portfolio/relationships.json")).unwrap();
    assert_eq!(run_graph(&options(&ws.root, TODAY)), 2);

    let ws = Workspace::new();
    ws.edit("ontology/schemas/relations.schema.json", |d| {
        d["minimum"] = json!(1)
    });
    assert_eq!(run_graph(&options(&ws.root, TODAY)), 2);
}

#[test]
fn inconsistent_relations_stop_the_graph_with_1_and_the_impact_query_with_2() {
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"asymmetric": true}));
    ws.set_edges(&[("cka-lab", "cka-lab", "consumes", "medium")]);
    let opts = options(&ws.root, TODAY);
    assert_eq!(run_validate(&opts), 1);
    assert_eq!(run_graph(&opts), 1);
    assert_eq!(run_impact(&opts, "cka-lab", "low"), 2);
    let graph = ws.graph();
    assert_eq!(graph["stopped"], "ontology-inconsistent");
    assert_eq!(
        graph["rules"]
            .as_object()
            .unwrap()
            .keys()
            .collect::<Vec<_>>(),
        ["ontology-inconsistent"]
    );
}

#[test]
fn findings_exit_1_in_both_formats() {
    let ws = Workspace::new();
    ws.edit("ontology/vocabularies/domain.json", |d| {
        d["extends"] = json!("ghost-vocab")
    });
    let json_opts = options(&ws.root, TODAY);
    let text_opts = Options {
        format: Format::Text,
        ..options(&ws.root, TODAY)
    };
    assert_eq!((run_validate(&json_opts), run_validate(&text_opts)), (1, 1));
}

#[test]
fn the_ontology_runs_alone_with_a_separate_source_root() {
    // AC-007: the ontology directory may live apart from the registry it reads
    let ws = Workspace::new();
    let lonely: PathBuf =
        std::env::temp_dir().join(format!("ontology-alone-{}", std::process::id()));
    copy(&ws.root.join("ontology"), &lonely);
    fs::remove_dir_all(ws.root.join("ontology")).unwrap();
    let opts = Options {
        ontology_dir: Some(lonely.clone()),
        ..options(&ws.root, TODAY)
    };
    let codes = (
        run_validate(&opts),
        run_graph(&opts),
        run_impact(&opts, "narwhal", "low"),
    );
    fs::remove_dir_all(&lonely).unwrap();
    assert_eq!(codes, (0, 0, 0));
    assert!(!lonely.exists());
}

#[test]
fn a_relative_source_root_is_resolved_against_the_working_directory() {
    // `cargo test` runs in the crate directory
    let opts = options(&PathBuf::from("../.."), TODAY);
    assert_eq!(run_validate(&opts), 0);
}

#[test]
fn nesting_beyond_the_parser_limit_is_a_finding_not_a_crash() {
    // D36: serde_json stops at 128 nested containers, so 5000 levels cannot overflow the stack
    let ws = Workspace::new();
    let deep = format!("{}{}", "[".repeat(5000), "]".repeat(5000));
    fs::write(ws.root.join("ontology/known-issues.json"), deep).unwrap();
    let result = ws.validate();
    assert!(!ok(&result));
    let new = new_keys(&result);
    assert!(
        new.contains(&"schema:known-issues.json".to_string()),
        "{new:?}"
    );
    assert!(
        result
            .list("new")
            .iter()
            .any(|v| v.s("message").contains("recursion limit"))
    );
    assert_eq!(run_validate(&options(&ws.root, TODAY)), 1);
}
