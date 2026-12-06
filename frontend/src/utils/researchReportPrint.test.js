import assert from "node:assert/strict";
import test from "node:test";
import { buildResearchReportPrintHTML } from "./researchReportPrint.js";

test("print export renders report headings and lists with revision metadata", () => {
  const html = buildResearchReportPrintHTML({
    title: "Target comparison",
    revision: 3,
    status: "approved",
    content_markdown: "# Findings\n\n**Observed:** values\n- Compound A\n- Compound B",
  });

  assert.match(html, /<h1>Target comparison<\/h1>/);
  assert.match(html, /revision 3 · approved/);
  assert.match(html, /<h1>Findings<\/h1>/);
  assert.match(html, /<strong>Observed:<\/strong> values/);
  assert.match(html, /<ul>\s*<li>Compound A<\/li>\s*<li>Compound B<\/li>\s*<\/ul>/);
});

test("print export escapes hostile report content and metadata", () => {
  const hostile = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  const html = buildResearchReportPrintHTML({
    title: hostile,
    status: hostile,
    revision: 1,
    content_markdown: `# ${hostile}\n\n${hostile}`,
  });

  assert.doesNotMatch(html, /<(?:img|script)\b/i);
  assert.doesNotMatch(html, /<[^>]+\sonerror\s*=/i);
  assert.match(html, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);
  assert.match(html, /&lt;script&gt;alert\(2\)&lt;\/script&gt;/);
});
