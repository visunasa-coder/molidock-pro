const TYPES = [
  "rare_disease", "disease", "gene_symbol", "protein_name", "uniprot_accession",
  "pdb_id", "compound_name", "smiles", "botanical_name", "unknown",
];

const SMILES_ATOMS = /^(?:\[[^\]]{1,20}\]|Br|Cl|[BCNOFPSI]|[bcnops]|\*|\(|\)|\.|=|#|-|\+|\\|\/|:|~|@|\?|\$|%\d{2}|\d)+$/;

/**
 * Conservative format triage only. Free-text names are inherently ambiguous;
 * this function never resolves an entity or asserts an external identity.
 */
export function classifyRDPLMIInput(rawValue) {
  const value = typeof rawValue === "string" ? rawValue.trim() : "";
  if (!value) return { detectedType: "unknown", ambiguous: true, reason: "Enter a value to classify." };

  const upper = value.toUpperCase();
  if (/^[0-9][A-Z0-9]{3}$/.test(upper)) {
    return { detectedType: "pdb_id", ambiguous: false, reason: "Four-character structure identifier format; verify the structure and organism." };
  }
  if (/^(?:[OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})$/.test(upper)) {
    return { detectedType: "uniprot_accession", ambiguous: false, reason: "UniProt accession format; confirm the returned protein and organism before use." };
  }
  if (SMILES_ATOMS.test(value) && /[A-Za-z]/.test(value) && value.length <= 4000) {
    return { detectedType: "smiles", ambiguous: false, reason: "SMILES-like syntax; validate with a chemical structure parser." };
  }
  if (/^[A-Z][A-Z0-9-]{0,14}$/.test(value)) {
    return { detectedType: "gene_symbol", ambiguous: true, reason: "Could be a gene symbol, short protein label, or another code; verify species and database identity." };
  }
  if (/^[A-Z][a-z]+\s+[a-z][a-z-]+$/.test(value)) {
    return { detectedType: "botanical_name", ambiguous: true, reason: "Looks like a Latin binomial; verify accepted taxonomy, author citation, and plant part." };
  }
  return {
    detectedType: "unknown",
    ambiguous: true,
    reason: "Free-text names cannot be distinguished reliably without a source-backed resolver. Choose a type and verify the entity before research use.",
  };
}

export const RDPLMI_INPUT_TYPES = TYPES;
