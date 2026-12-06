import test from "node:test";
import assert from "node:assert/strict";

import { buildDashboardActivity, summarizeDashboard } from "./dashboardSummary.js";

test("dashboard counts only returned records and keeps failed sources unknown", () => {
  const summary = summarizeDashboard({
    jobs: [
      { status: "queued" },
      { status: "running" },
      { status: "completed" },
      { status: "failed" },
    ],
    rdplmiProjects: [{ id: "project-1" }],
    screeningCampaigns: [],
    compounds: undefined,
    vaccineProjects: [{ id: "vaccine-1" }, { id: "vaccine-2" }],
    researchSessions: [],
  });

  assert.deepEqual(summary.jobs, { total: 4, active: 2, completed: 1, failed: 1 });
  assert.deepEqual(summary.research, {
    rdplmiProjects: 1,
    screeningCampaigns: 0,
    compounds: null,
    vaccineProjects: 2,
    researchSessions: 0,
  });
});

test("dashboard activity contains persisted records, sorts by timestamp and respects the limit", () => {
  const activity = buildDashboardActivity({
    jobs: [{ id: "job-1", status: "completed", created_at: "2026-12-01T12:00:00Z", target_name: "Target A" }],
    rdplmiProjects: [{ id: "rdplmi-1", title: "Rare disease study", updated_at: "2026-12-02T12:00:00Z" }],
    screeningCampaigns: [{ id: "campaign-1", status: "queued", created_at: "not-a-date", name: "Small screen" }],
    vaccineProjects: [],
    researchSessions: [],
  }, 2);

  assert.equal(activity.length, 2);
  assert.deepEqual(activity.map((item) => item.id), ["rdplmi-1", "job-1"]);
  assert.equal(activity[0].workspace, "rdplmi");
  assert.equal(activity[1].title, "Target A");
  assert.ok(activity.every((item) => item.id !== "campaign-1"));
});

test("dashboard activity handles absent sources without inventing placeholder records", () => {
  assert.deepEqual(buildDashboardActivity({ jobs: undefined, rdplmiProjects: null }), []);
  assert.deepEqual(summarizeDashboard({}).research, {
    rdplmiProjects: null,
    screeningCampaigns: null,
    compounds: null,
    vaccineProjects: null,
    researchSessions: null,
  });
});
