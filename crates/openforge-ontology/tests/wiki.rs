//! `export` (D43): deterministic pages, kept narrative blocks, `--check` drift and stale pages, exit codes.

mod support;

use std::fs;
use std::path::{Path, PathBuf};

use openforge_ontology::wiki::{self, NARRATIVE_BEGIN, NARRATIVE_END};
use openforge_ontology::{Format, Options, run_export};
use serde_json::json;
use support::*;

// 1 index + 13 projects + 10 capabilities + 9 relation types + 20 concepts in the real registry.
const PAGES: usize = 53;

fn out(ws: &Workspace) -> PathBuf {
    ws.root.join("wiki")
}

fn export(ws: &Workspace, check: bool) -> wiki::ExportReport {
    wiki::export(
        &ws.root,
        &ws.root.join("ontology"),
        &out(ws),
        today(),
        check,
    )
    .unwrap()
}

fn read(ws: &Workspace, page: &str) -> String {
    fs::read_to_string(out(ws).join(page)).unwrap()
}

fn options(root: &Path) -> Options {
    Options {
        source_root: root.to_path_buf(),
        ontology_dir: None,
        today: Some("2026-12-04".to_string()),
        format: Format::Json,
    }
}

#[test]
fn the_real_registry_exports_every_page_and_a_second_run_changes_nothing() {
    let ws = Workspace::new();
    let first = export(&ws, false);
    assert!(first.ok);
    assert_eq!((first.pages, first.changed.len()), (PAGES, PAGES));
    let before: Vec<String> = first.changed.iter().map(|p| read(&ws, p)).collect();

    let second = export(&ws, false);
    assert!(second.ok && second.changed.is_empty() && second.stale.is_empty());
    let check = export(&ws, true);
    assert!(check.ok && check.changed.is_empty());
    let after: Vec<String> = first.changed.iter().map(|p| read(&ws, p)).collect();
    assert_eq!(before, after);
}

#[test]
fn pages_carry_the_graph_and_impact_facts() {
    let ws = Workspace::new();
    export(&ws, false);
    let narwhal = read(&ws, "projects/narwhal.md");
    assert!(narwhal.starts_with("---\nid: narwhal\nkind: project\n"));
    assert!(narwhal.contains(
        "- Owns: [kubernetes-platform-control-plane](../capabilities/kubernetes-platform-control-plane.md)"
    ));
    assert!(narwhal.contains("[narwhal](narwhal.md) **consumes** [ldapium](ldapium.md)"));
    // a derived inverse edge names its axiom and premise
    assert!(narwhal.contains("derived via `consumes` from `clusterdeck->narwhal:consumes`"));
    // the impact section uses the CLI chain notation, with the derived-hop marker
    assert!(narwhal.contains("`narwhal -[consumes:low*]-> clusterdeck`"));
    // volatile registry fields stay out of the facts, so status refreshes do not churn the wiki
    assert!(!narwhal.contains("c9ea9ec5"));
    assert!(!narwhal.contains("81.8"));

    let isolated = read(&ws, "projects/cka-lab.md");
    assert!(isolated.contains("No relationship edges"));
    assert!(isolated.contains("reaches no other project"));

    let consumes = read(&ws, "relations/consumes.md");
    // front matter carries the certification state (proposed, or certified by a maintainer)
    assert!(consumes.contains("\ncertification: "));
    assert!(consumes.contains("- Inverse: [provides](provides.md)"));

    // a concept page lists every vocabulary attached to it, sorted by file name
    let status = read(&ws, "concepts/MilestoneStatus.md");
    let a = status.find("milestone-project-status.json").unwrap();
    let b = status
        .find("(`ontology/vocabularies/milestone-status.json`)")
        .unwrap();
    assert!(a < b);

    let index = read(&ws, "index.md");
    assert!(index.contains("## Projects (13)"));
    // the counts change as a maintainer certifies entries; the totals do not
    let line = index
        .lines()
        .find(|l| l.starts_with("Certified: "))
        .unwrap();
    assert!(line.contains(" of 20 concepts, ") && line.ends_with(" of 9 relation types."));
}

#[test]
fn the_narrative_block_survives_an_export_and_hand_edited_facts_do_not() {
    let ws = Workspace::new();
    export(&ws, false);
    let page = out(&ws).join("projects/narwhal.md");
    let original = fs::read_to_string(&page).unwrap();
    let narrative = format!(
        "{NARRATIVE_BEGIN}\nnarrative_status: proposed\n\nNarwhal is the reference platform.   \n{NARRATIVE_END}"
    );
    let start = original.find(NARRATIVE_BEGIN).unwrap();
    let end = original.find(NARRATIVE_END).unwrap() + NARRATIVE_END.len();
    let edited = format!("{}{}{}", &original[..start], narrative, &original[end..])
        .replace("- Role: reference-implementation", "- Role: hand-edited");
    fs::write(&page, &edited).unwrap();

    let check = export(&ws, true);
    assert!(!check.ok);
    assert_eq!(check.changed, vec!["projects/narwhal.md"]);

    let report = export(&ws, false);
    assert_eq!(report.changed, vec!["projects/narwhal.md"]);
    let body = read(&ws, "projects/narwhal.md");
    assert!(body.contains("- Role: reference-implementation"));
    // kept as written, except trailing spaces
    assert!(body.contains(
        "narrative_status: proposed\n\nNarwhal is the reference platform.\n<!-- END narrative -->"
    ));
    assert!(export(&ws, true).ok);
}

#[test]
fn a_registry_change_makes_check_fail_until_the_wiki_is_exported() {
    let ws = Workspace::new();
    export(&ws, false);
    ws.edit("portfolio/projects.json", |d| {
        d["projects"][1]["role"] = json!("adopter");
    });
    let check = export(&ws, true);
    assert!(!check.ok);
    assert_eq!(check.changed, vec!["index.md", "projects/narwhal.md"]);
    assert!(read(&ws, "projects/narwhal.md").contains("- Role: reference-implementation"));
    export(&ws, false);
    assert!(export(&ws, true).ok);

    // a status refresh (volatile fields) changes no page
    ws.edit("portfolio/projects.json", |d| {
        d["projects"][1]["adoption_percent"] = json!(12.5);
        d["projects"][1]["status"]["updated_at"] = json!("2026-12-15");
    });
    assert!(export(&ws, true).ok);
}

#[test]
fn a_page_with_no_entry_is_reported_as_stale_and_kept() {
    let ws = Workspace::new();
    export(&ws, false);
    fs::write(out(&ws).join("projects/ghost.md"), "# ghost\n").unwrap();
    for check in [true, false] {
        let report = export(&ws, check);
        assert!(!report.ok);
        assert_eq!(report.stale, vec!["projects/ghost.md"]);
    }
    assert!(out(&ws).join("projects/ghost.md").exists());
    // files outside the generated directories are not ours
    fs::remove_file(out(&ws).join("projects/ghost.md")).unwrap();
    fs::write(out(&ws).join("README.md"), "# wiki\n").unwrap();
    assert!(export(&ws, true).ok);
}

#[test]
fn broken_narrative_markers_are_unusable_input() {
    let ws = Workspace::new();
    export(&ws, false);
    let page = out(&ws).join("relations/consumes.md");
    let body = fs::read_to_string(&page)
        .unwrap()
        .replace(NARRATIVE_END, "");
    fs::write(&page, body).unwrap();
    let err = wiki::export(
        &ws.root,
        &ws.root.join("ontology"),
        &out(&ws),
        today(),
        false,
    )
    .err()
    .unwrap();
    assert!(err.to_string().contains("wiki/relations/consumes.md"));
    assert_eq!(run_export(&options(&ws.root), None, false), 2);
}

#[test]
fn an_id_that_is_not_a_file_name_is_unusable_input() {
    let ws = Workspace::new();
    ws.edit("portfolio/capability-ownership.json", |d| {
        d["capabilities"][0]["id"] = json!("../escape");
    });
    assert_eq!(run_export(&options(&ws.root), None, false), 2);
    assert!(!out(&ws).exists());
}

#[test]
fn exit_codes_follow_the_other_commands() {
    let ws = Workspace::new();
    let opts = options(&ws.root);
    assert_eq!(run_export(&opts, None, true), 1); // nothing exported yet
    assert_eq!(run_export(&opts, None, false), 0);
    assert_eq!(run_export(&opts, None, true), 0);
    let text = Options {
        format: Format::Text,
        ..options(&ws.root)
    };
    assert_eq!(run_export(&text, None, true), 0);
    // an explicit output directory
    let elsewhere = ws.root.join("elsewhere");
    assert_eq!(run_export(&opts, Some(&elsewhere), false), 0);
    assert!(elsewhere.join("index.md").exists());
    let bad_day = Options {
        today: Some("2026-13-01".to_string()),
        ..options(&ws.root)
    };
    assert_eq!(run_export(&bad_day, None, true), 2);
}

#[test]
fn a_contradictory_ontology_stops_the_export_with_2() {
    let ws = Workspace::new();
    ws.relation("shared-contract", json!({"asymmetric": true}));
    assert_eq!(run_export(&options(&ws.root), None, false), 2);
    assert!(!out(&ws).exists());
}
