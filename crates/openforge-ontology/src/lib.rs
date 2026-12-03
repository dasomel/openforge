//! OpenForge ontology engine: a Rust port of `ontology/scripts/*.py` (#212).
//!
//! The Python engine stays authoritative until PR-R2; `tests/test_ontology_rust_parity.py` proves both print byte-identical
//! JSON and exit with the same code. The crate reads files under `--source-root` only (no network) and does not depend on
//! the root `openforge` crate, so it can be extracted as is.

pub mod common;
pub mod graph;
mod pattern;
pub mod validate;
pub mod value;

use std::path::PathBuf;

use anyhow::Result;
use chrono::NaiveDate;

use crate::common::{parse_date, realpath};
use crate::graph::Unusable;
use crate::value::{Value, dumps};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    Text,
    Json,
}

/// The flags shared by every subcommand (the Python `add_common_args`).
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

fn emit(value: &Value, format: Format, text: impl FnOnce(&Value) -> String) {
    match format {
        Format::Json => println!("{}", dumps(value, true)),
        Format::Text => println!("{}", text(value)),
    }
}

fn exit_code(result: &Value) -> i32 {
    i32::from(!matches!(result.get("ok"), Some(Value::Bool(true))))
}

/// `validate_ontology.py`: 0 = clean (or fully baselined), 1 = failure, 2 = usage.
pub fn run_validate(opts: &Options) -> i32 {
    let today = match opts.today() {
        Ok(t) => t,
        Err(why) => return usage(&why),
    };
    let root = opts.root();
    match validate::validate(&root, &opts.ontology(&root), today) {
        Ok(result) => {
            emit(&result, opts.format, validate::render_text);
            exit_code(&result)
        }
        Err(err) => failed(&err, "ontology validation"),
    }
}

/// `check_graph.py`: 0 = clean (or fully baselined), 1 = failure, 2 = unusable input.
pub fn run_graph(opts: &Options) -> i32 {
    let today = match opts.today() {
        Ok(t) => t,
        Err(why) => return usage(&why),
    };
    let root = opts.root();
    match graph::check(&root, &opts.ontology(&root), today) {
        Ok(result) => {
            emit(&result, opts.format, graph::render_check);
            exit_code(&result)
        }
        Err(err) => failed(&err, "graph check"),
    }
}

/// `check_graph.py --impact`: 0 = answered, 2 = unusable input (unknown project, inconsistent ontology).
pub fn run_impact(opts: &Options, project: &str, min_impact: &str) -> i32 {
    if let Err(why) = opts.today() {
        return usage(&why);
    }
    let root = opts.root();
    match graph::impact(&root, &opts.ontology(&root), project, min_impact) {
        Ok(result) => {
            emit(&result, opts.format, graph::render_impact);
            0
        }
        Err(err) => failed(&err, "graph check"),
    }
}

fn usage(why: &str) -> i32 {
    eprintln!("openforge ontology: error: {why}");
    2
}

/// Unusable input exits 2; any other failure (the Python scripts' uncaught exceptions) exits 1.
fn failed(err: &anyhow::Error, prefix: &str) -> i32 {
    eprintln!("{prefix}: {err}");
    if err.downcast_ref::<Unusable>().is_some() {
        2
    } else {
        1
    }
}
