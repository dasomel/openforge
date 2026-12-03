//! Shared helpers (port of `ontology/scripts/ontology_common.py`): the JSON-Schema-subset interpreter (D11/D12),
//! mapping resolution, remedies, violations and the baseline.

use std::collections::{BTreeMap, HashSet};
use std::fmt;
use std::path::{Component, Path, PathBuf};

use anyhow::{Result, anyhow, bail};
use chrono::NaiveDate;

use crate::pattern::Pattern;
use crate::value::{OMap, Value, dict_from, loads, obj};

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
// Dates and files
// ---------------------------------------------------------------------------

/// Strict `YYYY-MM-DD`, like Python 3.10's `date.fromisoformat` (and the schema `format: date` check).
pub fn parse_date(text: &str) -> Option<NaiveDate> {
    let b = text.as_bytes();
    let digits = |r: std::ops::Range<usize>| {
        b.get(r.clone())
            .filter(|s| s.iter().all(u8::is_ascii_digit))
            .and_then(|_| text[r].parse::<u32>().ok())
    };
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let (y, m, d) = (digits(0..4)?, digits(5..7)?, digits(8..10)?);
    if y == 0 {
        return None;
    }
    NaiveDate::from_ymd_opt(y as i32, m, d)
}

/// A file that could not be read or parsed, worded like the Python exception it mirrors (`cannot load: ...`).
#[derive(Debug)]
pub struct LoadError(pub String);

impl fmt::Display for LoadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for LoadError {}

pub fn load_json(path: &Path) -> Result<Value, LoadError> {
    let bytes = std::fs::read(path).map_err(|e| {
        let (code, text) = match e.kind() {
            std::io::ErrorKind::NotFound => (2, "No such file or directory"),
            std::io::ErrorKind::PermissionDenied => (13, "Permission denied"),
            _ if path.is_dir() => (21, "Is a directory"),
            _ => return LoadError(e.to_string()),
        };
        LoadError(format!("[Errno {code}] {text}: '{}'", path.display()))
    })?;
    let text = String::from_utf8(bytes)
        .map_err(|e| LoadError(format!("'utf-8' codec can't decode: {}", e.utf8_error())))?;
    loads(&text).map_err(|e| LoadError(e.render(&text)))
}

// ---------------------------------------------------------------------------
// JSON Schema subset (D12): the schemas in ontology/schemas/ ARE the checks.
// ---------------------------------------------------------------------------

const ANNOTATIONS: [&str; 4] = ["$schema", "$id", "title", "description"];
const SUPPORTED_EXTRA: [&str; 12] = [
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

fn supported(key: &str) -> bool {
    ANNOTATIONS.contains(&key) || SUPPORTED_EXTRA.contains(&key) || key == "$ref"
}

pub type SchemaErrors = Vec<(String, String)>;

/// Fail closed: anything `schema_errors` could not enforce (D12) is an error, not a silent no-op.
pub fn schema_definition_errors(schema: &Value, path: &str) -> SchemaErrors {
    let Some(map) = schema.as_dict() else {
        return vec![(path.to_string(), "schema must be an object".to_string())];
    };
    let mut errors = Vec::new();
    for (key, value) in map.iter() {
        if !supported(key) {
            errors.push((
                format!("{path}.{key}"),
                format!("unsupported schema keyword '{key}'"),
            ));
        } else if key == "properties" || key == "$defs" {
            match value.as_dict() {
                Some(subs) => {
                    for (name, sub) in subs.iter() {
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
        } else if key == "additionalProperties" && !matches!(value, Value::Bool(_)) {
            errors.push((
                format!("{path}.{key}"),
                "only boolean 'additionalProperties' is supported".to_string(),
            ));
        } else if key == "type" {
            let names: Vec<&Value> = match value {
                Value::List(items) => items.iter().collect(),
                one => vec![one],
            };
            for name in names {
                if !name.as_str().is_some_and(|n| TYPES.contains(&n)) {
                    errors.push((
                        format!("{path}.type"),
                        format!("unsupported schema type '{}'", name.py_str()),
                    ));
                }
            }
        }
    }
    errors
}

fn type_matches(instance: &Value, name: &str) -> bool {
    matches!(
        (name, instance),
        ("string", Value::Str(_))
            | ("array", Value::List(_))
            | ("object", Value::Dict(_))
            | ("boolean", Value::Bool(_))
            | ("null", Value::Null)
    )
}

fn int_of(value: Option<&Value>) -> i128 {
    match value {
        Some(Value::Int(i)) => *i,
        Some(Value::Bool(b)) => i128::from(*b),
        _ => 0,
    }
}

pub fn schema_errors(instance: &Value, schema: &Value, root: &Value, path: &str) -> SchemaErrors {
    if let Some(reference) = schema.get("$ref") {
        let mut target = Some(root);
        let text = reference.as_str().unwrap_or("");
        for part in text.strip_prefix("#/").unwrap_or(text).split('/') {
            target = target.and_then(|t| t.get(part));
        }
        return match target {
            Some(t) => schema_errors(instance, t, root, path),
            None => vec![(
                path.to_string(),
                format!("unresolvable $ref {}", reference.py_repr()),
            )],
        };
    }
    let mut errors = SchemaErrors::new();
    if let Some(declared) = schema.get("type") {
        let names: Vec<&Value> = match declared {
            Value::List(items) => items.iter().collect(),
            one => vec![one],
        };
        if !names
            .iter()
            .any(|n| n.as_str().is_some_and(|n| type_matches(instance, n)))
        {
            let joined = names
                .iter()
                .map(|n| n.py_str())
                .collect::<Vec<_>>()
                .join("/");
            return vec![(
                path.to_string(),
                format!("expected {joined}, got {}", instance.type_name()),
            )];
        }
    }
    if let Some(constant) = schema.get("const") {
        if instance != constant {
            errors.push((
                path.to_string(),
                format!("must equal {}", constant.py_repr()),
            ));
        }
    }
    if let Some(allowed) = schema.get("enum") {
        if !allowed
            .as_list()
            .is_some_and(|items| items.contains(instance))
        {
            errors.push((
                path.to_string(),
                format!("{} is not one of {}", instance.py_repr(), allowed.py_repr()),
            ));
        }
    }
    if let Value::Str(text) = instance {
        if (text.chars().count() as i128) < int_of(schema.get("minLength")) {
            errors.push((path.to_string(), "must not be empty".to_string()));
        }
        if let Some(pattern) = schema.get("pattern") {
            let source = pattern.as_str().unwrap_or("");
            match Pattern::compile(source) {
                Ok(compiled) if !compiled.is_match(text) => errors.push((
                    path.to_string(),
                    format!("{} does not match {source}", instance.py_repr()),
                )),
                Ok(_) => {}
                Err(why) => errors.push((
                    path.to_string(),
                    format!("unsupported pattern {}: {why}", pattern.py_repr()),
                )),
            }
        }
        if schema.get("format").and_then(Value::as_str) == Some("date")
            && parse_date(text).is_none()
        {
            errors.push((
                path.to_string(),
                format!("{} is not a YYYY-MM-DD date", instance.py_repr()),
            ));
        }
    }
    if let Value::List(items) = instance {
        if (items.len() as i128) < int_of(schema.get("minItems")) {
            errors.push((
                path.to_string(),
                format!(
                    "needs at least {} item(s)",
                    schema.get("minItems").map_or(String::new(), Value::py_str)
                ),
            ));
        }
        if let Some(item_schema) = schema.get("items") {
            for (index, item) in items.iter().enumerate() {
                errors.extend(schema_errors(
                    item,
                    item_schema,
                    root,
                    &format!("{path}[{index}]"),
                ));
            }
        }
    }
    if let Value::Dict(map) = instance {
        for name in schema.list("required") {
            if !name.as_str().is_some_and(|n| map.contains_key(n)) {
                errors.push((
                    path.to_string(),
                    format!("missing required property '{}'", name.py_str()),
                ));
            }
        }
        let props = schema.get("properties");
        for (name, value) in map.iter() {
            if let Some(sub) = props.and_then(|p| p.get(name)) {
                errors.extend(schema_errors(value, sub, root, &format!("{path}.{name}")));
            } else if matches!(schema.get("additionalProperties"), Some(Value::Bool(false))) {
                errors.push((path.to_string(), format!("unexpected property '{name}'")));
            }
        }
    }
    errors
}

// ---------------------------------------------------------------------------
// Mapping path resolution
// ---------------------------------------------------------------------------

/// What a hit needs to remember about its container: only dict parents carry a `source`/`target`.
#[derive(Clone, Debug)]
pub struct Parent {
    pub source: Option<Value>,
    pub target: Option<Value>,
}

/// One value found by a mapping: where, what, its container and the nearest `id`.
#[derive(Clone, Debug)]
pub struct Hit {
    pub path: String,
    pub value: Value,
    pub parent: Option<Parent>,
    pub ctx: Option<String>,
}

/// A node is either a borrowed document value or, for `{keys}`, an owned key string.
#[derive(Clone, Copy)]
enum NodeValue<'a> {
    Ref(&'a Value),
    Key(&'a String),
}

struct Node<'a> {
    path: String,
    value: NodeValue<'a>,
    parent: Option<&'a Value>,
    ctx: Option<String>,
}

fn tokens(path: &str) -> Vec<String> {
    path.replace("[*]", ".[*]")
        .split('.')
        .filter(|t| !t.is_empty() && *t != "$")
        .map(str::to_string)
        .collect()
}

fn id_ctx(item: &Value, fallback: &Option<String>) -> Option<String> {
    match item.get("id") {
        Some(Value::Str(id)) => Some(id.clone()),
        _ => fallback.clone(),
    }
}

/// JSONPath-like subset: `name`, `[*]` (list items), `*` (dict values), `{keys}` (dict keys).
/// Returns (hits, missing) where `missing` counts steps that found no such key/container.
pub fn resolve_json_path(doc: &Value, path: &str) -> (Vec<Hit>, usize) {
    let mut nodes = vec![Node {
        path: "$".into(),
        value: NodeValue::Ref(doc),
        parent: None,
        ctx: None,
    }];
    let mut missing = 0;
    for token in tokens(path) {
        let mut next: Vec<Node> = Vec::new();
        for node in &nodes {
            let NodeValue::Ref(value) = node.value else {
                missing += 1; // a `{keys}` result is a string: nothing below it
                continue;
            };
            match token.as_str() {
                "[*]" => {
                    let Value::List(items) = value else {
                        missing += 1;
                        continue;
                    };
                    for (index, item) in items.iter().enumerate() {
                        next.push(Node {
                            path: format!("{}[{index}]", node.path),
                            value: NodeValue::Ref(item),
                            parent: Some(value),
                            ctx: id_ctx(item, &node.ctx),
                        });
                    }
                }
                "*" | "{keys}" => {
                    let Value::Dict(map) = value else {
                        missing += 1;
                        continue;
                    };
                    for (key, item) in map.iter() {
                        let ctx = match &node.ctx {
                            Some(c) if !c.is_empty() => format!("{c}.{key}"),
                            _ => key.clone(),
                        };
                        let shown = if token == "{keys}" {
                            NodeValue::Key(key)
                        } else {
                            NodeValue::Ref(item)
                        };
                        next.push(Node {
                            path: format!("{}.{key}", node.path),
                            value: shown,
                            parent: Some(value),
                            ctx: Some(ctx),
                        });
                    }
                }
                name => {
                    let Some(item) = value.get(name) else {
                        missing += 1;
                        continue;
                    };
                    next.push(Node {
                        path: format!("{}.{name}", node.path),
                        value: NodeValue::Ref(item),
                        parent: Some(value),
                        ctx: id_ctx(item, &node.ctx),
                    });
                }
            }
        }
        nodes = next;
    }
    let hits = nodes
        .into_iter()
        .map(|n| Hit {
            path: n.path,
            value: match n.value {
                NodeValue::Ref(v) => v.clone(),
                NodeValue::Key(k) => Value::Str(k.clone()),
            },
            parent: n.parent.and_then(Value::as_dict).map(|d| Parent {
                source: d.get("source").cloned(),
                target: d.get("target").cloned(),
            }),
            ctx: n.ctx,
        })
        .collect();
    (hits, missing)
}

/// `os.path.realpath` (non-strict): resolve symlinks component by component, then apply `..` to the resolved path.
pub fn realpath(path: &Path) -> PathBuf {
    enum Part {
        Root(std::ffi::OsString),
        Parent,
        Name(std::ffi::OsString),
    }
    let parts = |p: &Path| -> Vec<Part> {
        p.components()
            .filter_map(|c| match c {
                Component::RootDir | Component::Prefix(_) => {
                    Some(Part::Root(c.as_os_str().to_os_string()))
                }
                Component::CurDir => None,
                Component::ParentDir => Some(Part::Parent),
                Component::Normal(n) => Some(Part::Name(n.to_os_string())),
            })
            .rev()
            .collect()
    };
    let mut pending = parts(path);
    let mut out = PathBuf::new();
    let mut links = 0;
    while let Some(part) = pending.pop() {
        match part {
            Part::Root(root) => out.push(root),
            Part::Parent => {
                out.pop();
            }
            Part::Name(name) => {
                out.push(name);
                if let Ok(target) = std::fs::read_link(&out) {
                    links += 1;
                    if links > 40 {
                        break;
                    }
                    out.pop();
                    if target.is_absolute() {
                        out = PathBuf::new();
                    }
                    pending.extend(parts(&target));
                }
            }
        }
    }
    out
}

/// True when a mapping `source` is absolute or resolves outside `root` (e.g. via `..`).
pub fn source_escapes(root: &Path, source: &str) -> bool {
    if Path::new(source).is_absolute() {
        return true;
    }
    let base = realpath(root);
    !realpath(&base.join(source)).starts_with(&base)
}

fn fnmatch(pattern: &[char], name: &[char]) -> bool {
    match pattern.split_first() {
        None => name.is_empty(),
        Some(('*', rest)) => (0..=name.len()).any(|n| fnmatch(rest, &name[n..])),
        Some(('?', rest)) => !name.is_empty() && fnmatch(rest, &name[1..]),
        Some(('[', rest)) => {
            let Some(close) = rest.iter().skip(1).position(|c| *c == ']').map(|p| p + 1) else {
                return name.first() == Some(&'[') && fnmatch(rest, &name[1..]);
            };
            let (set, after) = (&rest[..close], &rest[close + 1..]);
            let (negated, set) = match set.split_first() {
                Some(('!', s)) => (true, s),
                _ => (false, set),
            };
            let Some(&c) = name.first() else { return false };
            let mut hit = false;
            let mut i = 0;
            while i < set.len() {
                if set.get(i + 1) == Some(&'-') && i + 2 < set.len() {
                    hit |= (set[i]..=set[i + 2]).contains(&c);
                    i += 3;
                } else {
                    hit |= set[i] == c;
                    i += 1;
                }
            }
            hit != negated && fnmatch(after, &name[1..])
        }
        Some((c, rest)) => name.first() == Some(c) && fnmatch(rest, &name[1..]),
    }
}

/// `Path.glob` for patterns made of literal and wildcard segments (`*`, `?`, `[...]`); `**` is not supported (D33).
fn glob(root: &Path, pattern: &str) -> Vec<PathBuf> {
    let mut current = vec![root.to_path_buf()];
    for segment in pattern.split('/').filter(|s| !s.is_empty() && *s != ".") {
        let mut next = Vec::new();
        for dir in &current {
            if segment.contains(['*', '?', '[']) {
                let pat: Vec<char> = segment.chars().collect();
                if let Ok(entries) = std::fs::read_dir(dir) {
                    for entry in entries.flatten() {
                        let name: Vec<char> = entry.file_name().to_string_lossy().chars().collect();
                        if fnmatch(&pat, &name) {
                            next.push(entry.path());
                        }
                    }
                }
            } else if dir.join(segment).exists() {
                next.push(dir.join(segment));
            }
        }
        current = next;
    }
    current
}

fn rel_parts(root: &Path, file: &Path) -> Vec<String> {
    file.strip_prefix(root)
        .unwrap_or(file)
        .components()
        .map(|c| c.as_os_str().to_string_lossy().into_owned())
        .collect()
}

pub fn source_files(root: &Path, source: &str) -> Vec<PathBuf> {
    if source.contains(['*', '?', '[']) {
        let mut files: Vec<PathBuf> = glob(root, source)
            .into_iter()
            .filter(|p| p.is_file())
            .collect();
        files.sort_by_key(|p| rel_parts(root, p));
        return files;
    }
    let target = root.join(source);
    if target.exists() {
        vec![target]
    } else {
        Vec::new()
    }
}

/// Python `str.splitlines()`.
fn splitlines(text: &str) -> Vec<&str> {
    let mut lines = Vec::new();
    let (mut start, mut chars) = (0, text.char_indices().peekable());
    while let Some((i, c)) = chars.next() {
        if matches!(
            c,
            '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}'
                ..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
        ) {
            lines.push(&text[start..i]);
            start = i + c.len_utf8();
            if c == '\r' && chars.peek().is_some_and(|(_, n)| *n == '\n') {
                chars.next();
                start += 1;
            }
        }
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `^\s*(?:-\s+)?KEY:\s*(.*?)\s*$` -> the captured value.
fn yaml_value<'a>(line: &'a str, key: &str) -> Option<&'a str> {
    let body = line.trim_start_matches(py_space);
    let mut tries = vec![body];
    if let Some(rest) = body.strip_prefix('-') {
        if rest.starts_with(py_space) {
            tries.insert(0, rest.trim_start_matches(py_space));
        }
    }
    tries.into_iter().find_map(|t| {
        t.strip_prefix(key)?
            .strip_prefix(':')
            .map(|v| v.trim_matches(py_space))
    })
}

/// `ast.walk` + `literal_eval` for `NAME = {...}` / `[...]` / `(...)` made of string literals (D33).
fn python_literal_strings(source: &str, name: &str) -> Result<Option<Vec<String>>> {
    let mut best: Option<(usize, usize)> = None; // (indent, byte offset after `=`)
    let mut offset = 0;
    for line in source.split_inclusive('\n') {
        let body = line.trim_start();
        let indent = line.len() - body.len();
        if let Some(rest) = body.strip_prefix(name) {
            let after = rest.trim_start();
            if after.starts_with('=')
                && !after.starts_with("==")
                && best.is_none_or(|(i, _)| indent < i)
            {
                best = Some((indent, offset + line.len() - after.len() + 1));
            }
        }
        offset += line.len();
    }
    let Some((_, at)) = best else { return Ok(None) };
    let chars: Vec<char> = source[at..].chars().collect();
    let mut i = 0;
    let skip = |i: &mut usize| {
        while *i < chars.len() {
            if chars[*i] == '#' {
                while *i < chars.len() && chars[*i] != '\n' {
                    *i += 1;
                }
            } else if chars[*i].is_whitespace() {
                *i += 1;
            } else {
                break;
            }
        }
    };
    skip(&mut i);
    let (close, is_set) = match chars.get(i) {
        Some('{') => ('}', true),
        Some('[') => (']', false),
        Some('(') => (')', false),
        _ => bail!("{name}: not a set, list or tuple literal"),
    };
    i += 1;
    let mut items: Vec<String> = Vec::new();
    loop {
        skip(&mut i);
        match chars.get(i) {
            Some(c) if *c == close => break,
            Some('"' | '\'') => {
                let mut value = String::new();
                while let Some(&quote @ ('"' | '\'')) = chars.get(i) {
                    i += 1;
                    loop {
                        match chars.get(i) {
                            None | Some('\n') => bail!("{name}: unterminated string literal"),
                            Some('\\') => {
                                value.push(match chars.get(i + 1) {
                                    Some('n') => '\n',
                                    Some('t') => '\t',
                                    Some(c) => *c,
                                    None => bail!("{name}: bad escape"),
                                });
                                i += 2;
                            }
                            Some(c) if *c == quote => break,
                            Some(c) => {
                                value.push(*c);
                                i += 1;
                            }
                        }
                    }
                    i += 1;
                    skip(&mut i);
                }
                items.push(value);
                match chars.get(i) {
                    Some(',') => i += 1,
                    Some(c) if *c == close => {}
                    _ => bail!("{name}: unsupported element in literal"),
                }
            }
            _ => bail!("{name}: unsupported element in literal"),
        }
    }
    i += 1;
    while i < chars.len() && chars[i] != '\n' {
        if chars[i] == '#' {
            break;
        }
        if !chars[i].is_whitespace() {
            bail!("{name}: not a plain literal");
        }
        i += 1;
    }
    items.sort();
    if is_set {
        items.dedup();
    }
    Ok(Some(items))
}

/// Resolve one concept mapping against the registry. Returns (hits, missing, files_found).
pub fn resolve_mapping(root: &Path, mapping: &Value) -> Result<(Vec<Hit>, usize, usize)> {
    let kind = mapping
        .get("kind")
        .and_then(Value::as_str)
        .unwrap_or("json");
    let (source, path) = (mapping.s("source"), mapping.s("path"));
    let files = source_files(root, source);
    let mut hits = Vec::new();
    let mut missing = 0;
    for file in &files {
        let rel = rel_parts(root, file).join("/");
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
                let text = std::fs::read_to_string(file)
                    .map_err(|e| anyhow!("{}: {e}", file.display()))?;
                let mut ctx: Option<String> = None;
                for (number, line) in splitlines(&text).into_iter().enumerate() {
                    if let Some(id) =
                        yaml_value(line, "id").filter(|v| !v.is_empty() && !v.contains(py_space))
                    {
                        ctx = Some(id.trim_matches(['"', '\'']).to_string());
                    }
                    if let Some(value) = yaml_value(line, path) {
                        let value = value
                            .split(" #")
                            .next()
                            .unwrap_or("")
                            .trim_matches(['"', '\'', ' ']);
                        hits.push(Hit {
                            path: format!("{rel}:line {}", number + 1),
                            value: Value::Str(value.to_string()),
                            parent: None,
                            ctx: ctx.clone(),
                        });
                    }
                }
            }
            "python-set" => {
                let text = std::fs::read_to_string(file)
                    .map_err(|e| anyhow!("{}: {e}", file.display()))?;
                match python_literal_strings(&text, path)? {
                    Some(values) => hits.extend(values.into_iter().map(|v| Hit {
                        path: format!("{rel}:{path}"),
                        value: Value::Str(v),
                        parent: None,
                        ctx: None,
                    })),
                    None => missing += 1,
                }
            }
            "adr-dir" => {
                let mut names: Vec<String> = std::fs::read_dir(file)
                    .map_err(|e| anyhow!("{}: {e}", file.display()))?
                    .flatten()
                    .filter(|e| e.path().is_file())
                    .map(|e| e.file_name().to_string_lossy().into_owned())
                    .collect();
                names.sort();
                hits.extend(names.into_iter().map(|n| Hit {
                    path: format!("{rel}/{n}"),
                    value: Value::Str(n),
                    parent: None,
                    ctx: None,
                }));
            }
            _ => {}
        }
    }
    Ok((hits, missing, files.len()))
}

// ---------------------------------------------------------------------------
// Relations (typed view over a schema-validated relations.json entry)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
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
    pub fn from_value(v: &Value) -> Result<Relation> {
        let flag = |k: &str| matches!(v.get(k), Some(Value::Bool(true)));
        let strings = |k: &str| {
            v.list(k)
                .iter()
                .filter_map(|s| s.as_str().map(str::to_string))
                .collect()
        };
        if v.get("id").and_then(Value::as_str).is_none() {
            bail!("relation without an id");
        }
        Ok(Relation {
            id: v.s("id").to_string(),
            inverse: v.s("inverse").to_string(),
            symmetric: flag("symmetric"),
            transitive: flag("transitive"),
            asymmetric: flag("asymmetric"),
            irreflexive: flag("irreflexive"),
            propagates_impact: v.s("propagates_impact").to_string(),
            implies_dependency: flag("implies_dependency"),
            source_concepts: strings("source_concepts"),
            target_concepts: strings("target_concepts"),
            usage: v.s("usage").to_string(),
        })
    }

    pub fn concepts(&self, side: &str) -> &[String] {
        if side == "source" {
            &self.source_concepts
        } else {
            &self.target_concepts
        }
    }
}

pub fn relation_map(items: &[Value]) -> Result<OMap<Relation>> {
    let mut map = OMap::new();
    for item in items {
        let rel = Relation::from_value(item)?;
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
}

#[derive(Default)]
pub struct Baseline {
    pub new: Vec<Value>,
    pub baselined: Vec<Value>,
    pub stale: Vec<Value>,
    pub expired: Vec<Value>,
    pub expiring: Vec<Value>,
}

impl Baseline {
    pub fn is_ok(&self) -> bool {
        self.new.is_empty() && self.stale.is_empty() && self.expired.is_empty()
    }

    pub fn put_into(self, map: &mut OMap<Value>) {
        for (key, rows) in [
            ("new", self.new),
            ("baselined", self.baselined),
            ("stale", self.stale),
            ("expired", self.expired),
            ("expiring", self.expiring),
        ] {
            map.insert(key.to_string(), Value::List(rows));
        }
    }

    /// `{rule: {"new": n, "baselined": n}}` over the new and baselined rows.
    pub fn rules(&self) -> Value {
        let mut counts: BTreeMap<&str, (usize, usize)> = BTreeMap::new();
        for row in &self.new {
            counts.entry(row.s("rule")).or_default().0 += 1;
        }
        for row in &self.baselined {
            counts.entry(row.s("rule")).or_default().1 += 1;
        }
        let mut map = OMap::new();
        for (rule, (new, baselined)) in counts {
            map.insert(
                rule.to_string(),
                obj([("new", new.into()), ("baselined", baselined.into())]),
            );
        }
        Value::Dict(map)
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
    let issue_key = |i: &Value| format!("{}:{}", i.s("rule"), i.s("subject"));
    let issue_keys: HashSet<String> = issues.iter().map(|i| issue_key(i)).collect();
    let mut out = Baseline::default();
    for (key, group) in &by_key {
        let bucket = if issue_keys.contains(key) {
            &mut out.baselined
        } else {
            &mut out.new
        };
        for violation in group {
            let (remedy, hint) = remedy_for(&violation.rule);
            bucket.push(obj([
                ("key", key.as_str().into()),
                ("rule", violation.rule.as_str().into()),
                ("subject", violation.subject.as_str().into()),
                ("message", violation.message.as_str().into()),
                ("remedy", remedy.into()),
                ("hint", hint.into()),
            ]));
        }
    }
    let mut sorted: Vec<&&Value> = issues.iter().collect();
    sorted.sort_by(|a, b| a.s("id").cmp(b.s("id")));
    for issue in sorted {
        let key = issue_key(issue);
        let review_by = parse_date(issue.s("review_by")).ok_or_else(|| {
            anyhow!(
                "invalid isoformat string: {}",
                issue.get("review_by").map_or("None".into(), Value::py_repr)
            )
        })?;
        let entry = Value::Dict(dict_from([
            ("id", issue.s("id").into()),
            ("key", key.as_str().into()),
            ("owner", issue.s("owner").into()),
            ("review_by", issue.s("review_by").into()),
        ]));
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
    use super::*;

    fn doc(text: &str) -> Value {
        loads(text).unwrap()
    }

    #[test]
    fn resolver_paths_and_ctx() {
        let d = doc(
            r#"{"items": [{"id": "a", "tags": ["x", "y"], "sub": {"k1": "v1", "k2": "v2"}}, {"id": "b", "tags": []}]}"#,
        );
        let values = |p: &str| {
            resolve_json_path(&d, p)
                .0
                .into_iter()
                .map(|h| h.value.py_str())
                .collect::<Vec<_>>()
        };
        assert_eq!(values("$.items[*].id"), ["a", "b"]);
        assert_eq!(values("$.items[*].tags[*]"), ["x", "y"]);
        assert_eq!(values("$.items[*].sub.*"), ["v1", "v2"]);
        assert_eq!(values("$.items[*].sub.{keys}"), ["k1", "k2"]);
        let (hits, missing) = resolve_json_path(&d, "$.items[*].sub.*");
        assert_eq!(missing, 1); // item b has no `sub`
        assert_eq!(
            hits.iter()
                .map(|h| h.ctx.clone().unwrap())
                .collect::<Vec<_>>(),
            ["a.k1", "a.k2"]
        );
    }

    #[test]
    fn schema_keywords_enum_pattern_date_and_additional_properties() {
        let schema = doc(
            r#"{"type": "object", "additionalProperties": false, "required": ["id", "review_by"],
                "properties": {"id": {"type": "string", "minLength": 1, "pattern": "^[a-z]+$"},
                               "review_by": {"type": "string", "format": "date"}, "n": {"enum": ["a", "b"]}}}"#,
        );
        assert!(schema_definition_errors(&schema, "$").is_empty());
        let bad = doc(r#"{"id": "A1", "review_by": "2027-13-40", "n": "c", "extra": 1}"#);
        let errors = schema_errors(&bad, &schema, &schema, "$");
        let paths: Vec<_> = errors.iter().map(|(p, m)| format!("{p} {m}")).collect();
        assert_eq!(
            paths,
            [
                "$.id 'A1' does not match ^[a-z]+$",
                "$.review_by '2027-13-40' is not a YYYY-MM-DD date",
                "$.n 'c' is not one of ['a', 'b']",
                "$ unexpected property 'extra'"
            ]
        );
        let missing = schema_errors(&doc("{}"), &schema, &schema, "$");
        assert_eq!(missing[0].1, "missing required property 'id'");
        assert_eq!(
            schema_errors(
                &doc("1"),
                &doc(r#"{"type": ["string", "null"]}"#),
                &schema,
                "$"
            )[0]
            .1,
            "expected string/null, got int"
        );
    }

    #[test]
    fn schema_definition_fails_closed() {
        let errors = schema_definition_errors(
            &doc(
                r#"{"minimum": 1, "additionalProperties": {"type": "string"}, "properties": {"v": {"type": "integer"}}}"#,
            ),
            "$",
        );
        let shown: Vec<_> = errors.iter().map(|(p, _)| p.as_str()).collect();
        assert_eq!(
            shown,
            ["$.minimum", "$.additionalProperties", "$.properties.v.type"]
        );
    }

    #[test]
    fn baseline_pure_function() {
        let violation = [Violation::new("r", "s", "m")];
        let issue = doc(
            r#"{"id": "r:s", "rule": "r", "subject": "s", "owner": "o", "review_by": "2026-12-10"}"#,
        );
        let out = apply_baseline(
            &violation,
            &[&issue],
            NaiveDate::from_ymd_opt(2026, 12, 4).unwrap(),
        )
        .unwrap();
        assert_eq!(
            (
                out.new.len(),
                out.baselined.len(),
                out.stale.len(),
                out.expired.len(),
                out.expiring.len()
            ),
            (0, 1, 0, 0, 1)
        );
    }

    #[test]
    fn dates_are_strict() {
        assert!(parse_date("2026-12-04").is_some());
        assert!(parse_date("2026-1-4").is_none());
        assert!(parse_date("2026-02-30").is_none());
        assert!(parse_date("0000-01-01").is_none());
    }

    #[test]
    fn python_set_and_yaml_readers() {
        let src = "X = 1\nVALID = {\n    \"B b\",  # note\n    'A',\n}\n";
        assert_eq!(
            python_literal_strings(src, "VALID").unwrap().unwrap(),
            ["A", "B b"]
        );
        assert!(python_literal_strings(src, "OTHER").unwrap().is_none());
        assert_eq!(
            yaml_value("  - archetype: \"Admin Console\"  ", "archetype"),
            Some("\"Admin Console\"")
        );
        assert_eq!(yaml_value("archetypes: x", "archetype"), None);
    }

    #[test]
    fn every_rule_has_a_remedy_entry() {
        for (rule, remedy, hint) in REMEDIES {
            assert!(
                ["fix-data", "fix-ontology", "either"].contains(&remedy),
                "{rule}"
            );
            assert!(!hint.is_empty(), "{rule}");
        }
    }
}
