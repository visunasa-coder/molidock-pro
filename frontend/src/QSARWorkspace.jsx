import React, { useCallback, useEffect, useState } from "react";
import { Activity, AlertTriangle, Database, Play, Trash2 } from "lucide-react";
import { request } from "./api";
import "./ScientificWorkspaces.css";

export default function QSARWorkspace({ onError = () => {} }) {
  const [name, setName] = useState("");
  const [endpoint, setEndpoint] = useState("IC50");
  const [datasetSource, setDatasetSource] = useState("");
  const [sourceLicense, setSourceLicense] = useState("");
  const [datasetText, setDatasetText] = useState("");
  const [predictionText, setPredictionText] = useState("");
  const [models, setModels] = useState([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [fitResult, setFitResult] = useState(null);
  const [fitJob, setFitJob] = useState(null);
  const [predictions, setPredictions] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadModels = useCallback(async () => {
    try {
      const items = await request("/qsar/models");
      setModels(items);
      setSelectedModel((current) => current || items[0]?.id || "");
    } catch (error) { onError(error.message || "Could not load saved QSAR models."); }
  }, [onError]);
  useEffect(() => { loadModels(); }, [loadModels]);

  useEffect(() => {
    if (!fitJob?.id || !["queued", "running"].includes(fitJob.status)) return undefined;
    let disposed = false;
    const timer = window.setInterval(async () => {
      try {
        const current = await request(`/scientific-jobs/${fitJob.id}`);
        if (disposed) return;
        setFitJob(current);
        if (current.status === "completed") {
          setFitResult(current.result);
          setSelectedModel(current.result?.id || "");
          setBusy(false);
          await loadModels();
          window.clearInterval(timer);
        } else if (["failed", "cancelled"].includes(current.status)) {
          setBusy(false);
          if (current.error_message) onError(current.error_message);
          window.clearInterval(timer);
        }
      } catch (error) { if (!disposed) onError(error.message || "Could not refresh QSAR job status."); }
    }, 1000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [fitJob?.id, fitJob?.status, loadModels, onError]);

  const fit = async () => {
    setBusy(true); onError(""); setFitResult(null);
    let queued = false;
    try {
      const records = JSON.parse(datasetText);
      const result = await request("/scientific-jobs/qsar", { method: "POST", body: JSON.stringify({
        name, endpoint, records, dataset_source: datasetSource || "researcher supplied",
        source_license: sourceLicense || "not specified by researcher",
      }) });
      setFitJob(result);
      queued = true;
    } catch (error) { onError(error.message || "QSAR fitting failed."); }
    finally { if (!queued) setBusy(false); }
  };

  const cancelFit = async () => {
    if (!fitJob?.id) return;
    try { setFitJob(await request(`/scientific-jobs/${fitJob.id}`, { method: "DELETE" })); }
    catch (error) { onError(error.message || "Could not cancel QSAR job."); }
  };

  const predict = async () => {
    setBusy(true); onError(""); setPredictions(null);
    try {
      if (!selectedModel) throw new Error("Select a saved model first.");
      const smiles = predictionText.split(/\r?\n/).map((value)=>value.trim()).filter(Boolean);
      const result = await request(`/qsar/models/${selectedModel}/predict`, { method: "POST", body: JSON.stringify({ smiles }) });
      setPredictions(result);
    } catch (error) { onError(error.message || "Prediction failed."); }
    finally { setBusy(false); }
  };

  const remove = async () => {
    if (!selectedModel) return;
    setBusy(true);
    try { await request(`/qsar/models/${selectedModel}`, { method: "DELETE" }); setSelectedModel(""); setPredictions(null); await loadModels(); }
    catch (error) { onError(error.message || "Could not delete model."); }
    finally { setBusy(false); }
  };

  return <div className="science-workspace">
    <section className="science-card science-intro"><div className="science-icon"><Activity size={21}/></div><div><p className="science-kicker">STRUCTURE–ACTIVITY MODELING</p><h2>SAR and QSAR</h2><p>Fit a bounded ridge-regression model to researcher-supplied measured activity data. Model evaluation uses scaffold-separated train, validation, and held-out test partitions.</p></div></section>
    {fitJob && <section className="science-card"><h3>QSAR job · {fitJob.status}</h3><p>{fitJob.error_message || `${fitJob.operation} · ${fitJob.id}`}</p>{["queued","running"].includes(fitJob.status) && <button className="secondary-button" onClick={cancelFit}>Cancel fit</button>}</section>}
    <section className="science-card"><h3><Database size={17}/>Measured dataset</h3><div className="science-columns"><label>Model name<input value={name} maxLength={160} onChange={(event)=>setName(event.target.value)} placeholder="Optional model label"/></label><label>Measured endpoint<select value={endpoint} onChange={(event)=>setEndpoint(event.target.value)}><option>IC50</option><option>Ki</option><option>Kd</option><option>EC50</option></select></label><label>Dataset source<input value={datasetSource} maxLength={200} onChange={(event)=>setDatasetSource(event.target.value)} placeholder="DOI, database, or lab study"/></label><label>Source license<input value={sourceLicense} maxLength={120} onChange={(event)=>setSourceLicense(event.target.value)} placeholder="License or reuse terms"/></label></div><label>Records as JSON · 12–1,000 measured rows</label><textarea rows={12} value={datasetText} onChange={(event)=>setDatasetText(event.target.value)} spellCheck="false" aria-label="Measured QSAR dataset JSON" placeholder={'[{"smiles":"...","value":25,"unit":"nM"}, ...]'}/><p className="science-limit">Each row requires a measured endpoint value. Supported units: M, mM, uM, nM, or pActivity. Duplicate canonical structures are rejected. Source and license fields are retained with the model.</p><button className="primary-button" disabled={busy||!datasetText.trim()} onClick={fit}><Play size={15}/>{busy?"Fitting…":"Fit and validate model"}</button></section>
    {fitResult&&<section className="science-card"><h3>Saved model · {fitResult.name}</h3><p className="science-limit">Dataset SHA-256: {fitResult.metrics.dataset_sha256}</p><div className="science-columns">{["train","validation","held_out_test"].map((split)=><article className="science-card" key={split}><h3>{split.replaceAll("_"," ")}</h3><p>{fitResult.metrics[split]?.count} records</p><p>RMSE: {fitResult.metrics[split]?.rmse_p_activity} pActivity</p><p>MAE: {fitResult.metrics[split]?.mae_p_activity} pActivity</p><p>R²: {fitResult.metrics[split]?.r2 ?? "undefined for constant endpoint"}</p></article>)}</div><p className="science-limit">Metrics are from the supplied dataset. Scaffold holdout performance is not experimental validation.</p></section>}
    <section className="science-card"><div style={{display:"flex",justifyContent:"space-between",alignItems:"center",gap:12}}><h3>Saved models</h3><button className="secondary-button" disabled={busy||!selectedModel} onClick={remove}><Trash2 size={14}/>Delete selected model</button></div><div className="science-actions"><select value={selectedModel} onChange={(event)=>{setSelectedModel(event.target.value);setPredictions(null);}} aria-label="Saved QSAR model"><option value="">Choose model</option>{models.map((model)=><option key={model.id} value={model.id}>{model.name} · {model.endpoint}</option>)}</select><button className="secondary-button" disabled={busy} onClick={loadModels}>Refresh</button></div><label>Prediction structures · one SMILES per line</label><textarea rows={4} value={predictionText} onChange={(event)=>setPredictionText(event.target.value)} placeholder="Paste shortlisted candidate SMILES" spellCheck="false"/><button className="primary-button" disabled={busy||!selectedModel||!predictionText.trim()} onClick={predict}><Activity size={15}/>Predict within model domain</button>{predictions?.predictions?.map((prediction,index)=><div className="engine-row" key={`${prediction.canonical_smiles}-${index}`}><div><b>{prediction.predicted_p_activity} pActivity · max Tanimoto {prediction.maximum_training_tanimoto}</b><small>{prediction.canonical_smiles} · validation RMSE scale {prediction.uncertainty_scale_p_activity}</small></div><span className={prediction.within_applicability_domain?"engine-badge supported":"engine-badge"}>{prediction.within_applicability_domain?"Within applicability domain":"Outside applicability domain"}</span></div>)}{predictions&&<p className="science-callout"><AlertTriangle size={15}/>{predictions.limitations}</p>}</section>
  </div>;
}
