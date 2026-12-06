export const API_BASE =
  import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://127.0.0.1:8010" : "https://molidock-pro-1.onrender.com");

  const TOKEN_KEY = "molidock_access_token";

  export function getToken() {
    return localStorage.getItem(TOKEN_KEY);
  }

  export function setToken(token) {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  }

  export class ApiRequestError extends Error {
    constructor(message, { status = 0, code = "request_failed", cause } = {}) {
      super(message, { cause });
      this.name = "ApiRequestError";
      this.status = status;
      this.code = code;
    }
  }

  async function parseResponse(response) {
    const contentType = response.headers.get("content-type") || "";
    if (!response.ok) {
      let message = response.statusText || `Request failed (${response.status})`;
      if (contentType.includes("application/json")) {
        const payload = await response.json().catch(() => ({}));
        message = payload.detail || payload.message || JSON.stringify(payload);
      } else {
        message = (await response.text()).slice(0, 1000) || message;
      }
      throw new ApiRequestError(String(message).slice(0, 1000), {
        status: response.status,
        code: response.status === 401 ? "authentication_required" : response.status === 503 ? "service_unavailable" : "http_error",
      });
    }
    if (response.status === 204) return null;
    return response.json();
  }

  export async function request(path, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const safeToRetry = method === "GET" || method === "HEAD";
    const token = getToken();
    const headers = new Headers(options.headers || {});
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const externalSignal = options.signal;
    const timeoutMs = Math.min(Math.max(Number(options.timeoutMs) || 30000, 1000), 120000);
    let lastError;
    for (let attempt = 0; attempt < (safeToRetry ? 2 : 1); attempt += 1) {
      const controller = new AbortController();
      let timedOut = false;
      const abortFromCaller = () => controller.abort(externalSignal?.reason);
      if (externalSignal?.aborted) abortFromCaller();
      else externalSignal?.addEventListener("abort", abortFromCaller, { once: true });
      const timer = window.setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
      try {
        const response = await fetch(`${API_BASE}${path}`, { ...options, method, headers, signal: controller.signal });
        const result = await parseResponse(response);
        window.dispatchEvent(new CustomEvent("molidock:api-connectivity", { detail: { status: "online" } }));
        return result;
      } catch (error) {
        if (error instanceof ApiRequestError) {
          if (error.status === 401 && !["/auth/token", "/auth/register"].includes(path)) {
            setToken("");
            window.dispatchEvent(new CustomEvent("molidock:auth-expired"));
          }
          if (error.status !== 502 && error.status !== 503 && error.status !== 504) throw error;
          lastError = error;
        } else if (error?.name === "AbortError") {
          if (externalSignal?.aborted) throw new ApiRequestError("Request cancelled.", { code: "cancelled", cause: error });
          lastError = new ApiRequestError(timedOut ? "The server did not respond before the request timed out." : "The request was interrupted.", { code: timedOut ? "timeout" : "interrupted", cause: error });
        } else {
          lastError = new ApiRequestError("Cannot reach the MoliDock Pro backend. Check that the backend is running and try again.", { code: "backend_unreachable", cause: error });
          window.dispatchEvent(new CustomEvent("molidock:api-connectivity", { detail: { status: "offline" } }));
        }
        if (!safeToRetry || attempt > 0) throw lastError;
        await new Promise((resolve) => window.setTimeout(resolve, 250 * (attempt + 1)));
      } finally {
        window.clearTimeout(timer);
        externalSignal?.removeEventListener("abort", abortFromCaller);
      }
    }
    throw lastError;
  }

  export async function register(payload) {
    return request("/auth/register", { method: "POST", body: JSON.stringify(payload) });
  }

  export async function login(email, password) {
    const body = new URLSearchParams();
    body.set("username", email);
    body.set("password", password);
    const data = await request("/auth/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body,
    });
    setToken(data.access_token);
    return data;
  }

  export function me() {
    return request("/auth/me");
  }

  export function health() {
    return request("/health");
  }

  export async function readiness() {
    try {
      return await request("/ready");
    } catch (error) {
      if (error?.status === 503) return { status: "not_ready", reason: error.message };
      throw error;
    }
  }

  export function runCandidateAssayAnalysis(payload) {
    return request("/discovery/analysis/assays", { method: "POST", body: JSON.stringify(payload) });
  }

  export function listCandidateAssayAnalyses(stage) {
    return request(`/discovery/analysis/assays${stage ? `?stage=${encodeURIComponent(stage)}` : ""}`);
  }

  export function scientificCapabilities() {
    return request("/health/capabilities");
  }

  export function createDockingJob(formData) {
    return request("/dock", { method: "POST", body: formData });
  }

  export function createBatchDockingJobs(formData) {
    return request("/dock/batch", { method: "POST", body: formData });
  }

  export function listJobs() {
    return request("/dock");
  }

  export function getJob(id) {
    return request(`/dock/${id}`);
  }

  export function cancelDockingJob(id) {
    return request(`/dock/${id}`, { method: "DELETE" });
  }

  export function runAdmet(smiles) {
    const body = new FormData();
    body.set("smiles", smiles);
    return request("/admet", { method: "POST", body });
  }

  export function runAdmetByCompound(name) {
    return request(`/admet/compound?name=${encodeURIComponent(name)}`);
  }

  export function searchPubChemCompound(name) {
    return request(`/compound/search?name=${encodeURIComponent(name)}`);
  }

  export function searchRcsbProteins(name) {
    return request(`/protein/search?name=${encodeURIComponent(name)}`);
  }

  export function fetchRcsbProtein(pdbId) {
    return request(`/protein/download/${encodeURIComponent(pdbId)}`);
  }

  export function prepareRcsbProtein(pdbId) {
    return request(`/protein/prepare/${encodeURIComponent(pdbId)}`);
  }

  export function fetchPubChemSdf(cid) {
    return request(`/compound/download-sdf/${encodeURIComponent(cid)}`);
  }

  export function convertPubChemToPdbqt(cid) {
    return request(`/compound/convert-pdbqt/${encodeURIComponent(cid)}`);
  }

  export async function downloadCompoundFile(cid, format) {
    if (!Number.isInteger(Number(cid)) || Number(cid) <= 0 || !["sdf", "pdbqt"].includes(format)) {
      throw new Error("A valid PubChem CID and file format are required.");
    }
    const headers = new Headers();
    const token = getToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(`${API_BASE}/compound/files/${encodeURIComponent(cid)}/${format}`, { headers });
    if (!response.ok) return parseResponse(response);

    const fileUrl = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = fileUrl;
    link.download = `compound_${cid}.${format}`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(fileUrl), 1000);
  }

  export function runChemistryDescriptors(smiles) {
    return request("/chemistry/descriptors", {
      method: "POST",
      body: JSON.stringify({ smiles }),
    });
  }

  export function listValidationRecords() {
    return request("/validation/records");
  }

  export function createValidationRecord(payload) {
    return request("/validation/records", { method: "POST", body: JSON.stringify(payload) });
  }

  export function calculateValidationRmsd(recordId, referenceLigand, assertSameAtomOrder = false) {
    const body = new FormData();
    body.set("reference_ligand", referenceLigand);
    body.set("assert_same_atom_order", String(Boolean(assertSameAtomOrder)));
    return request(`/validation/records/${encodeURIComponent(recordId)}/rmsd`, { method: "POST", body });
  }

  export function exportValidationRecord(recordId) {
    return downloadFile(
      `/validation/records/${encodeURIComponent(recordId)}/export`,
      `molidock-validation-${recordId}.json`,
    );
  }

  export function analyzeSequence(sequence, molecule_type) {
    return request("/chemistry/sequence/analyze", {
      method: "POST", body: JSON.stringify({ sequence, molecule_type }),
    });
  }

  export function alignSequences(sequence_1, sequence_2, molecule_type, alignment_type = "global") {
    return request("/chemistry/sequence/align", {
      method: "POST", body: JSON.stringify({ sequence_1, sequence_2, molecule_type, alignment_type }),
    });
  }

  export function analyzeFastqQuality(fastq_text) {
    return request("/chemistry/sequence/fastq-quality", {
      method: "POST", body: JSON.stringify({ fastq_text }),
    });
  }

  export function analyzeFastqFile(file) {
    const body = new FormData();
    body.append("file", file);
    return request("/chemistry/sequence/fastq-file-quality", { method: "POST", body });
  }

  export function analyzeSangerAb1(file) {
    const body = new FormData();
    body.append("file", file);
    return request("/chemistry/sequence/sanger-ab1", { method: "POST", body });
  }

  export function validateVariantVcf(vcf_text, reference_sequence, contig) {
    return request("/chemistry/genomics/variants/validate-vcf", {
      method: "POST", body: JSON.stringify({ vcf_text, reference_sequence, contig: contig || null }),
    });
  }

  export function integrateProcessedOmics(layers) {
    return request("/chemistry/omics/integrate", {
      method: "POST", body: JSON.stringify({ layers }),
    });
  }

  export function analyzeGeneSetEnrichment(payload) {
    return request("/chemistry/systems-biology/enrichment", {
      method: "POST", body: JSON.stringify(payload),
    });
  }

  export function analyzeTrajectory(file) {
    const body = new FormData();
    body.set("trajectory_file", file);
    return request("/trajectory/analyze", { method: "POST", body });
  }

  export function runSimilaritySearch(querySmiles, compounds) {
    return request("/chemistry/similarity", {
      method: "POST",
      body: JSON.stringify({ query_smiles: querySmiles, compounds }),
    });
  }

  export function runSubstructureSearch(smarts, compounds) {
    return request("/chemistry/substructure", {
      method: "POST",
      body: JSON.stringify({ smarts, compounds }),
    });
  }

  export function createCompoundRecord(payload) {
    return request("/chemistry/library", { method: "POST", body: JSON.stringify(payload) });
  }

  export function importCompoundLibraryCsv(file) {
    const body = new FormData();
    body.set("library_file", file);
    return request("/chemistry/library/import", { method: "POST", body });
  }

  export function listCompoundRecords(search = "") {
    const query = search ? `?search=${encodeURIComponent(search)}` : "";
    return request(`/chemistry/library${query}`);
  }

  export function searchPhytochemicalCatalog(filters = {}) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined) params.set(key, value);
    });
    return request(`/phytochemicals/records?${params.toString()}`);
  }

  export function getCoconutCatalogStatus() {
    return request("/phytochemicals/coconut-local/status");
  }

  export function searchReadOnlyCoconutCatalog(filters = {}) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined) params.set(key, value);
    });
    return request(`/phytochemicals/coconut-local/records?${params.toString()}`);
  }

  export function listScreeningCampaigns() { return request("/screening/campaigns"); }
  export function getScreeningCampaign(id) { return request(`/screening/campaigns/${encodeURIComponent(id)}`); }
export function listDiscoveryCandidateReviews(stage) { return request(`/discovery/candidates${stage ? `?stage=${encodeURIComponent(stage)}` : ""}`); }
export function createDiscoveryCandidateReview(payload) { return request("/discovery/candidates", { method: "POST", body: JSON.stringify(payload) }); }
export function decideDiscoveryCandidateReview(id, payload) { return request(`/discovery/candidates/${encodeURIComponent(id)}/decision`, { method: "POST", body: JSON.stringify(payload) }); }
  export function createScreeningCampaign(payload) { return request("/screening/campaigns", { method: "POST", body: JSON.stringify(payload) }); }
  export function approveScreeningCampaign(id) { return request(`/screening/campaigns/${encodeURIComponent(id)}/approval`, { method: "POST", body: JSON.stringify({ approved: true, acknowledge_computational_evidence: true }) }); }
  export function pauseScreeningCampaign(id) { return request(`/screening/campaigns/${encodeURIComponent(id)}/pause`, { method: "POST" }); }
  export function resumeScreeningCampaign(id) { return request(`/screening/campaigns/${encodeURIComponent(id)}/resume`, { method: "POST" }); }
  export function cancelScreeningCampaign(id) { return request(`/screening/campaigns/${encodeURIComponent(id)}/cancel`, { method: "POST" }); }
  export function retryScreeningCampaignItem(id, itemId) { return request(`/screening/campaigns/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}/retry`, { method: "POST" }); }

  export function deleteCompoundRecord(id) {
    return request(`/chemistry/library/${encodeURIComponent(id)}`, { method: "DELETE" });
  }

  export function screenCompoundLibrary(filters) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined) params.set(key, value);
    });
    return request(`/chemistry/screen?${params.toString()}`);
  }

  export function createRDPLMIRecord(payload) {
    return request("/rdplmi/records", { method: "POST", body: JSON.stringify(payload) });
  }

  export function listRDPLMIRecords() {
    return request("/rdplmi/records");
  }

  export function createRDPLMIProject(payload) {
    return request("/rdplmi/projects", { method: "POST", body: JSON.stringify(payload) });
  }

  export function listRDPLMIProjects(includeArchived = false) {
    return request(`/rdplmi/projects?include_archived=${includeArchived}`);
  }

  export function getRDPLMIWorkflow(projectId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/workflow`);
  }

  export function setRDPLMIWorkflowMode(projectId, payload) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/workflow/mode`, { method: "PUT", body: JSON.stringify(payload) });
  }

  export function reviewRDPLMIWorkflowStage(projectId, stageId, payload) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/workflow/stages/${encodeURIComponent(stageId)}/review`, { method: "POST", body: JSON.stringify(payload) });
  }

  export function attachRDPLMIWorkflowDiscoveryOutput(projectId, stageId, discoveryRunId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/workflow/stages/${encodeURIComponent(stageId)}/discovery-output`, { method: "POST", body: JSON.stringify({ discovery_run_id: discoveryRunId }) });
  }

  export function attachRDPLMIWorkflowResult(projectId, stageId, resultType, resultId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/workflow/stages/${encodeURIComponent(stageId)}/result`, { method: "POST", body: JSON.stringify({ result_type: resultType, result_id: resultId }) });
  }

  export function linkRDPLMIAssayAnalysis(projectId, runId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/assay-analyses/${encodeURIComponent(runId)}`, { method: "POST" });
  }

  export function listRDPLMIAssayAnalyses(projectId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/assay-analyses`);
  }
  export function updateRDPLMIProject(id, payload) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) });
  }

  export function archiveRDPLMIProject(id) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/archive`, { method: "POST" });
  }

  export function setRDPLMIProjectConsent(id, consented) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/external-data-consent`, { method: "PUT", body: JSON.stringify({ consented }) });
  }

  export function searchRDPLMIProjectLiterature(id, query, limit = 10) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/literature-search`, { method: "POST", body: JSON.stringify({ query, limit }) });
  }

  export function resolveRDPLMIProjectDisease(id) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/disease-resolution`, { method: "POST" });
  }

export function initiateRDPLMIProjectInvestigation(id) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/initiate-investigation`, { method: "POST" });
}

export function discoverRDPLMIProjectTargets(id) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/target-discovery`, { method: "POST" });
}

export function discoverRDPLMIProjectCompound(id) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/compound-discovery`, { method: "POST" });
}

export function selectRDPLMIProjectCompound(id, pubchemCid) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/compound-identity`, { method: "PUT", body: JSON.stringify({ pubchem_cid: pubchemCid }) });
}

export function selectRDPLMIProjectSmiles(id, canonicalIsomericSmiles) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/smiles-identity`, { method: "PUT", body: JSON.stringify({ canonical_isomeric_smiles: canonicalIsomericSmiles }) });
}

export function reviewRDPLMIProjectTarget(id, payload) {
  return request(`/rdplmi/projects/${encodeURIComponent(id)}/target-review`, { method: "POST", body: JSON.stringify(payload) });
}

  export function selectRDPLMIProjectDisease(id, identifier) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/disease-profile`, { method: "PUT", body: JSON.stringify({ identifier }) });
  }

  export function listRDPLMIProjectDiscoveries(id) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/discoveries`);
  }

  export function listRDPLMIProjectShortlist(id) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist`);
  }

  export function addRDPLMICoconutCandidate(id, catalogRecordId) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist/coconut`, { method: "POST", body: JSON.stringify({ catalog_record_id: catalogRecordId }) });
  }

  export function addRDPLMILibraryCandidate(id, compoundRecordId) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist/library-compound`, { method: "POST", body: JSON.stringify({ compound_record_id: compoundRecordId }) });
  }

  export function removeRDPLMICandidate(id, candidateId) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist/remove`, { method: "POST", body: JSON.stringify({ candidate_id: candidateId }) });
  }

  export function reviewRDPLMICandidate(id, candidateId, reviewStatus, rationale) {
    const params = new URLSearchParams({ candidate_id: candidateId });
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist/review?${params.toString()}`, {
      method: "POST", body: JSON.stringify({ review_status: reviewStatus, rationale }),
    });
  }

  export function assignRDPLMICandidateTarget(id, candidateId, targetId) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/shortlist/target-assignment`, {
      method: "POST", body: JSON.stringify({ candidate_id: candidateId, target_id: targetId }),
    });
  }

  export function discoverRDPLMITargetStructures(id, targetId) {
    const params = new URLSearchParams({ target_id: targetId });
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/target-structures?${params.toString()}`, { method: "POST" });
  }

  export function selectRDPLMITargetStructure(id, payload) {
    return request(`/rdplmi/projects/${encodeURIComponent(id)}/target-structures/select`, { method: "POST", body: JSON.stringify(payload) });
  }

  export function attachRDPLMIProjectEvidence(projectId, recordId) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/evidence/${encodeURIComponent(recordId)}`, { method: "POST" });
  }

  export function linkRDPLMICandidateEvidence(projectId, payload) {
    return request(`/rdplmi/projects/${encodeURIComponent(projectId)}/shortlist/evidence-link`, { method: "POST", body: JSON.stringify(payload) });
  }

  export function runAutoDock(protein, compound) {
    const params = new URLSearchParams({ protein, compound });
    return request(`/auto/dock?${params.toString()}`, { method: "POST" });
  }

  export function runVaccinePlan({ projectName, constructType, fasta }) {
    const body = new FormData();
    body.set("project_name", projectName);
    body.set("construct_type", constructType);
    body.set("fasta", fasta);
    return request("/vaccine/plan", { method: "POST", body });
  }

  export function analyzeVaccineConservation(alignedFasta) {
    return request("/vaccine/sequence/conservation", {
      method: "POST",
      body: JSON.stringify({ aligned_fasta: alignedFasta }),
    });
  }

  export function runMhcPrediction({
    fasta,
    mhcClass,
    alleles,
    peptideLength,
    method,
    rankThreshold,
    consentExternalSequenceProcessing = false,
  }) {
    const body = new FormData();
    body.set("fasta", fasta);
    body.set("mhc_class", mhcClass);
    body.set("alleles", alleles);
    body.set("peptide_length", peptideLength);
    body.set("method", method);
    body.set("rank_threshold", rankThreshold);
    body.set("consent_external_sequence_processing", String(consentExternalSequenceProcessing));
    return request("/vaccine/predict/mhc", { method: "POST", body });
  }

  export function runBcellPrediction({
    fasta,
    method = "Bepipred-2.0",
    consentExternalSequenceProcessing = false,
  }) {
    const body = new FormData();
    body.set("fasta", fasta);
    body.set("method", method);
    body.set("consent_external_sequence_processing", String(consentExternalSequenceProcessing));
    return request("/vaccine/predict/bcell", { method: "POST", body });
  }

  export function searchVaccineAntigens(query, organism = "") {
    const params = new URLSearchParams({ query });
    if (organism.trim()) params.set("organism", organism.trim());
    return request(`/vaccine/source/search?${params.toString()}`);
  }

  export function fetchVaccineAntigen(accession) {
    return request(`/vaccine/source/fetch/${encodeURIComponent(accession)}`);
  }

  export function createVaccineProject({ name, fasta, sourceAccession = "" }) {
    return request("/vaccine/projects", {
      method: "POST",
      body: JSON.stringify({
        name,
        fasta,
        source_accession: sourceAccession,
      }),
    });
  }

  export function listVaccineProjects() {
    return request("/vaccine/projects");
  }

  export function getVaccineProject(id) {
    return request(`/vaccine/projects/${id}`);
  }

  export function analyzeVaccineProject(id, payload = {}) {
    return request(`/vaccine/projects/${id}/analyze`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  export function buildVaccineConstruct(id, candidateIds) {
    return request(`/vaccine/projects/${id}/construct`, {
      method: "POST",
      body: JSON.stringify({
        candidate_ids: candidateIds,
        add_start_methionine: true,
      }),
    });
  }

  export function submitVaccineBlast(
    id,
    database = "swissprot",
    consentExternalSequenceProcessing = false,
  ) {
    const body = new FormData();
    body.set("database", database);
    body.set("consent_external_sequence_processing", String(consentExternalSequenceProcessing));
    return request(`/vaccine/projects/${id}/blast`, { method: "POST", body });
  }

  export function pollVaccineBlast(id) {
    return request(`/vaccine/projects/${id}/blast`);
  }

  export function createCheckout(plan) {
    return request(`/billing/checkout/${plan}`, { method: "POST" });
  }

  export function createBillingPortal() {
    return request("/billing/portal", { method: "POST" });
  }

  export async function getFileText(path) {
    const token = getToken();
    const response = await fetch(`${API_BASE}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!response.ok) throw new Error(await response.text());
    return response.text();
  }

  export async function downloadFile(path, filename) {
    const token = getToken();
    const response = await fetch(`${API_BASE}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!response.ok) throw new Error(await response.text());
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  export function getResearchProviderStatus() {
    return request("/research/provider-status");
  }

  export function listResearchSessions() {
    return request("/research/sessions");
  }

  export function createResearchSession(title = "Research conversation") {
    return request("/research/sessions", { method: "POST", body: JSON.stringify({ title }) });
  }

  export function setResearchExternalConsent(sessionId, allowExternalData) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/consent`, {
      method: "PATCH", body: JSON.stringify({ allow_external_data: allowExternalData }),
    });
  }

  export function listResearchMessages(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/messages`);
  }

  export function updateResearchMessageFeedback(sessionId, messageId, payload) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/feedback`, {
      method: "PUT", body: JSON.stringify(payload),
    });
  }

  export function deleteResearchMessageFeedback(sessionId, messageId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/feedback`, {
      method: "DELETE",
    });
  }

  export function listResearchAIRequests(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/requests`);
  }

  export function listResearchEvidence(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/evidence`);
  }

  export function listResearchHypotheses(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/hypotheses`);
  }

  export function createResearchHypothesis(sessionId, payload) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/hypotheses`, {
      method: "POST", body: JSON.stringify(payload),
    });
  }

  export function reviewResearchHypothesis(sessionId, hypothesisId, reviewStatus) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/hypotheses/${encodeURIComponent(hypothesisId)}`, {
      method: "PATCH", body: JSON.stringify({ review_status: reviewStatus }),
    });
  }

  export function listResearchExperimentPlans(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/experiment-plans`);
  }

  export function createResearchExperimentPlan(sessionId, payload) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/experiment-plans`, {
      method: "POST", body: JSON.stringify(payload),
    });
  }

  export function reviewResearchExperimentPlan(sessionId, planId, status) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/experiment-plans/${encodeURIComponent(planId)}`, {
      method: "PATCH", body: JSON.stringify({ status }),
    });
  }

  export function listResearchReports(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/reports`);
  }

  export function createResearchReport(sessionId, payload = { title: "Research report" }) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/reports`, {
      method: "POST", body: JSON.stringify(payload),
    });
  }

  export function createResearchReportRevision(sessionId, reportKey, payload) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/reports/${encodeURIComponent(reportKey)}`, {
      method: "PUT", body: JSON.stringify(payload),
    });
  }

  export function setResearchReportApproval(sessionId, reportKey, revision, approved) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/reports/${encodeURIComponent(reportKey)}/revisions/${revision}/approval`, {
      method: "PATCH", body: JSON.stringify({ approved }),
    });
  }

  export function searchResearchLiterature(
    sessionId, query, limit = 10, yearFrom = null, yearTo = null, organism = null,
    disease = null, compound = null, target = null,
  ) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/literature-search`, {
      method: "POST", body: JSON.stringify({ query, limit, year_from: yearFrom, year_to: yearTo, organism, disease, compound, target }),
    });
  }

export function refreshResearchEvidence(sessionId, evidenceId, source = "PubMed") {
  const path = source === "Crossref" ? "doi-refresh" : "refresh";
  return request(`/research/sessions/${encodeURIComponent(sessionId)}/evidence/${encodeURIComponent(evidenceId)}/${path}`, {
      method: "POST",
    });
  }

  export function listResearchEvidenceHistory(sessionId, evidenceId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/evidence/${encodeURIComponent(evidenceId)}/history`);
  }

  export function resolveResearchDOI(sessionId, doi) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/resolve-doi`, {
      method: "POST", body: JSON.stringify({ doi }),
    });
  }

  export function askResearchAssistant(sessionId, question) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/messages`, {
      method: "POST", body: JSON.stringify({ question }),
    });
  }

  export function attachRDPLMIResearchRecord(sessionId, recordId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/attach-rdplmi/${encodeURIComponent(recordId)}`, {
      method: "POST",
    });
  }

  export function attachDockingJobToResearch(sessionId, jobId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/attach-docking-job/${encodeURIComponent(jobId)}`, {
      method: "POST",
    });
  }

  export function attachCompoundRecordToResearch(sessionId, compoundId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/attach-compound/${encodeURIComponent(compoundId)}`, {
      method: "POST",
    });
  }

  export function attachVaccineProjectToResearch(sessionId, projectId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/attach-vaccine-project/${encodeURIComponent(projectId)}`, {
      method: "POST",
    });
  }

  export function attachPhytochemicalToResearch(sessionId, recordId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}/attach-phytochemical/${encodeURIComponent(recordId)}`, {
      method: "POST",
    });
  }

  export function deleteResearchSession(sessionId) {
    return request(`/research/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
  }



export function retryDockingJob(id) {
  return request("/dock/" + encodeURIComponent(id) + "/retry", { method: "POST" });
}

export function createBlindDockingJobs(formData) {
  return request("/dock/blind", { method: "POST", body: formData });
}



export function createWorkspaceResultTransfer(sessionId, payload) {
  return request(`/research/sessions/${encodeURIComponent(sessionId)}/transfers`, {
    method: "POST", body: JSON.stringify(payload),
  });
}

export function analyzeProcessedDifferential(payload) {
  return request("/chemistry/omics/differential", {
    method: "POST", body: JSON.stringify(payload),
  });
}

