import React, { useState } from "react";
import { Activity, Download, FileUp, LoaderCircle, Waves } from "lucide-react";
import { analyzeTrajectory, downloadFile } from "./api.js";
import "./ScientificWorkspaces.css";

const formatAngstrom = (value) => `${Number(value).toFixed(3)} Å`;

export default function TrajectoryWorkspace({ onError = () => {} }) {
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (!file) {
      setError("Choose a multi-model PDB trajectory first.");
      return;
    }
    setBusy(true);
    setError("");
    setResult(null);
    onError("");
    try {
      setResult(await analyzeTrajectory(file));
    } catch (cause) {
      setError(cause.message || "Trajectory analysis failed.");
    } finally {
      setBusy(false);
    }
  }

  async function downloadInput() {
    try {
      await downloadFile(result.download_path, file?.name || "trajectory.pdb");
    } catch (cause) {
      setError(cause.message || "Could not download the retained trajectory.");
    }
  }

  return (
    <div className="science-workspace">
      <section className="science-card science-intro">
        <div className="science-icon"><Waves size={21} /></div>
        <div>
          <p className="science-kicker">COORDINATE ANALYSIS · LOCAL</p>
          <h2>Trajectory Analysis</h2>
          <p>Analyze an existing multi-model PDB trajectory. This workspace calculates coordinate metrics; it does not run molecular dynamics.</p>
        </div>
      </section>

      <form className="science-card science-form" onSubmit={submit}>
        <h3><FileUp size={17} /> Upload a trajectory</h3>
        <label htmlFor="trajectory-file">Multi-model PDB file</label>
        <input
          id="trajectory-file"
          type="file"
          accept=".pdb,text/plain"
          onChange={(event) => { setFile(event.target.files?.[0] || null); setResult(null); setError(""); }}
          aria-describedby="trajectory-upload-help"
        />
        <div className="science-actions">
          <span id="trajectory-upload-help">PDB MODEL/ENDMDL frames · up to 50 MB, 250 frames, 10,000 heavy atoms/frame</span>
          <button className="primary-button" type="submit" disabled={busy || !file}>
            {busy ? <><LoaderCircle size={16} className="spin" /> Analyzing…</> : <><Activity size={16} /> Analyze coordinates</>}
          </button>
        </div>
        {file && <p className="science-limit">Selected: {file.name} · {(file.size / (1024 * 1024)).toFixed(2)} MB</p>}
        {error && <div className="science-callout trajectory-error" role="alert">{error}</div>}
      </form>

      {result && <>
        <section className="science-metrics" aria-label="Trajectory summary">
          <div className="science-metric"><span>Frames</span><strong>{result.frame_count}</strong></div>
          <div className="science-metric"><span>Heavy atoms</span><strong>{result.heavy_atom_count.toLocaleString()}</strong></div>
          <div className="science-metric"><span>Mean RMSD to frame 1</span><strong>{formatAngstrom(result.rmsd_summary_angstrom.mean)}</strong></div>
          <div className="science-metric"><span>Maximum RMSD to frame 1</span><strong>{formatAngstrom(result.rmsd_summary_angstrom.maximum)}</strong></div>          {result.aligned_rmsd_summary_angstrom && <div className="science-metric"><span>Mean fitted RMSD</span><strong>{formatAngstrom(result.aligned_rmsd_summary_angstrom.mean)}</strong></div>}
          <div className="science-metric"><span>Mean per-atom RMSF</span><strong>{formatAngstrom(result.rmsf_summary_angstrom.mean_per_atom)}</strong></div>
          <div className="science-metric"><span>Maximum radius of gyration</span><strong>{formatAngstrom(Math.max(...result.radius_of_gyration_angstrom))}</strong></div>
        </section>

        <section className="science-card">
          <div className="science-intro trajectory-result-heading">
            <div><p className="science-kicker">COMPUTED FROM UPLOADED COORDINATES</p><h3>Frame analysis</h3></div>
            <button className="secondary-button" type="button" onClick={downloadInput}><Download size={15} /> Download input</button>
          </div>
          <div className="trajectory-table-wrap">
            <table className="trajectory-table">
              <thead><tr><th>Frame</th><th>RMSD to frame 1 (Å)</th>{result.aligned_rmsd_to_first_frame_angstrom && <th>Fitted RMSD (Å)</th>}<th>Radius of gyration (Å)</th></tr></thead>
              <tbody>{result.rmsd_to_first_frame_angstrom.map((rmsd, index) => (
                <tr key={index}><td>{index + 1}</td><td>{Number(rmsd).toFixed(5)}</td>{result.aligned_rmsd_to_first_frame_angstrom && <td>{Number(result.aligned_rmsd_to_first_frame_angstrom[index]).toFixed(5)}</td>}<td>{Number(result.radius_of_gyration_angstrom[index]).toFixed(5)}</td></tr>
              ))}</tbody>
            </table>
          </div>
          <h3>Most flexible atoms by RMSF</h3>
          <div className="trajectory-table-wrap">
            <table className="trajectory-table">
              <thead><tr><th>Residue</th><th>Chain</th><th>Atom</th><th>RMSF (Å)</th></tr></thead>
              <tbody>{result.top_rmsf_atoms.map((atom, index) => (
                <tr key={`${atom.chain}-${atom.residue_id}-${atom.atom_name}-${index}`}><td>{atom.residue} {atom.residue_id}</td><td>{atom.chain}</td><td>{atom.atom_name} ({atom.element})</td><td>{Number(atom.rmsf_angstrom).toFixed(5)}</td></tr>
              ))}</tbody>
            </table>
          </div>
          <dl className="science-details trajectory-provenance">
            <dt>Analysis status</dt><dd>{result.execution_status}</dd>
            <dt>Input SHA-256</dt><dd className="trajectory-hash">{result.input_sha256}</dd>
            <dt>Method</dt><dd>{result.method.software}: {result.method.rmsd}{result.method.aligned_rmsd ? "; " + result.method.aligned_rmsd : ""}; RMSF uses the mean coordinate.</dd>
            <dt>Input file</dt><dd>{file?.name || result.trajectory_id}</dd>
          </dl>
          <div className="science-callout"><strong>Interpretation limits.</strong> {result.method.limitations} {result.coordinate_frame_policy}</div>
        </section>
      </>}
    </div>
  );
}
