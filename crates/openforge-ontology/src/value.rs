//! JSON value model that behaves like Python's `json` module (D31, D32).
//!
//! Byte-identical output with the Python engine needs three things `serde_json::Value` does not give: dict
//! insertion order, Python `repr()` of arbitrary values (it appears in violation messages) and `json.dumps` layout.

use std::collections::HashMap;
use std::fmt::Write as _;

/// Insertion-ordered string map. Re-inserting a key replaces the value and keeps the first position, like a Python dict.
#[derive(Clone, Debug)]
pub struct OMap<V> {
    entries: Vec<(String, V)>,
    index: HashMap<String, usize>,
}

impl<V> Default for OMap<V> {
    fn default() -> Self {
        Self {
            entries: Vec::new(),
            index: HashMap::new(),
        }
    }
}

impl<V> OMap<V> {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn insert(&mut self, key: String, value: V) {
        match self.index.get(&key) {
            Some(&at) => self.entries[at].1 = value,
            None => {
                self.index.insert(key.clone(), self.entries.len());
                self.entries.push((key, value));
            }
        }
    }

    pub fn get(&self, key: &str) -> Option<&V> {
        self.index.get(key).map(|&at| &self.entries[at].1)
    }

    pub fn contains_key(&self, key: &str) -> bool {
        self.index.contains_key(key)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&String, &V)> {
        self.entries.iter().map(|(k, v)| (k, v))
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

#[derive(Clone, Debug)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i128),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Dict(OMap<Value>),
}

impl PartialEq for Value {
    /// Python `==`: `True == 1 == 1.0`, dicts compare without regard to order.
    fn eq(&self, other: &Self) -> bool {
        use Value::*;
        match (self, other) {
            (Null, Null) => true,
            (Str(a), Str(b)) => a == b,
            (List(a), List(b)) => a == b,
            (Dict(a), Dict(b)) => a.len() == b.len() && a.iter().all(|(k, v)| b.get(k) == Some(v)),
            _ => match (self.number(), other.number()) {
                (Some(a), Some(b)) => a == b,
                _ => false,
            },
        }
    }
}

impl Value {
    fn number(&self) -> Option<f64> {
        match self {
            Value::Bool(b) => Some(f64::from(u8::from(*b))),
            Value::Int(i) => Some(*i as f64),
            Value::Float(f) => Some(*f),
            _ => None,
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(s) => Some(s),
            _ => None,
        }
    }

    pub fn as_list(&self) -> Option<&[Value]> {
        match self {
            Value::List(items) => Some(items),
            _ => None,
        }
    }

    pub fn as_dict(&self) -> Option<&OMap<Value>> {
        match self {
            Value::Dict(map) => Some(map),
            _ => None,
        }
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.as_dict().and_then(|map| map.get(key))
    }

    /// String field, or "" when absent or not a string. Only used on fields a schema already guarantees.
    pub fn s(&self, key: &str) -> &str {
        self.get(key).and_then(Value::as_str).unwrap_or("")
    }

    /// List field, or empty when absent or not a list.
    pub fn list(&self, key: &str) -> &[Value] {
        self.get(key).and_then(Value::as_list).unwrap_or(&[])
    }

    pub fn is_truthy(&self) -> bool {
        match self {
            Value::Null => false,
            Value::Bool(b) => *b,
            Value::Int(i) => *i != 0,
            Value::Float(f) => *f != 0.0,
            Value::Str(s) => !s.is_empty(),
            Value::List(l) => !l.is_empty(),
            Value::Dict(d) => !d.is_empty(),
        }
    }

    /// Python `type(x).__name__`.
    pub fn type_name(&self) -> &'static str {
        match self {
            Value::Null => "NoneType",
            Value::Bool(_) => "bool",
            Value::Int(_) => "int",
            Value::Float(_) => "float",
            Value::Str(_) => "str",
            Value::List(_) => "list",
            Value::Dict(_) => "dict",
        }
    }

    /// Python `str(x)`.
    pub fn py_str(&self) -> String {
        match self {
            Value::Str(s) => s.clone(),
            other => other.py_repr(),
        }
    }

    /// Python `repr(x)`.
    pub fn py_repr(&self) -> String {
        match self {
            Value::Null => "None".into(),
            Value::Bool(true) => "True".into(),
            Value::Bool(false) => "False".into(),
            Value::Int(i) => i.to_string(),
            Value::Float(f) => float_repr(*f),
            Value::Str(s) => str_repr(s),
            Value::List(items) => format!(
                "[{}]",
                items
                    .iter()
                    .map(Value::py_repr)
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
            Value::Dict(map) => {
                format!(
                    "{{{}}}",
                    map.iter()
                        .map(|(k, v)| format!("{}: {}", str_repr(k), v.py_repr()))
                        .collect::<Vec<_>>()
                        .join(", ")
                )
            }
        }
    }
}

impl From<&str> for Value {
    fn from(s: &str) -> Self {
        Value::Str(s.to_string())
    }
}
impl From<String> for Value {
    fn from(s: String) -> Self {
        Value::Str(s)
    }
}
impl From<bool> for Value {
    fn from(b: bool) -> Self {
        Value::Bool(b)
    }
}
impl From<usize> for Value {
    fn from(n: usize) -> Self {
        Value::Int(n as i128)
    }
}
impl From<Vec<Value>> for Value {
    fn from(items: Vec<Value>) -> Self {
        Value::List(items)
    }
}

/// Build a dict value from `(key, value)` pairs.
pub fn obj<const N: usize>(pairs: [(&str, Value); N]) -> Value {
    Value::Dict(dict_from(pairs))
}

pub fn dict_from<const N: usize>(pairs: [(&str, Value); N]) -> OMap<Value> {
    let mut map = OMap::new();
    for (k, v) in pairs {
        map.insert(k.to_string(), v);
    }
    map
}

pub fn str_list<S: AsRef<str>>(items: impl IntoIterator<Item = S>) -> Value {
    Value::List(
        items
            .into_iter()
            .map(|s| Value::Str(s.as_ref().to_string()))
            .collect(),
    )
}

// ---------------------------------------------------------------------------
// Python repr
// ---------------------------------------------------------------------------

fn printable(c: char) -> bool {
    let n = c as u32;
    !(c.is_control()
        || (c.is_whitespace() && c != ' ')
        || matches!(n, 0xad | 0x200b..=0x200f | 0x2028..=0x202e | 0x2060..=0x2064 | 0xfeff | 0xe000..=0xf8ff | 0xf0000..)
        || n == 0x1680)
}

/// Python `repr(str)`. "Printable" is approximated (no Unicode category tables in std); D32 notes the gap.
fn str_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if printable(c) => out.push(c),
            c => {
                let n = c as u32;
                let _ = if n <= 0xff {
                    write!(out, "\\x{n:02x}")
                } else if n <= 0xffff {
                    write!(out, "\\u{n:04x}")
                } else {
                    write!(out, "\\U{n:08x}")
                };
            }
        }
    }
    out.push(quote);
    out
}

/// Python `repr(float)`: shortest round-trip digits, scientific notation when the exponent is < -4 or >= 16.
fn float_repr(f: f64) -> String {
    if f.is_nan() {
        return "nan".into();
    }
    if f.is_infinite() {
        return if f > 0.0 { "inf" } else { "-inf" }.into();
    }
    let sci = format!("{:e}", f.abs());
    let (mantissa, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    let sign = if f.is_sign_negative() { "-" } else { "" };
    if !(-4..16).contains(&exp) {
        let frac = if digits.len() > 1 {
            format!(".{}", &digits[1..])
        } else {
            String::new()
        };
        return format!(
            "{sign}{}{frac}e{}{:02}",
            &digits[..1],
            if exp < 0 { '-' } else { '+' },
            exp.abs()
        );
    }
    let point = exp + 1; // digits before the decimal point
    let body = if point <= 0 {
        format!("0.{}{digits}", "0".repeat((-point) as usize))
    } else if point as usize >= digits.len() {
        format!("{digits}{}.0", "0".repeat(point as usize - digits.len()))
    } else {
        format!(
            "{}.{}",
            &digits[..point as usize],
            &digits[point as usize..]
        )
    };
    format!("{sign}{body}")
}

// ---------------------------------------------------------------------------
// json.dumps
// ---------------------------------------------------------------------------

fn dump_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            c => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
        }
    }
    out.push('"');
}

fn dump(value: &Value, indent: Option<usize>, level: usize, out: &mut String) {
    let newline = |out: &mut String, level: usize| {
        if let Some(width) = indent {
            out.push('\n');
            out.push_str(&" ".repeat(width * level));
        }
    };
    let item_sep = if indent.is_some() { "," } else { ", " };
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(i) => out.push_str(&i.to_string()),
        Value::Float(f) if f.is_nan() => out.push_str("NaN"),
        Value::Float(f) if f.is_infinite() => {
            out.push_str(if *f > 0.0 { "Infinity" } else { "-Infinity" })
        }
        Value::Float(f) => out.push_str(&float_repr(*f)),
        Value::Str(s) => dump_str(s, out),
        Value::List(items) if items.is_empty() => out.push_str("[]"),
        Value::List(items) => {
            out.push('[');
            for (n, item) in items.iter().enumerate() {
                if n > 0 {
                    out.push_str(item_sep);
                }
                newline(out, level + 1);
                dump(item, indent, level + 1, out);
            }
            newline(out, level);
            out.push(']');
        }
        Value::Dict(map) if map.is_empty() => out.push_str("{}"),
        Value::Dict(map) => {
            let mut keys: Vec<&String> = map.iter().map(|(k, _)| k).collect();
            keys.sort();
            out.push('{');
            for (n, key) in keys.into_iter().enumerate() {
                if n > 0 {
                    out.push_str(item_sep);
                }
                newline(out, level + 1);
                dump_str(key, out);
                out.push_str(": ");
                dump(map.get(key).unwrap_or(&Value::Null), indent, level + 1, out);
            }
            newline(out, level);
            out.push('}');
        }
    }
}

/// `json.dumps(value, sort_keys=True, ensure_ascii=True)` with `indent=2` when `pretty`, else the default separators.
pub fn dumps(value: &Value, pretty: bool) -> String {
    let mut out = String::new();
    dump(value, pretty.then_some(2), 0, &mut out);
    out
}

// ---------------------------------------------------------------------------
// json.loads
// ---------------------------------------------------------------------------

/// A parse failure worded like Python's `json.JSONDecodeError`.
#[derive(Debug)]
pub struct JsonError {
    msg: &'static str,
    pos: usize,
}

impl JsonError {
    pub fn render(&self, src: &str) -> String {
        let pos = self.pos.min(src.len());
        let prefix = &src[..pos];
        let chars = prefix.chars().count();
        let line = prefix.matches('\n').count() + 1;
        let col = match prefix.rfind('\n') {
            Some(at) => prefix[at + 1..].chars().count() + 1,
            None => chars + 1,
        };
        format!("{}: line {line} column {col} (char {chars})", self.msg)
    }
}

struct Parser<'a> {
    src: &'a str,
    bytes: &'a [u8],
}

type PResult<T> = Result<T, JsonError>;

/// D36: containers nest at most this deep; the parser recurses, so unbounded input would overflow the stack.
const MAX_DEPTH: usize = 256;

impl Parser<'_> {
    fn err<T>(&self, msg: &'static str, pos: usize) -> PResult<T> {
        Err(JsonError { msg, pos })
    }

    fn ws(&self, mut at: usize) -> usize {
        while matches!(self.bytes.get(at), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            at += 1;
        }
        at
    }

    fn value(&self, at: usize, depth: usize) -> PResult<(Value, usize)> {
        if matches!(self.bytes.get(at), Some(b'{' | b'[')) && depth >= MAX_DEPTH {
            return self.err("Maximum nesting depth exceeded", at);
        }
        let rest = &self.src[at..];
        match self.bytes.get(at) {
            Some(b'"') => self.string(at + 1).map(|(s, end)| (Value::Str(s), end)),
            Some(b'{') => self.object(at + 1, depth + 1),
            Some(b'[') => self.array(at + 1, depth + 1),
            Some(b'n') if rest.starts_with("null") => Ok((Value::Null, at + 4)),
            Some(b't') if rest.starts_with("true") => Ok((Value::Bool(true), at + 4)),
            Some(b'f') if rest.starts_with("false") => Ok((Value::Bool(false), at + 5)),
            Some(b'N') if rest.starts_with("NaN") => Ok((Value::Float(f64::NAN), at + 3)),
            Some(b'I') if rest.starts_with("Infinity") => Ok((Value::Float(f64::INFINITY), at + 8)),
            Some(b'-') if rest.starts_with("-Infinity") => {
                Ok((Value::Float(f64::NEG_INFINITY), at + 9))
            }
            _ => self.number(at),
        }
    }

    fn number(&self, at: usize) -> PResult<(Value, usize)> {
        let digits = |mut i: usize| {
            while self.bytes.get(i).is_some_and(u8::is_ascii_digit) {
                i += 1;
            }
            i
        };
        let mut end = at;
        if self.bytes.get(end) == Some(&b'-') {
            end += 1;
        }
        match self.bytes.get(end) {
            Some(b'0') => end += 1,
            Some(b'1'..=b'9') => end = digits(end),
            _ => return self.err("Expecting value", at),
        }
        let mut float = false;
        if self.bytes.get(end) == Some(&b'.')
            && self.bytes.get(end + 1).is_some_and(u8::is_ascii_digit)
        {
            end = digits(end + 1);
            float = true;
        }
        if matches!(self.bytes.get(end), Some(b'e' | b'E')) {
            let mut at_exp = end + 1;
            if matches!(self.bytes.get(at_exp), Some(b'+' | b'-')) {
                at_exp += 1;
            }
            if self.bytes.get(at_exp).is_some_and(u8::is_ascii_digit) {
                end = digits(at_exp);
                float = true;
            }
        }
        let text = &self.src[at..end];
        let value = match (float, text.parse::<i128>()) {
            (false, Ok(i)) => Value::Int(i),
            _ => Value::Float(text.parse::<f64>().unwrap_or(f64::NAN)),
        };
        Ok((value, end))
    }

    /// `at` is just past the opening quote. Returns the string and the index after the closing quote.
    fn string(&self, at: usize) -> PResult<(String, usize)> {
        let begin = at - 1;
        let mut out = String::new();
        let mut i = at;
        loop {
            let Some(&b) = self.bytes.get(i) else {
                return self.err("Unterminated string starting at", begin);
            };
            match b {
                b'"' => return Ok((out, i + 1)),
                b'\\' => {
                    let Some(&esc) = self.bytes.get(i + 1) else {
                        return self.err("Unterminated string starting at", begin);
                    };
                    i += 2;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let (unit, next) = self.hex4(i, i - 2)?;
                            i = next;
                            let mut code = unit;
                            if (0xd800..0xdc00).contains(&unit) && self.src[i..].starts_with("\\u")
                            {
                                let (low, next) = self.hex4(i + 2, i)?;
                                if (0xdc00..0xe000).contains(&low) {
                                    code = 0x10000 + ((unit - 0xd800) << 10) + (low - 0xdc00);
                                    i = next;
                                }
                            }
                            out.push(char::from_u32(code).unwrap_or('\u{fffd}'));
                        }
                        _ => return self.err("Invalid \\escape", i - 2),
                    }
                }
                0..=0x1f => return self.err("Invalid control character at", i),
                _ => {
                    let c = self.src[i..].chars().next().unwrap_or('\u{fffd}');
                    out.push(c);
                    i += c.len_utf8();
                }
            }
        }
    }

    fn hex4(&self, at: usize, report: usize) -> PResult<(u32, usize)> {
        match self.src.get(at..at + 4).and_then(|h| {
            if h.bytes().all(|b| b.is_ascii_hexdigit()) {
                u32::from_str_radix(h, 16).ok()
            } else {
                None
            }
        }) {
            Some(code) => Ok((code, at + 4)),
            None => self.err("Invalid \\uXXXX escape", report + 1),
        }
    }

    fn object(&self, at: usize, depth: usize) -> PResult<(Value, usize)> {
        let mut map = OMap::new();
        let mut i = self.ws(at);
        if self.bytes.get(i) == Some(&b'}') {
            return Ok((Value::Dict(map), i + 1));
        }
        loop {
            if self.bytes.get(i) != Some(&b'"') {
                return self.err("Expecting property name enclosed in double quotes", i);
            }
            let (key, next) = self.string(i + 1)?;
            i = self.ws(next);
            if self.bytes.get(i) != Some(&b':') {
                return self.err("Expecting ':' delimiter", i);
            }
            i = self.ws(i + 1);
            let (value, next) = self.value(i, depth)?;
            map.insert(key, value);
            i = self.ws(next);
            match self.bytes.get(i) {
                Some(b'}') => return Ok((Value::Dict(map), i + 1)),
                Some(b',') => i = self.ws(i + 1),
                _ => return self.err("Expecting ',' delimiter", i),
            }
        }
    }

    fn array(&self, at: usize, depth: usize) -> PResult<(Value, usize)> {
        let mut items = Vec::new();
        let mut i = self.ws(at);
        if self.bytes.get(i) == Some(&b']') {
            return Ok((Value::List(items), i + 1));
        }
        loop {
            let (value, next) = self.value(i, depth)?;
            items.push(value);
            i = self.ws(next);
            match self.bytes.get(i) {
                Some(b']') => return Ok((Value::List(items), i + 1)),
                Some(b',') => i = self.ws(i + 1),
                _ => return self.err("Expecting ',' delimiter", i),
            }
        }
    }
}

/// `json.loads`: NaN/Infinity accepted, duplicate keys keep the last value, a leading BOM is an error.
pub fn loads(src: &str) -> Result<Value, JsonError> {
    let parser = Parser {
        src,
        bytes: src.as_bytes(),
    };
    if src.starts_with('\u{feff}') {
        return Err(JsonError {
            msg: "Unexpected UTF-8 BOM (decode using utf-8-sig)",
            pos: 0,
        });
    }
    let (value, end) = parser.value(parser.ws(0), 0)?;
    let end = parser.ws(end);
    if end != src.len() {
        return parser.err("Extra data", end);
    }
    Ok(value)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dumps_matches_python_layout() {
        let v = obj([
            ("b", Value::List(vec![1usize.into(), Value::List(vec![])])),
            ("a", obj([])),
            ("é", "x\"\u{1f600}".into()),
        ]);
        assert_eq!(
            dumps(&v, true),
            "{\n  \"a\": {},\n  \"b\": [\n    1,\n    []\n  ],\n  \"\\u00e9\": \"x\\\"\\ud83d\\ude00\"\n}"
        );
        assert_eq!(
            dumps(&v, false),
            "{\"a\": {}, \"b\": [1, []], \"\\u00e9\": \"x\\\"\\ud83d\\ude00\"}"
        );
    }

    #[test]
    fn loads_rejects_nesting_beyond_the_depth_limit() {
        let nest = |n: usize| format!("{}{}", "[".repeat(n), "]".repeat(n));
        assert!(loads(&nest(MAX_DEPTH)).is_ok());
        let err = loads(&nest(MAX_DEPTH + 1)).unwrap_err();
        assert_eq!(err.msg, "Maximum nesting depth exceeded");
        // Unclosed input far past the limit must fail the same way instead of overflowing the stack.
        assert!(loads(&"[".repeat(5000)).is_err());
        assert!(loads(&"{\"a\":".repeat(5000)).is_err());
    }

    #[test]
    fn repr_matches_python() {
        let v = loads(r#"["it's", "a\"b", 1, 1.0, 1e16, 1e-5, 0.1, true, null, {"k": [2.5]}]"#)
            .unwrap();
        assert_eq!(
            v.py_repr(),
            "[\"it's\", 'a\"b', 1, 1.0, 1e+16, 1e-05, 0.1, True, None, {'k': [2.5]}]"
        );
        assert_eq!(Value::from("a\u{7f}\n").py_repr(), "'a\\x7f\\n'");
    }

    #[test]
    fn loads_keeps_order_last_duplicate_and_python_errors() {
        let v = loads(r#"{"b": 1, "a": 2, "b": 3}"#).unwrap();
        let keys: Vec<_> = v
            .as_dict()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
        assert_eq!(
            keys,
            vec![
                ("b".to_string(), Value::Int(3)),
                ("a".to_string(), Value::Int(2))
            ]
        );
        assert_eq!(
            loads("").unwrap_err().render(""),
            "Expecting value: line 1 column 1 (char 0)"
        );
        assert_eq!(
            loads("{\"a\": 1,}").unwrap_err().render("{\"a\": 1,}"),
            "Expecting property name enclosed in double quotes: line 1 column 9 (char 8)"
        );
        assert_eq!(
            loads("[1] x").unwrap_err().render("[1] x"),
            "Extra data: line 1 column 5 (char 4)"
        );
    }

    #[test]
    fn python_equality_treats_bool_and_numbers_alike() {
        assert_eq!(Value::Bool(true), Value::Int(1));
        assert_eq!(Value::Int(1), Value::Float(1.0));
        assert_ne!(Value::Str("1".into()), Value::Int(1));
    }
}
