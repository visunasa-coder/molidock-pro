import test from "node:test";
import assert from "node:assert/strict";
import { runRDPLMIDiseaseFirstWorkflow } from "./rdplmiDiseaseFirstWorkflow.js";

test("disease-first workflow requires external consent before attachment or search", async () => {
  let calls = 0;
  await assert.rejects(() => runRDPLMIDiseaseFirstWorkflow({
    session: { id: "session-1", external_data_consent: false },
    record: { id: "record-1", rare_disease_name: "Disease X" },
    attachRecord: async () => { calls += 1; },
    searchLiterature: async () => { calls += 1; },
  }), /consent/);
  assert.equal(calls, 0);
});

test("disease-first workflow attaches provenance then searches bounded evidence facets", async () => {
  const calls = [];
  const attached = { id: "rdplmi-evidence", source: "RDPLMI" };
  const result = await runRDPLMIDiseaseFirstWorkflow({
    session: { id: "session-1", external_data_consent: true },
    record: {
      id: "record-1", rare_disease_name: "Disease X", target_gene_symbol: "GENE1",
      compound_name: "Compound Y", smiles: "CCO",
    },
    attachRecord: async (...args) => { calls.push(["attach", ...args]); return attached; },
    searchLiterature: async (...args) => {
      calls.push(["search", ...args]);
      return [{ id: calls.length === 2 ? "pubmed-1" : "pubmed-2", source: "PubMed" }];
    },
  });
  assert.deepEqual(calls[0], ["attach", "session-1", "record-1"]);
  assert.equal(calls.length, 5);
  assert.deepEqual(calls.slice(1).map((call) => call.slice(1, 3)), [
    ["session-1", "Disease X"], ["session-1", "Disease X"],
    ["session-1", "Disease X"], ["session-1", "Disease X"],
  ]);
  assert.deepEqual(calls.slice(1).map((call) => call[9]), [null, null, "GENE1", null]);
  assert.deepEqual(calls.slice(1).map((call) => call[8]), [null, null, null, "Compound Y"]);
  assert.deepEqual(result.evidence.map((item) => item.id), ["rdplmi-evidence", "pubmed-1", "pubmed-2"]);
  assert.equal(result.outcomes.length, 4);
  assert.equal(result.noAiOrJobsStarted, true);
});

test("disease-first workflow continues after a PubMed facet failure and skips unsafe filters", async () => {
  const calls = [];
  const result = await runRDPLMIDiseaseFirstWorkflow({
    session: { id: "session-1", external_data_consent: true },
    record: { id: "record-1", rare_disease_name: "Disease X", target_gene_symbol: "GENE;DROP", compound_name: "" },
    attachRecord: async () => ({ id: "rdplmi-evidence" }),
    searchLiterature: async (...args) => {
      calls.push(args);
      if (calls.length === 1) throw new Error("PubMed unavailable");
      return [];
    },
  });
  assert.equal(calls.length, 2);
  assert.equal(result.outcomes[0].status, "failed");
  assert.deepEqual(result.skippedFilters, ["target"]);
});
