const queuedMessages = new Set([
  "Docking job queued",
  "A new docking attempt was queued with copied, provenance-preserving inputs",
]);

export function settleDockingNotification(message, job) {
  if (!queuedMessages.has(message) || !job || !["completed", "failed", "canceled"].includes(job.status)) return message;
  const status = job.status === "canceled" ? "canceled" : job.status;
  return `Docking job ${status}`;
}
