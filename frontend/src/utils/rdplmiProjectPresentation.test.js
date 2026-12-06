import assert from "node:assert/strict";
import test from "node:test";

import {
  rdplmiConsentDescription,
  rdplmiEvidenceLimitations,
  rdplmiProjectProgress,
  rdplmiPubChemFailureMessage,
  rdplmiResearchWorkflow,
} from "./rdplmiProjectPresentation.js";

test("compound project consent guidance names PubChem without disease wording", () => {
  const copy = rdplmiConsentDescription("compound_name");
  assert.match(copy, /compound name to PubChem/);
  assert.doesNotMatch(copy, /disease query/i);
});

test("compound project limitations use compound-specific review guidance", () => {
  const copy = rdplmiEvidenceLimitations("compound_name");
  assert.match(copy, /verify the exact compound/);
  assert.doesNotMatch(copy, /MONDO results/);
});

test("confirmed disease workflow state reflects selected identity and saved results", () => {
  const copy = rdplmiProjectProgress({ input_type: "rare_disease", resolved_disease_identifier: "MONDO:0010679" }, [
    { capability: "disease_resolution", status: "completed", result_count: 7 },
    { capability: "disease_target_associations", status: "completed", result_count: 10 },
  ]);
  assert.match(copy, /Disease identity confirmed \(MONDO:0010679\)/);
  assert.match(copy, /17 returned records/);
  assert.match(copy, /Target association retrieval completed/);
});

test("compound project progress does not imply a disease or efficacy association", () => {
  const copy = rdplmiProjectProgress({ input_type: "compound_name" }, [
    { capability: "compound_identity_resolution", status: "completed", result_count: 1 },
  ]);
  assert.match(copy, /chemical identity candidate retrieved/);
  assert.doesNotMatch(copy, /disease identity confirmed/i);
});

test("PubChem failure categories map to safe actionable guidance", () => {
  assert.match(rdplmiPubChemFailureMessage("rate_limited"), /Wait before retrying/);
  assert.match(rdplmiPubChemFailureMessage("invalid_provider_response"), /failed validation/);
  assert.doesNotMatch(rdplmiPubChemFailureMessage("provider_timeout"), /C:\\|Traceback|secret/i);
});

test("disease workflow shows researcher confirmation and evidence prerequisites", () => {
  const steps = rdplmiResearchWorkflow({ input_type: "rare_disease" }, [
    { capability: "disease_resolution", status: "completed", result_count: 2 },
  ]);
  assert.deepEqual(steps.map(({ id, state }) => [id, state]), [
    ["project", "complete"], ["identity", "review"], ["targets", "blocked"], ["target_structures", "blocked"], ["candidate_shortlist", "blocked"], ["literature", "available"],
  ]);
  assert.match(steps[1].detail, /researcher confirmation/);
  assert.match(steps[2].detail, /confirmed disease identity first/);
});

test("confirmed disease target retrieval is labeled evidence, not causal validation", () => {
  const steps = rdplmiResearchWorkflow({ input_type: "disease", resolved_disease_identifier: "MONDO:123" }, [
    { capability: "disease_target_associations", status: "completed", result_count: 3 },
  ]);
  assert.equal(steps.find(({ id }) => id === "targets").state, "complete");
  assert.match(steps.find(({ id }) => id === "targets").detail, /does not establish causality/);
  assert.equal(steps.find(({ id }) => id === "target_structures").state, "blocked");
  assert.match(steps.find(({ id }) => id === "target_structures").detail, /Requires researcher approval/);
  assert.equal(steps.find(({ id }) => id === "candidate_shortlist").state, "available");
});

test("saved structure and compound candidates remain in explicit researcher review", () => {
  const steps = rdplmiResearchWorkflow({
    input_type: "disease",
    resolved_disease_identifier: "MONDO:123",
    investigation_state: {
      target_reviews: { target1: { approved_for_structure_review: true } },
      selected_target_structures: { "run-1": { pdb_id: "1ABC" } },
      candidate_shortlist: [{ source_id: "CNP00001" }],
    },
  }, [{ capability: "target_structure_candidates", status: "completed", result_count: 2 }]);
  assert.equal(steps.find(({ id }) => id === "target_structures").state, "review");
  assert.match(steps.find(({ id }) => id === "target_structures").detail, /chain mapping/);
  assert.equal(steps.find(({ id }) => id === "candidate_shortlist").state, "review");
  assert.match(steps.find(({ id }) => id === "candidate_shortlist").detail, /disease association and activity require separate evidence/);
});

test("compound workflow does not invent disease-target stages", () => {
  const steps = rdplmiResearchWorkflow({ input_type: "compound_name" }, []);
  assert.deepEqual(steps.map(({ id }) => id), ["project", "identity", "candidate_shortlist", "literature"]);
  assert.equal(steps[1].state, "current");
});
