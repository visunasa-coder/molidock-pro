import React, { useEffect, useState } from "react";
import { request } from "./api.js";
import { ArrowLeft, Atom, Beaker, Check, CircleAlert, FlaskConical, LoaderCircle, Sparkles } from "lucide-react";
import "./MolecularDesignWorkspace.css";

const EXAMPLES = [
  { name: "Indinavir", smiles: "CC(C)(C)NC(=O)[C@@H]1CN(CCN1C[C@H](C[C@@H](CC2=CC=CC=C2)C(=O)N[C@@H]3[C@@H](CC4=CC=CC=C34)O)O)CC5=CN=CC=C5", source: "PubChem CID 5362440", url: "https://pubchem.ncbi.nlm.nih.gov/compound/5362440" },
  { name: "Aspirin", smiles: "CC(=O)Oc1ccccc1C(=O)O", source: "PubChem CID 2244", url: "https://pubchem.ncbi.nlm.nih.gov/compound/2244" },
  { name: "Caffeine", smiles: "Cn1c(=O)c2c(ncn2C)n(C)c1=O", source: "PubChem CID 2519", url: "https://pubchem.ncbi.nlm.nih.gov/compound/2519" },
];

const descriptorRows = [
  ["Molecular weight", "molecular_weight_g_mol", "g/mol"],
  ["cLogP", "logp", ""],
  ["Polar surface area", "tpsa_angstrom2", "Ã…Â²"],
  ["H bond donors", "h_bond_donors", ""],
  ["H bond acceptors", "h_bond_acceptors", ""],
  ["Rotatable bonds", "rotatable_bonds", ""],
  ["Heavy atoms", "heavy_atom_count", ""],
  ["Fraction spÂ³", "fraction_csp3", ""],
];

export default function MolecularDesignWorkspace({ onClose, onError }) {
  const [smiles, setSmiles] = useState(EXAMPLES[0].smiles);
  const [presetSource, setPresetSource] = useState(EXAMPLES[0]);
  const [conformerCount, setConformerCount] = useState(3);
  const [result, setResult] = useState(null);
  const [identityResult, setIdentityResult] = useState(null);
  const [identityLoading, setIdentityLoading] = useState(false);
  const [identityError, setIdentityError] = useState("");
  const [loading, setLoading] = useState(false);
  const [localError, setLocalError] = useState("");
  const [copied, setCopied] = useState(false);
  const [forceField, setForceField] = useState("MMFF94");
  const [mmResult, setMmResult] = useState(null);
  const [mmJob, setMmJob] = useState(null);

  async function analyze(event) {
    event.preventDefault();
    setLoading(true);
    setLocalError("");
    setResult(null);
    try {
      const analysis = await request("/design/analyze", {
        method: "POST",
        body: JSON.stringify({ smiles: smiles.trim(), conformer_count: Number(conformerCount), seed: 20261124 }),
      });
      setResult(analysis);
    } catch (error) {
      const message = error?.message || "Molecular analysis failed.";
      setLocalError(message);
      onError?.(message);
    } finally {
      setLoading(false);
    }
  }

  async function analyzeIdentity() {
    setIdentityLoading(true);
    setIdentityError("");
    setIdentityResult(null);
    try {
      const identity = await request("/chemistry/structure/identity", {
        method: "POST",
        body: JSON.stringify({ smiles: smiles.trim() }),
      });
      setIdentityResult(identity);
    } catch (error) {
      const message = error?.message || "Open Babel identity analysis failed.";
      setIdentityError(message);
      onError?.(message);
    } finally {
      setIdentityLoading(false);
    }
  }

  async function optimizeGeometry() {
    setLoading(true);
    setLocalError("");
    setMmResult(null);
    try {
      const submitted = await request("/scientific-jobs/molecular-mechanics", {
        method: "POST",
        body: JSON.stringify({ smiles: smiles.trim(), force_field: forceField, seed: 20261124, max_iterations: 200 }),
      });
      setMmJob(submitted);
      setMmResult(null);
    } catch (error) {
      const message = error?.message || "Molecular mechanics optimization failed.";
      setLocalError(message);
      onError?.(message);
    } finally { setLoading(false); }
  }

  async function cancelMmJob() {
    if (!mmJob?.id) return;
    try { setMmJob(await request(`/scientific-jobs/${mmJob.id}`, { method: "DELETE" })); }
    catch (error) { const message = error?.message || "Could not cancel molecular mechanics job."; setLocalError(message); onError?.(message); }
  }

  useEffect(() => {
    if (!mmJob?.id || !["queued", "running"].includes(mmJob.status)) return undefined;
    let disposed = false;
    const timer = window.setInterval(async () => {
      try {
        const current = await request(`/scientific-jobs/${mmJob.id}`);
        if (disposed) return;
        setMmJob(current);
        if (current.status === "completed") setMmResult(current.result);
        if (["failed", "cancelled"].includes(current.status) && current.error_message) setLocalError(current.error_message);
      } catch (error) {
        if (!disposed) { const message = error?.message || "Could not refresh scientific job status."; setLocalError(message); onError?.(message); }
      }
    }, 1000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [mmJob?.id, mmJob?.status, onError]);

  async function copySmiles() {
    if (!result?.canonical_smiles || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(result.canonical_smiles);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setLocalError("Clipboard access is unavailable in this browser.");
    }
  }

  const ro5 = result?.descriptors?.lipinski_rule_of_five;

  return (
    <main className="mdw-shell">
      <header className="mdw-header">
        <button className="mdw-back" type="button" onClick={onClose} aria-label="Return to main workspace"><ArrowLeft size={17} /> Workspace</button>
        <div className="mdw-brand"><span><Atom size={20} /></span><div><p>MOLECULAR ENGINEERING</p><h1>Molecular design</h1></div></div>
        <div className="mdw-status">Availability checked per operation</div>
      </header>

      <div className="mdw-layout">
        <section className="mdw-card mdw-input-card">
          <div className="mdw-section-title"><div className="mdw-icon"><FlaskConical size={19} /></div><div><h2>Design input</h2><p>Validate and characterize a candidate structure</p></div></div>
          <form onSubmit={analyze}>
            <label className="mdw-label" htmlFor="mdw-smiles">SMILES</label>
            <textarea id="mdw-smiles" value={smiles} onChange={(event) => { setSmiles(event.target.value); setPresetSource(null); setIdentityResult(null); setIdentityError(""); }} maxLength={4000} rows={7} placeholder="Enter a SMILES structure" required spellCheck="false" />
            <div className="mdw-field-foot"><span>{smiles.length}/4,000 characters</span><span>Canonicalization Â· fragments Â· descriptors</span></div>
            <div className="mdw-examples" aria-label="Example molecules">
              {EXAMPLES.map((example) => <button key={example.name} type="button" onClick={() => { setSmiles(example.smiles); setPresetSource(example); setIdentityResult(null); setIdentityError(""); }}>{example.name}</button>)}
            </div>
            {presetSource && <p className="mdw-note">Preset identity: <a href={presetSource.url} target="_blank" rel="noreferrer">{presetSource.source}</a>. Structure includes the PubChem-recorded stereochemistry.</p>}
            <label className="mdw-label" htmlFor="mdw-conformers">Conformer count</label>
            <select id="mdw-conformers" value={conformerCount} onChange={(event) => setConformerCount(event.target.value)}>
              <option value={0}>0 â€” descriptors only</option><option value={1}>1 conformer</option><option value={3}>3 conformers</option><option value={5}>5 conformers</option><option value={8}>8 conformers (maximum)</option>
            </select>
            <p className="mdw-note">Conformer generation uses a fixed seed for reproducibility when the installed RDKit build supports it.</p>
            <button className="mdw-submit" type="submit" disabled={loading || !smiles.trim()}>{loading ? <><LoaderCircle className="mdw-spin" size={17} /> Analyzing structureâ€¦</> : <><Sparkles size={17} /> Analyze molecule</>}</button><button className="mdw-submit" type="button" onClick={analyzeIdentity} disabled={identityLoading || !smiles.trim()}>{identityLoading ? <><LoaderCircle className="mdw-spin" size={17} /> Checking identity?</> : <><Atom size={17} /> Open Babel identity</>}</button>
          </form>
          <div style={{display:"grid",gap:9,marginTop:16}}><label className="mdw-label" htmlFor="mdw-force-field">Molecular mechanics force field</label><select id="mdw-force-field" value={forceField} onChange={(event)=>setForceField(event.target.value)}><option value="MMFF94">MMFF94</option><option value="MMFF94s">MMFF94s</option><option value="UFF">UFF</option></select><p className="mdw-note">Bounded to 80 heavy atoms and one conformer. Energies are intramolecular potential energies.</p><button className="mdw-submit" type="button" disabled={loading||!smiles.trim()||["queued","running"].includes(mmJob?.status)} onClick={optimizeGeometry}>{loading?<><LoaderCircle className="mdw-spin" size={17}/> Submitting geometry jobâ€¦</>:<><Atom size={17}/> Minimize geometry</>}</button></div>
          {localError && <div className="mdw-error" role="alert"><CircleAlert size={17} /><span>{localError}</span></div>}
        </section>

        <section className="mdw-results" aria-live="polite">
          {identityError && <div className="mdw-error" role="alert"><CircleAlert size={17} /><span>{identityError}</span></div>}
          {identityResult && <div className="mdw-card"><div className="mdw-section-title"><div className="mdw-icon"><Atom size={19} /></div><div><h2>Open Babel structure identity</h2><p>{identityResult.method?.software}</p></div></div><div className="mdw-metrics"><div className="mdw-metric"><span>Formula</span><strong>{identityResult.formula}</strong></div><div className="mdw-metric"><span>Average molecular mass</span><strong>{identityResult.molecular_weight_g_mol} g/mol</strong></div><div className="mdw-metric"><span>InChIKey</span><strong>{identityResult.inchikey}</strong></div></div><p className="mdw-note">Canonical SMILES</p><code>{identityResult.canonical_smiles}</code><p className="mdw-limitations">Identity calculation only; it does not provide logP, TPSA, fingerprints, ADMET, biological activity, or conformers. {identityResult.method?.limitations}</p>{identityResult.method?.warnings?.map((warning) => <p className="mdw-note" key={warning}>{warning}</p>)}</div>}
          {mmJob && <div className="mdw-card"><strong>Molecular mechanics job Â· {mmJob.status}</strong><span>{mmJob.error_message || `${mmJob.operation} Â· ${mmJob.id}`}</span>{["queued","running"].includes(mmJob.status) && <button className="mdw-back" type="button" onClick={cancelMmJob}>Cancel job</button>}</div>}
          {!result && !loading && <div className="mdw-card mdw-empty"><div className="mdw-empty-icon"><Beaker size={24} /></div><h2>Analysis workspace</h2><p>Submit a validated SMILES to run the chemistry methods available in this environment. Descriptor, scaffold, and conformer methods depend on a compatible chemistry engine.</p><div className="mdw-empty-tags"><span>Descriptors · engine dependent</span><span>Scaffold · engine dependent</span><span>Conformers · engine dependent</span></div></div>}
          {loading && <div className="mdw-card mdw-loading"><LoaderCircle className="mdw-spin" size={26} /><strong>Calculating molecular properties</strong><span>Validating structure and running bounded analysis</span></div>}
          {result && <>
            <div className="mdw-card mdw-overview">
              <div className="mdw-overview-top"><div><p className="mdw-kicker">VALID STRUCTURE Â· {result.method?.software} {result.method?.version}</p><h2>{result.descriptors?.formula || "Molecular candidate"}</h2></div><button type="button" className="mdw-copy" onClick={copySmiles} aria-label="Copy canonical SMILES">{copied ? <Check size={15} /> : "Copy SMILES"}</button></div>
              <code>{result.canonical_smiles}</code>
              <div className="mdw-ro5"><span className={ro5?.violations === 0 ? "mdw-pass" : "mdw-review"}>{ro5?.violations === 0 ? "Within" : `${ro5?.violations ?? 0} violation(s)`}</span><div><strong>Rule of Five screen</strong><small>{ro5?.method || "Descriptor threshold screen"}</small></div></div>
            </div>
            <div className="mdw-card">
              <div className="mdw-section-title"><div className="mdw-icon"><Atom size={19} /></div><div><h2>Molecular properties</h2><p>Calculated descriptors, not clinical predictions</p></div></div>
              <div className="mdw-metrics">{descriptorRows.map(([label, key, unit]) => <div className="mdw-metric" key={key}><span>{label}</span><strong>{result.descriptors?.[key] ?? "â€”"}{unit && result.descriptors?.[key] != null ? ` ${unit}` : ""}</strong></div>)}</div>
            </div>
            <div className="mdw-card mdw-analysis-grid">
              <article><h3>Scaffold</h3>{result.scaffold?.available ? <><code>{result.scaffold.murcko_smiles || "Acyclic structure"}</code><small>{result.scaffold.method}</small></> : <><span className="mdw-unavailable">Unavailable in this RDKit build</span><small>{result.scaffold?.method}</small></>}</article>
              <article><h3>Fragments <span>{result.fragments?.length ?? 0}</span></h3>{result.fragments?.length ? result.fragments.map((fragment, index) => <code key={`${fragment}-${index}`}>{fragment}</code>) : <small>No disconnected fragments found.</small>}</article>
              <article><h3>Stereocenters <span>{result.stereochemistry?.length ?? 0}</span></h3>{result.stereochemistry?.length ? result.stereochemistry.map((center) => <small key={center.atom_index}>Atom {center.atom_index + 1} Â· {center.assignment}</small>) : <small>No stereocenters assigned.</small>}</article>
              <article><h3>Structural alerts <span>{result.structural_alerts?.length ?? 0}</span></h3>{result.structural_alerts?.length ? result.structural_alerts.map((alert) => <div className="mdw-alert" key={alert.id}><CircleAlert size={14} /><span><strong>{alert.id.replaceAll("_", " ")}</strong><small>{alert.description}</small></span></div>) : <small>No configured SMARTS alert matched. This does not establish safety.</small>}</article>
            </div>
            <div className="mdw-card">
              <div className="mdw-section-title"><div className="mdw-icon"><Sparkles size={18} /></div><div><h2>Conformer analysis</h2><p>{result.method?.conformer_method || "No conformers requested"}</p></div></div>
              {result.conformers?.length ? <div className="mdw-conformers">{result.conformers.map((conformer) => <div key={conformer.rank}><b>Conformer {conformer.rank}</b><span>{conformer.force_field || "No force field"}</span><strong>{conformer.energy_kcal_mol == null ? "Energy unavailable" : `${conformer.energy_kcal_mol} kcal/mol`}</strong><small>{conformer.minimization_converged == null ? "Not minimized" : conformer.minimization_converged ? "Minimization converged" : "Minimization did not converge"}</small></div>)}</div> : <p className="mdw-note">No 3D conformers were generated. {result.method?.conformer_method}</p>}
            </div>
            <p className="mdw-limitations">{result.method?.limitations}</p>
          </>}
          {mmResult&&<div className="mdw-card"><div className="mdw-section-title"><div className="mdw-icon"><Atom size={19}/></div><div><h2>{mmResult.force_field} geometry optimization</h2><p>{mmResult.method?.software} {mmResult.method?.version} Â· {mmResult.method?.embedding}</p></div></div><div className="mdw-metrics"><div className="mdw-metric"><span>Initial potential energy</span><strong>{mmResult.initial_potential_energy} {mmResult.energy_units}</strong></div><div className="mdw-metric"><span>Final potential energy</span><strong>{mmResult.final_potential_energy} {mmResult.energy_units}</strong></div><div className="mdw-metric"><span>Optimization</span><strong>{mmResult.converged?"Converged":"Not converged"}</strong></div></div><details><summary>Optimized heavy-atom coordinates</summary><pre>{JSON.stringify(mmResult.atoms,null,2)}</pre></details><p className="mdw-limitations">{mmResult.method?.limitations}</p></div>}
        </section>
      </div>
    </main>
  );
}

