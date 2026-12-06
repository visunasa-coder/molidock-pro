import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Pause, Play, RefreshCw, RotateCw, Square, Target } from "lucide-react";
import {
  approveScreeningCampaign, cancelScreeningCampaign, createScreeningCampaign, getScreeningCampaign,
  listCompoundRecords, listScreeningCampaigns, pauseScreeningCampaign, resumeScreeningCampaign,
  retryScreeningCampaignItem,
} from "./api.js";
import "./ScreeningWorkspace.css";

const activeStates = new Set(["queued", "running"]);

export default function ScreeningWorkspace({ jobs = [], onError }) {
  const [compounds, setCompounds] = useState([]);
  const [campaigns, setCampaigns] = useState([]);
  const [selectedCampaign, setSelectedCampaign] = useState(null);
  const [selectedCompoundIds, setSelectedCompoundIds] = useState([]);
  const [sourceJobId, setSourceJobId] = useState("");
  const [title, setTitle] = useState("");
  const [targetId, setTargetId] = useState("");
  const [mechanism, setMechanism] = useState("");
  const [direction, setDirection] = useState("");
  const [druggability, setDruggability] = useState("");
  const [structure, setStructure] = useState("");
  const [secondsPerPair, setSecondsPerPair] = useState(180);
  const [wallBudget, setWallBudget] = useState(86400);
  const [cpuBudget, setCpuBudget] = useState(24);
  const [concurrency, setConcurrency] = useState(1);
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");

  const refresh = useCallback(async () => {
    const [library, rows] = await Promise.all([listCompoundRecords(), listScreeningCampaigns()]);
    setCompounds(library);
    setCampaigns(rows);
    return rows;
  }, []);

  const loadDetail = useCallback(async (id) => {
    if (!id) { setSelectedCampaign(null); return; }
    setSelectedCampaign(await getScreeningCampaign(id));
  }, []);

  useEffect(() => { refresh().catch((error) => onError(error.message)); }, [refresh, onError]);
  useEffect(() => {
    if (!selectedCampaign?.id || !activeStates.has(selectedCampaign.status)) return undefined;
    const timer = window.setInterval(() => loadDetail(selectedCampaign.id).catch((error) => onError(error.message)), 5000);
    return () => window.clearInterval(timer);
  }, [selectedCampaign?.id, selectedCampaign?.status, loadDetail, onError]);

  const availableJobs = useMemo(() => jobs.filter((job) => job.status === "completed"), [jobs]);
  const filteredCompounds = useMemo(() => compounds.filter((compound) =>
    `${compound.name} ${compound.source} ${compound.source_identifier}`.toLowerCase().includes(search.toLowerCase())), [compounds, search]);
  const estimatedPairs = selectedCompoundIds.length;
  const estimatedSeconds = secondsPerPair * estimatedPairs / Math.max(1, concurrency);

  function toggleCompound(id) {
    setSelectedCompoundIds((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
  }

  async function createCampaign(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const created = await createScreeningCampaign({
        title, source_job_id: sourceJobId, compound_ids: selectedCompoundIds, target_id: targetId,
        mechanism_review: mechanism, therapeutic_direction: direction, druggability_review: druggability,
        structure_review: structure, parameters: {}, seconds_per_pair_estimate: Number(secondsPerPair),
        max_wall_seconds: Number(wallBudget), max_cpu_hours: Number(cpuBudget), max_concurrent_jobs: Number(concurrency),
      });
      const rows = await refresh();
      await loadDetail(created.id);
      onError(`Campaign created for review. Estimated ${created.resource_estimate_json.pair_count} docking pairs.`);
      if (!rows.some((row) => row.id === created.id)) setCampaigns((current) => [created, ...current]);
    } catch (error) { onError(error.message); }
    finally { setBusy(false); }
  }

  async function runAction(action) {
    if (!selectedCampaign) return;
    setBusy(true);
    try { await action(selectedCampaign.id); await refresh(); await loadDetail(selectedCampaign.id); }
    catch (error) { onError(error.message); }
    finally { setBusy(false); }
  }

  return <section className="screening-workspace">
    <header className="screening-header surface">
      <div><p className="eyebrow">Persistent, bounded execution</p><h2>Virtual screening campaigns</h2>
        <p>Choose an owned completed docking job as the receptor source, review the target, select at least two saved compounds, and approve the resource estimate before jobs are created.</p></div>
      <button className="icon-button" type="button" onClick={() => refresh().catch((error) => onError(error.message))}><RefreshCw size={15}/> Refresh</button>
    </header>

    <div className="screening-layout">
      <section className="surface screening-create">
        <h3><Target size={17}/> New campaign</h3>
        <form onSubmit={createCampaign} className="screening-form">
          <label>Campaign title<input required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Target-focused compound screen" /></label>
          <label>Completed receptor job<select required value={sourceJobId} onChange={(event) => setSourceJobId(event.target.value)}><option value="">Choose an owned completed job</option>{availableJobs.map((job) => <option key={job.id} value={job.id}>{job.protein_name} · {job.id.slice(0, 8)}</option>)}</select></label>
          <label>Reviewed target identifier<input required maxLength={120} value={targetId} onChange={(event) => setTargetId(event.target.value)} placeholder="UniProt, gene, or reviewed target ID" /></label>
          <label>Mechanism evidence and review<textarea required minLength={20} maxLength={4000} rows={2} value={mechanism} onChange={(event) => setMechanism(event.target.value)} /></label>
          <label>Therapeutic direction rationale<textarea required minLength={10} maxLength={1000} rows={2} value={direction} onChange={(event) => setDirection(event.target.value)} placeholder="Explain whether modulation is inhibition, activation, stabilization, or another direction." /></label>
          <label>Druggability assessment<textarea required minLength={20} maxLength={4000} rows={2} value={druggability} onChange={(event) => setDruggability(event.target.value)} /></label>
          <label>Structure and pocket suitability review<textarea required minLength={20} maxLength={4000} rows={2} value={structure} onChange={(event) => setStructure(event.target.value)} /></label>

          <div className="screening-compound-heading"><strong>Compound library</strong><span>{selectedCompoundIds.length} selected · {compounds.length} available</span></div>
          <input aria-label="Filter saved compounds" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter compounds" />
          <div className="screening-compound-table" role="group" aria-label="Select compounds">
            {filteredCompounds.slice(0, 200).map((compound) => <label className="screening-compound-row" key={compound.id}>
              <input type="checkbox" checked={selectedCompoundIds.includes(compound.id)} onChange={() => toggleCompound(compound.id)} />
              <span><b>{compound.name}</b><small>{compound.source}{compound.source_identifier ? ` · ${compound.source_identifier}` : ""}</small></span>
            </label>)}
            {!filteredCompounds.length && <p className="screening-empty">Save or import compounds in Cheminformatics first.</p>}
            {filteredCompounds.length > 200 && <p className="screening-empty">Showing first 200 matches. Refine the filter to locate more.</p>}
          </div>

          <div className="screening-budget-grid">
            <label>Seconds per pair estimate<input type="number" min="1" max="86400" required value={secondsPerPair} onChange={(event) => setSecondsPerPair(event.target.value)} /></label>
            <label>Wall-time budget (seconds)<input type="number" min="60" max="604800" required value={wallBudget} onChange={(event) => setWallBudget(event.target.value)} /></label>
            <label>CPU-hour budget<input type="number" min="0.01" max="1000" step="0.01" required value={cpuBudget} onChange={(event) => setCpuBudget(event.target.value)} /></label>
            <label>Concurrent jobs<input type="number" min="1" max="8" required value={concurrency} onChange={(event) => setConcurrency(event.target.value)} /></label>
          </div>
          <p className="screening-estimate">Researcher supplied runtime estimate: {estimatedPairs} pairs · about {Math.ceil(estimatedSeconds)} seconds at configured concurrency. Actual time varies by structure, engine, and hardware.</p>
          <button className="primary-button" type="submit" disabled={busy || selectedCompoundIds.length < 2 || !sourceJobId || !title.trim()}>{busy ? "Saving…" : "Create for review"}</button>
        </form>
      </section>

      <section className="surface screening-campaigns">
        <div className="screening-section-title"><h3>Campaigns</h3><span>{campaigns.length}</span></div>
        <div className="screening-campaign-list">{campaigns.map((campaign) => <button type="button" key={campaign.id} className={`screening-campaign-row ${selectedCampaign?.id === campaign.id ? "selected" : ""}`} onClick={() => loadDetail(campaign.id).catch((error) => onError(error.message))}>
          <strong>{campaign.title}</strong><span>{campaign.status.replaceAll("_", " ")}</span><small>{campaign.resource_estimate_json.pair_count} pairs · {campaign.id.slice(0, 8)}</small>
        </button>)}{!campaigns.length && <p className="screening-empty">No campaigns yet.</p>}</div>

        {selectedCampaign && <div className="screening-detail">
          <div className="screening-section-title"><h3>{selectedCampaign.title}</h3><span className={`screening-status ${selectedCampaign.status}`}>{selectedCampaign.status.replaceAll("_", " ")}</span></div>
          <p className="screening-estimate">{selectedCampaign.progress?.completed || 0} completed · {selectedCampaign.progress?.failed || 0} failed · {selectedCampaign.progress?.generated_pairs || 0}/{selectedCampaign.progress?.planned_pairs || 0} generated</p>
          <progress max="100" value={selectedCampaign.progress?.progress_percent || 0} aria-label="Campaign progress" />
          <div className="screening-action-row">
            {selectedCampaign.status === "awaiting_approval" && <button className="primary-button" type="button" disabled={busy} onClick={() => runAction(approveScreeningCampaign)}><CheckCircle2 size={15}/> Approve scope and resources</button>}
            {["running", "queued"].includes(selectedCampaign.status) && <button className="icon-button" type="button" disabled={busy} onClick={() => runAction(pauseScreeningCampaign)}><Pause size={14}/> Pause</button>}
            {selectedCampaign.status === "paused" && <button className="icon-button" type="button" disabled={busy} onClick={() => runAction(resumeScreeningCampaign)}><Play size={14}/> Resume</button>}
            {["running", "queued", "paused"].includes(selectedCampaign.status) && <button className="icon-button" type="button" disabled={busy} onClick={() => runAction(cancelScreeningCampaign)}><Square size={14}/> Cancel</button>}
          </div>
          <div className="screening-item-table"><table><thead><tr><th>Compound</th><th>Status</th><th>Affinity</th><th></th></tr></thead><tbody>
            {(selectedCampaign.items || []).map((item) => <tr key={item.id}><td>{item.compound_name}</td><td>{item.status}</td><td>{item.result?.best_affinity_kcal_mol ?? "—"}</td><td>{item.status === "failed" && <button className="icon-button" type="button" disabled={busy} onClick={() => runAction((id) => retryScreeningCampaignItem(id, item.id))}><RotateCw size={14}/> Retry</button>}</td></tr>)}
          </tbody></table></div>
          {selectedCampaign.candidate_ranking?.length > 0 && <div className="screening-ranking"><h4>Same-target affinity ranking</h4>{selectedCampaign.candidate_ranking.map((candidate) => <p key={candidate.item_id}>#{candidate.rank} · {selectedCampaign.items.find((item) => item.id === candidate.item_id)?.compound_name} · {candidate.affinity_kcal_mol} kcal/mol</p>)}</div>}
          <p className="screening-caveat"><AlertTriangle size={14}/> Docking affinity ranks candidates within this campaign only. It is not experimental binding or a probability of therapeutic success.</p>
        </div>}
      </section>
    </div>
  </section>;
}
