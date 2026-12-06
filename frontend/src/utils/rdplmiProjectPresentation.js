export function rdplmiConsentDescription(inputType) {
  if (["rare_disease", "disease"].includes(inputType)) {
    return "Allow this project’s disease query to OLS4/MONDO and PubMed, and a researcher-confirmed MONDO identifier to Open Targets.";
  }
  if (inputType === "compound_name") {
    return "Allow this project’s compound name to PubChem for chemical identity lookup and to PubMed for literature search.";
  }
  if (inputType === "smiles") {
    return "Allow this project’s research context to be sent to PubMed for literature search. SMILES is not sent as a literature query by the discovery action.";
  }
  return "Allow this project’s input to be sent to PubMed for literature matching. A literature match does not resolve entity identity.";
}

export function rdplmiEvidenceLimitations(inputType) {
  if (["rare_disease", "disease"].includes(inputType)) {
    return "MONDO results are candidate identities requiring researcher selection. Open Targets associations do not establish causality, target suitability, or therapeutic effects. PubMed matches are not disease associations.";
  }
  if (inputType === "compound_name") {
    return "PubChem name lookup is an identity candidate; verify the exact compound, stereochemistry, salt and intended material. PubMed matches do not establish compound activity or a disease association.";
  }
  return "Literature matches do not resolve entity identity or prove a biological association. Verify identifiers and claims against their cited sources.";
}

export function rdplmiProjectProgress(project, runs = []) {
  const resultCount = runs.reduce((total, run) => total + (Number.isInteger(run.result_count) ? run.result_count : 0), 0);
  const runCount = runs.length;
  if (["rare_disease", "disease"].includes(project.input_type)) {
    if (project.resolved_disease_identifier) {
      const targetRuns = runs.filter((run) => run.capability === "disease_target_associations");
      const targetState = targetRuns.length ? `Target association retrieval ${targetRuns[0].status}.` : "Target associations not yet retrieved.";
      return `Disease identity confirmed (${project.resolved_disease_identifier}). ${targetState} ${runCount} saved provider runs, ${resultCount} returned records.`;
    }
    const identityRun = runs.find((run) => run.capability === "disease_resolution");
    if (identityRun?.status === "completed") return `Disease candidates await researcher confirmation. ${runCount} saved provider runs, ${resultCount} returned records.`;
    if (identityRun?.status === "failed") return `Disease identity lookup failed; retry is available. ${runCount} saved provider runs, ${resultCount} returned records.`;
    return `Disease investigation not initiated. ${runCount} saved provider runs, ${resultCount} returned records.`;
  }
  if (project.input_type === "compound_name") {
    const identityRun = runs.find((run) => run.capability === "compound_identity_resolution");
    if (identityRun?.status === "completed") return `PubChem chemical identity candidate retrieved for researcher review. ${runCount} saved provider runs, ${resultCount} returned records.`;
    if (identityRun?.status === "failed" || identityRun?.status === "empty") return `PubChem identity lookup ${identityRun.status}; review the saved provider detail and retry if appropriate. ${runCount} saved provider runs, ${resultCount} returned records.`;
  }
  return `${runCount} saved provider runs, ${resultCount} returned records. Provider matches do not by themselves resolve identity or establish an association.`;
}

export function rdplmiResearchWorkflow(project, runs = []) {
  const latest = (capability) => runs.find((run) => run.capability === capability);
  const isDisease = ["rare_disease", "disease"].includes(project.input_type);
  const identityCapability = isDisease ? "disease_resolution" : "compound_identity_resolution";
  const identityRun = latest(identityCapability);
  const confirmed = isDisease
    ? Boolean(project.resolved_disease_identifier)
    : Boolean(project.investigation_state?.resolved_compound_profile?.pubchem_cid);
  const identityLabel = isDisease ? "Disease identity" : "Compound identity";
  const identityDetail = confirmed
    ? `Researcher-confirmed ${isDisease ? project.resolved_disease_identifier : `PubChem CID ${project.investigation_state.resolved_compound_profile.pubchem_cid}`}.`
    : identityRun?.status === "completed" && identityRun.result_count > 0
      ? "Candidates retrieved; researcher confirmation is required."
      : identityRun?.status === "failed" || identityRun?.status === "empty"
        ? `Latest lookup ${identityRun.status}; inspect its saved provider run before retrying.`
        : "No identity lookup has returned a candidate yet.";
  const identityState = confirmed ? "complete"
    : identityRun?.status === "completed" && identityRun.result_count > 0 ? "review"
      : identityRun?.status === "failed" || identityRun?.status === "empty" ? "attention" : "current";
  const steps = [
    { id: "project", label: "Research project", state: "complete", detail: "Private project state is saved." },
    { id: "identity", label: identityLabel, state: identityState, detail: identityDetail },
  ];
  if (isDisease) {
    const targetRun = latest("disease_target_associations");
    const targetState = !confirmed ? "blocked"
      : targetRun?.status === "completed" ? "complete"
        : targetRun?.status === "failed" || targetRun?.status === "empty" ? "attention" : "available";
    const targetDetail = !confirmed ? "Requires a researcher-confirmed disease identity first."
      : targetRun?.status === "completed" ? `${targetRun.result_count} association records returned; association does not establish causality or target suitability.`
        : targetRun?.status === "failed" || targetRun?.status === "empty" ? `Latest provider run ${targetRun.status}; no negative biological conclusion follows.`
          : "Optional Open Targets association retrieval is available after disease identity confirmation.";
    steps.push({ id: "targets", label: "Disease-target evidence", state: targetState, detail: targetDetail });
    const structureRun = latest("target_structure_candidates");
    const selectedStructures = project.investigation_state?.selected_target_structures || {};
    const selectedStructureCount = Object.keys(selectedStructures).length;
    const approvedTargetCount = Object.values(project.investigation_state?.target_reviews || {}).filter((review) => review?.approved_for_structure_review).length;
    const structureState = !confirmed || approvedTargetCount === 0 ? "blocked"
      : selectedStructureCount > 0 ? "review"
        : structureRun?.status === "completed" ? "review"
          : structureRun?.status === "failed" || structureRun?.status === "empty" ? "attention" : "available";
    steps.push({
      id: "target_structures",
      label: "Protein and structure review",
      state: structureState,
      detail: !confirmed ? "Requires confirmed disease identity, an approved target and external-data consent."
        : approvedTargetCount === 0 ? "Requires researcher approval of a disease-associated target for structure review; association does not establish target suitability."
        : selectedStructureCount > 0 ? `${selectedStructureCount} structure candidate(s) selected; review chain mapping, model quality and binding site before preparation.`
          : structureRun?.status === "completed" ? "Protein and PDB candidates returned; select and review a structure before receptor preparation."
            : structureRun?.status === "failed" || structureRun?.status === "empty" ? `Latest provider run ${structureRun.status}; no structure-quality or biological conclusion follows.`
              : "Search bounded UniProt and RCSB candidates for a researcher-approved target." ,
    });
  }
  const shortlist = project.investigation_state?.candidate_shortlist;
  const shortlistCount = Array.isArray(shortlist) ? shortlist.length : 0;
  steps.push({
    id: "candidate_shortlist",
    label: "Compound shortlist",
    state: shortlistCount > 0 ? "review" : confirmed || !isDisease ? "available" : "blocked",
    detail: shortlistCount > 0
      ? `${shortlistCount} compound candidate(s) saved; identity and source are recorded, but disease association and activity require separate evidence.`
      : isDisease && !confirmed ? "Confirm disease identity before assembling disease-research candidates."
        : "Add an owner-owned library compound or an exact COCONUT catalog record; source presence does not establish disease relevance or activity.",
  });
  const literatureRun = latest("literature_search");
  steps.push({
    id: "literature",
    label: "Literature evidence",
    state: literatureRun?.status === "completed" ? "complete"
      : literatureRun?.status === "failed" || literatureRun?.status === "empty" ? "attention" : "available",
    detail: literatureRun?.status === "completed"
      ? `${literatureRun.result_count} literature records returned; matches require source review.`
      : literatureRun?.status === "failed" || literatureRun?.status === "empty"
        ? `Latest PubMed run ${literatureRun.status}; a match or empty result does not establish biological absence.`
        : "Optional PubMed search is available with project consent." ,
  });
  return steps;
}

export function rdplmiPubChemFailureMessage(category) {
  const messages = {
    compound_not_found: "No matching compound was found in PubChem. Check the spelling or search a verified synonym.",
    provider_timeout: "PubChem did not respond in time. Retry after the provider is available.",
    connection_failure: "MoliDock Pro could not connect to PubChem. Check provider connectivity and retry.",
    rate_limited: "PubChem rate-limited the request. Wait before retrying.",
    invalid_provider_response: "PubChem returned data that failed validation. The failed attempt is saved; no chemical identity was accepted.",
    unsupported_chemical_identity_data: "PubChem returned no supported structure representation. No identity was accepted.",
  };
  return messages[category] || "PubChem lookup failed. The saved provider run contains a sanitized failure category.";
}
