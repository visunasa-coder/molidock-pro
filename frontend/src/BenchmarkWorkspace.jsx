import React, { useCallback, useEffect, useState } from "react";
import { API_BASE, getToken, request } from "./api.js";

const emptyTarget = (n) => ({
  target_id: `target-${n}`,
  title: "",
  structure_source: "RCSB PDB",
  structure_id: "",
  ligand_identifier: "",
  preparation_notes: "",
  seeds: "20261125",
  receptor_file: null,
  ligand_file: null,
  reference_file: null,
});

function saveDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export default function BenchmarkWorkspace({ onError }) {
  const [title, setTitle] = useState("Curated redocking benchmark");
  const [targets, setTargets] = useState([emptyTarget(1)]);
  const [box, setBox] = useState({ center_x: "11.634", center_y: "22.470", center_z: "5.8585", size_x: "24.854", size_y: "20.214", size_z: "18.635", exhaustiveness: "8", num_modes: "9" });
  const [assertOrder, setAssertOrder] = useState(false);
  const [runs, setRuns] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const refresh = useCallback(async () => {
    const data = await request("/validation/benchmarks");
    setRuns(data.runs || []);
  }, []);

  useEffect(() => {
    refresh().catch((error) => onError?.(error.message));
  }, [refresh, onError]);

  useEffect(() => {
    if (!runs.some((run) => ["queued", "running"].includes(run.status))) return undefined;
    const timer = window.setInterval(() => refresh().catch(() => {}), 4000);
    return () => window.clearInterval(timer);
  }, [runs, refresh]);

  const updateTarget = (index, key, value) => setTargets((current) => current.map((target, i) => i === index ? { ...target, [key]: value } : target));
  const updateBox = (key, value) => setBox((current) => ({ ...current, [key]: value }));

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const manifests = [];
      for (const target of targets) {
        if (!target.receptor_file || !target.ligand_file || !target.reference_file) throw new Error(`Select all three prepared structure files for ${target.target_id}.`);
        const form = new FormData();
        form.append("receptor_file", target.receptor_file);
        form.append("ligand_file", target.ligand_file);
        form.append("reference_file", target.reference_file);
        const uploaded = await request("/validation/benchmarks/inputs", { method: "POST", body: form });
        const seeds = target.seeds.split(",").map((value) => Number(value.trim()));
        manifests.push({
          target_id: target.target_id.trim(), title: target.title.trim(),
          structure_source: target.structure_source.trim(), structure_id: target.structure_id.trim(),
          ligand_identifier: target.ligand_identifier.trim(), preparation_notes: target.preparation_notes.trim(),
          ...uploaded.inputs, seeds,
        });
      }
      const numericBox = Object.fromEntries(Object.entries(box).map(([key, value]) => [key, Number(value)]));
      await request("/validation/benchmarks", {
        method: "POST",
        body: JSON.stringify({ title, targets: manifests, box: numericBox, cpu: 1, assert_same_atom_order: assertOrder }),
      });
      setMessage("Benchmark queued. Each target and seed will retain its own status, hashes and failure reason.");
      await refresh();
    } catch (error) {
      setMessage(error.message);
      onError?.(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function cancel(runId) {
    try { await request(`/validation/benchmarks/${runId}/cancel`, { method: "POST" }); await refresh(); }
    catch (error) { onError?.(error.message); }
  }

  async function download(runId, kind) {
    const response = await fetch(`${API_BASE}/validation/benchmarks/${runId}/export.${kind}`, { headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {} });
    if (!response.ok) throw new Error(`Export failed (${response.status}).`);
    saveDownload(await response.blob(), `molidock-benchmark-${runId}.${kind}`);
  }

  return (
    <section className="surface scientific-workspace" aria-labelledby="benchmark-title">
      <div className="panel-heading"><div><h2 id="benchmark-title">Scientific benchmark runner</h2><p className="muted-copy">Run prepared, provenance-labeled redocking cases with symmetry-aware RMSD in the receptor frame.</p></div><button type="button" onClick={() => refresh().catch((error) => onError?.(error.message))}>Refresh</button></div>
      <div className="notice-card"><strong>Prepared inputs only.</strong> Receptor and ligand must already be valid PDBQT files; the reference must be one coordinate-bearing SDF/MOL. This workspace does not prepare structures or verify source metadata. Repeated seeds are trials of one target, not independent targets. RMSD is calculated without ligand fitting.</div>
      <form className="benchmark-form" onSubmit={submit}>
        <label>Run title<input required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} /></label>
        {targets.map((target, index) => (
          <fieldset className="benchmark-target" key={target.target_id}>
            <legend>Target {index + 1}</legend>
            <div className="form-grid">
              <label>Target key<input required value={target.target_id} onChange={(event) => updateTarget(index, "target_id", event.target.value)} /></label>
              <label>Display title<input required value={target.title} onChange={(event) => updateTarget(index, "title", event.target.value)} /></label>
              <label>Structure source<input required value={target.structure_source} onChange={(event) => updateTarget(index, "structure_source", event.target.value)} /></label>
              <label>Structure ID<input required value={target.structure_id} onChange={(event) => updateTarget(index, "structure_id", event.target.value)} /></label>
              <label>Ligand identifier<input required value={target.ligand_identifier} onChange={(event) => updateTarget(index, "ligand_identifier", event.target.value)} /></label>
              <label>Random seeds<input required value={target.seeds} onChange={(event) => updateTarget(index, "seeds", event.target.value)} aria-describedby="seed-help" /></label>
              <label>Preparation notes<textarea value={target.preparation_notes} maxLength={2000} onChange={(event) => updateTarget(index, "preparation_notes", event.target.value)} /></label>
            </div>
            <p id="seed-help" className="muted-copy">Comma-separated integers, at most five seeds per target.</p>
            <div className="form-grid">
              <label>Prepared receptor PDBQT<input required type="file" accept=".pdbqt" onChange={(event) => updateTarget(index, "receptor_file", event.target.files?.[0] || null)} /></label>
              <label>Prepared ligand PDBQT<input required type="file" accept=".pdbqt" onChange={(event) => updateTarget(index, "ligand_file", event.target.files?.[0] || null)} /></label>
              <label>Native ligand reference SDF/MOL<input required type="file" accept=".sdf,.mol" onChange={(event) => updateTarget(index, "reference_file", event.target.files?.[0] || null)} /></label>
            </div>
            {targets.length > 1 && <button type="button" onClick={() => setTargets((current) => current.filter((_, i) => i !== index))}>Remove target</button>}
          </fieldset>
        ))}
        <button type="button" onClick={() => setTargets((current) => current.length >= 20 ? current : [...current, emptyTarget(current.length + 1)])} disabled={targets.length >= 20}>Add target</button>
        <h3>Docking box</h3>
        <div className="form-grid">{Object.entries(box).map(([key, value]) => <label key={key}>{key.replaceAll("_", " ")}<input required type="number" step="any" value={value} onChange={(event) => updateBox(key, event.target.value)} /></label>)}</div>
        <label className="inline-choice"><input type="checkbox" checked={assertOrder} onChange={(event) => setAssertOrder(event.target.checked)} /> I confirm reference heavy-atom order matches the prepared ligand when coordinate anchoring cannot establish a unique mapping.</label>
        <button type="submit" disabled={busy}>{busy ? "Uploading and queueing…" : "Queue benchmark"}</button>
        {message && <p role="status">{message}</p>}
      </form>
      <h3>Saved benchmark runs</h3>
      {runs.length === 0 ? <p className="muted-copy">No benchmark runs yet.</p> : runs.map((run) => (
        <BenchmarkRunCard key={run.id} run={run} onCancel={cancel} onDownload={download} onError={onError} />
      ))}
    </section>
  );
}

function BenchmarkRunCard({ run, onCancel, onDownload, onError }) {
  const [details, setDetails] = useState(null);
  async function openDetails() {
    try { setDetails(await request(`/validation/benchmarks/${run.id}`)); }
    catch (error) { onError?.(error.message); }
  }
  return <article className="panel-card benchmark-run">
    <div className="panel-heading"><div><strong>{run.title}</strong><p className="muted-copy">{run.status} · {run.id}</p></div>
      <div className="button-row"><button type="button" onClick={() => openDetails()}>Details</button>{["queued", "running"].includes(run.status) && <button type="button" onClick={() => onCancel(run.id)}>Cancel</button>}
        <button type="button" onClick={() => onDownload(run.id, "json").catch((error) => onError?.(error.message))}>JSON</button><button type="button" onClick={() => onDownload(run.id, "csv").catch((error) => onError?.(error.message))}>CSV</button>
      </div>
    </div>
    {run.aggregate && Object.keys(run.aggregate).length > 0 && <p>Unique targets: {run.aggregate.unique_targets}; target success: {run.aggregate.unique_target_success_2a_rate == null ? "not available" : `${(100 * run.aggregate.unique_target_success_2a_rate).toFixed(1)}%`} ({run.aggregate.unique_target_success_2a_numerator}/{run.aggregate.unique_target_success_2a_denominator} targets); target-seed RMSDs evaluated: {run.aggregate.target_seed_rmsd_evaluated_count_non_independent}. Repeated seeds are not independent targets.</p>}
    {details?.results?.map((row) => <p key={row.id}>{row.target_id} · seed {row.seed}: {row.status}; score {row.score_kcal_mol ?? "—"} kcal/mol; RMSD {row.rmsd_angstrom ?? "—"} Å{row.failure_reason ? `; ${row.failure_reason}` : ""}</p>)}
  </article>;
}
