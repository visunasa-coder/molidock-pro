import React, { useEffect, useMemo, useState } from "react";
import AssayAnalysisPanel from "./AssayAnalysisPanel.jsx";
import { Check, RefreshCw, TriangleAlert } from "lucide-react";
import {
  createDiscoveryCandidateReview, decideDiscoveryCandidateReview, getScreeningCampaign,
  listCompoundRecords, listDiscoveryCandidateReviews, listRDPLMIProjects,
  listRDPLMIProjectShortlist, listScreeningCampaigns,
} from "./api";

const TITLES = { hit: "Hit Identification", lead: "Lead Identification", optimization: "Lead Optimization" };

export default function DiscoveryCandidateWorkspace({ stage, onError }) {
  const [records, setRecords] = useState([]), [compounds, setCompounds] = useState([]), [campaigns, setCampaigns] = useState([]), [campaignDetail, setCampaignDetail] = useState(null), [projects, setProjects] = useState([]), [shortlist, setShortlist] = useState([]), [busy, setBusy] = useState(false);
  const [compoundId, setCompoundId] = useState(""), [inputMode, setInputMode] = useState("direct"), [structureName, setStructureName] = useState(""), [structureFormat, setStructureFormat] = useState("smiles"), [structureInput, setStructureInput] = useState(""), [campaignId, setCampaignId] = useState(""), [itemId, setItemId] = useState(""), [parentId, setParentId] = useState(""), [projectId, setProjectId] = useState(""), [rdplmiCandidateId, setRdplmiCandidateId] = useState("");
  const [evidenceClass, setEvidenceClass] = useState("researcher_assessment"), [evidenceReference, setEvidenceReference] = useState(""), [summary, setSummary] = useState(""), [potencyValue, setPotencyValue] = useState(""), [potencyUnit, setPotencyUnit] = useState("nM"), [potencySource, setPotencySource] = useState("not supplied"), [selectivitySummary, setSelectivitySummary] = useState("not assessed"), [admetStatus, setAdmetStatus] = useState("not assessed"), [expertCriteria, setExpertCriteria] = useState(""), [rationale, setRationale] = useState("");
  async function refresh() {
    const [r, c, s, p] = await Promise.all([listDiscoveryCandidateReviews(), listCompoundRecords(), listScreeningCampaigns(), listRDPLMIProjects()]);
    setRecords(r); setCompounds(c); setCampaigns(s); setProjects(p);
  }
  useEffect(() => { refresh().catch((e) => onError(e.message)); }, [stage]);
  useEffect(() => { if (!campaignId) { setCampaignDetail(null); setItemId(""); return; } getScreeningCampaign(campaignId).then(setCampaignDetail).catch((e) => { setCampaignDetail(null); onError(e.message); }); }, [campaignId]);
  useEffect(() => { if (!projectId) { setShortlist([]); setRdplmiCandidateId(""); return; } listRDPLMIProjectShortlist(projectId).then((r) => setShortlist(r.items || [])).catch((e) => { setShortlist([]); onError(e.message); }); }, [projectId]);
  const compoundById = useMemo(() => new Map(compounds.map((c) => [c.id, c])), [compounds]);
  const visible = records.filter((r) => r.stage === stage);
  const parents = records.filter((r) => r.decision === "accepted" && r.stage === (stage === "lead" ? "hit" : "lead"));
  const doneItems = (campaignDetail?.items || []).filter((r) => r.status === "completed");

  async function submit(event) {
    event.preventDefault(); setBusy(true);
    try {
      const criteria = { potency_value: potencyValue ? Number(potencyValue) : null, potency_unit: potencyUnit, potency_evidence_class: potencySource, selectivity_summary: selectivitySummary, admet_evidence_status: admetStatus };
      if (expertCriteria.trim()) { const expert = JSON.parse(expertCriteria); if (!expert || Array.isArray(expert) || typeof expert !== "object") throw new Error("Advanced criteria must be a JSON object."); Object.assign(criteria, expert); }
      const payload = { stage, compound_id: inputMode === "library" ? compoundId : null, structure_name: inputMode === "direct" ? structureName : "", structure_format: inputMode === "direct" ? structureFormat : "", structure_input: inputMode === "direct" ? structureInput : "", evidence_class: stage === "hit" && itemId ? "computational_screening" : evidenceClass, evidence_reference: evidenceReference, evidence_summary: summary, criteria, rationale,
        ...(stage === "hit" && itemId ? { screening_campaign_id: campaignId, screening_item_id: itemId } : {}), ...(stage !== "hit" ? { parent_candidate_id: parentId } : {}),
        ...(projectId ? { rdplmi_project_id: projectId, rdplmi_candidate_id: rdplmiCandidateId } : {}) };
      await createDiscoveryCandidateReview(payload); setSummary(""); setEvidenceReference(""); setStructureName(""); setStructureInput(""); setPotencyValue(""); setExpertCriteria(""); setRationale(""); await refresh();
    } catch (e) { onError(e.message); } finally { setBusy(false); }
  }
  async function decide(record, decision) {
    const text = window.prompt(`Researcher rationale for ${decision}:`, record.rationale || ""); if (text === null) return;
    if (text.trim().length < 10) { onError("Please provide at least 10 characters of review rationale."); return; }
    setBusy(true); try { await decideDiscoveryCandidateReview(record.id, { decision, rationale: text.trim() }); await refresh(); } catch (e) { onError(e.message); } finally { setBusy(false); }
  }

  return <section className="candidate-workspace">
    <header className="surface candidate-header"><div><p className="eyebrow">Independent workspace · optional shared lineage</p><h2>{TITLES[stage]}</h2><p>{stage === "hit" ? "Review completed screening results or independently assess a supplied structure and evidence." : stage === "lead" ? "Assess directly supplied candidates or optionally continue an accepted hit." : "Assess an independently supplied analog or optionally continue an accepted lead. Structure comparison is recorded; no optimization calculation is implied."}</p></div><button className="icon-button" type="button" disabled={busy} onClick={() => refresh().catch((e) => onError(e.message))}><RefreshCw size={15}/> Refresh</button></header>
    <div className="candidate-grid">
      <form className="surface candidate-form" onSubmit={submit}><h3>New {stage} review</h3>
        {stage !== "hit" && <label>Internal accepted parent (optional)<select value={parentId} onChange={(e) => { setParentId(e.target.value); if (e.target.value) { const p = parents.find((r) => r.id === e.target.value); if (p?.compound_id) { setCompoundId(p.compound_id); setInputMode("library"); } } }}><option value="">Start independently</option>{parents.map((r) => <option key={r.id} value={r.id}>{compoundById.get(r.compound_id)?.name || r.structure_name || r.compound_id || "Direct structure"} · {r.id.slice(0, 8)}</option>)}</select></label>}
        <label>Candidate input<select value={inputMode} onChange={(e) => { setInputMode(e.target.value); setCompoundId(""); }}><option value="direct">Direct structure or external input</option><option value="library">Owned saved compound</option></select></label>
        {inputMode === "library" ? <label>Owned compound<select required value={compoundId} onChange={(e) => setCompoundId(e.target.value)}><option value="">Select registered compound</option>{compounds.slice(0, 500).map((c) => <option key={c.id} value={c.id}>{c.name} · {c.source}</option>)}</select></label> : <>
          <label>Structure label<input required maxLength={200} value={structureName} onChange={(e) => setStructureName(e.target.value)} placeholder="External compound, analog, or screening candidate"/></label>
          <label>Structure format<select value={structureFormat} onChange={(e) => setStructureFormat(e.target.value)}><option value="smiles">SMILES</option><option value="sdf">SDF</option><option value="mol">MOL</option><option value="pdbqt">Prepared ligand PDBQT</option></select></label>
          <label>Upload structure file<input type="file" accept=".sdf,.mol,.pdbqt,.smi,.smiles,.txt" onChange={(e) => { const file = e.target.files?.[0]; if (!file) return; const ext = file.name.split(".").pop().toLowerCase(); const format = ext === "smi" || ext === "smiles" || ext === "txt" ? "smiles" : ext; if (!["sdf", "mol", "pdbqt", "smiles"].includes(format)) { onError("Supported direct inputs are SMILES, SDF, MOL, and prepared PDBQT."); return; } setStructureFormat(format); const reader = new FileReader(); reader.onload = () => setStructureInput(String(reader.result || "")); reader.onerror = () => onError("Structure file could not be read."); reader.readAsText(file); }}/></label>
          <label>Paste structure<textarea required rows={5} maxLength={250000} value={structureInput} onChange={(e) => setStructureInput(e.target.value)} placeholder={structureFormat === "smiles" ? "Enter SMILES. RDKit validation is currently security blocked; it will be retained as unverified." : `Paste ${structureFormat.toUpperCase()} structure text`}/></label>
          {structureFormat !== "pdbqt" && <small>Identity and chemistry checks require RDKit, currently blocked by Windows Application Control. This input will be retained but is not eligible for chemistry-dependent execution.</small>}
        </>}
        {stage === "hit" && <><label>Completed screening campaign<select value={campaignId} onChange={(e) => { setCampaignId(e.target.value); setItemId(""); }}><option value="">Use a source-backed research claim</option>{campaigns.filter((c) => ["completed", "completed_with_failures"].includes(c.status)).map((c) => <option key={c.id} value={c.id}>{c.title} · {c.status}</option>)}</select></label>
        {campaignId && <label>Completed result<select value={itemId} onChange={(e) => { const id = e.target.value; setItemId(id); const item = doneItems.find((r) => r.id === id); if (item) { setCompoundId(item.compound_id); setInputMode("library"); } }}><option value="">Select completed result</option>{doneItems.map((r) => <option key={r.id} value={r.id}>{r.compound_name} · {r.result?.best_affinity_kcal_mol ?? "score unavailable"}</option>)}</select></label>}
          {!itemId && <><label>Evidence class<select value={evidenceClass} onChange={(e) => setEvidenceClass(e.target.value)}><option value="researcher_assessment">Researcher assessment</option><option value="experimental_assay_claim">Experimental assay claim (unverified)</option><option value="literature_claim">Literature claim (unverified)</option></select></label><label>Evidence reference<input required value={evidenceReference} onChange={(e) => setEvidenceReference(e.target.value)} maxLength={1000} placeholder="DOI, accession, or controlled dataset reference"/></label></>}
        </>}
        {stage !== "hit" && <label>Evidence class<select value={evidenceClass} onChange={(e) => setEvidenceClass(e.target.value)}><option value="researcher_assessment">Researcher assessment</option><option value="literature_claim">Literature claim (unverified)</option><option value="experimental_assay_claim">Experimental assay claim (unverified)</option></select></label>}
        <label>Evidence summary<textarea required minLength={15} maxLength={4000} rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="Record evidence or identify missing evidence."/></label>
        <fieldset className="candidate-assessment"><legend>Assessment evidence (optional)</legend><div className="candidate-assessment-grid"><label>Potency value<input type="number" min="0" step="any" value={potencyValue} onChange={(e) => setPotencyValue(e.target.value)} placeholder="Not supplied"/></label><label>Unit<select value={potencyUnit} onChange={(e) => setPotencyUnit(e.target.value)}><option>nM</option><option>µM</option><option>mM</option><option>IC50</option><option>Ki</option><option>Kd</option><option>EC50</option></select></label><label>Potency source<select value={potencySource} onChange={(e) => setPotencySource(e.target.value)}><option>not supplied</option><option>experimental measurement</option><option>literature claim</option><option>computational prediction</option></select></label><label>Selectivity evidence<select value={selectivitySummary} onChange={(e) => setSelectivitySummary(e.target.value)}><option>not assessed</option><option>evidence supplied</option><option>no evidence available</option></select></label><label>ADMET evidence<select value={admetStatus} onChange={(e) => setAdmetStatus(e.target.value)}><option>not assessed</option><option>calculated descriptors available</option><option>model prediction supplied</option><option>experimental evidence supplied</option><option>no evidence available</option></select></label></div></fieldset>
        <details><summary>Advanced criteria import (optional JSON)</summary><textarea rows={3} value={expertCriteria} onChange={(e) => setExpertCriteria(e.target.value)} placeholder='{"custom criterion": "value"}'/></details>
        <label>Researcher rationale<textarea required minLength={10} maxLength={4000} rows={2} value={rationale} onChange={(e) => setRationale(e.target.value)}/></label>
        <label>RDPLMI project (optional)<select value={projectId} onChange={(e) => { setProjectId(e.target.value); setRdplmiCandidateId(""); }}><option value="">Independent review</option>{projects.filter((p) => p.status === "active").map((p) => <option key={p.id} value={p.id}>{p.title}</option>)}</select></label>
        {projectId && <label>Link RDPLMI shortlisted compound (optional)<select value={rdplmiCandidateId} onChange={(e) => { setRdplmiCandidateId(e.target.value); const c = shortlist.find((x) => x.candidate_id === e.target.value); if (c?.source_record_id) { setCompoundId(c.source_record_id); setInputMode("library"); } }}><option value="">No shortlist link</option>{shortlist.filter((r) => r.source_kind === "owner_compound_library").map((r) => <option key={r.candidate_id} value={r.candidate_id}>{r.name}</option>)}</select></label>}
        <p className="candidate-caveat"><TriangleAlert size={14}/> Saving a review does not calculate potency, ADMET, activity or an optimized structure. Submitted source claims remain unverified.</p>
        <button className="primary-button" type="submit" disabled={busy || (inputMode === "library" && !compoundId) || (inputMode === "direct" && (!structureName.trim() || !structureInput.trim())) || (stage === "hit" && campaignId && !itemId) || (projectId && rdplmiCandidateId && !shortlist.length)}>{busy ? "Saving…" : `Save ${stage} review`}</button>
      </form>
      <section className="surface candidate-records"><h3>Saved {TITLES[stage].toLowerCase()} records <span>{visible.length}</span></h3>
        {visible.map((r) => <article className="candidate-record" key={r.id}><div className="candidate-record-title"><strong>{compoundById.get(r.compound_id)?.name || r.structure_name || "Unlabelled structure"}</strong><span className={`screening-status ${r.decision}`}>{r.decision}</span></div><small>{r.evidence_class.replaceAll("_", " ")} · {r.structure_validation_status || "structure status unavailable"} · {r.provenance_json?.result_class?.replaceAll("_", " ") || "recorded evidence"}</small><p>{r.evidence_summary}</p>
          {r.provenance_json?.chemical_identity && <p>Open Babel identity: {r.provenance_json.chemical_identity.formula} ? {r.provenance_json.chemical_identity.molecular_weight_g_mol} g/mol ? {r.provenance_json.chemical_identity.inchikey} ? activity unverified</p>}
          {r.provenance_json?.docking_affinity_kcal_mol != null && <p>Recorded docking score: {r.provenance_json.docking_affinity_kcal_mol} kcal/mol · computational prediction</p>}{r.parent_candidate_id && <small>Parent: {r.parent_candidate_id}</small>}
          <div className="candidate-review-actions">{["accepted", "hold", "rejected"].map((d) => <button key={d} className="icon-button" type="button" disabled={busy || r.decision === d} onClick={() => decide(r, d)}>{d === "accepted" && <Check size={13}/>} {d}</button>)}</div></article>)}
        {!visible.length && <p className="screening-empty">No saved records at this stage.</p>}{stage !== "hit" && !parents.length && <p className="candidate-caveat">You can work independently from a direct structure, imported evidence or owned compound; internal parent lineage is optional.</p>}
      </section>
    </div>
    <AssayAnalysisPanel stage={stage} onError={onError} />
  </section>;
}
