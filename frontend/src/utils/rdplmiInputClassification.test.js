import test from "node:test";
import assert from "node:assert/strict";
import { classifyRDPLMIInput } from "./rdplmiInputClassification.js";

test("recognizes structured identifiers conservatively", () => {
  assert.equal(classifyRDPLMIInput("P12345").detectedType, "uniprot_accession");
  assert.equal(classifyRDPLMIInput("1ABC").detectedType, "pdb_id");
  assert.equal(classifyRDPLMIInput("CC(=O)O").detectedType, "smiles");
});

test("marks short codes and botanical names for identity verification", () => {
  assert.equal(classifyRDPLMIInput("TP53").ambiguous, true);
  assert.equal(classifyRDPLMIInput("Withania somnifera").detectedType, "botanical_name");
  assert.equal(classifyRDPLMIInput("Withania somnifera").ambiguous, true);
});

test("does not claim to resolve free text or empty input", () => {
  assert.equal(classifyRDPLMIInput("Duchenne muscular dystrophy").detectedType, "unknown");
  assert.match(classifyRDPLMIInput("Duchenne muscular dystrophy").reason, /cannot be distinguished/);
  assert.equal(classifyRDPLMIInput("").ambiguous, true);
});
