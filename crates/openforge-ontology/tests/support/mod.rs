//! Shared fixtures: a temp copy of the ontology and the registry data it reads, plus result helpers.
#![allow(dead_code)]

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

use chrono::NaiveDate;
use openforge_ontology::graph;
use openforge_ontology::validate;
use serde::Serialize;
use serde_json::{Value as Json, json};

/// `report["key"]` as a list or string, empty when absent.
pub trait Ext {
    fn list(&self, key: &str) -> &[Json];
    fn s(&self, key: &str) -> &str;
}

impl Ext for Json {
    fn list(&self, key: &str) -> &[Json] {
        self[key].as_array().map_or(&[], Vec::as_slice)
    }

    fn s(&self, key: &str) -> &str {
        self[key].as_str().unwrap_or("")
    }
}

pub fn j<T: Serialize>(report: T) -> Json {
    serde_json::to_value(report).unwrap()
}

pub fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

pub fn today() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 12, 4).unwrap()
}

/// Temp copy of the ontology plus the registry data it reads (layout of the repository root).
pub struct Workspace {
    pub root: PathBuf,
}

impl Workspace {
    pub fn new() -> Self {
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

    pub fn edit(&self, rel: &str, f: impl FnOnce(&mut Json)) {
        let path = self.root.join(rel);
        let mut doc: Json = serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
        f(&mut doc);
        fs::write(path, serde_json::to_string_pretty(&doc).unwrap()).unwrap();
    }

    pub fn relation(&self, id: &str, fields: Json) {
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
    pub fn set_edges(&self, edges: &[(&str, &str, &str, &str)]) {
        let rows: Vec<Json> = edges.iter().map(|(s, t, ty, i)| json!({"source": s, "target": t, "type": ty, "impact": i, "scope": "test"})).collect();
        self.edit("portfolio/relationships.json", |d| {
            d["relationships"] = Json::Array(rows)
        });
        self.edit("portfolio/capability-ownership.json", |d| {
            d["capabilities"] = json!([])
        });
        self.edit("ontology/known-issues.json", |d| d["issues"] = json!([]));
    }

    pub fn validate(&self) -> Json {
        j(validate::validate(&self.root, &self.root.join("ontology"), today()).unwrap())
    }

    pub fn graph(&self) -> Json {
        j(graph::check(&self.root, &self.root.join("ontology"), today()).unwrap())
    }

    pub fn impact(&self, project: &str, min: &str) -> Vec<(String, String, usize, Vec<String>)> {
        impact_rows(&j(graph::impact(
            &self.root,
            &self.root.join("ontology"),
            project,
            min,
        )
        .unwrap()))
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

pub fn copy(from: &Path, to: &Path) {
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

pub fn keys(result: &Json, bucket: &str) -> Vec<String> {
    let mut keys: Vec<String> = result
        .list(bucket)
        .iter()
        .map(|r| r.s("key").to_string())
        .collect();
    keys.sort();
    keys
}

pub fn new_keys(result: &Json) -> Vec<String> {
    keys(result, "new")
}

pub fn ok(result: &Json) -> bool {
    result["ok"] == true
}

pub fn impact_rows(result: &Json) -> Vec<(String, String, usize, Vec<String>)> {
    result
        .list("affected")
        .iter()
        .map(|r| {
            let hops = r["hops"].as_u64().expect("hops") as usize;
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

pub fn row(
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
pub const BASELINE_KEYS: [&str; 5] = [
    "ownership-contradiction:beluga->kubemetal:unavailable",
    "ownership-contradiction:beluga->nfs-quota-agent:not-applicable",
    "vocabulary-leak:beluga->kubemetal:unavailable",
    "vocabulary-leak:beluga->narwhal:peer",
    "vocabulary-leak:beluga->nfs-quota-agent:not-applicable",
];
pub const GAP_KEYS: [&str; 4] = [
    "ownership-edge-gap:kube-ready-box->beluga",
    "ownership-edge-gap:kubemetal->siqoq",
    "ownership-edge-gap:ldapium->beluga",
    "ownership-edge-gap:narwhal->kubemetal",
];
