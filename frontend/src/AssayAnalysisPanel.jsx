import React, { useEffect, useState } from "react";
import { listCandidateAssayAnalyses, runCandidateAssayAnalysis, listRDPLMIProjects, linkRDPLMIAssayAnalysis } from "./api";

const HEADER = "measurement_id,candidate_id,endpoint,value,unit,assay_context,source_reference,evidence_class,direction";
const SAMPLE = `${HEADER}\nm1,Compound-A,IC50,120,nM,Enzyme assay lot 4,DOI:10.example/a,experimental_measurement,\nm2,Compound-B,IC50,0.08,uM,Enzyme assay lot 4,DOI:10.example/b,experimental_measurement,\nm3,Compound-A,Ki,0.5,uM,Binding assay lot 2,DOI:10.example/c,experimental_measurement,`;

function parseCsv(text) {
  const rows = text.trim().split(/\r?\n/);
  if (!rows.length || rows.length > 5001) throw new Error("CSV must contain a header and no more than 5,000 measurements.");
  const parseLine = (line) => {
    const out = []; let value = "", quoted = false;
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (ch === '"' && line[i + 1] === '"' && quoted) { value += '"'; i += 1; }
      else if (ch === '"') quoted = !quoted;
      else if (ch === "," && !quoted) { out.push(value); value = ""; }
      else value += ch;
    }
    if (quoted) throw new Error("CSV contains an unclosed quoted field.");
    out.push(value); return out;
  };
  const header = parseLine(rows[0]).map((v) => v.trim());
  const required = HEADER.split(",");
  if (required.some((key) => !header.includes(key))) throw new Error(`CSV requires columns: ${HEADER}`);
  return rows.slice(1).filter((line) => line.trim()).map((line, i) => {
    const cells = parseLine(line); if (cells.length !== header.length) throw new Error(`CSV row ${i + 2} has ${cells.length} columns; expected ${header.length}.`);
    const record = Object.fromEntries(header.map((key, j) => [key, cells[j].trim()]));
    return { ...record, value: Number(record.value), direction: record.direction || null };
  });
}

export default function AssayAnalysisPanel({ stage, onError }) {
  const [csv, setCsv] = useState(SAMPLE), [title, setTitle] = useState("Independent assay comparison"), [busy, setBusy] = useState(false), [runs, setRuns] = useState([]), [active, setActive] = useState(null), [selectedGroupIds, setSelectedGroupIds] = useState([]), [hitGroupId, setHitGroupId] = useState("assay-group-1"), [hitThreshold, setHitThreshold] = useState("7"), [minimumReplicates, setMinimumReplicates] = useState("2"), [projects, setProjects] = useState([]), [projectId, setProjectId] = useState(""), [notice, setNotice] = useState(""), [optimizationParent, setOptimizationParent] = useState(""), [optimizationGroupIds, setOptimizationGroupIds] = useState([]), [leadMaximumLayer, setLeadMaximumLayer] = useState("1"), [leadMinimumReplicates, setLeadMinimumReplicates] = useState("2");
  async function refresh() { setRuns(await listCandidateAssayAnalyses(stage)); }
  useEffect(() => { refresh().catch((e) => onError(e.message)); }, [stage]);
  useEffect(() => { listRDPLMIProjects().then(setProjects).catch((e) => onError(e.message)); }, []);
  async function execute(event) {
    event.preventDefault(); setBusy(true);
    try { const run = await runCandidateAssayAnalysis({ stage, title: title.trim(), measurements: parseCsv(csv) }); setActive(run); setSelectedGroupIds([]); await refresh(); }
    catch (e) { onError(e.message); } finally { setBusy(false); }
  }
  async function rankSelectedObjectives() {
    setBusy(true);
    try { const run = await runCandidateAssayAnalysis({ stage, title: title.trim(), measurements: parseCsv(csv), multiobjective_group_ids: selectedGroupIds }); setActive(run); await refresh(); }
    catch (e) { onError(e.message); } finally { setBusy(false); }
  }
  async function identifyLeads() {
    setBusy(true);
    try {
      const run = await runCandidateAssayAnalysis({ stage: "lead", title: title.trim(), measurements: parseCsv(csv), multiobjective_group_ids: selectedGroupIds, lead_selection_max_pareto_layer: Number(leadMaximumLayer), lead_selection_minimum_replicates: Number(leadMinimumReplicates) });
      setActive(run); await refresh();
    } catch (e) { onError(e.message); } finally { setBusy(false); }
  }
  async function identifyHits() {
    setBusy(true);
    try {
      const run = await runCandidateAssayAnalysis({ stage: "hit", title: title.trim(), measurements: parseCsv(csv), selection_group_id: hitGroupId, selection_threshold: Number(hitThreshold), minimum_replicates: Number(minimumReplicates) });
      setActive(run); await refresh();
    } catch (e) { onError(e.message); } finally { setBusy(false); }
  }  async function linkActiveAnalysis() {
    if (!projectId || !active?.id) return;
    setBusy(true);
    try { await linkRDPLMIAssayAnalysis(projectId, active.id); setNotice("Assay result linked to RDPLMI for researcher review; no workflow stage was marked complete."); }
    catch (e) { onError(e.message); } finally { setBusy(false); }
  }  async function compareOptimization() {
    setBusy(true);
    try {
      const parentId = optimizationParent || result?.groups?.[0]?.candidates?.[0]?.candidate_id;
      const run = await runCandidateAssayAnalysis({ stage: "optimization", title: title.trim(), measurements: parseCsv(csv), optimization_parent_candidate_id: parentId, optimization_group_ids: optimizationGroupIds });
      setActive(run); await refresh();
    } catch (e) { onError(e.message); } finally { setBusy(false); }
  }  const result = active?.result;
  return <section className="surface candidate-records" aria-label="Experimental assay analysis">
    <h3>Run assay comparison and Pareto analysis</h3>
    <p>Independent measurement input. Potency endpoints and assay contexts are analyzed separately; no missing values are imputed.</p>
    <form onSubmit={execute}>
      <label>Analysis title<input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} required /></label>
      <label>Assay measurement CSV<textarea rows={8} value={csv} onChange={(e) => setCsv(e.target.value)} spellCheck="false" /></label>
      <label>Upload CSV<input type="file" accept=".csv,text/csv" onChange={(e) => { const file = e.target.files?.[0]; if (!file) return; if (file.size > 2 * 1024 * 1024) { onError("CSV is limited to 2 MiB."); return; } const reader = new FileReader(); reader.onload = () => setCsv(String(reader.result || "")); reader.onerror = () => onError("CSV could not be read."); reader.readAsText(file); }} /></label>
      <small>Columns: {HEADER}. IC50, EC50, Ki, and Kd are normalized to pActivity but never merged across endpoints, assay contexts, or evidence classes. Other endpoints need an explicit max/min direction and common unit.</small>
      <button className="primary-button" type="submit" disabled={busy || !title.trim()}>{busy ? "Analyzing…" : "Run assay analysis"}</button>
    </form>
    {result && <div><h4>{active.title} · {result.measurements_received} measurements · {result.candidate_count} candidates</h4>
      {result.groups.map((group) => <div key={group.group_id}><label><input type="checkbox" checked={selectedGroupIds.includes(group.group_id)} onChange={(event) => setSelectedGroupIds((current) => event.target.checked ? (current.length < 10 ? [...current, group.group_id] : current) : current.filter((id) => id !== group.group_id))} disabled={busy || (!selectedGroupIds.includes(group.group_id) && selectedGroupIds.length >= 10)} /> Include {group.group_id} as a separate ranking objective</label><h5>{group.endpoint} · {group.assay_context} · {group.evidence_class}</h5><p>Units: {group.normalized_unit}; preferred direction: {group.direction}. Independent Pareto fronts.</p>
        <table><thead><tr><th>Candidate</th><th>n</th><th>Median</th><th>Range</th><th>Front</th><th>Sources</th></tr></thead><tbody>{group.candidates.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.candidate_id}</td><td>{candidate.replicate_count}</td><td>{candidate.median.toPrecision(5)}</td><td>{candidate.minimum.toPrecision(5)}–{candidate.maximum.toPrecision(5)}</td><td>{candidate.pareto_layer}</td><td>{candidate.source_references.join("; ")}</td></tr>)}</tbody></table>
      </div>)}
      {stage === "hit" && <fieldset className="scientific-parameter-group"><legend>Independent hit-selection rule</legend><p>Select one assay context. Potency thresholds use pActivity in Molar, where larger values are stronger.</p><label>Assay group<select value={hitGroupId} onChange={(e) => setHitGroupId(e.target.value)}>{result.groups.map((group) => <option key={group.group_id} value={group.group_id}>{group.endpoint} · {group.assay_context} · {group.normalized_unit}</option>)}</select></label><label>Threshold in displayed unit<input type="number" step="any" value={hitThreshold} onChange={(e) => setHitThreshold(e.target.value)} /></label><label>Minimum replicate count<input type="number" min="1" max="100" value={minimumReplicates} onChange={(e) => setMinimumReplicates(e.target.value)} /></label><button className="primary-button" type="button" disabled={busy || !hitGroupId || !Number.isFinite(Number(hitThreshold)) || Number(minimumReplicates) < 1} onClick={identifyHits}>{busy ? "Selecting…" : "Apply hit-selection rule"}</button></fieldset>}
      {stage === "lead" && result.groups.length >= 2 && <fieldset className="scientific-parameter-group"><legend>Independent lead selection</legend><p>Choose at least two complete assay objectives. Selection uses separate objective medians, Pareto layers and minimum replicate coverage; no universal score or missing-value imputation.</p><label>Maximum Pareto layer<input type="number" min="1" max="500" value={leadMaximumLayer} onChange={(e) => setLeadMaximumLayer(e.target.value)} /></label><label>Minimum replicates in every objective<input type="number" min="1" max="100" value={leadMinimumReplicates} onChange={(e) => setLeadMinimumReplicates(e.target.value)} /></label><button className="primary-button" type="button" disabled={busy || selectedGroupIds.length < 2 || Number(leadMaximumLayer) < 1 || Number(leadMinimumReplicates) < 1} onClick={identifyLeads}>{busy ? "Selecting..." : `Select leads across ${selectedGroupIds.length} objectives`}</button></fieldset>}
      {result.lead_selection && <section aria-label="Independent lead selection"><h4>Evidence-aware lead candidates: {result.lead_selection.selected_candidates.length} selected</h4><p>Maximum layer {result.lead_selection.criteria.maximum_pareto_layer}; at least {result.lead_selection.criteria.minimum_replicates_per_objective} replicates for each objective.</p><table><thead><tr><th>Candidate</th><th>Pareto layer</th><th>Minimum n</th><th>Objective measurements</th></tr></thead><tbody>{result.lead_selection.selected_candidates.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.candidate_id}</td><td>{candidate.pareto_layer}</td><td>{candidate.minimum_replicates_across_objectives}</td><td>{Object.entries(candidate.objective_values).map(([objectiveId, value]) => `${objectiveId}: ${value.median.toPrecision(5)} ${value.unit}`).join("; ")}</td></tr>)}</tbody></table><details><summary>Excluded candidates ({result.lead_selection.excluded_candidates.length})</summary>{result.lead_selection.excluded_candidates.map((candidate) => <p key={candidate.candidate_id}>{candidate.candidate_id}: {candidate.exclusion_reasons.join(", ")}</p>)}</details><small>{result.lead_selection.limitations.join(" ")}</small></section>}
      {notice && <p role="status">{notice}</p>}
      {active?.id && <fieldset className="scientific-parameter-group"><legend>Optional RDPLMI evidence handoff</legend><label>Research project<select value={projectId} onChange={(e) => setProjectId(e.target.value)}><option value="">Select an active project</option>{projects.filter((project) => project.status === "active").map((project) => <option key={project.id} value={project.id}>{project.title}</option>)}</select></label><button className="secondary-button" type="button" disabled={busy || !projectId} onClick={linkActiveAnalysis}>Link assay analysis by reference</button><small>The canonical analysis remains in Drug Discovery. RDPLMI will require researcher review; this link does not complete a stage.</small></fieldset>}      {result.hit_selection && <section aria-label="Independent hit selection"><h4>Assay-based selection · {result.hit_selection.selected_candidates.length} selected</h4><p>{result.hit_selection.selection_rule.endpoint} · {result.hit_selection.selection_rule.assay_context} · threshold {result.hit_selection.selection_rule.threshold} {result.hit_selection.selection_rule.unit} · minimum n={result.hit_selection.selection_rule.minimum_replicates}</p><table><thead><tr><th>Candidate</th><th>Median</th><th>Replicates</th><th>Evidence</th><th>Sources</th></tr></thead><tbody>{result.hit_selection.selected_candidates.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.candidate_id}</td><td>{candidate.median.toPrecision(5)} {candidate.unit}</td><td>{candidate.replicate_count}</td><td>{candidate.evidence_class}</td><td>{candidate.source_references.join("; ")}</td></tr>)}</tbody></table><details><summary>Excluded candidates ({result.hit_selection.excluded_candidates.length})</summary>{result.hit_selection.excluded_candidates.map((candidate) => <p key={candidate.candidate_id}>{candidate.candidate_id}: {candidate.exclusion_reasons.join(", ")}</p>)}</details><small>{result.hit_selection.limitations.join(" ")}</small></section>}      {stage === "optimization" && result.groups.length > 0 && <fieldset className="scientific-parameter-group"><legend>Independent parent versus supplied analogs</legend><p>Choose a parent and comparable assay groups. Each endpoint and context remains separate; this performs no structure generation.</p><label>Parent candidate<select value={optimizationParent || result.groups[0].candidates[0]?.candidate_id || ""} onChange={(e) => setOptimizationParent(e.target.value)}>{result.groups[0].candidates.map((candidate) => <option key={candidate.candidate_id} value={candidate.candidate_id}>{candidate.candidate_id}</option>)}</select></label>{result.groups.map((group) => <label key={group.group_id}><input type="checkbox" checked={optimizationGroupIds.includes(group.group_id)} onChange={(e) => setOptimizationGroupIds((current) => e.target.checked ? [...current, group.group_id].slice(0, 10) : current.filter((id) => id !== group.group_id))} /> Compare {group.endpoint} · {group.assay_context} · {group.normalized_unit}</label>)}<button className="primary-button" type="button" disabled={busy || !optimizationGroupIds.length} onClick={compareOptimization}>{busy ? "Comparing…" : "Compare supplied analog measurements"}</button></fieldset>}
      {result.optimization_comparison && <section aria-label="Parent and analog assay comparison"><h4>Parent-relative measured differences · {result.optimization_comparison.parent_candidate_id}</h4><table><thead><tr><th>Analog</th>{result.optimization_comparison.objectives.map((objective) => <th key={objective.group_id}>{objective.endpoint}<small>{objective.assay_context} · {objective.normalized_unit}</small></th>)}</tr></thead><tbody>{result.optimization_comparison.analogs.map((analog) => <tr key={analog.candidate_id}><td>{analog.candidate_id}</td>{result.optimization_comparison.objectives.map((objective) => { const value = analog.objective_values[objective.group_id]; return <td key={objective.group_id}>{value.directional_change.toPrecision(5)} {value.unit}{value.relative_potency_fold != null ? ` · ${value.relative_potency_fold.toPrecision(4)}× relative potency` : value.directional_percent_change != null ? ` · ${value.directional_percent_change.toPrecision(4)}% directional change` : ""}</td>; })}</tr>)}</tbody></table><small>{result.optimization_comparison.limitations.join(" ")}</small></section>}      {result.groups.length >= 2 && <button className="primary-button" type="button" disabled={busy || selectedGroupIds.length < 2} onClick={rankSelectedObjectives}>{busy ? "Ranking?" : `Run multiobjective Pareto ranking (${selectedGroupIds.length} selected)`}</button>}
      {result.multiobjective_ranking && <div><h4>Multiobjective Pareto ranking</h4><p>Separate selected assay medians; no cross-endpoint averaging. Review each objective context and evidence class.</p><table><thead><tr><th>Candidate</th><th>Front</th>{result.multiobjective_ranking.objectives.map((objective) => <th key={objective.group_id}>{objective.endpoint}<small>{objective.assay_context} ? {objective.normalized_unit}</small></th>)}</tr></thead><tbody>{result.multiobjective_ranking.candidates.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.candidate_id}</td><td>{candidate.pareto_layer}</td>{result.multiobjective_ranking.objectives.map((objective) => <td key={objective.group_id}>{candidate.objective_values[objective.group_id].median.toPrecision(5)}</td>)}</tr>)}</tbody></table><small>{result.multiobjective_ranking.limitations.join(" ")}</small></div>}
      <small>{result.limitations.join(" ")}</small></div>}
    <details><summary>Saved analyses ({runs.length})</summary>{runs.map((run) => <button className="icon-button" type="button" key={run.id} onClick={() => setActive(run)}>{run.title} · {new Date(run.created_at).toLocaleString()}</button>)}</details>
  </section>;
}
