import test from "node:test";
import assert from "node:assert/strict";
import {
  COLLAPSED_NAV_STORAGE_KEY,
  readCollapsedNavSections,
  toggleCollapsedNavSection,
  writeCollapsedNavSections,
} from "./navigationSections.js";

test("restores only known collapsed sections and removes duplicates", () => {
  const storage = { getItem: () => JSON.stringify(["Research", "Unknown", "Research", 2]) };
  assert.deepEqual(readCollapsedNavSections(storage, ["Research", "Discovery"]), ["Research"]);
});

test("invalid and unavailable saved state safely defaults to expanded", () => {
  assert.deepEqual(readCollapsedNavSections({ getItem: () => "{" }, ["Research"]), []);
  assert.deepEqual(readCollapsedNavSections(null, ["Research"]), []);
});

test("toggles sections without mutating prior state", () => {
  const initial = ["Research"];
  const expanded = toggleCollapsedNavSection(initial, "Research");
  assert.deepEqual(expanded, []);
  assert.deepEqual(toggleCollapsedNavSection(expanded, "Discovery"), ["Discovery"]);
  assert.deepEqual(initial, ["Research"]);
});

test("persists collapse state and safely reports storage failures", () => {
  let written;
  assert.equal(writeCollapsedNavSections({ setItem: (key, value) => { written = [key, value]; } }, ["Research"]), true);
  assert.deepEqual(written, [COLLAPSED_NAV_STORAGE_KEY, '["Research"]']);
  assert.equal(writeCollapsedNavSections({ setItem: () => { throw new Error("blocked"); } }, []), false);
});
