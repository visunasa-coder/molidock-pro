import React from "react";
import { Activity, CheckCircle2, Clock3, FlaskConical, Info } from "lucide-react";
import { calculateValidationRmsd, createValidationRecord, exportValidationRecord, listValidationRecords } from "./api.js";
import { useEffect, useState } from "react";
import "./ScientificWorkspaces.css";

const standaloneBenchmark = {
  name: "HIV-1 protease · 1HSG / MK1",
  engine: "AutoDock Vina 1.2.7 · standalone CLI",
  score: -11.574,
  rmsd: 0.489301,
  repeatable: true,
};

export default function ScientificValidationWorkspace({ jobs = [], onError = () => {} }) {
  const [records, setRecords] = useState([]);
  const [registering, setRegistering] = useState("");
  const [referenceFiles, setReferenceFiles] = useState({});
  const [orderAssertions, setOrderAssertions] = useState({});
  const [calculatingRmsd, setCalculatingRmsd] = useState("");
  const [rmsdErrors, setRmsdErrors] = useState({});
  useEffect(() => {
    let active = true;
    listValidationRecords().then((payload) => {
      if (active) setRecords(payload.records || []);
    }).catch(() => {
      if (active) setRecords([]);
    });
    return () => { active = false; };
  }, []);
  const completed = jobs.filter((job) => job.status === "completed");
  const failed = jobs.filter((job) => job.status === "failed");
  const liveScores = completed.map((job) => job.best_affinity_kcal_mol).filter(Number.isFinite);
  const registeredJobs = new Set(records.map((record) => record.job_id));
  const rmsds = records.map((record) => record.provenance?.rmsd_angstrom).filter(Number.isFinite);
  const rmsdStatuses = records.reduce((counts, record) => {
    const state = record.provenance?.rmsd_status || "not_calculated";
    counts[state] = (counts[state] || 0) + 1;
    return counts;
  }, {});
  async function registerJob(job) {
    setRegistering(job.id);
    try {
      const record = await createValidationRecord({ job_id: job.id, title: `${job.protein_name} / ${job.ligand_name}`.slice(0, 200), category: "other" });
      setRecords((current) => [record, ...current]);
    } catch (error) {
      onError(error.message || "Could not register this benchmark record.");
    } finally {
      setRegistering("");
    }
  }
  async function calculateRmsd(record) {
    const file = referenceFiles[record.id];
    if (!file) {
      setRmsdErrors((current) => ({ ...current, [record.id]: "Choose one native reference SDF or MOL file." }));
      return;
    }
    setCalculatingRmsd(record.id);
    setRmsdErrors((current) => ({ ...current, [record.id]: "" }));
    try {
      const updated = await calculateValidationRmsd(record.id, file, orderAssertions[record.id] === true);
      setRecords((current) => current.map((item) => item.id === record.id ? updated : item));
    } catch (error) {
      setRmsdErrors((current) => ({ ...current, [record.id]: error.message || "RMSD calculation failed." }));
    } finally {
      setCalculatingRmsd("");
    }
  }
  return (
    <div className="science-workspace">
      <section className="science-card science-intro"><div className="science-icon"><Activity size={21} /></div><div><p className="science-kicker">REPRODUCIBILITY · OWNER-SCOPED JOBS</p><h2>Scientific validation</h2><p>Keep standalone reference evidence separate from results executed and retrieved through this MoliDock account.</p></div></section>
      <section className="science-metrics"><div className="science-metric"><span>Successful owned jobs</span><strong>{completed.length}</strong></div><div className="science-metric"><span>Failed owned jobs</span><strong>{failed.length}</strong></div><div className="science-metric"><span>Integrated score range</span><strong>{liveScores.length ? `${Math.min(...liveScores).toFixed(2)} to ${Math.max(...liveScores).toFixed(2)}` : "No score yet"}</strong></div></section>
      <section className="science-metrics" aria-label="Persisted validation summary"><div className="science-metric"><span>Persisted records</span><strong>{records.length}</strong></div><div className="science-metric"><span>RMSD calculated</span><strong>{rmsdStatuses.calculated || 0}</strong></div><div className="science-metric"><span>Below 2 Å threshold</span><strong>{rmsds.filter((value) => value < 2).length}</strong></div><div className="science-metric"><span>Mean recorded RMSD</span><strong>{rmsds.length ? `${(rmsds.reduce((sum, value) => sum + value, 0) / rmsds.length).toFixed(3)} Å` : "Not calculated"}</strong></div></section>
      <section className="science-columns">
        <article className="science-card"><h3><FlaskConical size={17} /> Preserved reference benchmark</h3><p className="science-kicker">{standaloneBenchmark.name}</p><dl className="science-details"><dt>Execution provenance</dt><dd>{standaloneBenchmark.engine}</dd><dt>Top score</dt><dd>{standaloneBenchmark.score.toFixed(3)} kcal/mol</dd><dt>Pose RMSD</dt><dd>{standaloneBenchmark.rmsd.toFixed(6)} Å</dd><dt>Same-seed output</dt><dd>{standaloneBenchmark.repeatable ? "Two outputs byte-identical" : "Not established"}</dd></dl><div className="science-callout"><Info size={16} /><span>One protocol-specific redocking result. It does not establish general accuracy, measured affinity, or biological efficacy.</span></div></article>
        <article className="science-card"><h3><CheckCircle2 size={17} /> Integrated application jobs</h3>{completed.length || failed.length ? <ul className="validation-job-list">{[...completed, ...failed].slice(0, 10).map((job) => <li key={job.id}><span className="job-state"><span className={job.status === "completed" ? "status-dot good" : "status-dot bad"} />{job.status}</span><b>{job.protein_name} / {job.ligand_name}</b><span>{Number.isFinite(job.best_affinity_kcal_mol) ? `${job.best_affinity_kcal_mol.toFixed(3)} kcal/mol` : "No score recorded"}</span><small>Job {job.id.slice(0, 8)} · seed {job.seed ?? "not recorded"}</small>{job.status === "completed" && <button className="secondary-button" disabled={registering === job.id || registeredJobs.has(job.id)} onClick={() => registerJob(job)}>{registeredJobs.has(job.id) ? "Recorded" : registering === job.id ? "Saving…" : "Add to validation"}</button>}</li>)}</ul> : <div className="science-empty"><Clock3 size={18} /><p>Run a real docking job to add owner-scoped integrated results here.</p></div>}<p className="science-limit">Docking scores are engine-specific scoring outputs. This view does not calculate RMSD for application jobs unless a native reference pose is supplied.</p></article>
      </section>
      <section className="science-card"><h3><FlaskConical size={17} /> Persisted benchmark records</h3>{records.length ? <ul className="validation-job-list">{records.map((record) => <li key={record.id}><span className="job-state">{record.category}</span><b>{record.title}</b><span>{Number(record.provenance?.score_kcal_mol).toFixed(3)} kcal/mol</span><small>Integrated job {record.job_id.slice(0, 8)} · RMSD {record.provenance?.rmsd_status === "calculated" ? `${record.provenance.rmsd_angstrom} Å` : record.provenance?.rmsd_status || "not calculated"}</small>
        {record.provenance?.rmsd_failure_reason && <small role="status">{record.provenance.rmsd_failure_reason}</small>}
        <div className="science-actions"><label>Native reference SDF/MOL<input type="file" accept=".sdf,.mol" onChange={(event) => setReferenceFiles((current) => ({ ...current, [record.id]: event.target.files?.[0] || null }))} /></label><label><input type="checkbox" checked={orderAssertions[record.id] === true} onChange={(event) => setOrderAssertions((current) => ({ ...current, [record.id]: event.target.checked }))} /> Confirm same heavy-atom order if coordinate anchors cannot be established</label><button className="secondary-button" type="button" disabled={!referenceFiles[record.id] || calculatingRmsd === record.id} onClick={() => calculateRmsd(record)}>{calculatingRmsd === record.id ? "Calculating…" : "Calculate reference RMSD"}</button><button className="secondary-button" type="button" onClick={() => exportValidationRecord(record.id).catch((error) => onError(error.message || "Could not export validation record."))}>Export JSON</button></div>
        {rmsdErrors[record.id] && <small role="alert">{rmsdErrors[record.id]}</small>}
      </li>)}</ul> : <div className="science-empty"><Clock3 size={18} /><p>Register a completed owned job to persist its engine, input, parameter, runtime, and output-hash provenance.</p></div>}<p className="science-limit">Reference-pose RMSD is calculated in the receptor coordinate frame without fitting. A 2 Å pose-reproduction threshold is evidence for pose reproduction only; it does not establish binding or biological activity.</p></section>
    </div>
  );
}
