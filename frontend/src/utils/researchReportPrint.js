function escapeHTML(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function safeInlineMarkdown(value) {
  return escapeHTML(value)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function safeMarkdownHTML(markdown) {
  const output = [];
  let listType = "";
  const closeList = () => {
    if (listType) output.push(`</${listType}>`);
    listType = "";
  };
  for (const line of String(markdown || "").split(/\r?\n/)) {
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    const bullet = line.match(/^\s*[-*]\s+(.+)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (heading) {
      closeList();
      const level = heading[1].length;
      output.push(`<h${level}>${safeInlineMarkdown(heading[2])}</h${level}>`);
    } else if (bullet || numbered) {
      const nextType = bullet ? "ul" : "ol";
      if (listType !== nextType) { closeList(); listType = nextType; output.push(`<${listType}>`); }
      output.push(`<li>${safeInlineMarkdown((bullet || numbered)[1])}</li>`);
    } else if (line.trim() === "---" || line.trim() === "***") {
      closeList(); output.push("<hr>");
    } else if (!line.trim()) {
      closeList();
    } else {
      closeList(); output.push(`<p>${safeInlineMarkdown(line)}</p>`);
    }
  }
  closeList();
  return output.join("\n");
}

export function buildResearchReportPrintHTML(report) {
  const title = escapeHTML(report?.title || "Research report");
  const body = safeMarkdownHTML(report?.content_markdown);
  const status = escapeHTML(report?.status || "draft");
  const revision = Number.isInteger(report?.revision) ? report.revision : "unknown";
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title} · MoliDock Pro</title><style>@page{size:A4;margin:20mm}*{box-sizing:border-box}body{font:11pt/1.55 Arial,sans-serif;color:#18212b;margin:0}header{border-bottom:2px solid #526579;margin-bottom:24px;padding-bottom:12px}h1{font-size:21pt;margin:0 0 6px}h2{font-size:15pt;margin-top:24px}h3{font-size:12pt;margin-top:20px}.meta{color:#586777;font-size:9pt}.content{overflow-wrap:anywhere}p{margin:0 0 10px}li{margin:0 0 5px}code{font-family:Consolas,monospace;font-size:9pt;overflow-wrap:anywhere}hr{border:0;border-top:1px solid #aab4bf;margin:16px 0}@media print{h1,h2,h3{break-after:avoid}li,p{orphans:2;widows:2}}</style></head><body><header><h1>${title}</h1><div class="meta">MoliDock Pro · revision ${revision} · ${status}</div><div class="meta">Browser print export of the selected immutable report revision.</div></header><main class="content">${body}</main></body></html>`;
}
