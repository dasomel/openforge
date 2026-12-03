//! Tiny backtracking matcher for the regex subset the ontology schemas use (D33).
//!
//! No regex crate is in the dependency tree, so `pattern` is interpreted here with Python `re.search` semantics:
//! literals, `.`, classes `[...]` with ranges and `\d \w \s` escapes, `^`, `$`, and the quantifiers `? * + {n} {n,} {n,m}`.
//! Anything else (groups, alternation, lazy quantifiers, backreferences) fails to compile, and the schema check
//! reports that as an error instead of silently ignoring the pattern.

#[derive(Debug)]
enum Item {
    Range(char, char),
    Digit(bool),
    Word(bool),
    Space(bool),
}

#[derive(Debug)]
enum Atom {
    Any,
    Char(char),
    Class { negated: bool, items: Vec<Item> },
    Escape(Item),
}

#[derive(Debug)]
enum Node {
    Start,
    End,
    Rep {
        atom: Atom,
        min: usize,
        max: Option<usize>,
    },
}

#[derive(Debug)]
pub struct Pattern(Vec<Node>);

fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

impl Item {
    fn matches(&self, c: char) -> bool {
        match self {
            Item::Range(lo, hi) => (*lo..=*hi).contains(&c),
            Item::Digit(neg) => c.is_ascii_digit() != *neg,
            Item::Word(neg) => (c.is_alphanumeric() || c == '_') != *neg,
            Item::Space(neg) => is_space(c) != *neg,
        }
    }
}

impl Atom {
    fn matches(&self, c: char) -> bool {
        match self {
            Atom::Any => c != '\n',
            Atom::Char(x) => *x == c,
            Atom::Class { negated, items } => items.iter().any(|i| i.matches(c)) != *negated,
            Atom::Escape(item) => item.matches(c),
        }
    }
}

fn escape(c: char) -> Result<Result<Item, char>, String> {
    Ok(match c {
        'd' => Ok(Item::Digit(false)),
        'D' => Ok(Item::Digit(true)),
        'w' => Ok(Item::Word(false)),
        'W' => Ok(Item::Word(true)),
        's' => Ok(Item::Space(false)),
        'S' => Ok(Item::Space(true)),
        'n' => Err('\n'),
        't' => Err('\t'),
        'r' => Err('\r'),
        c if c.is_ascii_alphanumeric() => return Err(format!("unsupported escape \\{c}")),
        c => Err(c),
    })
}

impl Pattern {
    pub fn compile(pattern: &str) -> Result<Pattern, String> {
        let chars: Vec<char> = pattern.chars().collect();
        let mut nodes: Vec<Node> = Vec::new();
        let mut i = 0;
        while i < chars.len() {
            let atom = match chars[i] {
                '^' => {
                    nodes.push(Node::Start);
                    i += 1;
                    continue;
                }
                '$' => {
                    nodes.push(Node::End);
                    i += 1;
                    continue;
                }
                '(' | ')' | '|' => return Err(format!("unsupported construct '{}'", chars[i])),
                '?' | '*' | '+' | '{' => {
                    return Err(format!("nothing to repeat before '{}'", chars[i]));
                }
                '.' => Atom::Any,
                '\\' => {
                    i += 1;
                    let c = *chars.get(i).ok_or("trailing backslash")?;
                    match escape(c)? {
                        Ok(item) => Atom::Escape(item),
                        Err(lit) => Atom::Char(lit),
                    }
                }
                '[' => {
                    i += 1;
                    let negated = chars.get(i) == Some(&'^');
                    if negated {
                        i += 1;
                    }
                    let mut items = Vec::new();
                    let mut first = true;
                    loop {
                        let c = *chars.get(i).ok_or("unterminated character class")?;
                        if c == ']' && !first {
                            break;
                        }
                        first = false;
                        let lo = if c == '\\' {
                            i += 1;
                            match escape(*chars.get(i).ok_or("trailing backslash")?)? {
                                Ok(item) => {
                                    items.push(item);
                                    i += 1;
                                    continue;
                                }
                                Err(lit) => lit,
                            }
                        } else {
                            c
                        };
                        if chars.get(i + 1) == Some(&'-')
                            && chars.get(i + 2).is_some_and(|c| *c != ']')
                        {
                            let hi = chars[i + 2];
                            if hi == '\\' || hi < lo {
                                return Err("unsupported or bad character range".into());
                            }
                            items.push(Item::Range(lo, hi));
                            i += 3;
                        } else {
                            items.push(Item::Range(lo, lo));
                            i += 1;
                        }
                    }
                    Atom::Class { negated, items }
                }
                c => Atom::Char(c),
            };
            i += 1;
            let (min, max) = match chars.get(i) {
                Some('?') => (0, Some(1)),
                Some('*') => (0, None),
                Some('+') => (1, None),
                Some('{') => {
                    let close = chars[i..]
                        .iter()
                        .position(|c| *c == '}')
                        .ok_or("unterminated {")?
                        + i;
                    let body: String = chars[i + 1..close].iter().collect();
                    let num = |t: &str| {
                        t.parse::<usize>()
                            .map_err(|_| format!("unsupported quantifier {{{body}}}"))
                    };
                    let bounds = match body.split_once(',') {
                        None => (num(&body)?, Some(num(&body)?)),
                        Some((lo, "")) => (num(lo)?, None),
                        Some((lo, hi)) => (num(lo)?, Some(num(hi)?)),
                    };
                    i = close;
                    bounds
                }
                _ => {
                    nodes.push(Node::Rep {
                        atom,
                        min: 1,
                        max: Some(1),
                    });
                    continue;
                }
            };
            i += 1;
            if matches!(chars.get(i), Some('?' | '+' | '*' | '{')) {
                return Err("lazy, possessive or stacked quantifiers are unsupported".into());
            }
            nodes.push(Node::Rep { atom, min, max });
        }
        Ok(Pattern(nodes))
    }

    /// `re.search`: true when the pattern matches anywhere in `text`.
    pub fn is_match(&self, text: &str) -> bool {
        let chars: Vec<char> = text.chars().collect();
        (0..=chars.len()).any(|start| run(&self.0, &chars, start))
    }
}

fn run(nodes: &[Node], text: &[char], at: usize) -> bool {
    let Some((node, rest)) = nodes.split_first() else {
        return true;
    };
    match node {
        Node::Start => at == 0 && run(rest, text, at),
        // `$` also matches just before a trailing newline, as in Python.
        Node::End => {
            (at == text.len() || (at + 1 == text.len() && text[at] == '\n')) && run(rest, text, at)
        }
        Node::Rep { atom, min, max } => {
            let mut count = 0;
            while at + count < text.len()
                && max.is_none_or(|m| count < m)
                && atom.matches(text[at + count])
            {
                count += 1;
            }
            (*min..=count).rev().any(|n| run(rest, text, at + n))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::Pattern;

    fn m(p: &str, t: &str) -> bool {
        Pattern::compile(p).unwrap().is_match(t)
    }

    #[test]
    fn schema_patterns() {
        assert!(m("^[a-z][a-z0-9-]*$", "relation-id"));
        assert!(!m("^[a-z][a-z0-9-]*$", "Relation"));
        assert!(m("^[A-Z][A-Za-z0-9]*$", "Project"));
        assert!(!m("^[A-Z][A-Za-z0-9]*$", "Project X"));
        assert!(m(
            "^https?://[^\\s]+$",
            "http://usefulinc.com/ns/doap#Project"
        ));
        assert!(m("^https?://[^\\s]+$", "https://schema.org/x"));
        assert!(!m("^https?://[^\\s]+$", "ftp://x.org/a"));
        assert!(!m("^https?://[^\\s]+$", "not an iri"));
    }

    #[test]
    fn search_and_dollar_semantics() {
        assert!(m("b+", "aabbb"));
        assert!(m("^a$", "a\n"));
        assert!(!m("^a$", "a\n\n"));
    }

    #[test]
    fn unsupported_syntax_fails_closed() {
        assert!(Pattern::compile("(a|b)").is_err());
        assert!(Pattern::compile("a+?").is_err());
    }
}
