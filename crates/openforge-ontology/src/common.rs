//! Shared helpers: the JSON-Schema-subset interpreter (D11/D12), mapping resolution, remedies, violations and the baseline.

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Component, Path, PathBuf};

use anyhow::{Result, anyhow, bail};
use chrono::NaiveDate;
use globset::GlobBuilder;
use regex_automata::meta::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use walkdir::WalkDir;

pub const EXPIRY_WARNING_DAYS: i64 = 14; // R5': entries this close to review_by warn instead of fail

/// Rules reported by the graph check. known-issues.json is shared, so each engine baselines only its own rules (D19).
pub const GRAPH_RULES: [&str; 8] = [
    "edge-type-undefined",
    "edge-endpoint-unknown",
    "edge-endpoint-concept",
    "edge-impact-invalid",
    "ownership-edge-gap",
    "axiom-self-loop",
    "axiom-asymmetry",
    "axiom-transitive-cycle",
];

/// A4 (D27): where a rule's fix usually lives. `fix-data` = the registry is wrong, `fix-ontology` = the ontology definition
/// is wrong, `either` = decide which side is right. A unit test fails when a rule raised by the crate has no entry here.
pub const REMEDIES: [(&str, &str, &str); 26] = [
    (
        "schema",
        "fix-ontology",
        "an ontology file or schema breaks its JSON Schema; correct the named path",
    ),
    (
        "ontology-ref",
        "fix-ontology",
        "an ontology reference points at nothing; fix the id or add the target",
    ),
    (
        "relations-parity",
        "fix-ontology",
        "relations.json and the relationship-type vocabulary disagree; align ids and usage",
    ),
    (
        "certification",
        "fix-ontology",
        "a certified entry needs `by` and `date`, or go back to proposed",
    ),
    (
        "ontology-inconsistent",
        "fix-ontology",
        "relations.json contradicts itself; resolve the flags before any data check can be trusted",
    ),
    (
        "self-inverse-not-symmetric",
        "fix-ontology",
        "an inverse that names itself is `symmetric`; set the flag or name a real inverse",
    ),
    (
        "baseline-key",
        "fix-ontology",
        "known-issues.json id must be unique and equal rule:subject; this rule cannot be baselined",
    ),
    (
        "vocab-extends",
        "fix-ontology",
        "an extending vocabulary must keep every base term",
    ),
    (
        "mapping-source-escape",
        "fix-ontology",
        "a mapping source must be a relative path inside --source-root",
    ),
    (
        "mapping-source-missing",
        "either",
        "the mapped file moved or the mapping is stale; fix whichever is wrong",
    ),
    (
        "mapping-unresolved",
        "either",
        "the mapped path matches nothing; the registry shape changed or the mapping is stale",
    ),
    (
        "vocab-parity",
        "either",
        "registry values and the vocabulary differ; add the missing term or remove the stale one",
    ),
    (
        "unknown-term",
        "either",
        "a registry value is not in its vocabulary; add the term or correct the value",
    ),
    (
        "usage-mismatch",
        "either",
        "a relationship type's usage does not match the registry; fix usage or the edges",
    ),
    (
        "dangling-project",
        "fix-data",
        "the registry names a project that does not exist; fix the id",
    ),
    (
        "decision-unresolved",
        "fix-data",
        "the decision id has no ADR file; fix the id or add the ADR",
    ),
    (
        "vocabulary-leak",
        "fix-data",
        "a term of another vocabulary sits in the relationship type slot; move it in the source payload",
    ),
    (
        "ownership-contradiction",
        "fix-data",
        "the consumer list and the consumer's own declaration disagree; the owner decides which is right",
    ),
    (
        "edge-type-undefined",
        "either",
        "an edge uses a type relations.json does not define; define the type or fix the edge",
    ),
    (
        "edge-endpoint-unknown",
        "fix-data",
        "an edge endpoint is not in projects.json; fix the id",
    ),
    (
        "edge-endpoint-concept",
        "either",
        "the endpoint concept is not allowed for this type; fix the edge or widen the type",
    ),
    (
        "edge-impact-invalid",
        "fix-data",
        "set impact to high, medium or low on the edge",
    ),
    (
        "ownership-edge-gap",
        "fix-data",
        "add a dependency edge or drop the consumer claim; the owner decides",
    ),
    (
        "axiom-self-loop",
        "fix-data",
        "an edge points a project at itself; remove it or retarget it",
    ),
    (
        "axiom-asymmetry",
        "either",
        "both directions of an asymmetric type exist; drop one edge, or if both are real the axiom is wrong",
    ),
    (
        "axiom-transitive-cycle",
        "either",
        "a transitive type forms a cycle; break the cycle in the data, or fix the axiom if cycles are legitimate",
    ),
];

pub fn remedy_for(rule: &str) -> (&'static str, &'static str) {
    REMEDIES.iter().find(|(r, _, _)| *r == rule).map_or(
        ("either", "no remedy declared for this rule"),
        |(_, remedy, hint)| (*remedy, *hint),
    )
}

// ---------------------------------------------------------------------------
// Values, dates and files
// ---------------------------------------------------------------------------

/// A string as is, anything else as compact JSON (for messages).
pub fn text(value: &Value) -> String {
    value
        .as_str()
        .map_or_else(|| value.to_string(), str::to_string)
}

/// `value[key]` as a string; empty when absent or not a string.
pub fn s<'a>(value: &'a Value, key: &str) -> &'a str {
    value[key].as_str().unwrap_or("")
}

/// `value[key]` as a list; empty when absent or not a list.
pub fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

/// Present, non-null and not an empty string.
pub fn is_set(value: &Value) -> bool {
    !matches!(value, Value::Null) && value.as_str() != Some("")
}

/// Strict `YYYY-MM-DD` (also the schema `format: date` check).
pub fn parse_date(text: &str) -> Option<NaiveDate> {
    if text.len() != 10 {
        return None;
    }
    NaiveDate::parse_from_str(text, "%Y-%m-%d").ok()
}

/// D36: `serde_json` stops at 128 nested containers, so a hostile file is a normal load error, not a stack overflow.
pub fn load_json(path: &Path) -> Result<Value> {
    let text = std::fs::read_to_string(path).map_err(|e| anyhow!("{}: {e}", path.display()))?;
    serde_json::from_str(&text).map_err(|e| anyhow!("{}: {e}", path.display()))
}

// ---------------------------------------------------------------------------
// JSON Schema subset (D12): the schemas in ontology/schemas/ ARE the checks.
// ---------------------------------------------------------------------------

const SUPPORTED: [&str; 17] = [
    "$schema",
    "$id",
    "title",
    "description",
    "$ref",
    "$defs",
    "type",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "enum",
    "const",
    "pattern",
    "minLength",
    "minItems",
    "format",
];
const TYPES: [&str; 5] = ["string", "array", "object", "boolean", "null"];

pub type SchemaErrors = Vec<(String, String)>;

/// `type` is a name or a list of names.
fn type_names(declared: &Value) -> Vec<&Value> {
    match declared {
        Value::Array(items) => items.iter().collect(),
        one => vec![one],
    }
}

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

/// Fail closed: anything `schema_errors` could not enforce (D12) is an error, not a silent no-op.
pub fn schema_definition_errors(schema: &Value, path: &str) -> SchemaErrors {
    let Some(map) = schema.as_object() else {
        return vec![(path.to_string(), "schema must be an object".to_string())];
    };
    let mut errors = Vec::new();
    for (key, value) in map {
        if !SUPPORTED.contains(&key.as_str()) {
            errors.push((
                format!("{path}.{key}"),
                format!("unsupported schema keyword '{key}'"),
            ));
        } else if key == "properties" || key == "$defs" {
            match value.as_object() {
                Some(subs) => {
                    for (name, sub) in subs {
                        errors.extend(schema_definition_errors(
                            sub,
                            &format!("{path}.{key}.{name}"),
                        ));
                    }
                }
                None => errors.push((
                    format!("{path}.{key}"),
                    format!("'{key}' must be an object"),
                )),
            }
        } else if key == "items" {
            errors.extend(schema_definition_errors(value, &format!("{path}.items")));
        } else if key == "additionalProperties" && !value.is_boolean() {
            errors.push((
                format!("{path}.{key}"),
                "only boolean 'additionalProperties' is supported".to_string(),
            ));
        } else if key == "type" {
            for name in type_names(value) {
                if !name.as_str().is_some_and(|n| TYPES.contains(&n)) {
                    errors.push((
                        format!("{path}.type"),
                        format!("unsupported schema type '{}'", text(name)),
                    ));
                }
            }
        }
    }
    errors
}

/// Compiled `pattern`s of one `schema_errors` run, keyed by pattern text (`None` = invalid), and the
/// schema locations whose invalid pattern is already reported, so each is reported once, not per instance.
#[derive(Default)]
struct Patterns {
    compiled: HashMap<String, Option<Regex>>,
    reported: HashSet<*const Value>,
}

pub fn schema_errors(instance: &Value, schema: &Value, root: &Value, path: &str) -> SchemaErrors {
    schema_errors_in(instance, schema, root, path, &mut Patterns::default())
}

fn schema_errors_in(
    instance: &Value,
    schema: &Value,
    root: &Value,
    path: &str,
    patterns: &mut Patterns,
) -> SchemaErrors {
    if let Some(reference) = schema.get("$ref") {
        let target = reference
            .as_str()
            .and_then(|r| r.strip_prefix('#'))
            .and_then(|pointer| root.pointer(pointer));
        return match target {
            Some(t) => schema_errors_in(instance, t, root, path, patterns),
            None => vec![(path.to_string(), format!("unresolvable $ref {reference}"))],
        };
    }
    let mut errors = SchemaErrors::new();
    if let Some(declared) = schema.get("type") {
        let names = type_names(declared);
        let matched = names
            .iter()
            .any(|n| n.as_str() == Some(type_name(instance)));
        if !matched {
            let joined = names.iter().map(|n| text(n)).collect::<Vec<_>>().join("/");
            return vec![(
                path.to_string(),
                format!("expected {joined}, got {}", type_name(instance)),
            )];
        }
    }
    if let Some(constant) = schema.get("const").filter(|c| *c != instance) {
        errors.push((path.to_string(), format!("must equal {constant}")));
    }
    if let Some(allowed) = schema.get("enum") {
        if !allowed.as_array().is_some_and(|a| a.contains(instance)) {
            errors.push((
                path.to_string(),
                format!("{instance} is not one of {allowed}"),
            ));
        }
    }
    if let Some(string) = instance.as_str() {
        if (string.chars().count() as u64) < schema["minLength"].as_u64().unwrap_or(0) {
            errors.push((path.to_string(), "must not be empty".to_string()));
        }
        if let Some(pattern) = schema["pattern"].as_str() {
            let compiled = patterns
                .compiled
                .entry(pattern.to_string())
                .or_insert_with_key(|p| Regex::new(p).ok());
            match compiled {
                Some(re) if !re.is_match(string) => errors.push((
                    path.to_string(),
                    format!("{instance} does not match {pattern}"),
                )),
                Some(_) => {}
                None if patterns.reported.insert(schema as *const Value) => {
                    let why = Regex::new(pattern).err().map(|e| e.to_string());
                    errors.push((
                        path.to_string(),
                        format!("invalid pattern {pattern}: {}", why.unwrap_or_default()),
                    ));
                }
                None => {}
            }
        }
        if schema["format"] == "date" && parse_date(string).is_none() {
            errors.push((
                path.to_string(),
                format!("{instance} is not a YYYY-MM-DD date"),
            ));
        }
    }
    if let Some(items) = instance.as_array() {
        let min = schema["minItems"].as_u64().unwrap_or(0);
        if (items.len() as u64) < min {
            errors.push((path.to_string(), format!("needs at least {min} item(s)")));
        }
        if let Some(item_schema) = schema.get("items") {
            for (index, item) in items.iter().enumerate() {
                let at = format!("{path}[{index}]");
                errors.extend(schema_errors_in(item, item_schema, root, &at, patterns));
            }
        }
    }
    if let Some(map) = instance.as_object() {
        for name in list(schema, "required") {
            if !name.as_str().is_some_and(|n| map.contains_key(n)) {
                errors.push((
                    path.to_string(),
                    format!("missing required property '{}'", text(name)),
                ));
            }
        }
        for (name, value) in map {
            if let Some(sub) = schema["properties"].get(name) {
                errors.extend(schema_errors_in(
                    value,
                    sub,
                    root,
                    &format!("{path}.{name}"),
                    patterns,
                ));
            } else if schema["additionalProperties"] == false {
                errors.push((path.to_string(), format!("unexpected property '{name}'")));
            }
        }
    }
    errors
}

// ---------------------------------------------------------------------------
// Mapping path resolution
// ---------------------------------------------------------------------------

/// One value found by a mapping: where, what, the `source`/`target` of an edge-like parent and the nearest `id`.
#[derive(Clone, Debug)]
pub struct Hit {
    pub path: String,
    pub value: Value,
    pub source: Option<String>,
    pub target: Option<String>,
    pub ctx: Option<String>,
}

struct Node<'a> {
    path: String,
    value: Cow<'a, Value>,
    parent: Option<&'a Value>,
    ctx: Option<String>,
}

fn id_ctx(item: &Value, fallback: &Option<String>) -> Option<String> {
    item["id"].as_str().map(str::to_string).or(fallback.clone())
}

/// JSONPath-like subset: `name`, `[*]` (list items), `*` (object values), `{keys}` (object keys).
/// Returns (hits, missing) where `missing` counts steps that found no such key/container.
pub fn resolve_json_path(doc: &Value, path: &str) -> (Vec<Hit>, usize) {
    let mut nodes = vec![Node {
        path: "$".into(),
        value: Cow::Borrowed(doc),
        parent: None,
        ctx: None,
    }];
    let mut missing = 0;
    let steps = path
        .replace("[*]", ".[*]")
        .split('.')
        .filter(|t| !t.is_empty() && *t != "$")
        .map(str::to_string)
        .collect::<Vec<_>>();
    for token in steps {
        let mut next: Vec<Node> = Vec::new();
        for node in &nodes {
            // a `{keys}` result is a string: nothing below it, so every step counts it as missing
            let Cow::Borrowed(value) = node.value else {
                missing += 1;
                continue;
            };
            match (token.as_str(), value) {
                ("[*]", Value::Array(items)) => {
                    for (index, item) in items.iter().enumerate() {
                        next.push(Node {
                            path: format!("{}[{index}]", node.path),
                            value: Cow::Borrowed(item),
                            parent: Some(value),
                            ctx: id_ctx(item, &node.ctx),
                        });
                    }
                }
                ("*" | "{keys}", Value::Object(map)) => {
                    for (key, item) in map {
                        let ctx = match &node.ctx {
                            Some(c) if !c.is_empty() => format!("{c}.{key}"),
                            _ => key.clone(),
                        };
                        next.push(Node {
                            path: format!("{}.{key}", node.path),
                            value: if token == "{keys}" {
                                Cow::Owned(Value::String(key.clone()))
                            } else {
                                Cow::Borrowed(item)
                            },
                            parent: Some(value),
                            ctx: Some(ctx),
                        });
                    }
                }
                ("[*]" | "*" | "{keys}", _) => missing += 1,
                (name, _) => match value.get(name) {
                    Some(item) => next.push(Node {
                        path: format!("{}.{name}", node.path),
                        value: Cow::Borrowed(item),
                        parent: Some(value),
                        ctx: id_ctx(item, &node.ctx),
                    }),
                    None => missing += 1,
                },
            }
        }
        nodes = next;
    }
    let hits = nodes
        .into_iter()
        .map(|n| {
            let edge_end = |k: &str| {
                let end = n.parent?.get(k)?.as_str()?;
                Some(end.to_string())
            };
            Hit {
                source: edge_end("source"),
                target: edge_end("target"),
                path: n.path,
                value: n.value.into_owned(),
                ctx: n.ctx,
            }
        })
        .collect();
    (hits, missing)
}

/// `os.path.realpath` without requiring the path to exist: `..` is applied lexically, then the longest existing prefix
/// is canonicalized so symlinks cannot hide an escape.
pub fn realpath(path: &Path) -> PathBuf {
    let mut lexical = PathBuf::new();
    for part in path.components() {
        match part {
            Component::ParentDir => {
                lexical.pop();
            }
            Component::CurDir => {}
            other => lexical.push(other),
        }
    }
    let existing = lexical
        .ancestors()
        .find_map(|a| a.canonicalize().ok().map(|c| (a.to_path_buf(), c)));
    match existing {
        Some((prefix, canon)) => canon.join(lexical.strip_prefix(prefix).unwrap_or(&lexical)),
        None => lexical,
    }
}

/// True when a mapping `source` is absolute or resolves outside `root` (e.g. via `..`).
pub fn source_escapes(root: &Path, source: &str) -> bool {
    if Path::new(source).is_absolute() {
        return true;
    }
    let base = realpath(root);
    !realpath(&base.join(source)).starts_with(&base)
}

fn rel_path(root: &Path, file: &Path) -> String {
    let rel = file.strip_prefix(root).unwrap_or(file);
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/")
}

/// A literal path, or every file matching a glob (`*`, `?`, `[...]`, `**`; `*` does not cross `/`), sorted.
pub fn source_files(root: &Path, source: &str) -> Vec<PathBuf> {
    if !source.contains(['*', '?', '[']) {
        let target = root.join(source);
        return if target.exists() {
            vec![target]
        } else {
            Vec::new()
        };
    }
    let Ok(glob) = GlobBuilder::new(source).literal_separator(true).build() else {
        return Vec::new();
    };
    let matcher = glob.compile_matcher();
    let base: PathBuf = source
        .split('/')
        .take_while(|part| !part.contains(['*', '?', '[']))
        .collect();
    let mut files: Vec<PathBuf> = WalkDir::new(root.join(base))
        .into_iter()
        .flatten()
        .filter(|e| e.file_type().is_file() && matcher.is_match(rel_path(root, e.path())))
        .map(|e| e.into_path())
        .collect();
    files.sort();
    files
}

/// `^\s*(?:-\s+)?KEY:\s*(.*?)\s*$` -> the captured value.
fn yaml_value<'a>(line: &'a str, key: &str) -> Option<&'a str> {
    let body = line.trim_start();
    let body = body
        .strip_prefix('-')
        .filter(|rest| rest.starts_with(char::is_whitespace))
        .map_or(body, str::trim_start);
    body.strip_prefix(key)?.strip_prefix(':').map(str::trim)
}

/// The string literals of a top-level `NAME = {...}` / `[...]` / `(...)` in a Python file, sorted and de-duplicated.
/// `templates/scripts/audit-portfolio.py` stays Python, so this is the one reader of that language (D40);
/// anything but plain string literals is an error, never a silent pass.
fn python_literal_strings(source: &str, name: &str) -> Result<Option<Vec<String>>> {
    let prefix = format!("{name} = ");
    let Some(at) = source
        .match_indices(&prefix)
        .map(|(i, _)| i)
        .find(|i| *i == 0 || source.as_bytes()[i - 1] == b'\n')
    else {
        return Ok(None);
    };
    let mut chars = source[at + prefix.len()..].chars().peekable();
    let close = match chars.next() {
        Some('{') => '}',
        Some('[') => ']',
        Some('(') => ')',
        _ => bail!("{name}: not a set, list or tuple literal"),
    };
    let mut items = BTreeSet::new();
    loop {
        match chars.next() {
            Some(c) if c == close => break,
            Some(c) if c.is_whitespace() || c == ',' => {}
            Some('#') => while chars.next_if(|c| *c != '\n').is_some() {},
            Some(quote @ ('"' | '\'')) => {
                let mut value = String::new();
                loop {
                    match chars.next() {
                        Some(c) if c == quote => break,
                        Some('\\') => match chars.next() {
                            Some('n') => value.push('\n'),
                            Some('t') => value.push('\t'),
                            Some(c @ ('\\' | '\'' | '"')) => value.push(c),
                            _ => bail!("{name}: unsupported escape in string literal"),
                        },
                        Some('\n') | None => bail!("{name}: unterminated string literal"),
                        Some(c) => value.push(c),
                    }
                }
                items.insert(value);
            }
            _ => bail!("{name}: unsupported element in literal"),
        }
    }
    Ok(Some(items.into_iter().collect()))
}

/// Resolve one concept mapping against the registry. Returns (hits, missing, files_found).
pub fn resolve_mapping(root: &Path, mapping: &Value) -> Result<(Vec<Hit>, usize, usize)> {
    let kind = mapping["kind"].as_str().unwrap_or("json");
    let (source, path) = (s(mapping, "source"), s(mapping, "path"));
    let files = source_files(root, source);
    let mut hits = Vec::new();
    let mut missing = 0;
    let hit = |path: String, value: String, ctx: Option<String>| Hit {
        path,
        value: Value::String(value),
        source: None,
        target: None,
        ctx,
    };
    for file in &files {
        let rel = rel_path(root, file);
        let read = || std::fs::read_to_string(file).map_err(|e| anyhow!("{}: {e}", file.display()));
        match kind {
            "json" => {
                let (found, miss) = resolve_json_path(&load_json(file)?, path);
                hits.extend(found.into_iter().map(|h| Hit {
                    path: format!("{rel}:{}", h.path),
                    ..h
                }));
                missing += miss;
            }
            "yaml-key" => {
                let mut ctx: Option<String> = None;
                for (number, line) in read()?.lines().enumerate() {
                    if let Some(id) = yaml_value(line, "id")
                        .filter(|v| !v.is_empty() && !v.contains(char::is_whitespace))
                    {
                        ctx = Some(id.trim_matches(['"', '\'']).to_string());
                    }
                    if let Some(value) = yaml_value(line, path) {
                        let value = value.split(" #").next().unwrap_or("");
                        let value = value.trim_matches(['"', '\'', ' ']).to_string();
                        hits.push(hit(
                            format!("{rel}:line {}", number + 1),
                            value,
                            ctx.clone(),
                        ));
                    }
                }
            }
            "python-set" => match python_literal_strings(&read()?, path)? {
                Some(values) => hits.extend(
                    values
                        .into_iter()
                        .map(|v| hit(format!("{rel}:{path}"), v, None)),
                ),
                None => missing += 1,
            },
            "adr-dir" => {
                let mut names: Vec<String> = std::fs::read_dir(file)
                    .map_err(|e| anyhow!("{}: {e}", file.display()))?
                    .flatten()
                    .filter(|e| e.path().is_file())
                    .map(|e| e.file_name().to_string_lossy().into_owned())
                    .collect();
                names.sort();
                hits.extend(
                    names
                        .into_iter()
                        .map(|n| hit(format!("{rel}/{n}"), n, None)),
                );
            }
            _ => {}
        }
    }
    Ok((hits, missing, files.len()))
}

// ---------------------------------------------------------------------------
// Relations (typed view over a schema-validated relations.json entry)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Relation {
    pub id: String,
    pub inverse: String,
    pub symmetric: bool,
    pub transitive: bool,
    pub asymmetric: bool,
    pub irreflexive: bool,
    pub propagates_impact: String,
    pub implies_dependency: bool,
    pub source_concepts: Vec<String>,
    pub target_concepts: Vec<String>,
    pub usage: String,
}

impl Relation {
    pub fn concepts(&self, side: &str) -> &[String] {
        if side == "source" {
            &self.source_concepts
        } else {
            &self.target_concepts
        }
    }
}

pub fn relation_map(items: &[Value]) -> Result<BTreeMap<String, Relation>> {
    let mut map = BTreeMap::new();
    for item in items {
        let rel: Relation = serde_json::from_value(item.clone())?;
        map.insert(rel.id.clone(), rel);
    }
    Ok(map)
}

// ---------------------------------------------------------------------------
// Violations and baseline
// ---------------------------------------------------------------------------

pub struct Violation {
    pub rule: String,
    pub subject: String,
    pub message: String,
}

impl Violation {
    pub fn new(rule: &str, subject: impl Into<String>, message: impl Into<String>) -> Violation {
        Violation {
            rule: rule.to_string(),
            subject: subject.into(),
            message: message.into(),
        }
    }

    /// R5': stable key = rule + canonical subject.
    pub fn key(&self) -> String {
        format!("{}:{}", self.rule, self.subject)
    }

    pub fn finding(&self) -> Finding {
        let (remedy, hint) = remedy_for(&self.rule);
        Finding {
            key: self.key(),
            rule: self.rule.clone(),
            subject: self.subject.clone(),
            message: self.message.clone(),
            remedy,
            hint,
        }
    }
}

/// A violation with its remedy, as reported.
#[derive(Serialize)]
pub struct Finding {
    pub key: String,
    pub rule: String,
    pub subject: String,
    pub message: String,
    pub remedy: &'static str,
    pub hint: &'static str,
}

/// A known-issues entry that is stale, expired or about to expire.
#[derive(Clone, Serialize)]
pub struct Entry {
    pub id: String,
    pub key: String,
    pub owner: String,
    pub review_by: String,
}

#[derive(Serialize)]
pub struct RuleCount {
    pub new: usize,
    pub baselined: usize,
}

#[derive(Default, Serialize)]
pub struct Baseline {
    pub new: Vec<Finding>,
    pub baselined: Vec<Finding>,
    pub stale: Vec<Entry>,
    pub expired: Vec<Entry>,
    pub expiring: Vec<Entry>,
}

impl Baseline {
    pub fn is_ok(&self) -> bool {
        self.new.is_empty() && self.stale.is_empty() && self.expired.is_empty()
    }

    /// Per rule, how many findings are new and how many are baselined.
    pub fn rules(&self) -> BTreeMap<String, RuleCount> {
        let mut counts: BTreeMap<String, RuleCount> = BTreeMap::new();
        let mut count = |rows: &[Finding], is_new: bool| {
            for row in rows {
                let c = counts.entry(row.rule.clone()).or_insert(RuleCount {
                    new: 0,
                    baselined: 0,
                });
                *(if is_new { &mut c.new } else { &mut c.baselined }) += 1;
            }
        };
        count(&self.new, true);
        count(&self.baselined, false);
        counts
    }
}

/// Classify violations against the baseline. Pure function of its inputs (R5', D15): the baseline key is `rule:subject`.
pub fn apply_baseline(
    violations: &[Violation],
    issues: &[&Value],
    today: NaiveDate,
) -> Result<Baseline> {
    let mut by_key: BTreeMap<String, Vec<&Violation>> = BTreeMap::new();
    for violation in violations {
        by_key.entry(violation.key()).or_default().push(violation);
    }
    let issue_key = |i: &Value| format!("{}:{}", s(i, "rule"), s(i, "subject"));
    let issue_keys: HashSet<String> = issues.iter().map(|i| issue_key(i)).collect();
    let mut out = Baseline::default();
    for (key, group) in &by_key {
        let bucket = if issue_keys.contains(key) {
            &mut out.baselined
        } else {
            &mut out.new
        };
        for violation in group {
            bucket.push(violation.finding());
        }
    }
    let mut sorted: Vec<&&Value> = issues.iter().collect();
    sorted.sort_by_key(|i| s(i, "id"));
    for issue in sorted {
        let key = issue_key(issue);
        let review_by = parse_date(s(issue, "review_by"))
            .ok_or_else(|| anyhow!("invalid review_by: {}", issue["review_by"]))?;
        let entry = Entry {
            id: s(issue, "id").into(),
            key: key.clone(),
            owner: s(issue, "owner").into(),
            review_by: s(issue, "review_by").into(),
        };
        if !by_key.contains_key(&key) {
            out.stale.push(entry.clone());
        }
        if review_by < today {
            out.expired.push(entry);
        } else if (review_by - today).num_days() <= EXPIRY_WARNING_DAYS {
            out.expiring.push(entry);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn resolver_paths_and_ctx() {
        let d = json!({"items": [{"id": "a", "tags": ["x", "y"], "sub": {"k1": "v1", "k2": "v2"}}, {"id": "b", "tags": []}]});
        let values = |p: &str| {
            resolve_json_path(&d, p)
                .0
                .into_iter()
                .map(|h| text(&h.value))
                .collect::<Vec<_>>()
        };
        assert_eq!(values("$.items[*].id"), ["a", "b"]);
        assert_eq!(values("$.items[*].tags[*]"), ["x", "y"]);
        assert_eq!(values("$.items[*].sub.*"), ["v1", "v2"]);
        assert_eq!(values("$.items[*].sub.{keys}"), ["k1", "k2"]);
        let (hits, missing) = resolve_json_path(&d, "$.items[*].sub.*");
        assert_eq!(missing, 1); // item b has no `sub`
        let ctx: Vec<_> = hits.iter().map(|h| h.ctx.clone().unwrap()).collect();
        assert_eq!(ctx, ["a.k1", "a.k2"]);
    }

    #[test]
    fn schema_keywords_enum_pattern_date_and_additional_properties() {
        let schema = json!({"type": "object", "additionalProperties": false, "required": ["id", "review_by"],
            "properties": {"id": {"type": "string", "minLength": 1, "pattern": "^[a-z]+$"},
                           "review_by": {"type": "string", "format": "date"}, "n": {"enum": ["a", "b"]}}});
        assert!(schema_definition_errors(&schema, "$").is_empty());
        let bad = json!({"id": "A1", "review_by": "2027-13-40", "n": "c", "extra": 1});
        let shown: Vec<_> = schema_errors(&bad, &schema, &schema, "$")
            .iter()
            .map(|(p, m)| format!("{p} {m}"))
            .collect();
        assert_eq!(
            shown,
            [
                "$ unexpected property 'extra'",
                "$.id \"A1\" does not match ^[a-z]+$",
                "$.n \"c\" is not one of [\"a\",\"b\"]",
                "$.review_by \"2027-13-40\" is not a YYYY-MM-DD date",
            ]
        );
        let missing = schema_errors(&json!({}), &schema, &schema, "$");
        assert_eq!(missing[0].1, "missing required property 'id'");
        let typed = json!({"type": ["string", "null"]});
        let wrong = schema_errors(&json!(1), &typed, &schema, "$");
        assert_eq!(wrong[0].1, "expected string/null, got number");
    }

    #[test]
    fn an_invalid_pattern_is_reported_once_per_schema_location() {
        let schema = json!({"type": "array", "items": {"type": "string", "pattern": "("}});
        let errors = schema_errors(&json!(["a", "b", "c"]), &schema, &schema, "$");
        assert_eq!(errors.len(), 1);
        assert!(errors[0].1.starts_with("invalid pattern (:"));
    }

    #[test]
    fn schema_definition_fails_closed() {
        let schema = json!({"minimum": 1, "additionalProperties": {"type": "string"}, "properties": {"v": {"type": "integer"}}});
        let errors = schema_definition_errors(&schema, "$");
        let shown: Vec<_> = errors.iter().map(|(p, _)| p.as_str()).collect();
        assert_eq!(
            shown,
            ["$.additionalProperties", "$.minimum", "$.properties.v.type"]
        );
    }

    #[test]
    fn baseline_pure_function() {
        let violation = [Violation::new("r", "s", "m")];
        let issue = json!({"id": "r:s", "rule": "r", "subject": "s", "owner": "o", "review_by": "2026-12-10"});
        let today = NaiveDate::from_ymd_opt(2026, 12, 4).unwrap();
        let out = apply_baseline(&violation, &[&issue], today).unwrap();
        let sizes = (out.new.len(), out.baselined.len(), out.stale.len());
        assert_eq!(
            (sizes, out.expired.len(), out.expiring.len()),
            ((0, 1, 0), 0, 1)
        );
    }

    #[test]
    fn dates_are_strict() {
        assert!(parse_date("2026-12-04").is_some());
        assert!(parse_date("2026-1-4").is_none());
        assert!(parse_date("2026-02-30").is_none());
    }

    #[test]
    fn python_set_and_yaml_readers() {
        let src = "X = 1\nVALID = {\n    \"B b\",  # note\n    'A',\n}\n";
        assert_eq!(
            python_literal_strings(src, "VALID").unwrap().unwrap(),
            ["A", "B b"]
        );
        assert!(python_literal_strings(src, "OTHER").unwrap().is_none());
        assert!(python_literal_strings("V = {1}\n", "V").is_err());
        let escaped = r#"V = {"a\nb", 'it\'s', "t\tq", "back\\slash", "say \"hi\""}"#;
        assert_eq!(
            python_literal_strings(escaped, "V").unwrap().unwrap(),
            ["a\nb", "back\\slash", "it's", "say \"hi\"", "t\tq"]
        );
        assert!(python_literal_strings(r#"V = {"a\qb"}"#, "V").is_err());
        assert_eq!(
            yaml_value("  - archetype: \"Admin Console\"  ", "archetype"),
            Some("\"Admin Console\"")
        );
        assert_eq!(yaml_value("archetypes: x", "archetype"), None);
    }

    #[test]
    fn every_rule_has_a_remedy_entry() {
        for (rule, remedy, hint) in REMEDIES {
            let kinds = ["fix-data", "fix-ontology", "either"];
            assert!(kinds.contains(&remedy), "{rule}");
            assert!(!hint.is_empty(), "{rule}");
        }
    }
}
