//! OpenForge ontology engine: schema-subset validator, relation graph check, impact query (#212) and wiki export (D43).
//!
//! The crate reads files under `--source-root` only (no network); `export` also writes the wiki pages under its output directory and does not depend on the root `openforge` crate,
//! so it can be extracted as is.

pub mod common;
pub mod graph;
pub mod validate;
pub mod wiki;

use std::io::Write;
use std::path::PathBuf;

use anyhow::Result;
use chrono::NaiveDate;
use serde::Serialize;

use crate::common::{parse_date, realpath};
use crate::graph::Unusable;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    Text,
    Json,
}

/// The flags shared by every subcommand.
#[derive(Clone, Debug)]
pub struct Options {
    /// Directory that mapping `source` paths are relative to.
    pub source_root: PathBuf,
    /// Ontology data directory; `<source-root>/ontology` when absent (D34).
    pub ontology_dir: Option<PathBuf>,
    /// `YYYY-MM-DD` used for baseline expiry; the system date when absent.
    pub today: Option<String>,
    pub format: Format,
}

fn absolute(path: &PathBuf) -> PathBuf {
    let full = if path.is_absolute() {
        path.clone()
    } else {
        std::env::current_dir().unwrap_or_default().join(path)
    };
    realpath(&full)
}

impl Options {
    fn root(&self) -> PathBuf {
        absolute(&self.source_root)
    }

    fn ontology(&self, root: &std::path::Path) -> PathBuf {
        self.ontology_dir
            .as_ref()
            .map_or_else(|| root.join("ontology"), absolute)
    }

    fn today(&self) -> Result<NaiveDate, String> {
        match &self.today {
            Some(text) => parse_date(text).ok_or_else(|| "--today must be YYYY-MM-DD".to_string()),
            None => Ok(chrono::Local::now().date_naive()),
        }
    }
}

/// JSON output is deterministic: object keys are sorted (`serde_json::Value` is a `BTreeMap`) and lists are sorted by the engine.
/// `Err(code)` is an internal error (exit 2); a closed pipe (`... | head -1`) is not an error, so the caller keeps its intended exit code.
fn emit<T: Serialize>(
    report: &T,
    format: Format,
    text: impl FnOnce(&T) -> String,
) -> Result<(), i32> {
    let body = match format {
        Format::Json => serde_json::to_value(report)
            .and_then(|v| serde_json::to_string_pretty(&v))
            .map_err(|err| {
                eprintln!("openforge ontology: cannot serialize the report: {err}");
                2
            })?,
        Format::Text => text(report),
    };
    write_stdout(&body)
}

fn write_stdout(body: &str) -> Result<(), i32> {
    let mut out = std::io::stdout().lock();
    match writeln!(out, "{body}").and_then(|()| out.flush()) {
        Err(err) if err.kind() != std::io::ErrorKind::BrokenPipe => {
            eprintln!("openforge ontology: cannot write the report: {err}");
            Err(2)
        }
        _ => Ok(()),
    }
}

/// `validate`: 0 = clean (or fully baselined), 1 = failure, 2 = usage.
pub fn run_validate(opts: &Options) -> i32 {
    let today = match opts.today() {
        Ok(t) => t,
        Err(why) => return usage(&why),
    };
    let root = opts.root();
    match validate::validate(&root, &opts.ontology(&root), today) {
        Ok(report) => {
            if let Err(code) = emit(&report, opts.format, validate::render_text) {
                return code;
            }
            i32::from(!report.ok)
        }
        Err(err) => failed(&err, "ontology validation"),
    }
}

/// `graph`: 0 = clean (or fully baselined), 1 = failure, 2 = unusable input.
pub fn run_graph(opts: &Options) -> i32 {
    let today = match opts.today() {
        Ok(t) => t,
        Err(why) => return usage(&why),
    };
    let root = opts.root();
    match graph::check(&root, &opts.ontology(&root), today) {
        Ok(report) => {
            if let Err(code) = emit(&report, opts.format, graph::render_check) {
                return code;
            }
            i32::from(!report.ok)
        }
        Err(err) => failed(&err, "graph check"),
    }
}

/// `impact`: 0 = answered, 2 = unusable input (unknown project, inconsistent ontology).
pub fn run_impact(opts: &Options, project: &str, min_impact: &str) -> i32 {
    if let Err(why) = opts.today() {
        return usage(&why);
    }
    let root = opts.root();
    match graph::impact(&root, &opts.ontology(&root), project, min_impact) {
        Ok(report) => {
            if let Err(code) = emit(&report, opts.format, graph::render_impact) {
                return code;
            }
            0
        }
        Err(err) => failed(&err, "graph check"),
    }
}

/// `export`: 0 = written (or, with `check`, up to date), 1 = a page would change or a stale page exists, 2 = unusable input.
///
/// `out` defaults to `<source-root>/wiki`; a relative `out` is resolved against the working directory.
pub fn run_export(opts: &Options, out: Option<&PathBuf>, check: bool) -> i32 {
    let today = match opts.today() {
        Ok(t) => t,
        Err(why) => return usage(&why),
    };
    let root = opts.root();
    let out = out.map_or_else(|| root.join("wiki"), absolute);
    match wiki::export(&root, &opts.ontology(&root), &out, today, check) {
        Ok(report) => {
            if let Err(code) = emit(&report, opts.format, wiki::render_export) {
                return code;
            }
            i32::from(!report.ok)
        }
        Err(err) => failed(&err, "wiki export"),
    }
}

fn usage(why: &str) -> i32 {
    eprintln!("openforge ontology: error: {why}");
    2
}

/// Unusable input exits 2; any other failure exits 1.
fn failed(err: &anyhow::Error, prefix: &str) -> i32 {
    eprintln!("{prefix}: {err}");
    if err.downcast_ref::<Unusable>().is_some() {
        2
    } else {
        1
    }
}
