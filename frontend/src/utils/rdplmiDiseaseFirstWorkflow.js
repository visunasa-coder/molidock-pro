const PUBMED_FILTER_PATTERN = /^[\p{L}\p{N}_][\p{L}\p{N}_ .,'()-]{0,119}$/u;

export async function runRDPLMIDiseaseFirstWorkflow({ session, record, attachRecord, searchLiterature }) {
  if (!session?.id || !session.external_data_consent) {
    throw new Error("Enable external-data consent before sending disease or research terms to PubMed.");
  }
  if (!record?.id || typeof record.rare_disease_name !== "string" || record.rare_disease_name.trim().length < 2) {
    throw new Error("Select a saved RDPLMI record with a disease name first.");
  }

  const disease = record.rare_disease_name.trim();
  const attached = await attachRecord(session.id, record.id);
  const searches = [
    { stage: "broad_disease", disease: null, compound: null, target: null },
    { stage: "disease_mesh", disease, compound: null, target: null },
  ];
  const skipped = [];
  for (const [stage, field] of [["target", "target_gene_symbol"], ["compound", "compound_name"]]) {
    const value = typeof record[field] === "string" ? record[field].trim() : "";
    if (!value) continue;
    if (!PUBMED_FILTER_PATTERN.test(value)) {
      skipped.push(stage);
      continue;
    }
    searches.push({
      stage, disease: null,
      compound: stage === "compound" ? value : null,
      target: stage === "target" ? value : null,
    });
  }

  const outcomes = [];
  const evidenceById = new Map([[attached.id, attached]]);
  for (const item of searches) {
    try {
      const rows = await searchLiterature(
        session.id, disease, 10, null, null, null,
        item.disease, item.compound, item.target,
      );
      for (const row of rows) evidenceById.set(row.id, row);
      outcomes.push({ stage: item.stage, status: "succeeded", resultCount: rows.length });
    } catch (error) {
      outcomes.push({ stage: item.stage, status: "failed", error: error?.message || "Search failed." });
    }
  }
  return {
    evidence: [...evidenceById.values()],
    outcomes,
    skippedFilters: skipped,
    noAiOrJobsStarted: true,
  };
}
