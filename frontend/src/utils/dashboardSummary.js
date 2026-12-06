const asRows = (value) => Array.isArray(value) ? value : [];

function countLoadedRows(value) {
  return Array.isArray(value) ? value.length : null;
}

function activityItem(row, kind, workspace, title) {
  const timestamp = row?.updated_at || row?.created_at || row?.completed_at || row?.started_at || null;
  return {
    id: String(row?.id ?? `${kind}-${title}`),
    kind,
    title: String(title || `${kind} record`),
    status: String(row?.status || "recorded"),
    timestamp,
    workspace,
  };
}

export function summarizeDashboard({
  jobs = [],
  rdplmiProjects,
  screeningCampaigns,
  compounds,
  vaccineProjects,
  researchSessions,
}) {
  const jobRows = asRows(jobs);
  return {
    jobs: {
      total: jobRows.length,
      active: jobRows.filter((job) => ["queued", "running"].includes(job?.status)).length,
      completed: jobRows.filter((job) => job?.status === "completed").length,
      failed: jobRows.filter((job) => job?.status === "failed").length,
    },
    research: {
      rdplmiProjects: countLoadedRows(rdplmiProjects),
      screeningCampaigns: countLoadedRows(screeningCampaigns),
      compounds: countLoadedRows(compounds),
      vaccineProjects: countLoadedRows(vaccineProjects),
      researchSessions: countLoadedRows(researchSessions),
    },
  };
}

export function buildDashboardActivity({
  jobs,
  rdplmiProjects,
  screeningCampaigns,
  vaccineProjects,
  researchSessions,
} = {}, limit = 8) {
  const items = [
    ...asRows(jobs).map((job) => activityItem(
      job,
      "Docking job",
      "jobs",
      job?.name || job?.ligand_name || job?.target_name || `Docking job ${String(job?.id || "").slice(0, 8)}`,
    )),
    ...asRows(screeningCampaigns).map((campaign) => activityItem(
      campaign,
      "Screening campaign",
      "screening",
      campaign?.name || campaign?.title || campaign?.target_name || "Virtual screening campaign",
    )),
    ...asRows(rdplmiProjects).map((project) => activityItem(project, "RDPLMI project", "rdplmi", project?.title)),
    ...asRows(vaccineProjects).map((project) => activityItem(project, "Vaccine project", "vaccine", project?.name)),
    ...asRows(researchSessions).map((session) => activityItem(session, "Research conversation", "research", session?.title)),
  ];

  const validLimit = Number.isInteger(limit) && limit >= 0 ? limit : 8;
  return items
    .map((item, index) => ({ ...item, _index: index, _time: Date.parse(item.timestamp || "") }))
    .sort((left, right) => {
      const leftTime = Number.isFinite(left._time) ? left._time : Number.NEGATIVE_INFINITY;
      const rightTime = Number.isFinite(right._time) ? right._time : Number.NEGATIVE_INFINITY;
      return rightTime - leftTime || left._index - right._index;
    })
    .slice(0, validLimit)
    .map(({ _index, _time, ...item }) => item);
}
