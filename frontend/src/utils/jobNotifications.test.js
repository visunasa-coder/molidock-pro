import test from "node:test";
import assert from "node:assert/strict";
import { settleDockingNotification } from "./jobNotifications.js";

test("queued docking notification follows the job to completion", () => {
  assert.equal(settleDockingNotification("Docking job queued", { status: "completed" }), "Docking job completed");
});

test("retry notification follows failed and canceled terminal states", () => {
  const queued = "A new docking attempt was queued with copied, provenance-preserving inputs";
  assert.equal(settleDockingNotification(queued, { status: "failed" }), "Docking job failed");
  assert.equal(settleDockingNotification(queued, { status: "canceled" }), "Docking job canceled");
});

test("non-queue notices and active jobs are preserved", () => {
  assert.equal(settleDockingNotification("Saved research report", { status: "completed" }), "Saved research report");
  assert.equal(settleDockingNotification("Docking job queued", { status: "running" }), "Docking job queued");
});
