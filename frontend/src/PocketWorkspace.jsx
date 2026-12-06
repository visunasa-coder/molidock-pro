import React, { useState } from "react";
import { Activity, Crosshair, MapPin, Search } from "lucide-react";
import { createBlindDockingJobs, request } from "./api";
import "./ScientificWorkspaces.css";

export default function PocketWorkspace({ onError = () => {}, onJobsCreated = () => {} }) {
  const [structure, setStructure] = useState("");
  const [result, setResult] = useState(null);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [selectedCandidates, setSelectedCandidates] = useState([]);
  const [receptorFile, setReceptorFile] = useState(null);
  const [ligandFile, setLigandFile] = useState(null);
  const [blindResult, setBlindResult] = useState(null);

  async function detect(event) {
    event.preventDefault();
    setBusy(true);
    setResult(null);
    onError("");
    try {
      const data = await request("/pockets/detect", {
        method: "POST",
        body: JSON.stringify({ structure_text: structure, candidate_limit: 5, grid_spacing_angstrom: 2.5 }),
      });
      setResult(data);
      setSelected(0);
      setSelectedCandidates(data.candidates.slice(0, 1).map((item) => item.rank));
      onError("");
    } catch (error) {
      onError(error.message || "Pocket candidate calculation failed");
    } finally {
      setBusy(false);
    }
  }

  async function startBlindDocking(event) {
    event.preventDefault();
    if (!result || !receptorFile || !ligandFile || !selectedCandidates.length) return;
    setBusy(true);
    try {
      const boxes = result.candidates.filter((item) => selectedCandidates.includes(item.rank)).map((item) => ({
        center_x: item.center_angstrom[0], center_y: item.center_angstrom[1], center_z: item.center_angstrom[2],
        size_x: item.estimated_box_angstrom[0], size_y: item.estimated_box_angstrom[1], size_z: item.estimated_box_angstrom[2],
      }));
      const form = new FormData();
      form.set("protein_file", receptorFile);
      form.set("ligand_file", ligandFile);
      form.set("protein_name", "Pocket-screened receptor");
      form.set("ligand_name", ligandFile.name);
      form.set("pocket_boxes", JSON.stringify(boxes));
      form.set("exhaustiveness", "8");
      form.set("num_modes", "5");
      const created = await createBlindDockingJobs(form);
      setBlindResult(created);
      onJobsCreated(created);
    } catch (error) {
      onError(error.message || "Blind docking could not be queued");
    } finally {
      setBusy(false);
    }
  }

  function toggleCandidate(rank, checked) {
    setSelectedCandidates((current) => {
      if (!checked) return current.filter((item) => item !== rank);
      if (current.includes(rank)) return current;
      if (current.length >= 5) {
        onError("Blind docking is limited to five pocket candidates per group.");
        return current;
      }
      return [...current, rank].sort((a, b) => a - b);
    });
  }

  const candidate = result?.candidates?.[selected];
  return (
    <div className="science-workspace">
      <section className="science-card science-intro">
        <div className="science-icon"><Crosshair size={21} /></div>
        <div><p className="science-kicker">STRUCTURAL ANALYSIS · HEURISTIC</p><h2>Binding-site candidates</h2><p>Rank geometric void candidates in a protein structure and copy a candidate box into docking setup.</p></div>
      </section>
      <section className="science-card">
        <form onSubmit={detect} className="science-form">
          <label htmlFor="pocket-structure">Protein PDB or PDBQT coordinates</label>
          <textarea id="pocket-structure" rows={9} maxLength={4000000} value={structure} onChange={(event) => setStructure(event.target.value)} placeholder="Paste protein ATOM records. Water and hydrogen atoms are excluded from this geometric search." required />
          <div className="science-actions"><span>{structure.length.toLocaleString()} / 4,000,000 characters</span><button className="primary-button" disabled={busy || !structure.trim()}><Search size={16} />{busy ? "Ranking candidates…" : "Detect candidates"}</button></div>
        </form>
      </section>
      {result && <>
        <section className="science-metrics">
          <div className="science-metric"><span>Atoms analyzed</span><strong>{result.atom_count}</strong></div>
          <div className="science-metric"><span>Candidates returned</span><strong>{result.candidates.length}</strong></div>
          <div className="science-metric"><span>Method</span><strong>Geometric ranking</strong></div>
        </section>
        <section className="science-columns">
          <div className="science-card"><h3>Ranked regions</h3>{result.candidates.length ? <ol className="candidate-list">{result.candidates.map((item, index) => <li key={`${item.rank}-${item.center_angstrom.join(",")}`} className="candidate-item"><label><input type="checkbox" checked={selectedCandidates.includes(item.rank)} onChange={(event) => toggleCandidate(item.rank, event.target.checked)} /> Include</label><button className={index === selected ? "candidate-button selected" : "candidate-button"} onClick={() => setSelected(index)}><b>Candidate {item.rank}</b><span>Score {Number(item.score).toFixed(3)} · {item.surrounding_heavy_atoms} nearby atoms</span><small>{item.center_angstrom.map((value) => Number(value).toFixed(2)).join(", ")} Å</small></button></li>)}</ol> : <p>No candidates found for the supplied coordinates.</p>}</div>
          {candidate && <div className="science-card"><h3><MapPin size={16} /> Candidate {candidate.rank} details</h3><dl className="science-details"><dt>Center (Å)</dt><dd>{candidate.center_angstrom.map((value) => Number(value).toFixed(2)).join(", ")}</dd><dt>Suggested box (Å)</dt><dd>{candidate.estimated_box_angstrom.map((value) => Number(value).toFixed(1)).join(" × ")}</dd><dt>Heuristic score</dt><dd>{Number(candidate.score).toFixed(2)} / 100</dd><dt>Directional coverage</dt><dd>{Number(candidate.directional_coverage).toFixed(3)}</dd><dt>Shell atoms</dt><dd>{candidate.surrounding_heavy_atoms}</dd><dt>Nearby residues</dt><dd>{Array.isArray(candidate.nearby_residues) ? candidate.nearby_residues.map((item) => typeof item === "string" ? item : `${item.residue} (${item.min_distance_angstrom} Å)`).join(", ") || "None reported" : "Unavailable"}</dd></dl><button className="secondary-button" onClick={() => navigator.clipboard?.writeText(candidate.center_angstrom.map((value) => Number(value).toFixed(3)).join(", "))}><Activity size={15} />Copy center coordinates</button></div>}
        </section>
        <section className="science-card">
          <h3>Run bounded blind docking across selected regions</h3>
          <p>Runs one separate Vina job per selected box (maximum five). Supply receptor and ligand files already prepared as PDBQT. Review protonation, charges and stereochemistry before execution.</p>
          <form className="blind-docking-form" onSubmit={startBlindDocking}>
            <label>Prepared receptor (.pdbqt)<input type="file" accept=".pdbqt" onChange={(event) => setReceptorFile(event.target.files?.[0] || null)} required /></label>
            <label>Prepared ligand (.pdbqt)<input type="file" accept=".pdbqt" onChange={(event) => setLigandFile(event.target.files?.[0] || null)} required /></label>
            <button className="primary-button" disabled={busy || !selectedCandidates.length}>{busy ? "Queueing pocket jobs…" : `Queue ${selectedCandidates.length} pocket job${selectedCandidates.length === 1 ? "" : "s"}`}</button>
          </form>
          {blindResult && <p className="science-callout" role="status">Queued {blindResult.submitted_count} jobs in group {blindResult.batch_id}. Job progress is available in the Jobs workspace.</p>}
        </section>
        <p className="science-limit">{result.method.limitations} Candidate ranking is a geometric heuristic and has not been experimentally validated as a binding-site predictor.</p>
      </>}
    </div>
  );
}
