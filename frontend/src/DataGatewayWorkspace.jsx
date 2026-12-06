import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Archive, Database, Download, Search } from "lucide-react";
import { API_BASE, getToken, request } from "./api";
import "./ScientificWorkspaces.css";

const providers = [
  ["pubmed", "PubMed literature"],
  ["ncbi_proteins", "NCBI protein records"],
  ["ncbi_gene", "NCBI Gene records"],
  ["clinvar", "ClinVar variant records"],
  ["rcsb_pdb", "RCSB PDB structures"],
  ["pubchem", "PubChem compounds"],
  ["europe_pmc", "Europe PMC literature"],
  ["crossref", "Crossref scholarly metadata"],
  ["openalex", "OpenAlex research works"],
  ["uniprot", "UniProt protein records"],
  ["chembl", "ChEMBL compounds"],
  ["chembl_activities", "ChEMBL experimental activities"],
  ["lotus", "LOTUS natural-product records"],
];

export default function DataGatewayWorkspace({ onError = () => {} }) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(["pubmed", "ncbi_proteins", "rcsb_pdb", "pubchem", "chembl", "chembl_activities", "lotus"]);
  const [page, setPage] = useState(1);
  const [results, setResults] = useState(null);
  const [automaticLiterature, setAutomaticLiterature] = useState(null);
  const [policy, setPolicy] = useState({ retention_mode: "temporary", cache_retention_days: 7 });
  const [artifacts, setArtifacts] = useState([]);
  const [storage, setStorage] = useState(null);
  const [busy, setBusy] = useState(false);

  const refreshRetention = useCallback(async () => {
    const [p, a, s] = await Promise.allSettled([
      request("/data-gateway/retention"), request("/data-gateway/artifacts"), request("/data-gateway/storage"),
    ]);
    if (p.status === "fulfilled") setPolicy(p.value);
    if (a.status === "fulfilled") setArtifacts(a.value);
    if (s.status === "fulfilled") setStorage(s.value);
  }, []);
  useEffect(() => { refreshRetention(); }, [refreshRetention]);

  const runSearch = async (nextPage = 1) => {
    if (!query.trim() || selected.length === 0) return;
    setBusy(true); onError("");
    try {
      const params = new URLSearchParams({ query: query.trim(), page: String(nextPage), limit: "8" });
      selected.forEach((provider) => params.append("providers", provider));
      setResults(await request(`/data-gateway/search?${params.toString()}`));
      setPage(nextPage);
    } catch (error) { onError(error.message || "Scientific search failed."); }
    finally { setBusy(false); }
  };

  const runAutomaticLiteratureSearch = async () => {
    if (!query.trim()) return;
    setBusy(true); onError("");
    try {
      const params = new URLSearchParams({ query: query.trim(), operation: "literature_search", limit: "8" });
      setAutomaticLiterature(await request(`/data-gateway/auto-search?${params.toString()}`));
    } catch (error) { onError(error.message || "Compatible literature search failed."); }
    finally { setBusy(false); }
  };

  const updateMode = async (retention_mode) => {
    setBusy(true);
    try {
      setPolicy(await request("/data-gateway/retention", {
        method: "PUT", body: JSON.stringify({ retention_mode, cache_retention_days: policy.cache_retention_days || 7 }),
      }));
    } catch (error) { onError(error.message || "Could not save the retention setting."); }
    finally { setBusy(false); }
  };

  const retrieve = async (provider, sourceId) => {
    setBusy(true);
    try {
      await request(`/data-gateway/records/${provider}/${encodeURIComponent(sourceId)}`, { method: "POST" });
      await refreshRetention();
    } catch (error) { onError(error.message || "Record retrieval failed."); }
    finally { setBusy(false); }
  };

  const download = async (artifact) => {
    try {
      const response = await fetch(`${API_BASE}/data-gateway/artifacts/${artifact.id}/download`, {
        headers: { Authorization: `Bearer ${getToken()}` },
      });
      if (!response.ok) throw new Error("Artifact download failed.");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = artifact.file_name; anchor.click();
      URL.revokeObjectURL(url);
    } catch (error) { onError(error.message || "Artifact download failed."); }
  };

  const cleanup = async () => {
    setBusy(true);
    try { await request("/data-gateway/cleanup", { method: "POST" }); await refreshRetention(); }
    catch (error) { onError(error.message || "Cleanup failed."); }
    finally { setBusy(false); }
  };

  return <div className="science-workspace">
    <section className="science-card science-intro"><div className="science-icon"><Database size={21}/></div><div><p className="science-kicker">ONLINE FIRST · SELECTIVE RETRIEVAL</p><h2>Scientific Data Gateway</h2><p>Search selected public providers, inspect source attribution, then retrieve individual records only when needed. Search terms are sent to the selected providers. Nucleotide and protein sequence-like queries are blocked.</p></div></section>
    <section className="science-card"><label htmlFor="data-query">Scientific search</label><div className="science-actions"><input id="data-query" value={query} maxLength={200} onChange={(event)=>setQuery(event.target.value)} onKeyDown={(event)=>event.key==="Enter"&&runSearch(1)} placeholder="Disease, gene, protein or compound name"/><button className="primary-button" disabled={busy||!query.trim()||selected.length===0} onClick={()=>runSearch(1)}><Search size={15}/>{busy?"Working…":"Search providers"}</button><button className="secondary-button" disabled={busy||!query.trim()} onClick={runAutomaticLiteratureSearch}><Search size={15}/>{busy?"Working…":"Search literature with fallback"}</button></div><div className="science-columns">{providers.map(([id,label])=><label key={id} style={{display:"flex",gap:8,alignItems:"center",padding:"8px 0"}}><input type="checkbox" checked={selected.includes(id)} onChange={(event)=>setSelected((items)=>event.target.checked?[...items,id]:items.filter((item)=>item!==id))}/>{label}</label>)}</div><p className="science-limit">Each provider is queried independently with bounded result counts. Provider outages are reported per source.</p></section>
    {results&&<section className="science-card"><h3>Search results · page {results.page}</h3>{Object.entries(results.providers||{}).map(([providerId,group])=><article className="science-card" key={providerId} style={{marginBottom:12}}><div style={{display:"flex",alignItems:"center",justifyContent:"space-between",gap:12}}><h3>{group.provider||providerId.replaceAll("_"," ")}</h3><span>{group.state} · {group.record_count||0} records</span></div>{group.error&&<div className="science-callout"><AlertTriangle size={15}/>{group.error}</div>}<p className="science-limit">{group.license_notice||"Provider attribution and reuse terms apply."}</p>{(group.records||[]).map((record,index)=>{const sourceId=record.source_identifier||record.metadata?.cid||record.metadata?.identifier;const retrievable=Boolean(sourceId&&["pubchem","rcsb_pdb","ncbi_proteins","ncbi_gene","clinvar","uniprot"].includes(providerId));const retrievalProvider=providerId==="ncbi_proteins"?"ncbi_protein":providerId;return <div className="engine-row" key={`${sourceId||index}-${index}`}><div><b>{record.title||sourceId||"Scientific record"}</b><small>{sourceId||"No stable record identifier"}{record.organism?` · ${record.organism}`:""} · {record.url||""}</small>{Object.entries(record.metadata||{}).filter(([key,value])=>["standard_type","standard_relation","standard_value","standard_units","assay_type","assay_chembl_id","target_organism","organism","gene","molecular_formula","molecular_weight","canonical_smiles","standard_inchi_key","doi","taxon"].includes(key)&&(typeof value==="string"||typeof value==="number")&&String(value).length>0).slice(0,8).map(([key,value])=><small key={`${key}-${index}`}><b>{key.replaceAll("_"," ")}</b>: {String(value).slice(0,240)}</small>)}</div>{retrievable&&<button className="secondary-button" disabled={busy} onClick={()=>retrieve(retrievalProvider,sourceId)}><Download size={14}/>Retrieve selected</button>}</div>;})}</article>)}{Object.values(results.providers||{}).some((group)=>group.has_more)&&page<2&&<button className="secondary-button" disabled={busy} onClick={()=>runSearch(page+1)}>Next provider page</button>}<p className="science-limit">Search returns bounded metadata. Record downloads are explicit and are saved using the selected retention mode.</p></section>}
    <section className="science-card"><div style={{display:"flex",alignItems:"center",justifyContent:"space-between",gap:12}}><div><p className="science-kicker">RESEARCH DATA LIFECYCLE</p><h3>Retention and storage</h3></div><select value={policy.retention_mode} disabled={busy} onChange={(event)=>updateMode(event.target.value)} aria-label="Scientific data retention mode"><option value="temporary">Temporary · expires after 24 hours</option><option value="archive">Research archive · retained until you remove it</option></select></div><div className="science-columns"><p className="science-limit">Application storage: {((storage?.global_storage?.accounted_bytes||0)/1024**3).toFixed(3)} GiB / 60 GiB authorized (includes local SQLite); {((storage?.global_storage?.effective_admission_headroom_bytes||0)/1024**3).toFixed(2)} GiB currently admissible above the protected free-space reserve. Scientific gateway records: {((storage?.managed_global_bytes||0)/1024**3).toFixed(3)} GiB. Temporary working-data quota: 10 GiB. Persistent reference caching is disabled. Your research archive: {((storage?.user_archive_bytes||0)/1024**3).toFixed(3)} / {((storage?.user_archive_quota_bytes||0)/1024**3).toFixed(1)} GiB.</p><button className="secondary-button" disabled={busy} onClick={cleanup}><Archive size={15}/>Clean expired temporary / legacy cache files</button></div>{artifacts.map((artifact)=><div className="engine-row" key={artifact.id}><div><b>{artifact.provider} · {artifact.source_identifier}</b><small>{artifact.file_name} · {(artifact.size_bytes/1024).toFixed(1)} KiB · {artifact.retention_mode} · SHA-256 {artifact.sha256.slice(0,12)}…</small></div><button className="secondary-button" onClick={()=>download(artifact)}><Download size={14}/>Download</button></div>)}{artifacts.length===0&&<p className="science-limit">No selected records have been downloaded.</p>}<p className="science-limit">Cleanup only removes expired, managed temporary and legacy cache artifacts owned by your account. Original uploads, active-job inputs, and research archive files are not removed. The application-wide usage view includes managed files across configured scientific workspaces and excludes databases stored outside the application storage root.</p></section>
    {automaticLiterature&&<section className="science-card"><h3>Automatic literature search</h3><p className="science-limit">Selected provider: {automaticLiterature.selected_provider_id||"none"} · fallback used: {String(automaticLiterature.fallback_used)} · state: {automaticLiterature.status}</p><p className="science-limit">{automaticLiterature.compatibility_note}</p><p className="science-limit">Attempts: {(automaticLiterature.attempts||[]).map((item)=>`${item.provider_id}: ${item.state}`).join(" · ")}</p>{(automaticLiterature.provider_result?.records||[]).map((record,index)=><article className="engine-row" key={`${record.source_identifier||index}-${index}`}><div><b>{record.title||record.source_identifier||"Literature record"}</b><small>{automaticLiterature.provider_result.provider} · {record.source_identifier||"No source identifier"}</small><small>{record.url||""}</small></div>{record.url&&<a className="secondary-button" href={record.url} target="_blank" rel="noreferrer">Open source</a>}</article>)}</section>}
  </div>;
}
