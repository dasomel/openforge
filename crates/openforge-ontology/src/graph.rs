//! `openforge ontology graph|impact`: the typed portfolio relationship graph, its axioms (D24, D26), derived inverse
//! edges with provenance (D25) and the impact query (D16, D20-D22).

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fmt;
use std::path::Path;

use anyhow::{Result, anyhow};
use chrono::NaiveDate;
use serde::Serialize;
use serde_json::Value;

use crate::common::{
    Baseline, GRAPH_RULES, Relation, RuleCount, Violation, apply_baseline, list, load_json,
    relation_map, s, schema_definition_errors, schema_errors, text,
};
use crate::validate::{
    OWNERSHIP, PROJECTS, RELATIONSHIPS, baseline_entry_lines, check_ownership_contradictions,
    check_relation_axioms, finding_lines, rule_count_lines,
};

const PROJECT_CONCEPT: &str = "Project"; // every endpoint listed in projects.json is a Project (concepts.json)

/// Input that cannot be used (exit code 2), as opposed to a finding (exit code 1).
#[derive(Debug)]
pub struct Unusable(pub String);

impl fmt::Display for Unusable {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Unusable {}

fn rank(impact: &str) -> Option<u8> {
    match impact {
        "low" => Some(1),
        "medium" => Some(2),
        "high" => Some(3),
        _ => None,
    }
}

fn rank_name(rank: u8) -> &'static str {
    ["", "low", "medium", "high"][usize::from(rank)]
}

pub struct Inputs {
    relations: BTreeMap<String, Relation>,
    projects: Vec<String>,
    edges: Vec<Value>,
    capabilities: Vec<Value>,
    issues: Vec<Value>,
    availability: Value,
}

/// An edge that passed every check; all four fields are known-good strings.
#[derive(Clone)]
struct Edge {
    source: String,
    target: String,
    etype: String,
    impact: String,
}

impl Edge {
    fn label(&self) -> String {
        format!("{}->{}:{}", self.source, self.target, self.etype)
    }
}

fn edge_label(edge: &Value) -> String {
    format!(
        "{}->{}:{}",
        text(&edge["source"]),
        text(&edge["target"]),
        text(&edge["type"])
    )
}

pub fn load_inputs(root: &Path, ontology_dir: &Path) -> Result<Inputs> {
    let unusable =
        |why: String| anyhow::Error::new(Unusable(format!("cannot read graph inputs: {why}")));
    let load = |p: std::path::PathBuf| load_json(&p).map_err(|e| unusable(e.to_string()));
    // the field of a file that must be a list
    let field = |doc: Value, key: &str| match doc[key].as_array() {
        Some(items) => Ok(items.clone()),
        None => Err(unusable(format!("'{key}' is not a list"))),
    };
    let relations_doc = load(ontology_dir.join("relations.json"))?;
    let schema = load(ontology_dir.join("schemas/relations.schema.json"))?;
    let projects = field(load(root.join(PROJECTS))?, "projects")?;
    let edges = field(load(root.join(RELATIONSHIPS))?, "relationships")?;
    let capabilities = field(load(root.join(OWNERSHIP))?, "capabilities")?;
    let issues = field(load(ontology_dir.join("known-issues.json"))?, "issues")?;
    let availability = load(ontology_dir.join("vocabularies/capability-availability.json"))?;
    let project_ids = projects
        .iter()
        .map(|p| {
            p["id"]
                .as_str()
                .map(str::to_string)
                .ok_or_else(|| unusable("'id'".into()))
        })
        .collect::<Result<Vec<_>>>()?;
    let mut problems = schema_definition_errors(&schema, "$");
    if problems.is_empty() {
        problems = schema_errors(&relations_doc, &schema, &schema, "$");
    }
    if !problems.is_empty() {
        let text = problems
            .iter()
            .map(|(p, m)| format!("{p} {m}"))
            .collect::<Vec<_>>()
            .join("; ");
        return Err(Unusable(format!("ontology/relations.json is invalid: {text}")).into());
    }
    Ok(Inputs {
        relations: relation_map(list(&relations_doc, "relations"))?,
        projects: project_ids,
        edges,
        capabilities,
        issues,
        availability,
    })
}

/// Return the edges that are fully valid; report the others (AC-006).
fn check_edges(data: &Inputs, out: &mut Vec<Violation>) -> Vec<Edge> {
    let projects: HashSet<&str> = data.projects.iter().map(String::as_str).collect();
    let mut valid = Vec::new();
    for edge in &data.edges {
        let label = edge_label(edge);
        let rel = edge["type"].as_str().and_then(|t| data.relations.get(t));
        let Some(rel) = rel else {
            out.push(Violation::new(
                "edge-type-undefined",
                label.clone(),
                format!("relationships.json edge {label}: type '{}' is not defined in ontology/relations.json", text(&edge["type"])),
            ));
            continue;
        };
        let mut ok = true;
        for side in ["source", "target"] {
            let end = &edge[side];
            if !end.as_str().is_some_and(|e| projects.contains(e)) {
                ok = false;
                out.push(Violation::new(
                    "edge-endpoint-unknown",
                    format!("{label}:{}", text(end)),
                    format!(
                        "relationships.json edge {label}: {side} '{}' is not in {PROJECTS}",
                        text(end)
                    ),
                ));
            } else if !rel.concepts(side).iter().any(|c| c == PROJECT_CONCEPT) {
                ok = false;
                out.push(Violation::new(
                    "edge-endpoint-concept",
                    format!("{label}:{side}"),
                    format!(
                        "relationships.json edge {label}: {side} is a {PROJECT_CONCEPT} but '{}' allows only {}",
                        rel.id,
                        rel.concepts(side).join(", ")
                    ),
                ));
            }
        }
        let impact = edge["impact"].as_str().filter(|i| rank(i).is_some());
        if impact.is_none() {
            ok = false;
            out.push(Violation::new(
                "edge-impact-invalid",
                format!("{}-{}->{}", text(&edge["source"]), text(&edge["type"]), text(&edge["target"])),
                format!("relationships.json edge {label}: impact {} is missing or not one of high|medium|low", edge["impact"]),
            ));
        }
        if let (true, Some(impact)) = (ok, impact) {
            valid.push(Edge {
                source: s(edge, "source").into(),
                target: s(edge, "target").into(),
                etype: rel.id.clone(),
                impact: impact.into(),
            });
        }
    }
    valid
}

/// D8/D25: inverse edges come from relations.json `inverse`. Returns (derived edges, number suppressed).
///
/// A derived edge names the relation type whose axiom fired (`via`) and the asserted edges it follows from (`premises`).
/// A stored edge that already states the same fact wins (ADR-0002 of utopia: asserted beats derived): the derived edge is
/// dropped and counted. Several premises for one derived edge keep the strongest impact, so the result does not depend on file order.
fn derive_inverse_edges(
    valid: &[Edge],
    relations: &BTreeMap<String, Relation>,
) -> (Vec<DerivedEdge>, usize) {
    let stored: HashSet<(&str, &str, &str)> = valid
        .iter()
        .map(|e| (e.source.as_str(), e.target.as_str(), e.etype.as_str()))
        .collect();
    struct Row {
        via: String,
        premises: BTreeSet<String>,
        impact: String,
    }
    let mut derived: BTreeMap<(String, String, String), Row> = BTreeMap::new();
    let mut suppressed: HashSet<(String, String, String)> = HashSet::new();
    for edge in valid {
        let inverse = relations
            .get(&edge.etype)
            .map_or("", |r| r.inverse.as_str());
        let key = (
            edge.target.clone(),
            edge.source.clone(),
            inverse.to_string(),
        );
        if stored.contains(&(key.0.as_str(), key.1.as_str(), key.2.as_str())) {
            suppressed.insert(key);
            continue;
        }
        let row = derived.entry(key).or_insert_with(|| Row {
            via: edge.etype.clone(),
            premises: BTreeSet::new(),
            impact: edge.impact.clone(),
        });
        row.premises.insert(edge.label());
        if rank(&edge.impact) > rank(&row.impact) {
            row.impact = edge.impact.clone();
        }
    }
    let rows = derived
        .into_iter()
        .map(|((source, target, etype), row)| DerivedEdge {
            source,
            target,
            etype,
            derived: true,
            via: row.via,
            premises: row.premises,
            impact: row.impact,
        })
        .collect();
    (rows, suppressed.len())
}

/// Nodes reachable from `start` by one or more edges (depth-first, iterative).
fn reachable(graph: &BTreeMap<String, Vec<String>>, start: &str) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    let mut stack: Vec<String> = graph.get(start).cloned().unwrap_or_default();
    while let Some(node) = stack.pop() {
        if found.insert(node.clone()) {
            stack.extend(graph.get(&node).cloned().unwrap_or_default());
        }
    }
    found
}

/// A2 (D26): data against the declared axioms. Each group is reported once, in sorted order, over asserted edges only.
///
/// A self-loop is reported by `axiom-self-loop` alone: the cycle search ignores it, and an asymmetric pair of two nodes is not
/// reported again as a 2-cycle, so one fault is one finding.
fn check_axioms(valid: &[Edge], relations: &BTreeMap<String, Relation>, out: &mut Vec<Violation>) {
    let mut by_type: BTreeMap<&str, BTreeSet<(&str, &str)>> = BTreeMap::new();
    for edge in valid {
        by_type
            .entry(edge.etype.as_str())
            .or_default()
            .insert((edge.source.as_str(), edge.target.as_str()));
    }
    for (etype, pairs) in by_type {
        let Some(rel) = relations.get(etype) else {
            continue;
        };
        if rel.irreflexive {
            let nodes: BTreeSet<&str> = pairs
                .iter()
                .filter(|(s, t)| s == t)
                .map(|(s, _)| *s)
                .collect();
            for node in nodes {
                out.push(Violation::new("axiom-self-loop", format!("{etype}:{node}"), format!("relationships.json: {node} has a '{etype}' edge to itself but '{etype}' is irreflexive")));
            }
        }
        let mut asymmetric_pairs: BTreeSet<(&str, &str)> = BTreeSet::new();
        if rel.asymmetric {
            asymmetric_pairs = pairs
                .iter()
                .filter(|(s, t)| s < t && pairs.contains(&(*t, *s)))
                .copied()
                .collect();
            for (a, b) in &asymmetric_pairs {
                out.push(Violation::new("axiom-asymmetry", format!("{etype}:{a}<->{b}"), format!("relationships.json: both {a}->{b} and {b}->{a} exist as '{etype}' but '{etype}' is asymmetric")));
            }
        }
        if rel.transitive {
            let mut graph: BTreeMap<String, Vec<String>> = BTreeMap::new();
            for (s, t) in &pairs {
                if s != t {
                    graph.entry(s.to_string()).or_default().push(t.to_string());
                }
            }
            let reach: BTreeMap<&String, BTreeSet<String>> =
                graph.keys().map(|n| (n, reachable(&graph, n))).collect();
            let mut seen: BTreeSet<String> = BTreeSet::new();
            for node in graph.keys() {
                // a strongly connected group: every member reaches every other
                let group: Vec<String> = if reach[node].contains(node) {
                    reach[node]
                        .iter()
                        .filter(|n| reach.get(n).is_some_and(|r| r.contains(node)))
                        .cloned()
                        .collect()
                } else {
                    Vec::new()
                };
                if group.is_empty() || seen.contains(node) {
                    continue;
                }
                seen.extend(group.iter().cloned());
                if group.len() == 2
                    && asymmetric_pairs.contains(&(group[0].as_str(), group[1].as_str()))
                {
                    continue;
                }
                out.push(Violation::new(
                    "axiom-transitive-cycle",
                    format!("{etype}:{}", group.join(",")),
                    format!("relationships.json: '{etype}' is transitive but {} form a cycle of '{etype}' edges", group.join(", ")),
                ));
            }
        }
    }
}

fn ownership_pairs(capabilities: &[Value]) -> BTreeMap<(String, String), String> {
    let mut pairs = BTreeMap::new();
    for c in capabilities {
        for consumer in list(c, "consumers") {
            pairs.insert((text(&c["owner"]), text(consumer)), text(&c["id"]));
        }
    }
    pairs
}

fn pair_set(a: &str, b: &str) -> BTreeSet<String> {
    BTreeSet::from([a.to_string(), b.to_string()])
}

/// D17: an owner->consumer pair needs an edge, in either direction, whose type has implies_dependency.
///
/// Pairs the Phase 1 `ownership-contradiction` rule already reports are skipped (D18, no double report) and returned.
fn check_ownership_gaps(
    data: &Inputs,
    valid: &[Edge],
    root: &Path,
    out: &mut Vec<Violation>,
) -> Vec<String> {
    let linked: HashSet<BTreeSet<String>> = valid
        .iter()
        .filter(|e| {
            data.relations
                .get(&e.etype)
                .is_some_and(|r| r.implies_dependency)
        })
        .map(|e| pair_set(&e.source, &e.target))
        .collect();
    let mut contradictions = Vec::new();
    check_ownership_contradictions(root, Some(&data.availability), &mut contradictions);
    // `consumer->owner` -> (owner, consumer)
    let covered: HashSet<Vec<String>> = contradictions
        .iter()
        .map(|v| {
            let mut pair: Vec<String> = v
                .subject
                .split(':')
                .next()
                .unwrap_or("")
                .split("->")
                .map(str::to_string)
                .collect();
            pair.reverse();
            pair
        })
        .collect();
    let known: HashSet<&str> = data.projects.iter().map(String::as_str).collect();
    let mut skipped = Vec::new();
    for ((owner, consumer), capability) in ownership_pairs(&data.capabilities) {
        if !known.contains(owner.as_str())
            || !known.contains(consumer.as_str())
            || linked.contains(&pair_set(&owner, &consumer))
        {
            continue; // unknown ids are the validator's `dangling-project`
        }
        if covered.contains(&vec![owner.clone(), consumer.clone()]) {
            skipped.push(format!("{owner}->{consumer}"));
            continue;
        }
        let mut types: Vec<&str> = valid
            .iter()
            .filter(|e| pair_set(&e.source, &e.target) == pair_set(&owner, &consumer))
            .map(|e| e.etype.as_str())
            .collect();
        types.sort_unstable();
        let seen = if types.is_empty() {
            "no edge of any type".to_string()
        } else {
            format!("only {} (does not imply dependency)", types.join(", "))
        };
        out.push(Violation::new(
            "ownership-edge-gap",
            format!("{owner}->{consumer}"),
            format!("{OWNERSHIP}: {consumer} is a consumer of {owner}'s capability {capability} but {RELATIONSHIPS} has {seen} between them"),
        ));
    }
    skipped
}

fn informational(data: &Inputs, valid: &[Edge], covered: Vec<String>) -> Informational {
    let pairs = ownership_pairs(&data.capabilities);
    let pair_sets: HashSet<BTreeSet<String>> = pairs.keys().map(|(a, b)| pair_set(a, b)).collect();
    let mut mentioned: HashSet<&str> = HashSet::new();
    for e in &data.edges {
        mentioned.extend(["source", "target"].iter().filter_map(|k| e[k].as_str()));
    }
    mentioned.extend(pairs.keys().flat_map(|(a, b)| [a.as_str(), b.as_str()]));
    let mut without: Vec<String> = valid
        .iter()
        .filter(|e| !pair_sets.contains(&pair_set(&e.source, &e.target)))
        .map(Edge::label)
        .collect();
    without.sort();
    let isolated: BTreeSet<&str> = data
        .projects
        .iter()
        .map(String::as_str)
        .filter(|p| !mentioned.contains(p))
        .collect();
    Informational {
        edges_without_ownership: without,
        isolated_projects: isolated.into_iter().map(str::to_string).collect(),
        ownership_pairs_reported_by_ownership_contradiction: covered,
    }
}

type Hop = (String, String, String, String, bool); // (from, type, impact, to, derived)
type Flow = (String, String, String, String, u8, bool, bool); // (from, to, type, impact, rank, transitive, derived)

/// D21/D22: path strength is the weakest edge on the path; only transitive edges may be followed by another hop.
///
/// A non-transitive propagating edge is allowed only as the last hop of a path. Per project the chosen path has the
/// highest D21 strength, then the fewest hops (D22), then the smallest path text. Rows: strength desc, hops, name.
/// Optimal substructure fails for (strength, hops), so search per strength threshold: the first (highest) threshold at
/// which a project is reachable is its strength, and a breadth-first search over edges >= threshold gives its fewest hops.
fn impact_paths(
    valid: &[Edge],
    relations: &BTreeMap<String, Relation>,
    start: &str,
    min_rank: u8,
) -> Vec<Affected> {
    let stored: HashSet<(&str, &str, &str)> = valid
        .iter()
        .map(|e| (e.source.as_str(), e.target.as_str(), e.etype.as_str()))
        .collect();
    let mut flows: Vec<Flow> = Vec::new();
    for e in valid {
        let Some(rel) = relations.get(&e.etype) else {
            continue;
        };
        let r = rank(&e.impact).unwrap_or(1);
        if r < min_rank {
            continue;
        }
        let forward = matches!(rel.propagates_impact.as_str(), "forward" | "both");
        let reverse = matches!(rel.propagates_impact.as_str(), "reverse" | "both");
        if forward {
            flows.push((
                e.source.clone(),
                e.target.clone(),
                e.etype.clone(),
                e.impact.clone(),
                r,
                rel.transitive,
                false,
            ));
        }
        if reverse {
            // against the stored direction: a derived hop unless the inverse is asserted (A3)
            let derived =
                !stored.contains(&(e.target.as_str(), e.source.as_str(), rel.inverse.as_str()));
            flows.push((
                e.target.clone(),
                e.source.clone(),
                e.etype.clone(),
                e.impact.clone(),
                r,
                rel.transitive,
                derived,
            ));
        }
    }
    flows.sort();
    let mut chosen: BTreeMap<String, Vec<Hop>> = BTreeMap::new();
    for threshold in (min_rank..=3).rev() {
        let mut out: BTreeMap<&str, Vec<&Flow>> = BTreeMap::new();
        for f in flows.iter().filter(|f| f.4 >= threshold) {
            out.entry(f.0.as_str()).or_default().push(f);
        }
        let mut expandable: BTreeMap<String, Vec<Hop>> =
            BTreeMap::from([(start.to_string(), Vec::new())]); // reached through transitive edges only
        let mut frontier = vec![start.to_string()];
        let mut fin: BTreeMap<String, Vec<Hop>> = BTreeMap::new();
        while !frontier.is_empty() {
            let mut layer: BTreeMap<String, Vec<Hop>> = BTreeMap::new();
            for node in &frontier {
                for f in out.get(node.as_str()).map_or(&[][..], Vec::as_slice) {
                    let mut path = expandable[node].clone();
                    path.push((f.0.clone(), f.2.clone(), f.3.clone(), f.1.clone(), f.6));
                    if f.5 {
                        if !expandable.contains_key(&f.1)
                            && layer.get(&f.1).is_none_or(|old| path < *old)
                        {
                            layer.insert(f.1.clone(), path);
                        }
                    } else if fin
                        .get(&f.1)
                        .is_none_or(|old| (path.len(), &path) < (old.len(), old))
                    {
                        fin.insert(f.1.clone(), path); // D22: a non-transitive edge ends the path
                    }
                }
            }
            frontier = layer.keys().cloned().collect();
            expandable.extend(layer);
        }
        let projects: Vec<String> = fin.keys().cloned().collect();
        for project in projects {
            // an expandable path may be shorter than the non-transitive one
            if let Some(path) = expandable
                .get(&project)
                .filter(|p| p.len() <= fin[&project].len())
            {
                fin.insert(project, path.clone());
            }
        }
        for (project, path) in expandable {
            fin.entry(project).or_insert(path);
        }
        for (project, path) in fin {
            if project != start {
                chosen.entry(project).or_insert(path);
            }
        }
    }
    let mut rows: Vec<(u8, Affected)> = chosen
        .into_iter()
        .map(|(project, path)| {
            let strength = path.iter().filter_map(|h| rank(&h.2)).min().unwrap_or(1);
            let hops = path
                .iter()
                .map(|(from, etype, impact, to, derived)| Step {
                    from: from.clone(),
                    etype: etype.clone(),
                    impact: impact.clone(),
                    to: to.clone(),
                    derived: *derived,
                })
                .collect::<Vec<_>>();
            let row = Affected {
                project,
                strength: rank_name(strength),
                hops: hops.len(),
                path: hops,
            };
            (strength, row)
        })
        .collect();
    rows.sort_by(|a, b| {
        (b.0.cmp(&a.0))
            .then(a.1.hops.cmp(&b.1.hops))
            .then_with(|| a.1.project.cmp(&b.1.project))
    });
    rows.into_iter().map(|r| r.1).collect()
}

#[derive(Serialize)]
pub struct DerivedEdge {
    pub source: String,
    pub target: String,
    #[serde(rename = "type")]
    pub etype: String,
    pub derived: bool,
    pub via: String,
    pub premises: BTreeSet<String>,
    pub impact: String,
}

#[derive(Default, Serialize)]
pub struct Informational {
    pub edges_without_ownership: Vec<String>,
    pub isolated_projects: Vec<String>,
    pub ownership_pairs_reported_by_ownership_contradiction: Vec<String>,
}

#[derive(Default, Serialize)]
pub struct Summary {
    pub projects: usize,
    pub edges: usize,
    pub inverse_edges: usize,
    pub derived_suppressed: usize,
    pub ownership_pairs: usize,
}

#[derive(Serialize)]
pub struct CheckReport {
    pub ok: bool,
    pub today: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stopped: Option<&'static str>,
    pub summary: Summary,
    pub rules: BTreeMap<String, RuleCount>,
    #[serde(flatten)]
    pub baseline: Baseline,
    pub informational: Informational,
    pub inverse_edges: Vec<DerivedEdge>,
}

/// One hop of an impact path.
#[derive(Serialize)]
pub struct Step {
    pub from: String,
    #[serde(rename = "type")]
    pub etype: String,
    pub impact: String,
    pub to: String,
    pub derived: bool,
}

#[derive(Serialize)]
pub struct Affected {
    pub project: String,
    pub strength: &'static str,
    pub hops: usize,
    pub path: Vec<Step>,
}

#[derive(Serialize)]
pub struct ImpactReport {
    pub project: String,
    pub min_impact: String,
    pub affected: Vec<Affected>,
}

/// A1: the relation definitions contradict themselves, so no data check runs; the findings cannot be baselined.
fn inconsistent_result(
    data: &Inputs,
    errors: &[Violation],
    today: NaiveDate,
) -> Result<CheckReport> {
    let baseline = apply_baseline(errors, &[], today)?;
    Ok(CheckReport {
        ok: false,
        today: today.to_string(),
        stopped: Some("ontology-inconsistent"),
        summary: Summary {
            projects: data.projects.len(),
            edges: data.edges.len(),
            ..Summary::default()
        },
        rules: baseline.rules(),
        baseline,
        informational: Informational::default(),
        inverse_edges: Vec::new(),
    })
}

pub fn check(root: &Path, ontology_dir: &Path, today: NaiveDate) -> Result<CheckReport> {
    let data = load_inputs(root, ontology_dir)?;
    let (errors, _) = check_relation_axioms(&data.relations);
    if !errors.is_empty() {
        return inconsistent_result(&data, &errors, today);
    }
    let mut violations = Vec::new();
    let valid = check_edges(&data, &mut violations);
    check_axioms(&valid, &data.relations, &mut violations);
    let covered = check_ownership_gaps(&data, &valid, root, &mut violations);
    let own: Vec<&Value> = data
        .issues
        .iter()
        .filter(|i| GRAPH_RULES.contains(&s(i, "rule")))
        .collect();
    let baseline = apply_baseline(&violations, &own, today)?;
    let (inverse_edges, derived_suppressed) = derive_inverse_edges(&valid, &data.relations);
    Ok(CheckReport {
        ok: baseline.is_ok(),
        today: today.to_string(),
        stopped: None,
        summary: Summary {
            projects: data.projects.len(),
            edges: data.edges.len(),
            inverse_edges: inverse_edges.len(),
            derived_suppressed,
            ownership_pairs: ownership_pairs(&data.capabilities).len(),
        },
        rules: baseline.rules(),
        baseline,
        informational: informational(&data, &valid, covered),
        inverse_edges,
    })
}

pub fn impact(
    root: &Path,
    ontology_dir: &Path,
    project: &str,
    min_impact: &str,
) -> Result<ImpactReport> {
    let data = load_inputs(root, ontology_dir)?;
    let (errors, _) = check_relation_axioms(&data.relations);
    if !errors.is_empty() {
        let text = errors
            .iter()
            .map(|v| v.message.as_str())
            .collect::<Vec<_>>()
            .join("; ");
        return Err(Unusable(format!("ontology-inconsistent: {text}")).into());
    }
    if !data.projects.iter().any(|p| p == project) {
        return Err(Unusable(format!("unknown project '{project}' (not in {PROJECTS})")).into());
    }
    let min = rank(min_impact).ok_or_else(|| anyhow!("min-impact must be high, medium or low"))?;
    let valid = check_edges(&data, &mut Vec::new());
    Ok(ImpactReport {
        project: project.into(),
        min_impact: min_impact.into(),
        affected: impact_paths(&valid, &data.relations, project, min),
    })
}

pub fn render_check(report: &CheckReport) -> String {
    let s = &report.summary;
    let mut lines = vec![format!(
        "graph check: {} (today {})",
        if report.ok { "PASS" } else { "FAIL" },
        report.today
    )];
    if let Some(stopped) = report.stopped {
        lines.push(format!("stopped before the data checks: {stopped}"));
    }
    lines.push(format!(
        "projects={} edges={} inverse_edges={} derived_suppressed={} ownership_pairs={}",
        s.projects, s.edges, s.inverse_edges, s.derived_suppressed, s.ownership_pairs
    ));
    lines.push("findings per rule:".to_string());
    lines.extend(rule_count_lines(&report.rules));
    for (title, rows) in [
        ("NEW findings", &report.baseline.new),
        ("baselined findings", &report.baseline.baselined),
    ] {
        if !rows.is_empty() {
            lines.push(format!("{title}:"));
            lines.extend(finding_lines(rows));
        }
    }
    lines.extend(baseline_entry_lines(&report.baseline));
    let info = &report.informational;
    for (title, items) in [
        (
            "info: edges without an ownership counterpart",
            &info.edges_without_ownership,
        ),
        ("info: isolated projects", &info.isolated_projects),
        (
            "info: gap pairs already reported as ownership-contradiction",
            &info.ownership_pairs_reported_by_ownership_contradiction,
        ),
    ] {
        if !items.is_empty() {
            lines.push(format!("{title}: {}", items.join(", ")));
        }
    }
    lines.join("\n")
}

pub fn render_impact(report: &ImpactReport) -> String {
    let project = &report.project;
    let mut lines = vec![format!(
        "impact of a change in {project} (min-impact {}): {} project(s)",
        report.min_impact,
        report.affected.len()
    )];
    let mut any_derived = false;
    for row in &report.affected {
        let mut chain = project.clone();
        for hop in &row.path {
            any_derived |= hop.derived;
            let star = if hop.derived { "*" } else { "" };
            chain.push_str(&format!(
                " -[{}:{}{star}]-> {}",
                hop.etype, hop.impact, hop.to
            ));
        }
        lines.push(format!(
            "  {:<6} {}  hops={}  {chain}",
            row.strength, row.project, row.hops
        ));
    }
    if any_derived {
        lines.push("  * = derived hop: followed against the stored edge direction (inverse of an asserted edge, nothing asserted for it)".to_string());
    }
    lines.join("\n")
}
