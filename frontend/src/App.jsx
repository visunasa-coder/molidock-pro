import React, { useCallback, useEffect, useRef, useState } from "react";
import "./ScientificWorkspaces.css";
import { Search } from "lucide-react";
import { buildResearchReportPrintHTML } from "./utils/researchReportPrint.js";
import { runRDPLMIDiseaseFirstWorkflow } from "./utils/rdplmiDiseaseFirstWorkflow.js";
import { classifyRDPLMIInput, RDPLMI_INPUT_TYPES } from "./utils/rdplmiInputClassification.js";
import { rdplmiConsentDescription, rdplmiEvidenceLimitations, rdplmiProjectProgress, rdplmiPubChemFailureMessage, rdplmiResearchWorkflow } from "./utils/rdplmiProjectPresentation.js";
import { buildDashboardActivity, summarizeDashboard } from "./utils/dashboardSummary.js";
import { readCollapsedNavSections, toggleCollapsedNavSection, writeCollapsedNavSections } from "./utils/navigationSections.js";
const PocketWorkspace = React.lazy(() => import("./PocketWorkspace.jsx"));
const ScientificValidationWorkspace = React.lazy(() => import("./ScientificValidationWorkspace.jsx"));
const InfrastructureWorkspace = React.lazy(() => import("./InfrastructureWorkspace.jsx"));
const MolecularDesignWorkspace = React.lazy(() => import("./MolecularDesignWorkspace.jsx"));
const BioinformaticsWorkspace = React.lazy(() => import("./BioinformaticsWorkspace.jsx"));
const TrajectoryWorkspace = React.lazy(() => import("./TrajectoryWorkspace.jsx"));
const BenchmarkWorkspace = React.lazy(() => import("./BenchmarkWorkspace.jsx"));
const ScreeningWorkspace = React.lazy(() => import("./ScreeningWorkspace.jsx"));
const DiscoveryCandidateWorkspace = React.lazy(() => import("./DiscoveryCandidateWorkspace.jsx"));
const DataGatewayWorkspace = React.lazy(() => import("./DataGatewayWorkspace.jsx"));
const QSARWorkspace = React.lazy(() => import("./QSARWorkspace.jsx"));
import { settleDockingNotification } from "./utils/jobNotifications.js";
import {
  Activity,
  AlertTriangle,
  Beaker,
  Brain,
  CreditCard,
  ChevronDown,
  Database,
  Dna,
  Download,
  Eye,
  FileText,
  FlaskConical,
  ListChecks,
  LogOut,
  Moon,
  Microscope,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Pill,
  Play,
  RefreshCw,
  ShieldCheck,
  Server,
  Syringe,
  Sun,
  Target,
  TestTube,
  Waves,
  Upload,
  UserPlus,
  Workflow,
  Zap,
} from "lucide-react";

import {
  createCheckout,
  createBillingPortal,
  cancelDockingJob,
  retryDockingJob,
  createCompoundRecord,
  createRDPLMIRecord,
  createRDPLMIProject,
  listRDPLMIProjects,
  getRDPLMIWorkflow,
  setRDPLMIWorkflowMode,
  reviewRDPLMIWorkflowStage,
  attachRDPLMIWorkflowDiscoveryOutput,
  attachRDPLMIWorkflowResult,
  archiveRDPLMIProject,
  setRDPLMIProjectConsent,
  searchRDPLMIProjectLiterature,
  resolveRDPLMIProjectDisease,
  initiateRDPLMIProjectInvestigation,
  discoverRDPLMIProjectTargets,
  discoverRDPLMIProjectCompound,
  selectRDPLMIProjectCompound,
  selectRDPLMIProjectSmiles,
  reviewRDPLMIProjectTarget,
  selectRDPLMIProjectDisease,
  listRDPLMIProjectDiscoveries,
  listRDPLMIProjectShortlist,
  addRDPLMICoconutCandidate,
  addRDPLMILibraryCandidate,
  removeRDPLMICandidate,
  reviewRDPLMICandidate,
  assignRDPLMICandidateTarget,
  discoverRDPLMITargetStructures,
  selectRDPLMITargetStructure,
  attachRDPLMIProjectEvidence,
  linkRDPLMICandidateEvidence,
  createDockingJob,
  createBatchDockingJobs,
  createVaccineProject,
  analyzeVaccineConservation,
  downloadFile,
  deleteCompoundRecord,
  fetchPubChemSdf,
  fetchRcsbProtein,
  fetchVaccineAntigen,
  convertPubChemToPdbqt,
  downloadCompoundFile,
  getFileText,
  getJob,
  getToken,
  getVaccineProject,
  health,
  readiness,
  scientificCapabilities,
  analyzeVaccineProject,
  buildVaccineConstruct,
  listJobs,
  listScreeningCampaigns,
  listCompoundRecords,
  searchPhytochemicalCatalog,
  getCoconutCatalogStatus,
  searchReadOnlyCoconutCatalog,
  importCompoundLibraryCsv,
  listRDPLMIRecords,
  listVaccineProjects,
  login,
  me,
  pollVaccineBlast,
  register,
  runAdmet,
  runAdmetByCompound,
  runChemistryDescriptors,
  runSimilaritySearch,
  runSubstructureSearch,
  screenCompoundLibrary,
  runAutoDock,
  runBcellPrediction,
  runMhcPrediction,
  runVaccinePlan,
  prepareRcsbProtein,
  searchRcsbProteins,
  searchVaccineAntigens,
  searchPubChemCompound,
  setToken,
  submitVaccineBlast,
  askResearchAssistant,
  attachDockingJobToResearch,
  attachCompoundRecordToResearch,
  attachVaccineProjectToResearch,
  attachPhytochemicalToResearch,
  attachRDPLMIResearchRecord,
  createResearchSession,
  deleteResearchSession,
  getResearchProviderStatus,
  createResearchHypothesis,
  createResearchExperimentPlan,
  createResearchReport,
  createResearchReportRevision,
  listResearchEvidence,
  listResearchEvidenceHistory,
  listResearchExperimentPlans,
  listResearchHypotheses,
  listResearchAIRequests,
  listResearchMessages,
  updateResearchMessageFeedback,
  deleteResearchMessageFeedback,
  listResearchReports,
  listResearchSessions,
  searchResearchLiterature,
  resolveResearchDOI,
  refreshResearchEvidence,
  reviewResearchHypothesis,
  reviewResearchExperimentPlan,
  setResearchReportApproval,
  setResearchExternalConsent,
  createWorkspaceResultTransfer,
  listCandidateAssayAnalyses,
  listDiscoveryCandidateReviews,
} from "./api";

const terminalStates = new Set(["completed", "failed", "canceled"]);
const releaseRDPLMIEnabled = import.meta.env.DEV || import.meta.env.VITE_RELEASE_RDPLMI_ENABLED === "true";

const navItems = [
  ["studio", Workflow, "Design Studio"],
  ["dashboard", Activity, "Dashboard"],
  ["docking", FlaskConical, "Docking"],
  ["vaccine", Syringe, "Vaccine Design"],
  ["viewer", Eye, "3D Viewer"],
  ["admet", Beaker, "ADMET"],
  ["chemistry", TestTube, "Cheminformatics"],
  ["screening", ListChecks, "Virtual Screening"],
  ["hits", Target, "Hit Identification"],
  ["leads", Pill, "Lead Identification"],
  ["optimization", Workflow, "Lead Optimization"],
  ["bioinformatics", Dna, "Bioinformatics"],
  ["design", Dna, "Molecular Design"],
  ["pockets", Target, "Binding Sites"],
  ["validation", ShieldCheck, "Validation"],
  ["benchmarks", ListChecks, "Benchmarks"],
  ["infrastructure", Server, "Infrastructure"],
  ["trajectory", Waves, "Trajectory Analysis"],
  ["research", Brain, "AI Research"],
  ["data", Database, "Scientific Data"],
  ["qsar", Activity, "SAR & QSAR"],
  ["rdplmi", Network, "RDPLMI Research"],
  ["jobs", Database, "Jobs"],
  ["billing", CreditCard, "Billing"],
].filter(([key]) => key !== "rdplmi" || releaseRDPLMIEnabled);

const navSections = [
  ["Research", ["dashboard", "studio", "research", "rdplmi", "data"]],
  ["Discovery", ["docking", "chemistry", "screening", "hits", "leads", "optimization", "admet", "qsar"]],
  ["Molecular modeling", ["viewer", "design", "pockets", "trajectory"]],
  ["Biological research", ["bioinformatics", "vaccine"]],
  ["Results", ["validation", "jobs"]],
  ["Account", ["billing"]],
  ["Platform administration", ["benchmarks", "infrastructure"]],
];
const privateWorkspaceKeys = new Set(["benchmarks", "infrastructure"]);
const workspaceIconComponents = {
  docking: FlaskConical,
  bioinformatics: Dna,
  discovery: Pill,
  modelling: Waves,
  vaccine: Syringe,
  rdplmi: Network,
};
const workspacePresentation = {
  docking: "Prepare receptors and ligands, configure supported docking runs, and review poses and contacts.",
  bioinformatics: "Analyze sequences, sequencing quality, variants, processed omics and biological evidence.",
  discovery: "Explore compounds and natural products, review assay evidence, and compare research candidates.",
  modelling: "Inspect molecular structures and run supported mechanics or trajectory analyses.",
  vaccine: "Review antigen sequences, immunology evidence and supported epitope research tools.",
  rdplmi: "Connect disease, target, protein and compound evidence in a structured research project.",
};

function readWorkspaceLocation() {
  const match = window.location.pathname.match(/^\/workspace\/([a-z-]+)(?:\/([a-z-]+))?\/?$/);
  return match ? { workspaceId: match[1], moduleId: match[2] || "" } : { workspaceId: "", moduleId: "" };
}

function navigationStorage() {
  try { return window.localStorage; }
  catch { return null; }
}

const workflowDefinitions = {
  drug: {
    title: "Drug discovery",
    icon: Pill,
    summary: "Target selection, ligand preparation, docking, pose review, and reporting in one workspace.",
    stages: [
      ["Target intelligence", "UniProt, RCSB PDB, AlphaFold DB, binding-site grid prediction"],
      ["Ligand library", "PubChem lookup, SMILES/SDF intake, RDKit descriptors, Open Babel conversion"],
      ["Docking setup", "Receptor/ligand preparation, grid controls, exhaustiveness, and run tracking"],
      ["Docking and scoring", "AutoDock Vina jobs, exhaustiveness controls, pose and log capture"],
      ["Review package", "3D pose viewer, contact table, report, result JSON, downloadable files"],
    ],
    tools: [
      ["RCSB/PDB target fetch", "configured"],
      ["PubChem compound fetch", "configured"],
      ["Open Babel conversion", "configured"],
      ["AutoDock Vina docking", "configured"],
      ["3Dmol pose viewer", "configured"],
    ],
  },
  vaccine: {
    title: "Vaccine design",
    icon: Syringe,
    summary: "Antigen sourcing, sequence QC, epitope screening, population coverage, construct design, structure review, and reports.",
    stages: [
      ["Pathogen and antigen intake", "NCBI Protein search/fetch, FASTA cleanup, provenance, and sequence profiling"],
      ["Conservation and specificity", "NCBI blastp submission, hit review, strain coverage, and host similarity exclusion"],
      ["Epitope discovery", "IEDB MHC I, MHC II, MHC I processing, and BepiPred-2.0 candidate ranking"],
      ["Population and construct design", "HLA coverage handoff, linker assembly, reverse translation, and export"],
      ["Structure and validation", "Structure modeling, docking, immune simulation handoff, final evidence report"],
    ],
    tools: [
      ["NCBI antigen source", "configured"],
      ["Persisted construct planner", "configured"],
      ["NCBI BLAST homology module", "configured"],
      ["IEDB MHC I/II epitope module", "configured"],
      ["IEDB MHC I processing module", "configured"],
      ["IEDB B-cell epitope module", "configured"],
      ["Evidence reports and FASTA exports", "configured"],
      ["Population coverage module", "planned"],
      ["Antigenicity/allergenicity/toxicity filters", "planned"],
      ["Structure modeling handoff", "planned"],
    ],
  },
};

const platformCapabilities = [
  [FlaskConical, "Docking", "Manual receptor-ligand docking plus automatic target and compound preparation.", "docking"],
  [Syringe, "Vaccine Design", "Antigen FASTA intake, sequence QC, epitope planning gates, and construct planning.", "vaccine"],
  [Beaker, "ADMET", "Separate compound-name and SMILES descriptor workspace for drug-likeness checks.", "admet"],
  [Eye, "3D Viewer", "Pose visualization, receptor overlay, contact review, and downloadable result files.", "viewer"],
  [Database, "Jobs", "One job history for docking runs, reports, logs, and result JSON files.", "jobs"],
];

const vaccineDesignGates = [
  ["Sequence QC", "FASTA cleanup, length checks, amino-acid validation, and window generation"],
  ["Homology filter", "Pathogen conservation and host-similarity exclusion before prioritizing epitopes"],
  ["Epitope prediction", "MHC I, MHC II, and B-cell epitope modules for candidate selection"],
  ["Safety filters", "Antigenicity, allergenicity, toxicity, and physicochemical stability gates"],
  ["Population coverage", "HLA population coverage review before final construct assembly"],
  ["Construct validation", "Linkers, adjuvant plan, structure modeling handoff, docking, and final report"],
];

export default function App() {
  const [user, setUser] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [selectedJob, setSelectedJob] = useState(null);
  const [active, setActive] = useState(() => readWorkspaceLocation().moduleId || "studio");
  const [workspaceId, setWorkspaceId] = useState(() => readWorkspaceLocation().workspaceId || "");
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState("");
  const [systemHealth, setSystemHealth] = useState(null);
  const [jobsError, setJobsError] = useState("");
  const [jobsLoading, setJobsLoading] = useState(false);
  const [backendStatus, setBackendStatus] = useState("checking");
  const [commandSearchOpen, setCommandSearchOpen] = useState(false);
  const [commandSearch, setCommandSearch] = useState("");
  const [commandIndex, setCommandIndex] = useState(0);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => window.localStorage.getItem("molidock-sidebar-collapsed") === "true");
  const [collapsedNavSections, setCollapsedNavSections] = useState(() => readCollapsedNavSections(navigationStorage(), navSections.map(([section]) => section)));
  const [theme, setTheme] = useState(() => {
    const saved = window.localStorage.getItem("molidock-theme");
    return saved || "light";
  });
  const workspaceCatalog = (systemHealth?.scientific_registry?.workspaces || [])
    .filter((workspace) => workspace.id !== "rdplmi" || releaseRDPLMIEnabled);

  useEffect(() => {
    let active = true;
    const check = async () => {
      try {
        const live = await health();
        let ready = null;
        try { ready = await readiness(); } catch { ready = null; }
        if (active) {
          setBackendStatus(live?.status === "ok" && ready?.status === "ready" ? "online" : "degraded");
          setSystemHealth((current) => current || live);
        }
      } catch {
        if (active) setBackendStatus("offline");
      }
    };
    check();
    const timer = window.setInterval(check, 15000);
    const onAuthExpired = () => { setUser(null); setToken(""); setBusy(false); };
    window.addEventListener("molidock:auth-expired", onAuthExpired);
    return () => { active = false; window.clearInterval(timer); window.removeEventListener("molidock:auth-expired", onAuthExpired); };
  }, []);
  const moduleCatalog = systemHealth?.scientific_registry?.modules || [];
  const moduleById = new Map(moduleCatalog.map((item) => [item.id, item]));
  const activeWorkspace = workspaceCatalog.find((item) => item.id === workspaceId) || null;
  const commandTargets = workspaceCatalog.flatMap((workspace) =>
    (workspace.modules || []).map((moduleId) => {
      const item = navItems.find(([key]) => key === moduleId);
      if (!item || (privateWorkspaceKeys.has(moduleId) && !user?.platform_admin)) return null;
      return { workspace, moduleId, Icon: item[1], label: item[2], module: moduleById.get(moduleId) };
    }).filter(Boolean)
  ).filter((target, index, rows) =>
    rows.findIndex((item) => item.workspace.id === target.workspace.id && item.moduleId === target.moduleId) === index
  );
  const normalizedCommandSearch = commandSearch.trim().toLocaleLowerCase();
  const filteredCommandTargets = commandTargets.filter((target) => {
    const haystack = [target.label, target.workspace.name, target.module?.category, target.module?.capability_summary].filter(Boolean).join(" ").toLocaleLowerCase();
    return !normalizedCommandSearch || haystack.includes(normalizedCommandSearch);
  }).slice(0, 12);
  const workspaceModuleKeys = new Set(activeWorkspace?.modules || []);
  const globalNavigationKeys = new Set(["billing", "benchmarks", "infrastructure"]);
  const visibleNavItems = navItems.filter(([key]) =>
    (workspaceModuleKeys.has(key) || globalNavigationKeys.has(key))
    && (!privateWorkspaceKeys.has(key) || Boolean(user?.platform_admin))
  );
  const workspaceSections = (() => {
    const groups = new Map();
    for (const moduleId of activeWorkspace?.modules || []) {
      const item = navItems.find(([key]) => key === moduleId);
      const module = moduleById.get(moduleId);
      if (!item || !module) continue;
      const category = module.category || "Scientific tools";
      if (!groups.has(category)) groups.set(category, []);
      groups.get(category).push(moduleId);
    }
    const sections = [...groups.entries()];
    const accountItems = ["billing"].filter((key) => navItems.some(([id]) => id === key));
    const adminItems = ["benchmarks", "infrastructure"].filter((key) => user?.platform_admin && navItems.some(([id]) => id === key));
    if (accountItems.length) sections.push(["Account", accountItems]);
    if (adminItems.length) sections.push(["Platform administration", adminItems]);
    return sections;
  })();

  useEffect(() => {
    const handleCommandShortcut = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandSearchOpen((open) => !open);
        setCommandSearch("");
        setCommandIndex(0);
      }
      if (event.key === "Escape") setCommandSearchOpen(false);
    };
    window.addEventListener("keydown", handleCommandShortcut);
    return () => window.removeEventListener("keydown", handleCommandShortcut);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem("molidock-theme", theme);
  }, [theme]);

  useEffect(() => {
    window.localStorage.setItem("molidock-sidebar-collapsed", String(sidebarCollapsed));
  }, [sidebarCollapsed]);

  const enterWorkspace = (nextWorkspaceId, moduleId) => {
    const workspace = workspaceCatalog.find((item) => item.id === nextWorkspaceId);
    if (!workspace) {
      setMessage("Workspace capability inventory is unavailable. Refresh and try again.");
      return;
    }
    const nextModule = workspace.modules.includes(moduleId) ? moduleId : workspace.default_module;
    window.history.pushState({}, "", `/workspace/${workspace.id}/${nextModule}`);
    setWorkspaceId(workspace.id);
    setActive(nextModule);
  };

  const navigateModule = (moduleId) => {
    if (workspaceId && (moduleId === "workspace-home" || activeWorkspace?.modules.includes(moduleId))) {
      window.history.pushState({}, "", moduleId === "workspace-home" ? `/workspace/${workspaceId}` : `/workspace/${workspaceId}/${moduleId}`);
    }
    setActive(moduleId);
  };

  const showWorkspaceSelection = () => {
    window.history.pushState({}, "", "/workspaces");
    setWorkspaceId("");
    setActive("workspace-home");
  };

  useEffect(() => {
    const restoreLocation = () => {
      const next = readWorkspaceLocation();
      if (!next.workspaceId) {
        setWorkspaceId("");
        setActive("workspace-home");
        return;
      }
      const knownWorkspace = workspaceCatalog.find((item) => item.id === next.workspaceId);
      if (!knownWorkspace) return;
      setWorkspaceId(knownWorkspace.id);
      setActive(!next.moduleId ? "workspace-home" : knownWorkspace.modules.includes(next.moduleId) ? next.moduleId : knownWorkspace.default_module);
    };
    window.addEventListener("popstate", restoreLocation);
    return () => window.removeEventListener("popstate", restoreLocation);
  }, [workspaceCatalog]);

  const toggleNavigationSection = (section) => {
    setCollapsedNavSections((current) => {
      const next = toggleCollapsedNavSection(current, section);
      writeCollapsedNavSections(navigationStorage(), next);
      return next;
    });
  };

  const loadJobs = useCallback(async () => {
    if (!getToken()) return null;
    setJobsLoading(true);
    setJobsError("");
    try {
      const rows = await listJobs();
      setJobs(rows);
      setSelectedJob((current) => {
        if (!current) return rows[0] || null;
        return rows.find((job) => job.id === current.id) || current;
      });
      return rows;
    } catch (error) {
      setJobsError(error.message || "Could not load docking jobs.");
      return null;
    } finally {
      setJobsLoading(false);
    }
  }, []);

  useEffect(() => {
    async function boot() {
      try {
        setSystemHealth(await health());
      } catch {
        setSystemHealth(null);
      }

      if (!getToken()) {
        setBusy(false);
        return;
      }

      try {
        const profile = await me();
        setUser(profile);
        let capabilityData = null;
        try {
          capabilityData = await scientificCapabilities();
          setSystemHealth(capabilityData);
        } catch {
          setSystemHealth(null);
        }
        const location = readWorkspaceLocation();
        const requestedWorkspace = capabilityData?.scientific_registry?.workspaces?.find((item) => item.id === location.workspaceId);
        if (requestedWorkspace) {
          setWorkspaceId(requestedWorkspace.id);
          setActive(!location.moduleId ? "workspace-home" : requestedWorkspace.modules.includes(location.moduleId) ? location.moduleId : requestedWorkspace.default_module);
        } else if (location.workspaceId) {
          window.history.replaceState({}, "", "/workspaces");
          setWorkspaceId("");
          setActive("workspace-home");
        }
        if (!location.workspaceId && window.location.pathname === "/") {
          window.history.replaceState({}, "", "/workspaces");
          setActive("workspace-home");
        }
        await loadJobs();
      } catch {
        setToken("");
      } finally {
        setBusy(false);
      }
    }

    boot();
  }, [loadJobs]);

  useEffect(() => {
    if (!selectedJob || terminalStates.has(selectedJob.status)) return undefined;

    const handle = window.setInterval(async () => {
      try {
        const next = await getJob(selectedJob.id);
        setSelectedJob(next);
        setJobs((current) => current.map((job) => (job.id === next.id ? next : job)));
      } catch (error) {
        setMessage(error.message);
      }
    }, 2500);

    return () => window.clearInterval(handle);
  }, [selectedJob]);

  useEffect(() => {
    if (!selectedJob || !terminalStates.has(selectedJob.status)) return;
    setMessage((current) => settleDockingNotification(current, selectedJob));
  }, [selectedJob?.id, selectedJob?.status]);

  async function handleAuth(nextUser) {
    setUser(nextUser);
    try {
      const capabilityData = await scientificCapabilities();
      setSystemHealth(capabilityData);
      const location = readWorkspaceLocation();
      const requestedWorkspace = capabilityData?.scientific_registry?.workspaces?.find((item) => item.id === location.workspaceId);
      if (requestedWorkspace) {
        setWorkspaceId(requestedWorkspace.id);
        setActive(!location.moduleId ? "workspace-home" : requestedWorkspace.modules.includes(location.moduleId) ? location.moduleId : requestedWorkspace.default_module);
      }
    } catch {
      setSystemHealth(null);
      if (readWorkspaceLocation().workspaceId) {
        window.history.replaceState({}, "", "/workspaces");
        setWorkspaceId("");
        setActive("workspace-home");
      }
    }
    if (window.location.pathname === "/" || window.location.pathname === "/login" || window.location.pathname === "/register") {
      window.history.replaceState({}, "", "/workspaces");
      setWorkspaceId("");
      setActive("workspace-home");
    }
    await loadJobs();
  }

  function logout() {
    setToken("");
    setUser(null);
    setJobs([]);
    setSelectedJob(null);
    setWorkspaceId("");
    window.history.replaceState({}, "", "/login");
  }

  async function cancelJob(jobId) {
    try {
      const updated = await cancelDockingJob(jobId);
      setJobs((current) => current.map((job) => (job.id === updated.id ? updated : job)));
      setSelectedJob((current) => current?.id === updated.id ? updated : current);
      setMessage("Docking job canceled");
    } catch (error) {
      setMessage(error.message);
    }
  }

  async function retryJob(jobId) {
    try {
      const job = await retryDockingJob(jobId);
      setJobs((current) => [job, ...current]);
      setSelectedJob(job);
      setMessage("A new docking attempt was queued with copied, provenance-preserving inputs");
    } catch (error) {
      setMessage(error.message);
    }
  }

  function handleJobCreated(job, nextMessage = "Docking job queued") {
    setSelectedJob(job);
    setJobs((current) => [job, ...current]);
    navigateModule("viewer");
    setMessage(nextMessage);
  }

  if (busy) return <div className="boot">Starting MoliDock Pro</div>;
  if (!user) return <AuthScreen onAuth={handleAuth} />;
  if (!workspaceId) {
    const IconById = workspaceIconComponents;
    return <main className="workspace-directory-page">
      <header className="directory-topbar">
        <div className="directory-brand">
          <span className="directory-brand-mark" aria-hidden="true"><ShieldCheck size={20} /></span>
          <div><strong>MoliDock Pro</strong><span>ANTIQUARKZ CATENATIONS</span></div>
        </div>
        <div className="directory-utilities">
          <span className={`backend-status status-${backendStatus}`} role="status" aria-live="polite">Backend {backendStatus}</span>
          <span className="directory-user">{user.email || user.username || "Signed in"}</span>
          <button className="icon-button directory-theme" type="button" onClick={() => setTheme((value) => value === "dark" ? "light" : "dark")} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}<span>{theme === "dark" ? "Light" : "Dark"}</span>
          </button>
          <button className="ghost-button directory-signout" type="button" onClick={logout}><LogOut size={16} /><span>Sign out</span></button>
        </div>
      </header>
      <div className="workspace-directory">
        <section className="directory-intro" aria-labelledby="workspace-heading">
          <p className="eyebrow">Research environments</p>
          <h1 id="workspace-heading">Choose a place to begin.</h1>
          <p className="directory-intro-copy">Move between molecular, biological and integrated research in one account. Each environment opens the tools and evidence relevant to that work.</p>
          <div className="directory-facts">
            <span className="directory-count">{workspaceCatalog.length}</span>
            <span><strong>Scientific environments</strong><small>One shared MoliDock Pro account</small></span>
          </div>
          <div className="directory-note">
            <span className="directory-note-rule" aria-hidden="true" />
            <p>Capabilities reflect the current scientific registry. A linked operation does not guarantee that every engine or calculation is available in this runtime.</p>
          </div>
        </section>
        <section className="workspace-index" aria-label="Scientific workspaces">
          <div className="workspace-index-heading"><span>Workspace</span><span>Registry status</span></div>
          {!workspaceCatalog.length && <div className="science-callout" role="status">The scientific capability registry is unavailable. Refresh the application to load workspace tools.</div>}
          <div className="workspace-index-list">
            {workspaceCatalog.map((workspace, index) => {
              const Icon = IconById[workspace.id] || Microscope;
              const count = Number(workspace.available_module_count || 0);
              const total = Number(workspace.module_count || 0);
              const linkedSummary = count > 0
                ? `${count} of ${total} modules have at least one linked operation`
                : "No linked operation is currently reported";
              return <button
                className="workspace-index-row"
                data-workspace={workspace.id}
                type="button"
                key={workspace.id}
                onClick={() => enterWorkspace(workspace.id, workspace.default_module)}
                aria-label={`Enter ${workspace.name}. ${linkedSummary}.`}
              >
                <span className="workspace-index-number" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
                <span className="workspace-index-icon" aria-hidden="true"><Icon size={20} strokeWidth={1.8} /></span>
                <span className="workspace-index-copy">
                  <strong>{workspace.name}</strong>
                  <span>{workspacePresentation[workspace.id] || workspace.description}</span>
                </span>
                <span className="workspace-index-status">
                  <strong>{total} registered modules</strong>
                  <small>{linkedSummary}</small>
                </span>
                <span className="workspace-index-arrow" aria-hidden="true">→</span>
              </button>;
            })}
          </div>
          <p className="workspace-index-footnote">Registry status describes linked operations, not independent scientific validation or guaranteed runtime availability.</p>
        </section>
      </div>
      <footer className="directory-footer"><span>MoliDock Pro</span><span>Scientific research environments · Online-first reference data</span></footer>
    </main>;
  }
  if (!activeWorkspace) return <div className="boot">Loading workspace capability registry…</div>;

  return (
    <div className={sidebarCollapsed ? "app-shell sidebar-collapsed" : "app-shell"}>
      <aside className="sidebar">
        <div className="brand">
          <ShieldCheck size={26} />
          <div>
            <strong>MoliDock Pro</strong>
            <span>{user.plan} workspace</span>
          </div>
          <button className="sidebar-toggle" type="button" onClick={() => setSidebarCollapsed((value) => !value)} aria-label={sidebarCollapsed ? "Expand navigation" : "Collapse navigation"} aria-expanded={!sidebarCollapsed} title={sidebarCollapsed ? "Expand navigation" : "Collapse navigation"}>
            {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>
        </div>

        <nav className="nav-sections" aria-label="Research workspaces">
          {workspaceSections.map(([section, keys]) => {
            const items = keys.map((key) => navItems.find((item) => item[0] === key)).filter((item) => item && visibleNavItems.includes(item));
            if (!items.length) return null;
            const collapsed = collapsedNavSections.includes(section);
            const listId = `nav-list-${section.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
            return <section className="nav-section" key={section} aria-label={section}>
              <button className="nav-section-toggle" type="button" aria-expanded={!collapsed} aria-controls={listId} onClick={() => toggleNavigationSection(section)}>
                <span className="nav-section-title">{section}</span>
                <ChevronDown size={14} aria-hidden="true" />
              </button>
              <div className="nav-list" id={listId} hidden={collapsed}>
                {items.map(([key, Icon, label]) => (
                  <button key={key} className={active === key ? "nav-button active" : "nav-button"} onClick={() => navigateModule(key)} title={label} aria-current={active === key ? "page" : undefined}>
                    <Icon size={17} />
                    <span>{label}</span>
                  </button>
                ))}
              </div>
            </section>;
          })}
        </nav>

        <button className="ghost-button" onClick={() => navigateModule("workspace-home")}>
          <Activity size={18} /><span>Workspace overview</span>
        </button>
        <button className="ghost-button" onClick={showWorkspaceSelection}>
          <Microscope size={18} /><span>Switch workspace</span>
        </button>
        <button className="ghost-button" onClick={logout}>
          <LogOut size={18} />
          <span>Sign out</span>
        </button>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div>
            <nav className="workbench-breadcrumbs" aria-label="Breadcrumb">
              <button type="button" onClick={showWorkspaceSelection}>Workspaces</button><span aria-hidden="true">/</span><span>{activeWorkspace.name}</span>
            </nav>
            <h1>{active === "workspace-home" ? "Workspace overview" : visibleNavItems.find(([key]) => key === active)?.[2] || "Research"}</h1>
          </div>
          <div className="topbar-actions">
          <button className="command-trigger" type="button" onClick={() => { setCommandSearchOpen(true); setCommandIndex(0); }} aria-haspopup="dialog" aria-expanded={commandSearchOpen}>
            <Search size={15} /><span>Find a tool</span><kbd>Ctrl K</kbd>
          </button>
          <span className={"backend-status status-" + backendStatus} role="status" aria-label={"Backend " + backendStatus}>{backendStatus}</span>
          <button className="icon-button theme-toggle" type="button" onClick={() => setTheme((value) => value === "dark" ? "light" : "dark")} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
            <span>{theme === "dark" ? "Light" : "Dark"}</span>
          </button>
          <button
            className="icon-button"
            onClick={async () => {
              await loadJobs();
              setMessage("Jobs refreshed");
            }}
            title="Refresh jobs"
          >
            <RefreshCw size={18} />
            <span>Refresh</span>
          </button>
          </div>
        </header>

        {commandSearchOpen && (
          <div className="command-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setCommandSearchOpen(false); }}>
            <section className="command-dialog" role="dialog" aria-modal="true" aria-labelledby="command-title">
              <div className="command-searchbox">
                <Search size={19} aria-hidden="true" />
                <label className="sr-only" id="command-title" htmlFor="command-search-input">Find a scientific tool</label>
                <input
                  id="command-search-input"
                  autoFocus
                  value={commandSearch}
                  onChange={(event) => { setCommandSearch(event.target.value); setCommandIndex(0); }}
                  onKeyDown={(event) => {
                    if (event.key === "ArrowDown") { event.preventDefault(); setCommandIndex((index) => Math.min(index + 1, Math.max(filteredCommandTargets.length - 1, 0))); }
                    if (event.key === "ArrowUp") { event.preventDefault(); setCommandIndex((index) => Math.max(index - 1, 0)); }
                    if (event.key === "Enter" && filteredCommandTargets[commandIndex]) {
                      event.preventDefault();
                      const target = filteredCommandTargets[commandIndex];
                      enterWorkspace(target.workspace.id, target.moduleId);
                      setCommandSearchOpen(false);
                    }
                  }}
                  placeholder="Search tools and environments"
                  aria-controls="command-results"
                  aria-activedescendant={filteredCommandTargets[commandIndex] ? "command-result-" + commandIndex : undefined}
                />
                <kbd>ESC</kbd>
              </div>
              <p className="command-caption">Available scientific routes</p>
              <div className="command-results" id="command-results" role="listbox" aria-label="Scientific tools">
                {filteredCommandTargets.map((target, index) => {
                  const Icon = target.Icon;
                  return <button type="button" role="option" aria-selected={index === commandIndex} id={"command-result-" + index} key={target.workspace.id + "-" + target.moduleId}
                    onMouseEnter={() => setCommandIndex(index)}
                    onClick={() => { enterWorkspace(target.workspace.id, target.moduleId); setCommandSearchOpen(false); }}>
                    <span className="command-result-icon"><Icon size={17} /></span>
                    <span className="command-result-copy"><strong>{target.label}</strong><small>{target.workspace.name}{target.module?.status ? " · " + target.module.status : ""}</small></span>
                    <span className="command-result-open">Open</span>
                  </button>;
                })}
                {!filteredCommandTargets.length && <p className="command-empty">No registered tool routes match that search.</p>}
              </div>
              <footer><span>Navigate to a registered route</span><span><kbd>↑</kbd><kbd>↓</kbd> select <kbd>↵</kbd> open</span></footer>
            </section>
          </div>
        )}
        {message && (
          <div className="toast" role="status">
            {message}
            <button onClick={() => setMessage("")}>Dismiss</button>
          </div>
        )}

        <React.Suspense fallback={<div className="module-loading" role="status">Loading scientific workspace…</div>}>
        {active === "workspace-home" && (
          <section className="science-card">
            <h2>{activeWorkspace.name}</h2><p>{workspacePresentation[activeWorkspace.id] || activeWorkspace.description}</p>
            <p className="science-limit">{activeWorkspace.module_count} registered tools · {activeWorkspace.available_module_count} with at least one available linked operation</p>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 }}>
              {activeWorkspace.modules.map((moduleId) => {
                const module = moduleById.get(moduleId);
                const navigation = navItems.find(([key]) => key === moduleId);
                const Icon = navigation?.[1] || Microscope;
                return <article className="science-card" key={moduleId}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}><Icon size={17}/><strong>{module?.name || navigation?.[2] || moduleId}</strong></div>
                  <small>{module?.status || "Capability status unavailable"} · {module?.capability_summary || "No capability details"}</small>
                  {navigation && <button className="secondary-button" onClick={() => navigateModule(moduleId)}>Open tool</button>}
                </article>;
              })}
            </div>
          </section>
        )}

        {active === "dashboard" && (
          <Dashboard jobs={jobs} selectedJob={selectedJob} health={systemHealth} onOpenWorkspace={navigateModule} />
        )}

        {active === "studio" && (
          <DesignStudioPanel
            jobs={jobs}
            health={systemHealth}
            setActive={setActive}
          />
        )}

        {active === "docking" && (
          <DockingWorkspace
            onCreated={handleJobCreated}
            onError={setMessage}
          />
        )}

        {active === "vaccine" && <VaccineDesignPanel onError={setMessage} />}
        {active === "viewer" && <ViewerPanel job={selectedJob} onError={setMessage} />}
        {active === "admet" && <AdmetPanel onError={setMessage} />}
        {active === "chemistry" && <ChemistryPanel onError={setMessage} />}
        {active === "screening" && <ScreeningWorkspace jobs={jobs} onError={setMessage} />}
        {active === "hits" && <DiscoveryCandidateWorkspace stage="hit" onError={setMessage} />}
        {active === "leads" && <DiscoveryCandidateWorkspace stage="lead" onError={setMessage} />}
        {active === "optimization" && <DiscoveryCandidateWorkspace stage="optimization" onError={setMessage} />}
        {active === "bioinformatics" && <BioinformaticsWorkspace onError={setMessage} />}
        {active === "design" && <MolecularDesignWorkspace onClose={() => navigateModule("workspace-home")} onError={setMessage} />}
        {active === "pockets" && <PocketWorkspace onError={setMessage} onJobsCreated={async (result) => { await loadJobs(); navigateModule("jobs"); setMessage(`Queued ${result.submitted_count} pocket-specific docking jobs`); }} />}
        {active === "validation" && <ScientificValidationWorkspace jobs={jobs} onError={setMessage} />}
        {active === "benchmarks" && user.platform_admin && <BenchmarkWorkspace onError={setMessage} />}
        {active === "infrastructure" && user.platform_admin && <InfrastructureWorkspace />}
        {active === "trajectory" && <TrajectoryWorkspace onError={setMessage} />}
        {active === "research" && <ResearchAssistantPanel jobs={jobs} onError={setMessage} />}
        {active === "rdplmi" && <RDPLMIPanel onError={setMessage} />}
        {active === "data" && <DataGatewayWorkspace onError={setMessage} />}
        {active === "qsar" && <QSARWorkspace onError={setMessage} />}
        {active === "jobs" && (
          <JobsPanel jobs={jobs} jobsError={jobsError} jobsLoading={jobsLoading} selectedJob={selectedJob} onSelect={setSelectedJob} onRefresh={loadJobs} onCancel={cancelJob} onRetry={retryJob} />
        )}
        {active === "billing" && <BillingPanel user={user} onError={setMessage} />}
        </React.Suspense>

      </main>
    </div>
  );
}

function ResearchAssistantPanel({ jobs, onError }) {
  const [provider, setProvider] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [session, setSession] = useState(null);
  const [messages, setMessages] = useState([]);
  const [feedbackDrafts, setFeedbackDrafts] = useState({});
  const [feedbackSavingFor, setFeedbackSavingFor] = useState("");
  const [aiRequests, setAIRequests] = useState([]);
  const [evidence, setEvidence] = useState([]);
  const [evidenceHistory, setEvidenceHistory] = useState({});
  const [expandedEvidenceId, setExpandedEvidenceId] = useState("");
  const [loadingEvidenceHistoryId, setLoadingEvidenceHistoryId] = useState("");
  const [hypotheses, setHypotheses] = useState([]);
  const [experimentPlans, setExperimentPlans] = useState([]);
  const [reports, setReports] = useState([]);
  const [selectedReportId, setSelectedReportId] = useState("");
  const [reportDraft, setReportDraft] = useState("");
  const [hypothesisTitle, setHypothesisTitle] = useState("");
  const [hypothesisStatement, setHypothesisStatement] = useState("");
  const [hypothesisRationale, setHypothesisRationale] = useState("");
  const [hypothesisEvidenceIds, setHypothesisEvidenceIds] = useState([]);
  const [planTitle, setPlanTitle] = useState("");
  const [planObjective, setPlanObjective] = useState("");
  const [planStepsText, setPlanStepsText] = useState("");
  const [planEvidenceIds, setPlanEvidenceIds] = useState([]);
  const [planSourceMessageId, setPlanSourceMessageId] = useState("");
  const [rdplmiRecords, setRdplmiRecords] = useState([]);
  const [compoundRecords, setCompoundRecords] = useState([]);
  const [vaccineProjects, setVaccineProjects] = useState([]);
  const [selectedRecordId, setSelectedRecordId] = useState("");
  const [selectedJobId, setSelectedJobId] = useState("");
  const [selectedCompoundIds, setSelectedCompoundIds] = useState([]);
  const [selectedVaccineProjectId, setSelectedVaccineProjectId] = useState("");
  const [phytochemicalQuery, setPhytochemicalQuery] = useState("");
  const [phytochemicalSearch, setPhytochemicalSearch] = useState(null);
  const [selectedPhytochemicalId, setSelectedPhytochemicalId] = useState("");
  const [searchingPhytochemicals, setSearchingPhytochemicals] = useState(false);
  const [question, setQuestion] = useState("");
  const questionRef = useRef(null);
  const [query, setQuery] = useState("");
  const [yearFrom, setYearFrom] = useState("");
  const [yearTo, setYearTo] = useState("");
  const [organism, setOrganism] = useState("");
  const [disease, setDisease] = useState("");
  const [compound, setCompound] = useState("");
  const [target, setTarget] = useState("");
  const [doi, setDoi] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [searching, setSearching] = useState(false);
  const [resolvingDOI, setResolvingDOI] = useState(false);
  const [refreshingEvidenceId, setRefreshingEvidenceId] = useState("");
  const [refreshStatus, setRefreshStatus] = useState("");
  const [rdplmiWorkflowStatus, setRDPLMIWorkflowStatus] = useState("");
  const [startingRDPLMIWorkflowId, setStartingRDPLMIWorkflowId] = useState("");
  const [savingWorkspaceRecord, setSavingWorkspaceRecord] = useState(false);
  const [transferKind, setTransferKind] = useState("docking_job");
  const [transferStage, setTransferStage] = useState("hit");
  const [transferResultId, setTransferResultId] = useState("");
  const [transferDestination, setTransferDestination] = useState(releaseRDPLMIEnabled ? "rdplmi" : "discovery");
  const [transferCandidates, setTransferCandidates] = useState([]);
  const [transferAnalyses, setTransferAnalyses] = useState([]);
  const [transferSaving, setTransferSaving] = useState(false);
  const [transferStatus, setTransferStatus] = useState("");
  const [error, setError] = useState("");
  const selectedReport = reports.find((row) => row.id === selectedReportId) || null;
  const yearFilterInvalid = Boolean(yearFrom) !== Boolean(yearTo)
    || Boolean(yearFrom && (!Number.isInteger(Number(yearFrom)) || Number(yearFrom) < 1800 || Number(yearFrom) > 2100))
    || Boolean(yearTo && (!Number.isInteger(Number(yearTo)) || Number(yearTo) < 1800 || Number(yearTo) > 2100))
    || Boolean(yearFrom && yearTo && Number(yearFrom) > Number(yearTo));
  const organismFilterInvalid = Boolean(organism.trim())
    && !/^[\p{L}\p{N}_][\p{L}\p{N}_ .,'()-]{0,119}$/u.test(organism.trim());
  const diseaseFilterInvalid = Boolean(disease.trim())
    && !/^[\p{L}\p{N}_][\p{L}\p{N}_ .,'()-]{0,119}$/u.test(disease.trim());
  const compoundFilterInvalid = Boolean(compound.trim())
    && !/^[\p{L}\p{N}_][\p{L}\p{N}_ .,'()-]{0,119}$/u.test(compound.trim());
  const targetFilterInvalid = Boolean(target.trim())
    && !/^[\p{L}\p{N}_][\p{L}\p{N}_ .,'()-]{0,119}$/u.test(target.trim());
  const queryFilterOverLimit = 4
    + (organism.trim() ? organism.trim().length + 17 : 0)
    + (disease.trim() ? disease.trim().length + 19 : 0)
    + (compound.trim() ? compound.trim().length + 23 : 0)
    + (target.trim() ? target.trim().length + 23 : 0)
    + (yearFrom && yearTo ? yearFrom.length + yearTo.length + 12 : 0) > 300;
  const literatureQueryMaxLength = Math.max(
    2,
    300 - 2
      - (organism.trim() ? organism.trim().length + 17 : 0)
      - (disease.trim() ? disease.trim().length + 19 : 0)
      - (compound.trim() ? compound.trim().length + 23 : 0)
      - (target.trim() ? target.trim().length + 23 : 0)
      - (yearFrom && yearTo ? yearFrom.length + yearTo.length + 12 : 0),
  );
  const selectedReportIsLatest = Boolean(selectedReport) && !reports.some(
    (row) => row.report_key === selectedReport.report_key && row.revision > selectedReport.revision,
  );

  const refreshSessions = useCallback(async () => {
    const rows = await listResearchSessions();
    if (rows.length) {
      setSessions(rows);
      setSession((current) => rows.find((row) => row.id === current?.id) || rows[0]);
      return;
    }
    const created = await createResearchSession();
    setSessions([created]);
    setSession(created);
  }, []);

  useEffect(() => {
    let active = true;
    async function initialize() {
      try {
        const [status] = await Promise.all([getResearchProviderStatus(), refreshSessions()]);
        if (active) setProvider(status);
        const records = releaseRDPLMIEnabled ? await listRDPLMIRecords().catch(() => []) : [];
        if (active) setRdplmiRecords(records);
        const compounds = await listCompoundRecords().catch(() => []);
        if (active) setCompoundRecords(compounds);
        const vaccines = await listVaccineProjects().catch(() => []);
        if (active) setVaccineProjects(vaccines);
      } catch (err) {
        if (active) setError(err.message);
      } finally {
        if (active) setLoading(false);
      }
    }
    initialize();
    return () => { active = false; };
  }, [refreshSessions]);

  useEffect(() => {
    if (!session) return undefined;
    let active = true;
    setMessages([]); setFeedbackDrafts({}); setAIRequests([]); setEvidence([]); setEvidenceHistory({}); setExpandedEvidenceId(""); setLoadingEvidenceHistoryId(""); setRefreshStatus(""); setHypotheses([]); setExperimentPlans([]); setReports([]); setSelectedReportId(""); setReportDraft(""); setHypothesisEvidenceIds([]); setSelectedCompoundIds([]); setPlanTitle(""); setPlanObjective(""); setPlanStepsText(""); setPlanEvidenceIds([]); setPlanSourceMessageId("");
    Promise.all([
      listResearchMessages(session.id), listResearchAIRequests(session.id), listResearchEvidence(session.id),
      listResearchHypotheses(session.id), listResearchExperimentPlans(session.id), listResearchReports(session.id),
    ])
      .then(([rows, requests, sources, savedHypotheses, savedPlans, savedReports]) => {
        if (active) {
          setMessages(rows); setFeedbackDrafts(Object.fromEntries(rows.filter((item) => item.role === "assistant").map((item) => [item.id, { rating: item.feedback_rating || "", comment: item.feedback_comment || "" }]))); setAIRequests(requests); setEvidence(sources); setHypotheses(savedHypotheses); setExperimentPlans(savedPlans); setReports(savedReports);
          setSelectedReportId(savedReports[0]?.id || "");
        }
      })
      .catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [session?.id]);

  useEffect(() => {
    const selected = reports.find((row) => row.id === selectedReportId);
    setReportDraft(selected?.content_markdown || "");
  }, [selectedReportId, reports]);

  useEffect(() => {
    let active = true;
    Promise.all([listDiscoveryCandidateReviews(transferStage), listCandidateAssayAnalyses(transferStage)])
      .then(([reviews, analyses]) => {
        if (!active) return;
        setTransferCandidates(Array.isArray(reviews) ? reviews : []);
        setTransferAnalyses(Array.isArray(analyses) ? analyses : []);
      })
      .catch(() => { if (active) { setTransferCandidates([]); setTransferAnalyses([]); } });
    return () => { active = false; };
  }, [transferStage]);

  useEffect(() => {
    setTransferResultId(""); setTransferStatus("");
    if (transferKind === "candidate_review" && transferStage === "optimization") {
      if (releaseRDPLMIEnabled) setTransferDestination("rdplmi");
      else setTransferStage("lead");
    }
  }, [transferKind, transferStage, transferDestination]);

  async function submitWorkspaceTransfer(event) {
    event.preventDefault();
    if (!session || !selectedTransferSource || !transferResultId) return;
    const sourceModule = transferKind === "docking_job" ? "docking" : ({ hit: "hits", lead: "leads", optimization: "optimization" }[transferStage]);
    const targetWorkspace = transferKind === "docking_job" || transferDestination === "rdplmi" ? transferDestination : "discovery";
    const targetModule = transferKind === "docking_job" ? (targetWorkspace === "rdplmi" ? "rdplmi" : "hits")
      : transferKind === "candidate_review" && targetWorkspace === "discovery"
        ? ({ hit: "leads", lead: "optimization" }[transferStage])
        : transferKind === "candidate_analysis" && targetWorkspace === "discovery"
          ? ({ hit: "hits", lead: "leads", optimization: "optimization" }[transferStage]) : "rdplmi";
    if (!targetModule) return;
    setTransferSaving(true); setTransferStatus("");
    try {
      const result = await createWorkspaceResultTransfer(session.id, {
        source_workspace: transferKind === "docking_job" ? "docking" : "discovery",
        source_module: sourceModule,
        result_type: transferKind,
        result_id: transferResultId,
        target_workspace: targetWorkspace,
        target_module: targetModule,
      });
      setTransferStatus(`${result.created ? "Reference handoff saved" : "This reference was already attached"}. ${result.metadata?.artifact_policy || "The canonical result remains at its source."}`);
      setEvidence(await listResearchEvidence(session.id));
    } catch (err) { setTransferStatus(err.message); }
    finally { setTransferSaving(false); }
  }

  async function changeConsent(event) {
    if (!session) return;
    const allowed = event.target.checked;
    try {
      const updated = await setResearchExternalConsent(session.id, allowed);
      setSession(updated);
      setSessions((rows) => rows.map((row) => row.id === updated.id ? updated : row));
      setError("");
    } catch (err) { setError(err.message); }
  }

  async function submitQuestion(event) {
    event.preventDefault();
    if (!session || !question.trim()) return;
    setSending(true);
    setError("");
    try {
      await askResearchAssistant(session.id, question.trim());
      setQuestion("");
      const [rows, requests, sources, sessionRows, status] = await Promise.all([
        listResearchMessages(session.id), listResearchAIRequests(session.id), listResearchEvidence(session.id),
        listResearchSessions(), getResearchProviderStatus(),
      ]);
      setMessages(rows); setAIRequests(requests); setEvidence(sources); setSessions(sessionRows); setProvider(status);
      setSession(sessionRows.find((row) => row.id === session.id) || session);
    } catch (err) {
      setError(err.message); onError(err.message);
      listResearchAIRequests(session.id).then(setAIRequests).catch(() => {});
    }
    finally { setSending(false); }
  }

  async function saveAnswerFeedback(event, messageId) {
    event.preventDefault();
    if (!session) return;
    const draft = feedbackDrafts[messageId] || {};
    if (!draft.rating) return;
    setFeedbackSavingFor(messageId); setError("");
    try {
      const updated = await updateResearchMessageFeedback(session.id, messageId, {
        rating: draft.rating, comment: draft.comment || "",
      });
      setMessages((rows) => rows.map((item) => item.id === messageId ? updated : item));
      setFeedbackDrafts((rows) => ({ ...rows, [messageId]: { rating: updated.feedback_rating, comment: updated.feedback_comment || "" } }));
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setFeedbackSavingFor(""); }
  }

  async function clearAnswerFeedback(messageId) {
    if (!session) return;
    setFeedbackSavingFor(messageId); setError("");
    try {
      await deleteResearchMessageFeedback(session.id, messageId);
      setMessages((rows) => rows.map((item) => item.id === messageId ? {
        ...item, feedback_rating: null, feedback_comment: null, feedback_updated_at: null,
      } : item));
      setFeedbackDrafts((rows) => ({ ...rows, [messageId]: { rating: "", comment: "" } }));
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setFeedbackSavingFor(""); }
  }

  async function submitSearch(event) {
    event.preventDefault();
    if (!session || !query.trim()) return;
    if (yearFilterInvalid) {
      setError("Enter both publication years and ensure the start year is not after the end year.");
      return;
    }
    if (organismFilterInvalid || diseaseFilterInvalid || compoundFilterInvalid || targetFilterInvalid || queryFilterOverLimit) {
      setError("Check the literature filters and ensure the complete PubMed query fits its 300-character limit.");
      return;
    }
    setSearching(true); setError("");
    try {
      const rows = await searchResearchLiterature(
        session.id, query.trim(), 10,
        yearFrom ? Number(yearFrom) : null,
        yearTo ? Number(yearTo) : null,
        organism.trim() || null,
        disease.trim() || null,
        compound.trim() || null,
        target.trim() || null,
      );
      setEvidence((current) => {
        const merged = new Map(current.map((item) => [item.id, item]));
        rows.forEach((item) => merged.set(item.id, item));
        return [...merged.values()];
      });
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setSearching(false); }
  }

  async function refreshLiteratureEvidence(item) {
    if (!session || !session.external_data_consent) return;
    setRefreshingEvidenceId(item.id); setRefreshStatus(""); setError("");
    try {
      const updated = await refreshResearchEvidence(session.id, item.id, item.source);
      setEvidence((rows) => rows.map((row) => row.id === updated.id ? updated : row));
      setEvidenceHistory((rows) => { const next = { ...rows }; delete next[item.id]; return next; });
      setExpandedEvidenceId("");
      setRefreshStatus(`Refreshed ${updated.source} record ${updated.source_identifier}; the previous retrieved snapshot was retained.`);
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setRefreshingEvidenceId(""); }
  }

  async function toggleEvidenceHistory(item) {
    if (expandedEvidenceId === item.id) {
      setExpandedEvidenceId("");
      return;
    }
    setExpandedEvidenceId(item.id);
    if (Object.prototype.hasOwnProperty.call(evidenceHistory, item.id) || !session) return;
    setLoadingEvidenceHistoryId(item.id); setError("");
    try {
      const versions = await listResearchEvidenceHistory(session.id, item.id);
      setEvidenceHistory((rows) => ({ ...rows, [item.id]: versions }));
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setLoadingEvidenceHistoryId(""); }
  }

  async function submitDOI(event) {
    event.preventDefault();
    if (!session || !doi.trim()) return;
    setResolvingDOI(true); setError("");
    try {
      const item = await resolveResearchDOI(session.id, doi.trim());
      setEvidence((current) => [...new Map([...current, item].map((row) => [row.id, row])).values()]);
      setDoi("");
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setResolvingDOI(false); }
  }

  async function submitHypothesis(event) {
    event.preventDefault();
    if (!session || !hypothesisTitle.trim() || !hypothesisStatement.trim()) return;
    setSavingWorkspaceRecord(true); setError("");
    try {
      const created = await createResearchHypothesis(session.id, {
        title: hypothesisTitle.trim(), statement: hypothesisStatement.trim(),
        rationale: hypothesisRationale.trim(), evidence_ids: hypothesisEvidenceIds,
      });
      setHypotheses((rows) => [created, ...rows]);
      setHypothesisTitle(""); setHypothesisStatement(""); setHypothesisRationale(""); setHypothesisEvidenceIds([]);
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setSavingWorkspaceRecord(false); }
  }

  async function decideHypothesis(hypothesisId, reviewStatus) {
    if (!session) return;
    try {
      const updated = await reviewResearchHypothesis(session.id, hypothesisId, reviewStatus);
      setHypotheses((rows) => rows.map((row) => row.id === updated.id ? updated : row));
    } catch (err) { setError(err.message); }
  }

  function draftExperimentPlanFromAnswer(message) {
    setPlanSourceMessageId(message.id);
    setPlanTitle(`${session?.title || "Research"} follow-up plan`.slice(0, 200));
    setPlanObjective(message.content.slice(0, 3000));
    setPlanStepsText("");
    setPlanEvidenceIds((message.evidence_ids || []).slice(0, 20));
    setError("Review and edit the proposed objective, add concrete steps, then save it as unapproved.");
  }

  async function submitExperimentPlan(event) {
    event.preventDefault();
    if (!session || !planTitle.trim() || !planObjective.trim()) return;
    const steps = planStepsText.split(/\r?\n/).map((step) => step.trim()).filter(Boolean);
    if (!steps.length || steps.length > 12) {
      setError("Add between 1 and 12 non-empty experiment steps, one per line.");
      return;
    }
    setSavingWorkspaceRecord(true); setError("");
    try {
      const created = await createResearchExperimentPlan(session.id, {
        title: planTitle.trim(), objective: planObjective.trim(), steps,
        evidence_ids: planEvidenceIds, source_message_id: planSourceMessageId || null,
      });
      setExperimentPlans((rows) => [created, ...rows]);
      setPlanTitle(""); setPlanObjective(""); setPlanStepsText(""); setPlanEvidenceIds([]); setPlanSourceMessageId("");
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setSavingWorkspaceRecord(false); }
  }

  async function decideExperimentPlan(planId, status) {
    if (!session) return;
    try {
      const updated = await reviewResearchExperimentPlan(session.id, planId, status);
      setExperimentPlans((rows) => rows.map((row) => row.id === updated.id ? updated : row));
    } catch (err) { setError(err.message); }
  }

  async function createReportSnapshot() {
    if (!session) return;
    setSavingWorkspaceRecord(true); setError("");
    try {
      const created = await createResearchReport(session.id, { title: `${session.title.slice(0, 190)} report` });
      const refreshed = await listResearchReports(session.id);
      setReports(refreshed); setSelectedReportId(created.id); setReportDraft(created.content_markdown);
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setSavingWorkspaceRecord(false); }
  }

  async function saveReportRevision(event) {
    event.preventDefault();
    if (!session || !selectedReportId || !reportDraft.trim()) return;
    const current = reports.find((row) => row.id === selectedReportId);
    if (!current) return;
    setSavingWorkspaceRecord(true); setError("");
    try {
      const created = await createResearchReportRevision(session.id, current.report_key, {
        title: current.title, content_markdown: reportDraft,
      });
      const refreshed = await listResearchReports(session.id);
      setReports(refreshed); setSelectedReportId(created.id);
    } catch (err) { setError(err.message); onError(err.message); }
    finally { setSavingWorkspaceRecord(false); }
  }

  async function toggleReportApproval(report) {
    if (!session || !report) return;
    setSavingWorkspaceRecord(true); setError("");
    try {
      await setResearchReportApproval(session.id, report.report_key, report.revision, report.status !== "approved");
      setReports(await listResearchReports(session.id));
    } catch (err) { setError(err.message); }
    finally { setSavingWorkspaceRecord(false); }
  }

  async function newSession() {
    try {
      const created = await createResearchSession();
      setSessions((rows) => [created, ...rows]); setSession(created);
      setMessages([]); setEvidence([]); setError("");
    } catch (err) { setError(err.message); }
  }

  async function attachRecord(kind) {
    if (!session) return;
    try {
      if (kind === "rdplmi" && selectedRecordId) await attachRDPLMIResearchRecord(session.id, selectedRecordId);
      if (kind === "docking" && selectedJobId) await attachDockingJobToResearch(session.id, selectedJobId);
      if (kind === "compound" && selectedCompoundIds.length) {
        for (const compoundId of selectedCompoundIds) await attachCompoundRecordToResearch(session.id, compoundId);
      }
      if (kind === "vaccine" && selectedVaccineProjectId) await attachVaccineProjectToResearch(session.id, selectedVaccineProjectId);
      if (kind === "phytochemical" && selectedPhytochemicalId) await attachPhytochemicalToResearch(session.id, selectedPhytochemicalId);
      setEvidence(await listResearchEvidence(session.id));
      setError("");
    } catch (err) { setError(err.message); }
  }

  async function searchResearchPhytochemicals(event) {
    event.preventDefault();
    const queryValue = phytochemicalQuery.trim();
    if (queryValue.length < 2) return;
    setSearchingPhytochemicals(true); setError("");
    try { setPhytochemicalSearch(await searchPhytochemicalCatalog({ q: queryValue, limit: 20 })); setSelectedPhytochemicalId(""); }
    catch (err) { setError(err.message || "Could not search the eligible phytochemical catalog."); }
    finally { setSearchingPhytochemicals(false); }
  }

  async function loadMoreResearchPhytochemicals() {
    if (!phytochemicalSearch?.has_more || searchingPhytochemicals) return;
    setSearchingPhytochemicals(true); setError("");
    try {
      const page = await searchPhytochemicalCatalog({ q: phytochemicalQuery.trim(), limit: 20, offset: phytochemicalSearch.next_offset });
      setPhytochemicalSearch((current) => current ? { ...page, items: [...current.items, ...page.items] } : page);
    } catch (err) { setError(err.message || "Could not load the next catalog page."); }
    finally { setSearchingPhytochemicals(false); }
  }

  async function startRDPLMIDiseaseFirstReview() {
    if (!session || !selectedRecordId) return;
    const record = rdplmiRecords.find((item) => item.id === selectedRecordId);
    if (!record) return;
    setStartingRDPLMIWorkflowId(record.id);
    setRDPLMIWorkflowStatus("");
    setError("");
    try {
      const result = await runRDPLMIDiseaseFirstWorkflow({
        session,
        record,
        attachRecord: attachRDPLMIResearchRecord,
        searchLiterature: searchResearchLiterature,
      });
      setEvidence((current) => [...new Map([...current, ...result.evidence].map((item) => [item.id, item])).values()]);
      const succeeded = result.outcomes.filter((item) => item.status === "succeeded").length;
      const failed = result.outcomes.filter((item) => item.status === "failed").length;
      const skipped = result.skippedFilters.length ? ` Unsafe ${result.skippedFilters.join(" and ")} filter(s) were skipped.` : "";
      setRDPLMIWorkflowStatus(
        `Attached the owner-provided disease record. PubMed evidence searches: ${succeeded}/${result.outcomes.length} succeeded; ${result.evidence.length - 1} unique PubMed record(s) added.${failed ? ` ${failed} search(es) failed.` : ""}${skipped} No AI call or docking job was started. A missing result does not show that an association is absent.`,
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setStartingRDPLMIWorkflowId("");
    }
  }

  async function removeSession() {
    if (!session || sessions.length < 2) return;
    try {
      await deleteResearchSession(session.id);
      const remaining = sessions.filter((row) => row.id !== session.id);
      setSessions(remaining); setSession(remaining[0]); setError("");
    } catch (err) { setError(err.message); }
  }

  const selectedPhytochemical = phytochemicalSearch?.items?.find((item) => item.id === selectedPhytochemicalId);
  const transferSourceRows = transferKind === "docking_job" ? jobs.filter((item) => item.status === "completed")
    : transferKind === "candidate_review" ? transferCandidates : transferAnalyses;
  const selectedTransferSource = transferSourceRows.find((item) => String(item.id) === transferResultId);
  const transferTargetModule = transferKind === "docking_job" ? "hits"
    : transferKind === "candidate_review" ? ({ hit: "leads", lead: "optimization", optimization: "rdplmi" }[transferStage])
      : ({ hit: "hits", lead: "leads", optimization: "optimization" }[transferStage]);
  const transferTargetWorkspace = transferDestination === "discovery" ? "discovery" : "rdplmi";

  if (loading) return <section className="surface"><p role="status">Loading research workspace...</p></section>;

  return (
    <section className="research-workspace">
      <div className="surface research-header">
        <div className="research-heading">
          <PanelTitle icon={Brain} title="Research workspace" />
          <span className="research-scope-note">Evidence-grounded assistance · No jobs are started by chat</span>
        </div>
        <div className={`research-provider ${provider?.available ? "is-available" : "is-offline"}`} role="status" aria-label="Research assistant provider status">
          <span className="research-provider-dot" aria-hidden="true" />
          <strong>{provider?.provider || "Provider unavailable"}</strong>
          <span>{provider?.model || provider?.message || "Offline evidence summaries are available."}</span>
          {provider && <span>Month {provider.monthly_requests_used} / {provider.monthly_request_limit}</span>}
        </div>
        <p className="research-caveat">Computational predictions are hypotheses. Docking scores are not measured binding, and ADMET flags are not validated toxicology.</p>
      </div>

      <div className="research-columns">
        <div className="surface research-chat">
          <div className="research-chat-log" aria-live="polite" aria-label="Research conversation">
            {messages.length === 0 && <div className="research-welcome">
              <span className="research-welcome-mark"><Brain size={22} aria-hidden="true" /></span>
              <h2>What are you researching?</h2>
              <p>Ask about your saved results or attached sources. Answers stay grounded in the evidence available to this conversation.</p>
              <div className="research-suggestions" aria-label="Research question suggestions">
                {[
                  "Summarize the attached evidence and note conflicting findings.",
                  "Compare study methods and limitations across these sources.",
                  "Which evidence gaps should I review before drafting a follow-up plan?",
                ].map((suggestion) => <button key={suggestion} className="research-suggestion" type="button" onClick={() => { setQuestion(suggestion); window.requestAnimationFrame(() => questionRef.current?.focus()); }}>{suggestion}</button>)}
              </div>
            </div>}
            {messages.map((item) => (
              <article key={item.id} className={`research-message ${item.role}`}>
                <strong>{item.role === "assistant" ? (item.provider === "offline" ? "Offline evidence summary" : "AI-generated interpretation") : "You"}</strong>
                <p>{item.content}</p>
                {item.role === "assistant" && item.evidence_ids?.length > 0 && (
                  <small>Sources: {item.evidence_ids.map((id) => evidence.find((source) => source.id === id)?.source_identifier || "source unavailable").join(", ")}</small>
                )}
                {item.role === "assistant" && <form className="research-answer-feedback" onSubmit={(event) => saveAnswerFeedback(event, item.id)}>
                  <label htmlFor={`answer-feedback-rating-${item.id}`}>Was this answer useful?</label>
                  <select
                    id={`answer-feedback-rating-${item.id}`}
                    value={feedbackDrafts[item.id]?.rating ?? item.feedback_rating ?? ""}
                    onChange={(event) => setFeedbackDrafts((rows) => ({ ...rows, [item.id]: { ...rows[item.id], rating: event.target.value } }))}
                  >
                    <option value="">Choose a rating</option>
                    <option value="helpful">Helpful</option>
                    <option value="unhelpful">Needs improvement</option>
                    <option value="unclear">Unclear</option>
                  </select>
                  <label htmlFor={`answer-feedback-comment-${item.id}`}>Optional private note</label>
                  <textarea
                    id={`answer-feedback-comment-${item.id}`}
                    value={feedbackDrafts[item.id]?.comment ?? item.feedback_comment ?? ""}
                    onChange={(event) => setFeedbackDrafts((rows) => ({ ...rows, [item.id]: { ...rows[item.id], comment: event.target.value } }))}
                    maxLength={1000} rows={2}
                  />
                  <small>Feedback is saved to this workspace and is not sent to an AI provider.</small>
                  <div className="button-row">
                    <button className="secondary-button" disabled={!feedbackDrafts[item.id]?.rating || feedbackSavingFor === item.id}>
                      {feedbackSavingFor === item.id ? "Saving..." : item.feedback_rating ? "Update feedback" : "Save feedback"}
                    </button>
                    {item.feedback_rating && <button className="secondary-button" type="button" disabled={feedbackSavingFor === item.id} onClick={() => clearAnswerFeedback(item.id)}>Remove feedback</button>}
                  </div>
                </form>}
                {item.role === "assistant" && item.provider !== "offline" && <button className="secondary-button" type="button" onClick={() => draftExperimentPlanFromAnswer(item)}>Draft reviewed plan from this answer</button>}
              </article>
            ))}
          </div>
          {error && <div className="research-error" role="alert">{error}</div>}
          <form className="research-question" onSubmit={submitQuestion}>
            <label htmlFor="research-question">Research question</label>
            <textarea ref={questionRef} id="research-question" value={question} onChange={(event) => setQuestion(event.target.value)} rows={3} maxLength={8000} placeholder="Ask a research question..." />
            <div className="button-row">
              <button className="primary-button" disabled={sending || !question.trim()}>{sending ? "Preparing..." : "Ask assistant"}</button>
            </div>
          </form>
          <details className="research-panel research-transfer-panel">
            <summary>Transfer a scientific result</summary>
            <div className="research-panel-body">
              <p>Save an owner-scoped reference in this research session. Source files are not copied, and the handoff does not complete the destination workflow.</p>
              <form className="research-search" onSubmit={submitWorkspaceTransfer}>
                <label htmlFor="transfer-kind">Result type</label>
                <select id="transfer-kind" value={transferKind} onChange={(event) => setTransferKind(event.target.value)}><option value="docking_job">Completed docking result</option><option value="candidate_review">Candidate review</option><option value="candidate_analysis">Assay analysis</option></select>
                {transferKind !== "docking_job" && <><label htmlFor="transfer-stage">Discovery stage</label><select id="transfer-stage" value={transferStage} onChange={(event) => setTransferStage(event.target.value)}><option value="hit">Hit</option><option value="lead">Lead</option>{(transferKind !== "candidate_review" || releaseRDPLMIEnabled) && <option value="optimization">Optimization</option>}</select></>}
                <label htmlFor="transfer-result">Owned source result</label>
                <select id="transfer-result" value={transferResultId} onChange={(event) => setTransferResultId(event.target.value)}><option value="">Select a result</option>{transferSourceRows.map((item) => <option key={item.id} value={item.id}>{transferKind === "docking_job" ? `${item.protein_name || "Protein"} / ${item.ligand_name || "Ligand"} · ${item.id}` : `${item.title || item.candidate_name || item.structure_name || item.id} · ${item.decision || item.evidence_class || item.stage}`}</option>)}</select>
                <label htmlFor="transfer-destination">Destination</label>
                <select id="transfer-destination" value={transferDestination} onChange={(event) => setTransferDestination(event.target.value)}>
                  {transferKind === "docking_job" && <option value="discovery">Drug Discovery · Hit Identification</option>}
                  {transferKind === "candidate_review" && transferStage === "hit" && <option value="discovery">Drug Discovery · Lead Identification (accepted reviews only)</option>}
                  {transferKind === "candidate_review" && transferStage === "lead" && <option value="discovery">Drug Discovery · Lead Optimization (accepted reviews only)</option>}
                  {transferKind === "candidate_analysis" && <option value="discovery">Drug Discovery · matching stage</option>}
                  {releaseRDPLMIEnabled && <option value="rdplmi">RDPLMI · Evidence review</option>}
                </select>
                {selectedTransferSource && <small>Source: {transferKind === "docking_job" ? "Molecular Docking / Docking" : `Drug Discovery / ${transferStage}`} · ${selectedTransferSource.id}. Destination: {transferTargetWorkspace}/${transferTargetModule}. The backend verifies ownership, status and compatibility.</small>}
                <button className="secondary-button" disabled={!session || !selectedTransferSource || !transferTargetModule || transferSaving}>{transferSaving ? "Saving reference..." : "Save reference handoff"}</button>
              </form>
              {transferStatus && <p role="status">{transferStatus}</p>}
              {!transferSourceRows.length && <small>No eligible owned source results are currently available for this selection.</small>}
            </div>
          </details>
          <details className="research-panel research-attach-menu">
            <summary><Plus size={16} aria-hidden="true" /> Add evidence or results</summary>
            <div className="research-panel-body">
          {releaseRDPLMIEnabled && <div className="research-search">
            <label htmlFor="research-rdplmi">Attach an owned RDPLMI record</label>
            <select id="research-rdplmi" value={selectedRecordId} onChange={(event) => setSelectedRecordId(event.target.value)}>
              <option value="">Select a research record</option>
              {rdplmiRecords.map((item) => <option key={item.id} value={item.id}>{item.rare_disease_name} ? {item.compound_name || item.source_title}</option>)}
            </select>
            <button className="secondary-button" type="button" disabled={!selectedRecordId} onClick={() => attachRecord("rdplmi")}>Attach record</button>
            <button className="secondary-button" type="button" disabled={!session?.external_data_consent || !selectedRecordId || Boolean(startingRDPLMIWorkflowId)} onClick={startRDPLMIDiseaseFirstReview}>
              {startingRDPLMIWorkflowId ? "Building disease-first evidence..." : "Start disease-first evidence review"}
            </button>
            <small>Starts from the saved RDPLMI disease/source record, then searches up to 10 PubMed records per broad disease, disease MeSH, target, and compound facet. PubMed indexing is incomplete; no results do not rule out an association. Your existing external-data consent is required. No model or docking job runs automatically.</small>
            {rdplmiWorkflowStatus && <small role="status">{rdplmiWorkflowStatus}</small>}
          </div>}
            <label htmlFor="research-docking">Attach an owned docking result</label>
            <select id="research-docking" value={selectedJobId} onChange={(event) => setSelectedJobId(event.target.value)}>
              <option value="">Select a docking job</option>
              {jobs.map((item) => <option key={item.id} value={item.id}>{item.protein_name} / {item.ligand_name} | {item.status}</option>)}
            </select>
            <button className="secondary-button" type="button" disabled={!selectedJobId} onClick={() => attachRecord("docking")}>Attach result</button>
            <label htmlFor="research-compound">Attach owned compounds with RDKit descriptors and heuristic ADMET</label>
            <select id="research-compound" multiple size={Math.min(6, Math.max(3, compoundRecords.length))} value={selectedCompoundIds} onChange={(event) => setSelectedCompoundIds(Array.from(event.target.selectedOptions, (option) => option.value))} aria-describedby="research-compound-help">
              {compoundRecords.map((item) => <option key={item.id} value={item.id}>{item.name} | {item.canonical_smiles?.slice(0, 45)}</option>)}
            </select>
            <small id="research-compound-help">Select one or more records, then ask the assistant to compare their saved properties. Multi-select with Ctrl or Command.</small>
            <button className="secondary-button" type="button" disabled={!selectedCompoundIds.length} onClick={() => attachRecord("compound")}>Attach selected compound analyses</button>
            <form className="research-search" onSubmit={searchResearchPhytochemicals}>
              <label htmlFor="research-phytochemical-query">Search eligible phytochemical records</label>
              <input id="research-phytochemical-query" value={phytochemicalQuery} maxLength={300} onChange={(event) => setPhytochemicalQuery(event.target.value)} placeholder="Compound name, formula, or identifier" />
              <button className="secondary-button" disabled={searchingPhytochemicals || phytochemicalQuery.trim().length < 2}>{searchingPhytochemicals ? "Searching catalog…" : "Search catalog"}</button>
            </form>
            {phytochemicalSearch?.items?.length > 0 && <><label htmlFor="research-phytochemical-record">Select an eligible source record</label><select id="research-phytochemical-record" value={selectedPhytochemicalId} onChange={(event) => setSelectedPhytochemicalId(event.target.value)}><option value="">Select a catalog record</option>{phytochemicalSearch.items.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.provider} {item.provider_record_id}</option>)}</select><button className="secondary-button" type="button" disabled={!selectedPhytochemicalId} onClick={() => attachRecord("phytochemical")}>Attach source-backed phytochemical</button><small>Only commercially reusable and redistributable source records appear. External AI sharing still requires this research session’s explicit consent. No botanical occurrence or bioactivity is inferred.</small></>}
            {selectedPhytochemical && <div className="record-card"><strong>{selectedPhytochemical.name}</strong><small>{selectedPhytochemical.provider} {selectedPhytochemical.provider_record_id} · {selectedPhytochemical.license_id}</small>
              {selectedPhytochemical.occurrences.slice(0, 5).map((item, index) => <small key={`research-occ-${index}`}>Source-reported occurrence: {item.botanical_name}{item.plant_part ? ` · ${item.plant_part}` : ""}{item.evidence_reference ? ` · ${item.evidence_reference}` : ""}</small>)}
              {selectedPhytochemical.activities.slice(0, 5).map((item, index) => <small key={`research-act-${index}`}>Source-reported activity: {item.activity_name}{item.dosage_or_observation ? ` · ${item.dosage_or_observation}` : ""}{item.evidence_reference ? ` · ${item.evidence_reference}` : ""} · verify citation</small>)}
              {(selectedPhytochemical.occurrences_truncated || selectedPhytochemical.activities_truncated) && <small>Additional source evidence is summarized when attached.</small>}
              <small>Source reports do not establish mechanism, safety, therapeutic efficacy, or clinical benefit.</small></div>}
            {phytochemicalSearch?.has_more && <button className="secondary-button" type="button" disabled={searchingPhytochemicals} onClick={loadMoreResearchPhytochemicals}>{searchingPhytochemicals ? "Loading catalog…" : "Load more catalog records"}</button>}
            <label htmlFor="research-vaccine-project">Attach an owned vaccine sequence analysis</label>
            <select id="research-vaccine-project" value={selectedVaccineProjectId} onChange={(event) => setSelectedVaccineProjectId(event.target.value)}>
              <option value="">Select an analyzed vaccine project</option>
              {vaccineProjects.map((item) => <option key={item.id} value={item.id}>{item.name} | {item.status}</option>)}
            </select>
            <button className="secondary-button" type="button" disabled={!vaccineProjects.some((item) => item.id === selectedVaccineProjectId && ["analyzed", "construct_ready"].includes(item.status))} onClick={() => attachRecord("vaccine")}>Attach analysis summary</button>
            <small>Only a bounded analysis summary is attached. Raw sequences and stored file paths are excluded; external AI sharing still requires this conversation's consent.</small>
            </div>
          </details>

        </div>
        <aside className="surface research-sources">
          <div className="research-toolbar">
            <label>History
              <select value={session?.id || ""} onChange={(event) => setSession(sessions.find((row) => row.id === event.target.value) || null)}>
                {sessions.map((row) => <option key={row.id} value={row.id}>{row.title}</option>)}
              </select>
            </label>
            <div className="button-row">
              <button className="secondary-button" type="button" onClick={newSession}>New chat</button>
              <button className="secondary-button" type="button" onClick={removeSession} disabled={sessions.length < 2}>Delete</button>
            </div>
          </div>
          {session && (
            <label className="consent-control">
              <input type="checkbox" checked={session.external_data_consent} onChange={changeConsent} />
              <span>I consent to sending this conversation's question/context to the configured AI provider, and PubMed search terms, selected PubMed record identifiers, disease/compound/target/organism filters, year filters, or DOIs to PubMed/Crossref. This session's attached evidence may also be sent to an external AI provider.</span>
            </label>
          )}
          <details className="research-panel literature-panel">
            <summary>Literature <span>PubMed, Crossref, filters</span></summary>
            <div className="research-panel-body">
          <form className="research-search" onSubmit={submitSearch}>
            <label htmlFor="literature-query">Search PubMed</label>
            <input id="literature-query" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Target, compound, disease..." maxLength={literatureQueryMaxLength} />
            <label htmlFor="literature-organism">Optional organism</label>
            <input id="literature-organism" value={organism} onChange={(event) => setOrganism(event.target.value)} placeholder="e.g. Homo sapiens" maxLength={120} />
            <label htmlFor="literature-disease">Optional disease (PubMed MeSH)</label>
            <input id="literature-disease" value={disease} onChange={(event) => setDisease(event.target.value)} placeholder="e.g. breast neoplasms" maxLength={120} />
            <label htmlFor="literature-compound">Optional compound (PubMed substance index)</label>
            <input id="literature-compound" value={compound} onChange={(event) => setCompound(event.target.value)} placeholder="e.g. gefitinib" maxLength={120} />
            <label htmlFor="literature-target">Optional target or gene (title/abstract)</label>
            <input id="literature-target" value={target} onChange={(event) => setTarget(event.target.value)} placeholder="e.g. EGFR" maxLength={120} />
            <fieldset className="research-year-filters" aria-describedby="literature-year-help">
              <legend>Optional publication year range</legend>
              <label htmlFor="literature-year-from">From year<input id="literature-year-from" type="number" min="1800" max="2100" step="1" inputMode="numeric" value={yearFrom} onChange={(event) => setYearFrom(event.target.value)} /></label>
              <label htmlFor="literature-year-to">To year<input id="literature-year-to" type="number" min="1800" max="2100" step="1" inputMode="numeric" value={yearTo} onChange={(event) => setYearTo(event.target.value)} /></label>
            </fieldset>
            <small id="literature-year-help">Enter both whole years (1800-2100) to filter PubMed. The date range is included in the saved query history.</small>
            <button className="secondary-button" disabled={!session?.external_data_consent || searching || query.trim().length < 2 || yearFilterInvalid || organismFilterInvalid || diseaseFilterInvalid || compoundFilterInvalid || targetFilterInvalid || queryFilterOverLimit}>
              {searching ? "Searching..." : "Search literature"}
            </button>
            {!session?.external_data_consent && <small>Enable the consent checkbox before sending a search to NCBI PubMed.</small>}
            {organismFilterInvalid && <small role="alert">Use a plain organism name (letters, numbers, spaces, periods, commas, apostrophes, parentheses or hyphens).</small>}
            {(diseaseFilterInvalid || compoundFilterInvalid || targetFilterInvalid) && <small role="alert">Disease, compound and target filters must be plain names (letters, numbers, spaces, periods, commas, apostrophes, parentheses or hyphens).</small>}
            {queryFilterOverLimit && <small role="alert">These filters leave fewer than two characters for the search query. Shorten one or more filters.</small>}
          </form>
          <form className="research-search" onSubmit={submitDOI}>
            <label htmlFor="literature-doi">Resolve a DOI with Crossref</label>
            <input id="literature-doi" value={doi} onChange={(event) => setDoi(event.target.value)} placeholder="10.1038/example" maxLength={300} />
            <button className="secondary-button" disabled={!session?.external_data_consent || resolvingDOI || doi.trim().length < 3}>
              {resolvingDOI ? "Resolving..." : "Add citation metadata"}
            </button>
            <small>Only citation metadata is stored; Crossref abstracts and full text are not ingested.</small>
          </form>
            </div>
          </details>
          <details className="research-panel evidence-drawer">
            <summary>Attached evidence <span>{evidence.length}</span></summary>
            <div className="research-panel-body">
          <div className="research-evidence-list">
            <h3>Evidence ({evidence.length})</h3>
            {evidence.length > 0 && <p className="muted-copy">Retrieval dates show when MoliDock fetched metadata; source updates are not monitored.</p>}
            {refreshStatus && <p className="muted-copy" role="status">{refreshStatus}</p>}
            {evidence.length === 0 && <p className="empty-state">No evidence attached yet.</p>}
            {evidence.map((item) => (
              <article key={item.id} className="evidence-card">
                {item.url ? <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a> : <strong>{item.title}</strong>}
                <small>{item.source} | {item.source_identifier}{item.year ? ` | ${item.year}` : ""}</small>
                {item.retrieved_at && <small><time dateTime={item.retrieved_at} title="MoliDock retrieval timestamp; source revision is not monitored">Retrieved {new Date(item.retrieved_at).toLocaleString()}</time></small>}
                {item.snippet && <p>{item.snippet}</p>}
                {["PubMed", "Crossref"].includes(item.source) && <div className="button-row">
                  <button className="secondary-button" type="button" disabled={!session?.external_data_consent || refreshingEvidenceId === item.id} onClick={() => refreshLiteratureEvidence(item)}>
                    {refreshingEvidenceId === item.id ? "Refreshing citation metadata..." : `Refresh ${item.source} metadata`}
                  </button>
                  <button className="secondary-button" type="button" disabled={loadingEvidenceHistoryId === item.id} onClick={() => toggleEvidenceHistory(item)} aria-expanded={expandedEvidenceId === item.id}>
                    {loadingEvidenceHistoryId === item.id ? "Loading retrieved versions..." : expandedEvidenceId === item.id ? "Hide retrieved versions" : "View retrieved versions"}
                  </button>
                </div>}
                {expandedEvidenceId === item.id && ["PubMed", "Crossref"].includes(item.source) && <div className="research-evidence-history" aria-label={`Prior retrieved versions for ${item.source_identifier}`}>
                  {evidenceHistory[item.id]?.length ? evidenceHistory[item.id].map((version, index) => (
                    <article key={`${item.id}-${version.retrieved_at}-${index}`}>
                      <strong>{version.title}</strong>
                      <small>Retrieved {new Date(version.retrieved_at).toLocaleString()}{version.year ? ` | ${version.year}` : "" } SHA-256 {version.content_sha256.slice(0, 12)}...</small>
                      {version.snippet && <p>{version.snippet}</p>}
                    </article>
                  )) : evidenceHistory[item.id] ? <p className="muted-copy">No earlier retrieved version is saved yet.</p> : null}
                </div>}
              </article>
            ))}
          </div>
            </div>
          </details>
          <details className="research-panel contextual-tools">
            <summary>Research tools <span>Hypotheses, experiment plans, request history</span></summary>
            <div className="research-panel-body">
          <div className="research-evidence-list" aria-label="AI request activity">
            <h3>AI request activity ({aiRequests.length})</h3>
            {aiRequests.map((request) => (
              <article className="evidence-card" key={request.id}>
                <strong>{request.provider} | {request.status.replaceAll("_", " ")}</strong>
                {request.model && <small>Model: {request.model}</small>}
                <small>{new Date(request.created_at).toLocaleString()}</small>
                {(request.input_tokens != null || request.output_tokens != null) && <small>Tokens: {request.input_tokens ?? "?"} in / {request.output_tokens ?? "?"} out</small>}
                {request.estimated_cost_usd != null && <small>Estimated provider cost: ${Number(request.estimated_cost_usd).toFixed(8)} USD (configured token rates)</small>}
                {request.error_code && <small>Outcome: {request.error_code.replaceAll("_", " ")}</small>}
              </article>
            ))}
            {aiRequests.length === 0 && <p className="empty-state">No assistant requests recorded.</p>}
          </div>
          <form className="research-search research-record-form" onSubmit={submitHypothesis}>
            <h3>Research hypothesis</h3>
            <label htmlFor="hypothesis-title">Title</label>
            <input id="hypothesis-title" value={hypothesisTitle} onChange={(event) => setHypothesisTitle(event.target.value)} maxLength={200} required />
            <label htmlFor="hypothesis-statement">Hypothesis statement</label>
            <textarea id="hypothesis-statement" value={hypothesisStatement} onChange={(event) => setHypothesisStatement(event.target.value)} rows={3} maxLength={8000} required />
            <label htmlFor="hypothesis-rationale">Rationale and limitations</label>
            <textarea id="hypothesis-rationale" value={hypothesisRationale} onChange={(event) => setHypothesisRationale(event.target.value)} rows={2} maxLength={8000} />
            {evidence.length > 0 && <fieldset className="research-evidence-picker">
              <legend>Link supporting records</legend>
              {evidence.slice(0, 20).map((item) => (
                <label key={item.id}>
                  <input type="checkbox" checked={hypothesisEvidenceIds.includes(item.id)} onChange={(event) => setHypothesisEvidenceIds((ids) => event.target.checked ? [...ids, item.id] : ids.filter((id) => id !== item.id))} />
                  <span>{item.source_identifier} | {item.title}</span>
                </label>
              ))}
            </fieldset>}
            <button className="secondary-button" disabled={savingWorkspaceRecord || !hypothesisTitle.trim() || !hypothesisStatement.trim()}>
              {savingWorkspaceRecord ? "Saving..." : "Save hypothesis"}
            </button>
            <small>Saved as unreviewed. Follow-up status records your workflow decision, not scientific validation.</small>
          </form>
          <div className="research-evidence-list">
            <h3>Hypotheses ({hypotheses.length})</h3>
            {hypotheses.map((item) => (
              <article className="evidence-card" key={item.id}>
                <strong>{item.title}</strong>
                <small>{item.review_status.replaceAll("_", " ")}</small>
                <p>{item.statement}</p>
                {item.rationale && <small>{item.rationale}</small>}
                {item.evidence_ids.length > 0 && <small>Evidence IDs: {item.evidence_ids.map((id) => evidence.find((source) => source.id === id)?.source_identifier || "unavailable").join(", ")}</small>}
                <div className="button-row">
                  <button className="secondary-button" type="button" onClick={() => decideHypothesis(item.id, "accepted_for_followup")} disabled={item.review_status === "accepted_for_followup"}>Mark for follow-up</button>
                  <button className="secondary-button" type="button" onClick={() => decideHypothesis(item.id, "declined")} disabled={item.review_status === "declined"}>Decline</button>
                </div>
              </article>
            ))}
            {hypotheses.length === 0 && <p className="empty-state">No hypotheses recorded.</p>}
          </div>
          <form className="research-search research-record-form" onSubmit={submitExperimentPlan}>
            <h3>Human-reviewed experiment plan</h3>
            {planSourceMessageId && <small>Draft linked to assistant response {planSourceMessageId.slice(0, 8)}. Review its content and evidence before saving.</small>}
            <label htmlFor="experiment-plan-title">Plan title</label>
            <input id="experiment-plan-title" value={planTitle} onChange={(event) => setPlanTitle(event.target.value)} maxLength={200} required />
            <label htmlFor="experiment-plan-objective">Objective and rationale</label>
            <textarea id="experiment-plan-objective" value={planObjective} onChange={(event) => setPlanObjective(event.target.value)} rows={4} maxLength={3000} required />
            <label htmlFor="experiment-plan-steps">Proposed steps (one per line)</label>
            <textarea id="experiment-plan-steps" value={planStepsText} onChange={(event) => setPlanStepsText(event.target.value)} rows={5} maxLength={12000} placeholder={'Review target and assay choice\nDefine controls and replicates\nRecord acceptance criteria'} required />
            {planEvidenceIds.length > 0 && <fieldset className="research-evidence-picker">
              <legend>Source evidence linked to this proposal</legend>
              {planEvidenceIds.map((id) => {
                const source = evidence.find((item) => item.id === id);
                return <label key={id}><input type="checkbox" checked={planEvidenceIds.includes(id)} onChange={(event) => setPlanEvidenceIds((ids) => event.target.checked ? [...ids, id] : ids.filter((value) => value !== id))} /><span>{source?.source_identifier || "Source unavailable"} | {source?.title || id}</span></label>;
              })}
            </fieldset>}
            <button className="secondary-button" disabled={savingWorkspaceRecord || !planTitle.trim() || !planObjective.trim() || !planStepsText.trim()}>
              {savingWorkspaceRecord ? "Saving..." : "Save proposed plan"}
            </button>
            <small>Saved as proposed and unapproved. Review status does not launch a job or establish scientific validity.</small>
          </form>
          <div className="research-evidence-list" aria-label="Human-reviewed experiment plans">
            <h3>Experiment plans ({experimentPlans.length})</h3>
            {experimentPlans.map((plan) => (
              <article className="evidence-card" key={plan.id}>
                <strong>{plan.title}</strong>
                <small>{plan.status.replaceAll("_", " ")}{plan.reviewed_at ? ` | reviewed ${new Date(plan.reviewed_at).toLocaleString()}` : " | awaiting review"}</small>
                <p>{plan.objective}</p>
                <ol>{plan.steps_json.map((step, index) => <li key={`${plan.id}-${index}`}>{step}</li>)}</ol>
                {plan.evidence_ids.length > 0 && <small>Evidence: {plan.evidence_ids.map((id) => evidence.find((source) => source.id === id)?.source_identifier || "unavailable").join(", ")}</small>}
                {plan.source_message_id && <small>Assistant source message: {plan.source_message_id.slice(0, 8)}</small>}
                <div className="button-row">
                  {plan.status !== "completed" && <button className="secondary-button" type="button" onClick={() => decideExperimentPlan(plan.id, "approved")}>Approve plan</button>}
                  {plan.status !== "completed" && plan.status !== "declined" && <button className="secondary-button" type="button" onClick={() => decideExperimentPlan(plan.id, "declined")}>Decline plan</button>}
                  {plan.status === "approved" && <button className="secondary-button" type="button" onClick={() => decideExperimentPlan(plan.id, "completed")}>Mark completed</button>}
                </div>
              </article>
            ))}
            {experimentPlans.length === 0 && <p className="empty-state">No proposed experiment plans. Draft one from an assistant interpretation or start with your own objective.</p>}
          </div>
          <details className="research-panel research-report-panel">
            <summary>Reports and exports <span>{reports.length} saved</span></summary>
            <div className="research-panel-body">
          <section className="research-report-editor" aria-labelledby="research-report-heading">
            <div className="research-report-toolbar">
              <div>
                <h3 id="research-report-heading">Research reports</h3>
                <p className="muted-copy">Snapshots are deterministic. Edits create new immutable revisions; approval is a user workflow marker.</p>
              </div>
              <button className="secondary-button" type="button" onClick={createReportSnapshot} disabled={savingWorkspaceRecord || !session}>
                Create report snapshot
              </button>
            </div>
            {reports.length > 0 && <label htmlFor="research-report-revision">Report revision
              <select id="research-report-revision" value={selectedReportId} onChange={(event) => setSelectedReportId(event.target.value)}>
                {reports.map((row) => <option key={row.id} value={row.id}>{row.title} | v{row.revision} | {row.status}</option>)}
              </select>
            </label>}
            {selectedReport && <form className="research-report-form" onSubmit={saveReportRevision}>
              <div className="research-report-meta">
                <span>Selected revision v{selectedReport.revision} | {selectedReport.status}</span>
                {selectedReport.approved_at && <small>Marked approved {new Date(selectedReport.approved_at).toLocaleString()}</small>}
              </div>
              <label htmlFor="research-report-content">Editable Markdown</label>
              <textarea id="research-report-content" value={reportDraft} onChange={(event) => setReportDraft(event.target.value)} rows={12} maxLength={30000} />
              <div className="button-row">
                <button className="secondary-button" disabled={savingWorkspaceRecord || !reportDraft.trim()}>Save as new revision</button>
                <button className="secondary-button" type="button" onClick={() => toggleReportApproval(selectedReport)} disabled={savingWorkspaceRecord || (!selectedReportIsLatest && selectedReport.status !== "approved")}>
                  {selectedReport.status === "approved" ? "Revoke approval" : "Approve latest revision"}
                </button>
                <button className="secondary-button" type="button" onClick={() => downloadFile(`/research/sessions/${encodeURIComponent(session.id)}/reports/${encodeURIComponent(selectedReport.report_key)}/revisions/${selectedReport.revision}/export`, `report-${selectedReport.id}-v${selectedReport.revision}.md`)}>
                  Export selected report
                </button>
                <button className="secondary-button" type="button" onClick={() => downloadFile(`/research/sessions/${encodeURIComponent(session.id)}/reports/${encodeURIComponent(selectedReport.report_key)}/revisions/${selectedReport.revision}/export.docx`, `report-${selectedReport.id}-v${selectedReport.revision}.docx`)}>
                  Export DOCX
                </button>
                <button className="secondary-button" type="button" onClick={() => printResearchReport(selectedReport, setError)}>
                  Print / Save as PDF
                </button>
              </div>
              <small>Approval records that you reviewed this report; it does not imply external scientific or regulatory review.</small>
            </form>}
            {reports.length === 0 && <p className="empty-state">Create a snapshot to start a versioned report.</p>}
            {session && <button className="secondary-button" type="button" onClick={() => downloadFile(`/research/sessions/${encodeURIComponent(session.id)}/export`, `research-${session.id}.md`)}>Export full conversation Markdown</button>}
          </section>
            </div>
          </details>
            </div>
          </details>
        </aside>


      </div>
    </section>
  );
}

function AuthScreen({ onAuth }) {
  const [mode, setMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [passwordVisible, setPasswordVisible] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    setLoading(true);

    try {
      if (mode === "register") {
        await register({ email, password, full_name: fullName });
      }

      await login(email, password);
      onAuth(await me());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="auth-screen">
      <section className="auth-panel" aria-labelledby="auth-heading">
        <div className="auth-brand">
          <span className="auth-brand-mark" aria-hidden="true"><ShieldCheck size={22} /></span>
          <div><strong>MoliDock Pro</strong><span>ANTIQUARKZ CATENATIONS</span></div>
        </div>
        <div className="auth-intro">
          <p className="eyebrow">Scientific research workspace</p>
          <h1 id="auth-heading">{mode === "login" ? "Continue your research." : "Create your research account."}</h1>
          <p>One account for molecular, biological and integrated research environments.</p>
        </div>
        <form className="auth-form" onSubmit={submit}>
          {mode === "register" && (
            <label htmlFor="auth-full-name">Full name
              <input id="auth-full-name" value={fullName} onChange={(event) => setFullName(event.target.value)} autoComplete="name" required />
            </label>
          )}
          <label htmlFor="auth-email">Email address
            <input id="auth-email" value={email} onChange={(event) => setEmail(event.target.value)} type="email" autoComplete="email" required />
          </label>
          <label htmlFor="auth-password">Password
            <span className="password-field">
              <input id="auth-password" value={password} onChange={(event) => setPassword(event.target.value)} type={passwordVisible ? "text" : "password"} autoComplete={mode === "login" ? "current-password" : "new-password"} required />
              <button className="password-visibility" type="button" onClick={() => setPasswordVisible((value) => !value)} aria-label={passwordVisible ? "Hide password" : "Show password"} aria-pressed={passwordVisible}>
                <Eye size={16} /><span>{passwordVisible ? "Hide" : "Show"}</span>
              </button>
            </span>
          </label>
          {error && <div className="error-line" role="alert" aria-live="assertive">{error}</div>}
          <button className="primary-button auth-submit" type="submit" disabled={loading}>
            {mode === "login" ? <ShieldCheck size={17} /> : <UserPlus size={17} />}
            <span>{loading ? "Working…" : mode === "login" ? "Sign in" : "Create account"}</span>
          </button>
        </form>
        <div className="auth-switch">
          <span>{mode === "login" ? "New to MoliDock Pro?" : "Already have an account?"}</span>
          <button className="link-button" type="button" onClick={() => { setError(""); setMode(mode === "login" ? "register" : "login"); }}>
            {mode === "login" ? "Create an account" : "Sign in instead"}
          </button>
        </div>
      </section>
    </main>
  );
}

function DockingWorkspace({ onCreated, onError }) {
  return (
    <section className="panel-grid">
      <AutoDockPanel onCreated={(job) => onCreated(job, "Auto-docking job queued")} onError={onError} />
      <DockingPanel onCreated={onCreated} onError={onError} />
    </section>
  );
}

function Dashboard({ jobs = [], selectedJob, health: systemHealth, onOpenWorkspace }) {
  const [researchRecords, setResearchRecords] = useState({
    rdplmiProjects: null,
    screeningCampaigns: null,
    compounds: null,
    vaccineProjects: null,
    researchSessions: null,
  });
  const [recordsLoading, setRecordsLoading] = useState(true);
  const [sourceErrors, setSourceErrors] = useState(0);

  const loadResearchRecords = useCallback(async () => {
    setRecordsLoading(true);
    const requests = [
      ...(releaseRDPLMIEnabled ? [["rdplmiProjects", listRDPLMIProjects]] : []),
      ["screeningCampaigns", listScreeningCampaigns],
      ["compounds", listCompoundRecords],
      ["vaccineProjects", listVaccineProjects],
      ["researchSessions", listResearchSessions],
    ];
    const results = await Promise.allSettled(requests.map(([, load]) => load()));
    const values = Object.fromEntries(results.map((result, index) => [
      requests[index][0],
      result.status === "fulfilled" && Array.isArray(result.value) ? result.value : null,
    ]));
    if (!releaseRDPLMIEnabled) values.rdplmiProjects = null;
    setResearchRecords(values);
    setSourceErrors(results.filter((result) => result.status === "rejected" || !Array.isArray(result.value)).length);
    setRecordsLoading(false);
  }, []);

  useEffect(() => { loadResearchRecords(); }, [loadResearchRecords]);

  const summary = summarizeDashboard({ jobs, ...researchRecords });
  const activity = buildDashboardActivity({ jobs, ...researchRecords });
  const bestDockingScore = jobs
    .map((job) => job.best_affinity_kcal_mol)
    .filter((value) => typeof value === "number" && Number.isFinite(value))
    .sort((left, right) => left - right)[0];

  return (
    <section className="dashboard-layout">
      <header className="dashboard-heading">
        <div>
          <p className="eyebrow">Owner-scoped research overview</p>
          <h2>Research operations</h2>
          <p>Persisted activity and local scientific job status across your workspaces.</p>
        </div>
        <button className="secondary-button" type="button" onClick={loadResearchRecords} disabled={recordsLoading}>
          {recordsLoading ? "Refreshing…" : "Refresh research data"}
        </button>
      </header>

      <div className="dashboard-metrics" aria-label="Research summary">
        <Metric label="Docking jobs" value={summary.jobs.total} />
        <Metric label="Active jobs" value={summary.jobs.active} />
        <Metric label="Completed jobs" value={summary.jobs.completed} />
        <Metric label="Failed jobs" value={summary.jobs.failed} />
        {releaseRDPLMIEnabled && <Metric label="RDPLMI projects loaded" value={summary.research.rdplmiProjects ?? (recordsLoading ? "Loading" : "Unavailable")} />}
        <Metric label="Screening campaigns loaded" value={summary.research.screeningCampaigns ?? (recordsLoading ? "Loading" : "Unavailable")} />
        <Metric label="Saved compounds loaded" value={summary.research.compounds ?? (recordsLoading ? "Loading" : "Unavailable")} />
        <Metric label="Vaccine projects loaded" value={summary.research.vaccineProjects ?? (recordsLoading ? "Loading" : "Unavailable")} />
        <Metric label="Research conversations loaded" value={summary.research.researchSessions ?? (recordsLoading ? "Loading" : "Unavailable")} />
        {bestDockingScore !== undefined && <Metric label="Best docking score" value={`${bestDockingScore} kcal/mol`} />}
      </div>

      <p className="dashboard-data-note">
        Counts reflect records returned by the owner-scoped list endpoints, which are bounded to recent records; they are not unbounded account totals.
        {sourceErrors > 0 ? ` ${sourceErrors} data source${sourceErrors === 1 ? " is" : "s are"} unavailable.` : ""}
      </p>

      <div className="dashboard-content-grid">
        <section className="surface dashboard-activity">
          <PanelTitle icon={Activity} title="Recent research activity" />
          {activity.length ? (
            <ul className="dashboard-activity-list">
              {activity.map((item) => (
                <li className="dashboard-activity-item" key={`${item.kind}-${item.id}`}>
                  <div className="dashboard-activity-main">
                    <span className="dashboard-activity-kind">{item.kind}</span>
                    <strong>{item.title}</strong>
                    <small>{formatDashboardDate(item.timestamp)}</small>
                  </div>
                  <div className="dashboard-activity-actions">
                    <span className={`dashboard-status status-${item.status.replace(/[^a-z0-9_-]/gi, "-").toLowerCase()}`}>{item.status.replaceAll("_", " ")}</span>
                    <button className="dashboard-open-button" type="button" onClick={() => onOpenWorkspace(item.workspace)} aria-label={`Open ${item.kind} workspace`}>
                      Open
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          ) : recordsLoading ? (
            <EmptyState text="Loading persisted research activity…" />
          ) : sourceErrors > 0 ? (
            <EmptyState text="Research activity could not be loaded from the available data sources." />
          ) : (
            <EmptyState text="No persisted research activity yet" />
          )}
        </section>

        <div className="dashboard-side-stack">
          <section className="surface">
            <PanelTitle icon={Database} title="Selected job" />
            {selectedJob ? <JobSummary job={selectedJob} /> : <EmptyState text="No docking job selected" />}
          </section>
          <section className="surface">
            <PanelTitle icon={ShieldCheck} title="Docking capability" />
            <DockingReadiness health={systemHealth} />
          </section>
        </div>
      </div>
    </section>
  );
}

function formatDashboardDate(value) {
  if (!value) return "Date unavailable";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleString();
}

function DesignStudioPanel({ jobs, health: systemHealth, setActive }) {
  const completed = jobs.filter((job) => job.status === "completed").length;
  const activeJobs = jobs.filter((job) => ["queued", "running"].includes(job.status)).length;

  return (
    <section className="studio-layout">
      <section className="surface full-width">
        <div className="studio-heading">
          <div>
            <PanelTitle icon={Workflow} title="Integrated design studio" />
            <p className="eyebrow">Everything currently available in this integrated platform.</p>
          </div>
        </div>
      </section>

      <section className="surface full-width">
        <PanelTitle icon={ListChecks} title="Available modules" />
        <div className="capability-grid">
          {platformCapabilities.map(([Icon, title, detail, route]) => (
            <div className="capability-card" key={title}>
              <Icon size={22} />
              <div>
                <strong>{title}</strong>
                <p>{detail}</p>
              </div>
              <button className="icon-button" type="button" onClick={() => setActive(route)}>
                <span>Open</span>
              </button>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <PanelTitle icon={Pill} title="Drug discovery flow" />
        <p className="muted-copy">{workflowDefinitions.drug.summary}</p>
        <WorkflowStageList stages={workflowDefinitions.drug.stages} />
        <div className="studio-metrics">
          <Metric label="Total jobs" value={jobs.length} />
          <Metric label="Active jobs" value={activeJobs} />
          <Metric label="Completed jobs" value={completed} />
        </div>
      </section>

      <section className="surface">
        <PanelTitle icon={Syringe} title="Vaccine design flow" />
        <p className="muted-copy">{workflowDefinitions.vaccine.summary}</p>
        <WorkflowStageList stages={workflowDefinitions.vaccine.stages} />
      </section>

      <section className="surface full-width">
        <PanelTitle icon={ShieldCheck} title="Docking capability" />
        <DockingReadiness health={systemHealth} />
      </section>
    </section>
  );
}

function VaccineDesignPanel({ onError }) {
  return (
    <section className="studio-layout">
      <section className="surface workflow-main">
        <PanelTitle icon={Syringe} title="Vaccine designing workflow" />
        <p className="muted-copy">{workflowDefinitions.vaccine.summary}</p>
        <WorkflowStageList stages={workflowDefinitions.vaccine.stages} />
      </section>

      <section className="surface">
        <PanelTitle icon={ListChecks} title="Vaccine gates" />
        <WorkflowStageList stages={vaccineDesignGates} />
      </section>

      <VaccineConstructPanel onError={onError} />
      <AlignedAntigenConservationPanel onError={onError} />
    </section>
  );
}

function AlignedAntigenConservationPanel({ onError }) {
  const [alignedFasta, setAlignedFasta] = useState("");
  const [result, setResult] = useState(null);
  const [running, setRunning] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setRunning(true);
    try {
      setResult(await analyzeVaccineConservation(alignedFasta));
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <section className="surface full-width">
      <PanelTitle icon={Dna} title="Aligned antigen conservation" />
      <p className="muted-copy">Summarize residue conservation in an alignment you provide. This operation does not align sequences or predict epitope binding, antigenicity, immunogenicity, efficacy, or safety.</p>
      <form className="docking-form" onSubmit={submit}>
        <label className="wide-field">
          Pre-aligned protein FASTA
          <textarea aria-label="Pre-aligned protein FASTA" value={alignedFasta} onChange={(event) => setAlignedFasta(event.target.value)} rows={7} maxLength={1048576} placeholder={">reference\nMKWVTFISLL...\n>variant_1\nMKWITFISLL..."} />
        </label>
        <button className="primary-button" type="submit" disabled={running || !alignedFasta.trim()}>
          <Dna size={18} /><span>{running ? "Analyzing alignment" : "Analyze conservation"}</span>
        </button>
      </form>
      {result && (
        <div className="construct-output" aria-live="polite">
          <div className="summary-grid">
            <Metric label="Sequences" value={result.sequence_count} />
            <Metric label="Alignment columns" value={result.alignment_length} />
            <Metric label="Mean conservation" value={`${(result.mean_column_conservation_fraction * 100).toFixed(1)}%`} />
            <Metric label="Variable positions" value={result.variable_alignment_positions.length} />
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead><tr><th scope="col">Position</th><th scope="col">Consensus</th><th scope="col">Residues</th><th scope="col">Gaps</th><th scope="col">Conservation</th><th scope="col">Entropy (bits)</th></tr></thead>
              <tbody>{result.columns.map((column) => (
                <tr key={column.alignment_position}>
                  <td>{column.alignment_position}</td><td>{column.consensus_residue || (column.consensus_tie ? "Tie" : "—")}</td>
                  <td>{Object.entries(column.residue_counts).map(([residue, count]) => `${residue}:${count}`).join(" ")}</td>
                  <td>{column.gap_count} ({(column.gap_fraction * 100).toFixed(1)}%)</td>
                  <td>{(column.conservation_fraction * 100).toFixed(1)}%</td><td>{column.shannon_entropy_bits.toFixed(3)}</td>
                </tr>
                ))}</tbody>
            </table>
          </div>
          <details><summary>Method and limitations</summary><p>{result.method.operation}. {result.method.input_requirement} {result.method.limitations}</p><p>Input SHA-256: <code>{result.input_sha256}</code></p></details>
        </div>
      )}
    </section>
  );
}

function WorkflowStageList({ stages }) {
  return (
    <div className="workflow-stage-list">
      {stages.map(([title, detail], index) => (
        <div className="workflow-stage" key={title}>
          <span className="stage-index">{index + 1}</span>
          <div>
            <strong>{title}</strong>
            <p>{detail}</p>
          </div>
        </div>
      ))}
    </div>
  );
}

function ToolMatrix({ tools, health }) {
  return (
    <div className="tool-matrix">
      {tools.map(([name, status]) => (
        <div className="tool-row" key={name}>
          <span>{name}</span>
          <StatusBadge status={resolveToolStatus(name, status, health)} />
        </div>
      ))}
    </div>
  );
}

function resolveToolStatus(name, status, health) {
  const binaries = health?.binaries || {};
  if (status !== "configured") return status;
  if (name.includes("AutoDock Vina")) {
    const vina = health?.engine_capabilities?.autodock_vina;
    if (vina?.execution_verified) return "ready";
    return vina?.version_verified || binaries.vina ? "available" : "missing";
  }
  if (name.includes("Open Babel")) return binaries.obabel ? "ready" : "missing";
  return "ready";
}

function VaccineConstructPanel({ onError }) {
  const [projectName, setProjectName] = useState("Candidate vaccine");
  const [constructType, setConstructType] = useState("multi-epitope");
  const [fasta, setFasta] = useState("");
  const [sourceAccession, setSourceAccession] = useState("");
  const [plan, setPlan] = useState(null);
  const [running, setRunning] = useState(false);
  const [externalSequenceConsent, setExternalSequenceConsent] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setRunning(true);
    try {
      setPlan(await runVaccinePlan({ projectName, constructType, fasta }));
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <section className="surface full-width">
      <PanelTitle icon={Dna} title="Vaccine construct planner" />

      <VaccineAntigenSourcePanel
        onSelect={(record) => {
          setExternalSequenceConsent(false);
          setFasta(record.fasta);
          setSourceAccession(record.accession);
          setProjectName(record.title || record.accession || "Candidate vaccine");
        }}
        onError={onError}
      />

      <form className="docking-form" onSubmit={submit}>
        <div className="form-grid">
          <label>
            Project name
            <input value={projectName} onChange={(event) => setProjectName(event.target.value)} />
          </label>
          <label>
            Construct focus
            <select value={constructType} onChange={(event) => setConstructType(event.target.value)}>
              <option value="multi-epitope">Multi-epitope vaccine</option>
              <option value="mhc-i">MHC I cytotoxic T-cell screen</option>
              <option value="mhc-ii">MHC II helper T-cell screen</option>
              <option value="b-cell">Linear B-cell screen</option>
            </select>
          </label>
        </div>

        <label className="wide-field">
          Antigen FASTA sequence
          <textarea
            value={fasta}
            onChange={(event) => {
              setExternalSequenceConsent(false);
              setFasta(event.target.value);
            }}
            rows={6}
            placeholder=">antigen&#10;MNNQRK..."
          />
        </label>

        <button className="primary-button" type="submit" disabled={running || !fasta.trim()}>
          <Microscope size={18} />
          <span>{running ? "Building" : "Build plan"}</span>
        </button>
      </form>

      {plan && (
        <div className="construct-output">
          <div className="summary-grid">
            <Metric label="Project" value={plan.projectName} />
            <Metric label="Sequence length" value={`${plan.length} aa`} />
            <Metric label="Focus" value={labelFor(plan.constructType)} />
            <Metric label="Required gates" value={plan.requiredGates.length} />
          </div>

          <div className="workflow-stage-list compact">
            <div className="workflow-stage">
              <span className="stage-index">
                <Target size={15} />
              </span>
              <div>
                <strong>Screening windows</strong>
                <p>{plan.windows.map((item) => `${item.range} ${item.sequence}`).join(" | ")}</p>
              </div>
            </div>
            <div className="workflow-stage">
              <span className="stage-index">
                <Network size={15} />
              </span>
              <div>
                <strong>Required predictors</strong>
                <p>{plan.requiredGates.join(", ")}</p>
              </div>
            </div>
            <div className="workflow-stage">
              <span className="stage-index">
                <TestTube size={15} />
              </span>
              <div>
                <strong>Amino-acid composition</strong>
                <p>{Object.entries(plan.composition).map(([key, value]) => `${key}:${value}`).join(" ")}</p>
              </div>
            </div>
          </div>
        </div>
      )}

      <label className="consent-control">
        <input
          type="checkbox"
          checked={externalSequenceConsent}
          onChange={(event) => setExternalSequenceConsent(event.target.checked)}
          aria-describedby="vaccine-external-consent-detail"
        />
        <span>
          I authorize sending the antigen sequence shown above or in the selected saved project to IEDB for epitope predictions and to NCBI only when I separately submit BLAST.
          <small id="vaccine-external-consent-detail">Provider requests include the sequence itself. Keep this unchecked for private sequences unless you have permission to share them.</small>
        </span>
      </label>

      <VaccinePredictorPanel
        fasta={fasta}
        consentExternalSequenceProcessing={externalSequenceConsent}
        onError={onError}
      />
      <IntegratedVaccineProjectPanel
        projectName={projectName}
        fasta={fasta}
        sourceAccession={sourceAccession}
        consentExternalSequenceProcessing={externalSequenceConsent}
        onConsentReset={() => setExternalSequenceConsent(false)}
        onError={onError}
      />
    </section>
  );
}

function VaccineAntigenSourcePanel({ onSelect, onError }) {
  const [query, setQuery] = useState("");
  const [organism, setOrganism] = useState("");
  const [results, setResults] = useState([]);
  const [running, setRunning] = useState(false);
  const [fetching, setFetching] = useState("");

  async function search(event) {
    event.preventDefault();
    setRunning(true);
    try {
      const response = await searchVaccineAntigens(query, organism);
      setResults(response.results || []);
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  async function choose(record) {
    setFetching(record.accession);
    try {
      const fetched = await fetchVaccineAntigen(record.accession);
      onSelect({ ...fetched, title: record.title });
    } catch (error) {
      onError(error.message);
    } finally {
      setFetching("");
    }
  }

  return (
    <div className="source-panel">
      <div className="panel-heading">
        <div>
          <h2>NCBI antigen source</h2>
          <p className="muted-copy">
            Search the official NCBI Protein database and load a public FASTA record.
          </p>
        </div>
        <StatusBadge status="ready" />
      </div>
      <form className="source-search" onSubmit={search}>
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Protein, pathogen, gene, or accession"
        />
        <input aria-label="Optional organism filter" value={organism} onChange={(event) => setOrganism(event.target.value)} maxLength={120} placeholder="Organism filter (optional)" />
        <button className="icon-button" type="submit" disabled={running || query.trim().length < 2}>
          <Database size={18} />
          <span>{running ? "Searching" : "Search NCBI"}</span>
        </button>
      </form>
      {results.length > 0 && (
        <div className="source-results">
          {results.map((record) => (
            <button
              className="source-result"
              type="button"
              key={record.uid}
              onClick={() => choose(record)}
              disabled={Boolean(fetching)}
            >
              <span>
                <strong>{record.accession}</strong>
                  <small>{record.title} · {record.organism || "Organism unknown"} · {record.relevance_category || "provider candidate"} · verify before use</small>
              </span>
              <span>{fetching === record.accession ? "Loading" : `${record.length || "?"} aa`}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function VaccinePredictorPanel({ fasta, consentExternalSequenceProcessing, onError }) {
  const [predictor, setPredictor] = useState("mhc-i");
  const [alleles, setAlleles] = useState(
    "HLA-A*01:01, HLA-A*02:01, HLA-A*03:01, HLA-A*24:02",
  );
  const [peptideLength, setPeptideLength] = useState("9");
  const [rankThreshold, setRankThreshold] = useState("1");
  const [method, setMethod] = useState("recommended_epitope");
  const [prediction, setPrediction] = useState(null);
  const [running, setRunning] = useState(false);

  function changePredictor(value) {
    setPredictor(value);
    setPrediction(null);
    if (value === "mhc-i") {
      setAlleles("HLA-A*01:01, HLA-A*02:01, HLA-A*03:01, HLA-A*24:02");
      setPeptideLength("9");
      setRankThreshold("1");
    } else if (value === "mhc-ii") {
      setAlleles(
        "HLA-DRB1*01:01, HLA-DRB1*04:01, HLA-DRB1*07:01, HLA-DRB1*15:01",
      );
      setPeptideLength("15");
      setRankThreshold("10");
    }
  }

  async function submit(event) {
    event.preventDefault();
    setRunning(true);
    setPrediction(null);
    try {
      const result =
        predictor === "b-cell"
          ? await runBcellPrediction({ fasta, consentExternalSequenceProcessing })
          : await runMhcPrediction({
              fasta,
              mhcClass: predictor,
              alleles,
              peptideLength,
              method,
              rankThreshold,
              consentExternalSequenceProcessing,
            });
      setPrediction(result);
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  const sequenceLength = cleanProteinSequence(fasta).length;

  return (
    <div className="predictor-panel">
      <div className="panel-heading">
        <div>
          <h2>Live IEDB predictors</h2>
          <p className="muted-copy">
            Submit the antigen to the official IEDB MHC or linear B-cell prediction API.
          </p>
        </div>
        <StatusBadge status="ready" />
      </div>

      <form className="docking-form" onSubmit={submit}>
        <div className="form-grid">
          <label>
            Predictor
            <select value={predictor} onChange={(event) => changePredictor(event.target.value)}>
              <option value="mhc-i">MHC I peptide binding</option>
              <option value="mhc-ii">MHC II peptide binding</option>
              <option value="b-cell">Linear B-cell epitopes</option>
            </select>
          </label>

          {predictor !== "b-cell" && (
            <label>
              IEDB method
              <select value={method} onChange={(event) => setMethod(event.target.value)}>
                <option value="recommended_epitope">Recommended epitope likelihood</option>
                <option value="recommended_binding">Recommended binding affinity</option>
                <option value="recommended">IEDB recommended default</option>
              </select>
            </label>
          )}
        </div>

        {predictor !== "b-cell" && (
          <>
            <label className="wide-field">
              Human HLA alleles, comma or line separated
              <textarea
                value={alleles}
                onChange={(event) => setAlleles(event.target.value)}
                rows={3}
              />
            </label>
            <div className="form-grid">
              <label>
                Peptide length
                <input
                  type="number"
                  min={predictor === "mhc-i" ? 8 : 11}
                  max={predictor === "mhc-i" ? 15 : 30}
                  value={peptideLength}
                  onChange={(event) => setPeptideLength(event.target.value)}
                />
              </label>
              <label>
                Binder rank cutoff (%)
                <input
                  type="number"
                  min="0.1"
                  max="100"
                  step="0.1"
                  value={rankThreshold}
                  onChange={(event) => setRankThreshold(event.target.value)}
                />
              </label>
            </div>
          </>
        )}

        <div className="predictor-submit-row">
          <span>{sequenceLength.toLocaleString()} amino acids ready for submission</span>
          <button className="primary-button" type="submit" disabled={running || !fasta.trim() || !consentExternalSequenceProcessing}>
            <Network size={18} />
            <span>{running ? "Running IEDB" : "Run predictor"}</span>
          </button>
        </div>
      </form>

      {prediction && <VaccinePredictionResults prediction={prediction} />}
    </div>
  );
}

function VaccinePredictionResults({ prediction }) {
  const isBcell = prediction.predictor === "b-cell";
  return (
    <div className="prediction-output">
      <div className="summary-grid">
        <Metric label="Provider" value={prediction.provider} />
        <Metric label="Method" value={prediction.method} />
        <Metric
          label={isBcell ? "Predicted regions" : "Rank-filtered binders"}
          value={isBcell ? prediction.regionCount : prediction.binderCount}
        />
        <Metric
          label={isBcell ? "Epitope residues" : "Total predictions"}
          value={isBcell ? prediction.epitopeResidueCount : prediction.totalPredictions}
        />
      </div>

      <p className="prediction-note">
        {prediction.scientificNote}{" "}
        <a href={prediction.providerUrl} target="_blank" rel="noreferrer">
          Provider documentation
        </a>
      </p>

      {isBcell ? (
        prediction.regions.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Range</th>
                  <th>Sequence</th>
                  <th>Length</th>
                  <th>Mean score</th>
                  <th>Max score</th>
                </tr>
              </thead>
              <tbody>
                {prediction.regions.map((region) => (
                  <tr key={`${region.start}-${region.end}`}>
                    <td>{region.start}-{region.end}</td>
                    <td className="sequence-cell">{region.sequence}</td>
                    <td>{region.length}</td>
                    <td>{region.meanScore}</td>
                    <td>{region.maxScore}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState text="IEDB returned no contiguous linear B-cell regions." />
        )
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Allele</th>
                <th>Range</th>
                <th>Peptide</th>
                <th>Core</th>
                <th>Rank %</th>
                <th>Model value</th>
                <th>Binder</th>
              </tr>
            </thead>
            <tbody>
              {prediction.results.slice(0, 100).map((result) => (
                <tr key={`${result.allele}-${result.start}-${result.peptide}`}>
                  <td>{result.allele}</td>
                  <td>{result.start}-{result.end}</td>
                  <td className="sequence-cell">{result.peptide}</td>
                  <td className="sequence-cell">{result.core}</td>
                  <td>{result.rankPercent}</td>
                  <td>
                    {result.affinityNm !== null
                      ? `${result.affinityNm} nM`
                      : result.score ?? "n/a"}
                  </td>
                  <td>
                    <StatusBadge status={result.isBinder ? "ready" : "filtered"} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {prediction.results.length > 100 && (
            <p className="prediction-note">
              Showing the top 100 of {prediction.returnedPredictions} returned predictions,
              sorted by percentile rank.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function IntegratedVaccineProjectPanel({
  projectName,
  fasta,
  sourceAccession,
  consentExternalSequenceProcessing,
  onConsentReset,
  onError,
}) {
  const [project, setProject] = useState(null);
  const [projects, setProjects] = useState([]);
  const [selectedCandidates, setSelectedCandidates] = useState([]);
  const [running, setRunning] = useState("");
  const [blastDatabase, setBlastDatabase] = useState("swissprot");

  const refreshProjects = useCallback(async () => {
    try {
      setProjects(await listVaccineProjects());
    } catch (error) {
      onError(error.message);
    }
  }, [onError]);

  useEffect(() => {
    refreshProjects();
  }, [refreshProjects]);

  async function createAndAnalyze() {
    setRunning("analysis");
    try {
      const created = await createVaccineProject({
        name: projectName,
        fasta,
        sourceAccession,
      });
      const analyzed = await analyzeVaccineProject(created.id, {
        consent_external_sequence_processing: consentExternalSequenceProcessing,
      });
      setProject(analyzed);
      setSelectedCandidates(
        (analyzed.results?.candidates || []).slice(0, 8).map((item) => item.id),
      );
      await refreshProjects();
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning("");
    }
  }

  async function loadProject(id) {
    onConsentReset();
    if (!id) {
      setProject(null);
      setSelectedCandidates([]);
      return;
    }
    setRunning("load");
    try {
      const loaded = await getVaccineProject(id);
      setProject(loaded);
      setSelectedCandidates(
        loaded.results?.construct?.selectedCandidateIds
          || (loaded.results?.candidates || []).slice(0, 8).map((item) => item.id),
      );
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning("");
    }
  }

  async function buildConstruct() {
    if (!project) return;
    setRunning("construct");
    try {
      const updated = await buildVaccineConstruct(project.id, selectedCandidates);
      setProject(updated);
      await refreshProjects();
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning("");
    }
  }

  async function submitBlast() {
    if (!project) return;
    setRunning("blast");
    try {
      const blast = await submitVaccineBlast(
        project.id,
        blastDatabase,
        consentExternalSequenceProcessing,
      );
      setProject({
        ...project,
        results: { ...project.results, blast },
      });
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning("");
    }
  }

  async function pollBlast() {
    if (!project) return;
    setRunning("blast-poll");
    try {
      const blast = await pollVaccineBlast(project.id);
      setProject({
        ...project,
        results: { ...project.results, blast },
      });
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning("");
    }
  }

  function toggleCandidate(id) {
    setSelectedCandidates((current) =>
      current.includes(id)
        ? current.filter((candidateId) => candidateId !== id)
        : [...current, id],
    );
  }

  const results = project?.results || {};
  const profile = results.sequenceProfile;
  const candidates = results.candidates || [];
  const construct = results.construct;
  const blast = results.blast;

  return (
    <div className="integrated-vaccine-panel">
      <div className="panel-heading">
        <div>
          <h2>Integrated vaccine project</h2>
          <p className="muted-copy">
            Persist provenance, run all configured IEDB predictors, rank candidates,
            assemble a construct, submit NCBI BLAST, and export evidence artifacts.
          </p>
        </div>
        <StatusBadge status={project?.status || "planned"} />
      </div>

      <div className="project-controls">
        <label>
          Saved projects
          <select
            value={project?.id || ""}
            onChange={(event) => loadProject(event.target.value)}
          >
            <option value="">New analysis</option>
            {projects.map((item) => (
              <option value={item.id} key={item.id}>
                {item.name} - {item.status} - {item.length} aa
              </option>
            ))}
          </select>
        </label>
        <button
          className="primary-button"
          type="button"
          onClick={createAndAnalyze}
          disabled={Boolean(running) || !fasta.trim() || !consentExternalSequenceProcessing}
        >
          <Play size={18} />
          <span>{running === "analysis" ? "Running full analysis" : "Run integrated analysis"}</span>
        </button>
      </div>

      {project && (
        <>
          <div className="summary-grid project-summary">
            <Metric label="Project" value={project.name} />
            <Metric label="Status" value={<StatusBadge status={project.status} />} />
            <Metric label="Length" value={`${project.length} aa`} />
            <Metric label="Candidates" value={candidates.length} />
          </div>

          {profile && (
            <div className="summary-grid">
              <Metric label="Molecular weight" value={`${profile.molecularWeightDa} Da`} />
              <Metric label="Estimated pI" value={profile.estimatedPI} />
              <Metric label="GRAVY" value={profile.gravy} />
              <Metric label="Charge at pH 7" value={profile.estimatedChargePH7} />
            </div>
          )}

          {candidates.length > 0 && (
            <div className="candidate-section">
              <div className="panel-heading">
                <div>
                  <h2>Ranked epitope candidates</h2>
                  <p className="muted-copy">
                    Select candidates for construct assembly. Every candidate still requires
                    safety and experimental review.
                  </p>
                </div>
                <span>{selectedCandidates.length} selected</span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Select</th>
                      <th>Type</th>
                      <th>Allele</th>
                      <th>Range</th>
                      <th>Sequence</th>
                      <th>Rank %</th>
                      <th>Processing</th>
                      <th>Composite</th>
                    </tr>
                  </thead>
                  <tbody>
                    {candidates.slice(0, 100).map((candidate) => (
                      <tr key={candidate.id}>
                        <td>
                          <input
                            className="candidate-checkbox"
                            type="checkbox"
                            checked={selectedCandidates.includes(candidate.id)}
                            onChange={() => toggleCandidate(candidate.id)}
                          />
                        </td>
                        <td>{candidate.type}</td>
                        <td>{candidate.allele || "-"}</td>
                        <td>{candidate.start}-{candidate.end}</td>
                        <td className="sequence-cell">{candidate.sequence}</td>
                        <td>{candidate.rankPercent ?? "-"}</td>
                        <td>{candidate.processingScore ?? "-"}</td>
                        <td>{candidate.compositeScore}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <button
                className="primary-button"
                type="button"
                onClick={buildConstruct}
                disabled={Boolean(running) || selectedCandidates.length === 0}
              >
                <Dna size={18} />
                <span>{running === "construct" ? "Assembling" : "Assemble construct"}</span>
              </button>
            </div>
          )}

          {construct && (
            <div className="construct-result">
              <div className="summary-grid">
                <Metric label="Epitopes" value={construct.epitopeCount} />
                <Metric label="Protein length" value={`${construct.proteinSequence.length} aa`} />
                <Metric label="DNA length" value={`${construct.dnaSequence.length} nt`} />
                <Metric label="GC content" value={`${construct.gcPercent}%`} />
              </div>
              <label>
                Protein construct
                <textarea value={construct.proteinSequence} rows={5} readOnly />
              </label>
            </div>
          )}

          <div className="blast-panel">
            <div>
              <strong>NCBI BLAST homology handoff</strong>
              <p>
                Submit blastp, then poll no more than once per minute. Expert review is
                required for conservation and human-homology decisions.
              </p>
            </div>
            <div className="blast-controls">
              <select
                value={blastDatabase}
                onChange={(event) => setBlastDatabase(event.target.value)}
              >
                <option value="swissprot">Swiss-Prot</option>
                <option value="refseq_protein">RefSeq Protein</option>
                <option value="nr">Non-redundant protein</option>
              </select>
              <button
                className="icon-button"
                type="button"
                onClick={submitBlast}
                disabled={Boolean(running) || !consentExternalSequenceProcessing}
              >
                <Network size={18} />
                <span>{running === "blast" ? "Submitting" : "Submit BLAST"}</span>
              </button>
              {blast?.rid && (
                <button
                  className="icon-button"
                  type="button"
                  onClick={pollBlast}
                  disabled={Boolean(running)}
                >
                  <RefreshCw size={18} />
                  <span>{running === "blast-poll" ? "Checking" : "Check result"}</span>
                </button>
              )}
            </div>
            {blast && (
              <p className="prediction-note">
                RID {blast.rid} | Status: {blast.status} | Hits: {blast.hits?.length || 0}
              </p>
            )}
          </div>

          <div className="button-row">
            <button
              className="icon-button"
              type="button"
              disabled={!project.files?.report}
              onClick={() => downloadFile(project.files.report, `${project.id}-vaccine-report.md`)}
            >
              <Download size={18} />
              <span>Report</span>
            </button>
            <button
              className="icon-button"
              type="button"
              disabled={!project.files?.resultJson}
              onClick={() => downloadFile(project.files.resultJson, `${project.id}-vaccine-result.json`)}
            >
              <Download size={18} />
              <span>Result JSON</span>
            </button>
            <button
              className="icon-button"
              type="button"
              disabled={!project.files?.constructFasta}
              onClick={() => downloadFile(project.files.constructFasta, `${project.id}-construct.fasta`)}
            >
              <Download size={18} />
              <span>Protein FASTA</span>
            </button>
            <button
              className="icon-button"
              type="button"
              disabled={!project.files?.dnaFasta}
              onClick={() => downloadFile(project.files.dnaFasta, `${project.id}-construct-dna.fasta`)}
            >
              <Download size={18} />
              <span>DNA FASTA</span>
            </button>
          </div>

          {results.validationGaps?.length > 0 && (
            <div className="validation-gaps">
              {results.validationGaps.map((gap) => (
                <div className="workflow-stage" key={gap.gate}>
                  <span className="stage-index"><ShieldCheck size={15} /></span>
                  <div>
                    <strong>{gap.gate}</strong>
                    <p>{gap.handoff}</p>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function DockingPanel({ onCreated, onError }) {
  const [proteinFile, setProteinFile] = useState(null);
  const [proteinSearchQuery, setProteinSearchQuery] = useState("");
  const [proteinSearchResults, setProteinSearchResults] = useState([]);
  const [proteinSearchComplete, setProteinSearchComplete] = useState(false);
  const [proteinSearching, setProteinSearching] = useState(false);
  const [proteinPreparing, setProteinPreparing] = useState("");
  const [ligandFile, setLigandFile] = useState(null);
  const [batchLigandFiles, setBatchLigandFiles] = useState([]);
  const [ligandSmiles, setLigandSmiles] = useState("");
  const [form, setForm] = useState({
    protein_name: "Protein",
    ligand_name: "Ligand",
    center_x: "0",
    center_y: "0",
    center_z: "0",
    size_x: "20",
    size_y: "20",
    size_z: "20",
    exhaustiveness: "16",
    num_modes: "10",
    seed: "",
  });
  const [submitting, setSubmitting] = useState(false);
  const [batchSubmitting, setBatchSubmitting] = useState(false);

  function setValue(key, value) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  async function searchProteinStructures() {
    if (!proteinSearchQuery.trim()) return;
    setProteinSearching(true);
    setProteinSearchComplete(false);
    setProteinSearchResults([]);
    try {
      const result = await searchRcsbProteins(proteinSearchQuery.trim());
      setProteinSearchResults(Array.isArray(result.result_set) ? result.result_set : []);
      setProteinSearchComplete(true);
    } catch (error) {
      onError(error.message);
    } finally {
      setProteinSearching(false);
    }
  }

  async function selectProteinStructure(rawPdbId) {
    const pdbId = String(rawPdbId || "").toUpperCase();
    if (!pdbId) return;
    setProteinPreparing(pdbId);
    try {
      await fetchRcsbProtein(pdbId);
      await prepareRcsbProtein(pdbId);
      const pdbqt = await getFileText(`/protein/files/${encodeURIComponent(pdbId)}/pdbqt`);
      if (!pdbqt.trim()) throw new Error("RCSB preparation returned an empty receptor file.");
      setProteinFile(new File([pdbqt], `${pdbId}.pdbqt`, { type: "text/plain" }));
      setValue("protein_name", pdbId);
    } catch (error) {
      onError(error.message);
    } finally {
      setProteinPreparing("");
    }
  }

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);

    try {
      const body = new FormData();
      Object.entries(form).forEach(([key, value]) => {
        if (key !== "seed" || value.trim()) body.set(key, value);
      });

      if (proteinFile) body.set("protein_file", proteinFile);
      if (ligandFile) body.set("ligand_file", ligandFile);
      if (ligandSmiles.trim()) body.set("ligand_smiles", ligandSmiles.trim());

      const job = await createDockingJob(body);
      onCreated(job);
    } catch (error) {
      onError(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function submitBatch(event) {
    event.preventDefault();
    if (!proteinFile || batchLigandFiles.length < 2 || batchLigandFiles.length > 20) return;
    setBatchSubmitting(true);
    try {
      const body = new FormData();
      body.set("protein_file", proteinFile);
      body.set("protein_name", form.protein_name);
      ["center_x", "center_y", "center_z", "size_x", "size_y", "size_z", "exhaustiveness", "num_modes"]
        .forEach((key) => body.set(key, form[key]));
      if (form.seed.trim()) body.set("seed", form.seed);
      batchLigandFiles.forEach((file) => body.append("ligand_files", file));

      const result = await createBatchDockingJobs(body);
      const message = `Docking batch queued: ${result.submitted_count} jobs (${result.batch_id})`;
      result.jobs.forEach((job) => onCreated(job, message));
    } catch (error) {
      onError(error.message);
    } finally {
      setBatchSubmitting(false);
    }
  }

  return (
    <>
    <form className="surface docking-form" onSubmit={submit}>
      <PanelTitle icon={FlaskConical} title="Docking setup" />

      <section className="chemistry-result" aria-label="RCSB protein retrieval">
        <PanelTitle icon={Database} title="Prepare a receptor from RCSB PDB" />
        <label>
          Protein name, gene, or PDB ID
          <input maxLength={200} value={proteinSearchQuery} onChange={(event) => setProteinSearchQuery(event.target.value)} placeholder="For example, hemoglobin or 1ABC" />
        </label>
        <button className="icon-button" type="button" disabled={proteinSearching || Boolean(proteinPreparing) || !proteinSearchQuery.trim()} onClick={searchProteinStructures}>
          {proteinSearching ? "Searching RCSB…" : "Search protein structures"}
        </button>
        {proteinSearchComplete && proteinSearchResults.length === 0 && <p className="eyebrow">No PDB entries matched this query.</p>}
        {proteinSearchResults.length > 0 && <div className="record-list">
          {proteinSearchResults.map((entry) => {
            const pdbId = String(entry.identifier || "").toUpperCase();
            if (!pdbId) return null;
            return <article className="record-card" key={pdbId}>
              <strong>{pdbId}</strong>
              {Number.isFinite(entry.score) && <small>RCSB relevance score: {entry.score.toFixed(3)}</small>}
              <button className="icon-button" type="button" disabled={Boolean(proteinPreparing) || submitting} onClick={() => selectProteinStructure(pdbId)}>
                {proteinPreparing === pdbId ? "Downloading and preparing…" : "Use prepared receptor"}
              </button>
            </article>;
          })}
        </div>}
        {proteinFile && <p className="eyebrow">Receptor ready: {proteinFile.name}. Review the PDB entry and preparation before docking.</p>}
      </section>

      <div className="upload-row">
        <FilePicker label="Protein PDB/PDBQT" file={proteinFile} onChange={setProteinFile} required disabled={Boolean(proteinPreparing)} />
        <FilePicker label="Ligand SDF/MOL2/PDB/PDBQT" file={ligandFile} onChange={setLigandFile} />
      </div>

      <label className="wide-field">
        Ligand SMILES
        <textarea value={ligandSmiles} onChange={(event) => setLigandSmiles(event.target.value)} rows={3} />
      </label>


      <div className="form-grid">
        <Field label="Exhaustiveness" value={form.exhaustiveness} onChange={(value) => setValue("exhaustiveness", value)} />
        <Field label="Modes" value={form.num_modes} onChange={(value) => setValue("num_modes", value)} />
        <label>
          Vina random seed (optional)
          <input
            type="number"
            min="1"
            max="2147483647"
            step="1"
            value={form.seed}
            onChange={(event) => setValue("seed", event.target.value)}
            placeholder="Auto-derived if blank"
          />
          <small>Reuse a seed to repeat a run with the same inputs and Vina version.</small>
        </label>
      </div>

      <button className="primary-button" disabled={submitting || Boolean(proteinPreparing)}>
        <Play size={18} />
        <span>{submitting ? "Queueing" : "Start docking"}</span>
      </button>
    </form>
    <section className="surface chemistry-result" aria-label="Batch docking">
      <PanelTitle icon={ListChecks} title="Batch docking" />
      <p className="eyebrow">
        Submit 2 to 20 ligand files against the prepared receptor above. Each ligand becomes an independently tracked docking job and counts toward your monthly quota. The batch shares the configured upload-size limit.
      </p>
      <form onSubmit={submitBatch}>
        <label className="file-picker">
          <Upload size={18} />
          <span>{batchLigandFiles.length ? `${batchLigandFiles.length} ligand files selected` : "Select ligand files"}</span>
          <input
            type="file"
            multiple
            accept=".sdf,.mol,.mol2,.pdb,.pdbqt,.smi,.smiles"
            disabled={batchSubmitting || submitting}
            onChange={(event) => {
              const files = Array.from(event.target.files || []);
              if (files.length > 20) {
                setBatchLigandFiles([]);
                event.target.value = "";
                onError("Select no more than 20 ligand files per batch.");
                return;
              }
              setBatchLigandFiles(files);
            }}
          />
        </label>
        {batchLigandFiles.length > 0 && <small>{batchLigandFiles.map((file) => file.name).join(", ")}</small>}
        <button
          className="primary-button"
          type="submit"
          disabled={!proteinFile || batchLigandFiles.length < 2 || batchSubmitting || submitting || Boolean(proteinPreparing)}
        >
          <ListChecks size={18} />
          <span>{batchSubmitting ? "Queueing batch…" : `Queue ${batchLigandFiles.length || "batch"} jobs`}</span>
        </button>
      </form>
    </section>
    </>
  );
}

function ViewerPanel({ job, onError }) {
  const viewerRef = useRef(null);
  const viewerInstanceRef = useRef(null);
  const loadGenerationRef = useRef(0);
  const resizeTimerRef = useRef(null);
  const selectionShapesRef = useRef([]);
  const contactShapesRef = useRef([]);
  const [selectedContact, setSelectedContact] = useState(null);
  const [selectedPose, setSelectedPose] = useState(1);
  const [loadingPose, setLoadingPose] = useState(false);
  const [viewerLoaded, setViewerLoaded] = useState(false);
  const [viewerError, setViewerError] = useState("");

  useEffect(() => {
    setSelectedContact(null);
    setSelectedPose(1);
    selectionShapesRef.current = [];
    contactShapesRef.current = [];
    setLoadingPose(false);
    setViewerLoaded(false);
    setViewerError("");
    if (viewerRef.current) viewerRef.current.innerHTML = "";

    return () => {
      loadGenerationRef.current += 1;
      if (resizeTimerRef.current !== null) {
        window.clearTimeout(resizeTimerRef.current);
        resizeTimerRef.current = null;
      }
      viewerInstanceRef.current?.clear();
      viewerInstanceRef.current = null;
      if (viewerRef.current) viewerRef.current.innerHTML = "";
    };
  }, [job?.id]);

  useEffect(() => {
    const viewer = viewerInstanceRef.current;
    if (!viewer) return;
    selectionShapesRef.current.forEach((shape) => viewer.removeShape(shape));
    selectionShapesRef.current = [];
    if (!selectedContact) return;
    const ligand = selectedContact.ligand_coordinates;
    const receptor = selectedContact.receptor_coordinates;
    if (ligand && receptor) {
      selectionShapesRef.current.push(viewer.addSphere({ center: ligand, radius: 0.65, color: "#ffeb3b", alpha: 0.85 }));
      selectionShapesRef.current.push(viewer.addSphere({ center: receptor, radius: 0.65, color: "#ff6b6b", alpha: 0.85 }));
      selectionShapesRef.current.push(viewer.addLine({ start: ligand, end: receptor, color: "#ffffff", linewidth: 4 }));
      viewer.render();
    }
  }, [selectedContact, viewerLoaded]);

  const selectedPoseContacts = job?.pose_contacts?.find((item) => item.mode === selectedPose)?.contacts
    || (selectedPose === 1 ? job?.contacts || [] : []);

  useEffect(() => {
    const viewer = viewerInstanceRef.current;
    if (!viewer || !viewerLoaded) return;
    if (typeof viewer.setFrame === "function") viewer.setFrame(Math.max(0, selectedPose - 1));
    contactShapesRef.current.forEach((shape) => viewer.removeShape(shape));
    contactShapesRef.current = [];
    setSelectedContact(null);
    const contactColors = {
      possible_hbond: "#f4b942",
      ionic_interaction_candidate: "#e879f9",
      hydrophobic_contact: "#79c267",
      polar_or_vdw_contact: "#64b5f6",
      nearby_contact: "#a78bfa",
    };
    selectedPoseContacts.forEach((contact) => {
      if (!contact.ligand_coordinates || !contact.receptor_coordinates) return;
      contactShapesRef.current.push(viewer.addLine({
        start: contact.ligand_coordinates, end: contact.receptor_coordinates,
        color: contactColors[contact.interaction_type] || "#d1d5db", dashed: true, linewidth: 1.5,
      }));
    });
    viewer.render();
  }, [selectedPose, viewerLoaded, job?.id]);

  async function loadPose() {
    if (!job?.files?.pose || !viewerRef.current) return;

    const generation = ++loadGenerationRef.current;
    setLoadingPose(true);
    setViewerLoaded(false);
    setViewerError("");
    viewerInstanceRef.current?.clear();
    viewerInstanceRef.current = null;
    viewerRef.current.innerHTML = "";

    try {
      const poseText = await getFileText(job.files.pose);
      if (generation !== loadGenerationRef.current) return;
      validateViewerStructure(poseText, "Docking pose");

      const receptorText = job.files.receptor ? await getFileText(job.files.receptor) : null;
      if (generation !== loadGenerationRef.current) return;
      if (receptorText) validateViewerStructure(receptorText, "Receptor");

      const $3Dmol = await import("3dmol");
      if (generation !== loadGenerationRef.current || !viewerRef.current) return;

      viewerInstanceRef.current?.clear();
      viewerRef.current.innerHTML = "";

      const viewer = $3Dmol.createViewer(viewerRef.current, {
        backgroundColor: "black",
      });

      viewerInstanceRef.current = viewer;

      if (receptorText) {
        const receptorModel = viewer.addModel(receptorText, "pdbqt");
        receptorModel.setStyle(
          {},
          {
            cartoon: {
              color: "spectrum",
            },
          }
        );
      }

      const poseModel = viewer.addModelsAsFrames(poseText, "pdbqt");

      poseModel.setStyle(
        {},
        {
          stick: {
            radius: 0.25,
            colorscheme: "cyanCarbon",
          },
          sphere: {
            scale: 0.25,
          },
        }
      );

      if (typeof viewer.setFrame === "function") viewer.setFrame(Math.max(0, selectedPose - 1));
      viewer.zoomTo();
      viewer.render();
      setViewerLoaded(true);

      resizeTimerRef.current = window.setTimeout(() => {
        if (generation !== loadGenerationRef.current || viewerInstanceRef.current !== viewer) return;
        viewer.resize();
        viewer.zoomTo();
        viewer.render();
        resizeTimerRef.current = null;
      }, 300);
    } catch (error) {
      if (generation === loadGenerationRef.current) {
        viewerInstanceRef.current?.clear();
        viewerInstanceRef.current = null;
        if (viewerRef.current) viewerRef.current.innerHTML = "";
        setViewerError(error.message || "The structure could not be displayed.");
        onError(error.message || "The structure could not be displayed.");
      }
    } finally {
      if (generation === loadGenerationRef.current) setLoadingPose(false);
    }
  }

  useEffect(() => {
    function handleResize() {
      if (viewerInstanceRef.current) {
        viewerInstanceRef.current.resize();
        viewerInstanceRef.current.render();
      }
    }

    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  return (
    <section className="viewer-layout">
      <div className="surface">
        <PanelTitle icon={Eye} title="Pose viewer" />
        <div className="viewer-canvas" aria-busy={loadingPose}>
          <div className="viewer-viewport" ref={viewerRef} />
          {!viewerLoaded && (
            <div className="viewer-overlay" role={viewerError ? "alert" : "status"}>
              {loadingPose
                ? "Loading molecular structures…"
                : viewerError
                  ? viewerError
                  : !job
                    ? "Select a docking job to view its pose."
                    : !job.files?.pose
                      ? "This job does not have a docking pose available."
                      : "Load the docking pose to begin 3D review."}
            </div>
          )}
        </div>
        <p className="muted-copy">Dashed lines show parsed distance-based contacts (heuristic); they do not establish hydrogen bonds or biological activity.</p>
        <div className="button-row">
          <button className="primary-button" onClick={loadPose} disabled={!job?.files?.pose || loadingPose}>
            <Eye size={18} />
            <span>{loadingPose ? "Loading" : "Load pose"}</span>
          </button>
          <FileButtons job={job} onError={onError} />
        </div>
        {job?.pose_contacts?.length > 1 && <label className="pose-selector">Pose<select value={selectedPose} onChange={(event) => setSelectedPose(Number(event.target.value))}>{job.pose_contacts.map((pose) => <option key={pose.mode} value={pose.mode}>Rank {pose.mode} · {pose.affinity_kcal_mol} kcal/mol</option>)}</select></label>}
      </div>

      <div className="surface">
        <PanelTitle icon={FileText} title="Result" />
        {job ? <JobSummary job={job} /> : <EmptyState text="Select a docking job" />}
      </div>

      <div className="surface full-width">
        <PanelTitle icon={Beaker} title="Contacts" />
        <ContactsTable contacts={selectedPoseContacts} onSelect={setSelectedContact} selectedContact={selectedContact} />
      </div>
    </section>
  );
}

function validateViewerStructure(text, label) {
  if (typeof text !== "string" || !text.trim()) {
    throw new Error(`${label} file is empty.`);
  }
  if (!text.split(/\r?\n/).some((line) => line.startsWith("ATOM  ") || line.startsWith("HETATM"))) {
    throw new Error(`${label} file contains no atom records.`);
  }
}

function AdmetPanel({ onError }) {
  const [compound, setCompound] = useState("");
  const [result, setResult] = useState(null);
  const [running, setRunning] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setRunning(true);

    try {
      const data = await runAdmetByCompound(compound);
      setResult(data);
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <form className="surface" onSubmit={submit}>
      <PanelTitle icon={Beaker} title="ADMET descriptor screening" />
      <p className="muted-copy">RDKit descriptors and transparent threshold signals only. These are not validated ADMET predictions, toxicology conclusions, or experimental measurements.</p>

      <label className="wide-field">
        Compound Name
        <input
          type="text"
          value={compound}
          onChange={(e) => setCompound(e.target.value)}
          placeholder="e.g. Aspirin, Curcumin, Erinacine A"
        />
      </label>

      <button
        className="primary-button"
        disabled={running || !compound.trim()}
      >
        <Play size={18} />
        <span>{running ? "Calculating..." : "Calculate screening signals"}</span>
      </button>

      {result && (
        <div className="metric-row admet-grid">
          {Object.entries(result).map(([key, value]) => (
            <Metric
              key={key}
              label={key.replaceAll("_", " ")}
              value={
                Array.isArray(value)
                  ? value.join(", ")
                  : value && typeof value === "object"
                    ? JSON.stringify(value)
                    : String(value)
              }
            />
          ))}
        </div>
      )}
    </form>
  );
}

function ChemistryPanel({ onError }) {
  const [smiles, setSmiles] = useState("");
  const [compoundName, setCompoundName] = useState("");
  const [pubchemName, setPubchemName] = useState("");
  const [compoundSource, setCompoundSource] = useState("manual");
  const [sourceIdentifier, setSourceIdentifier] = useState("");
  const [pubchemResult, setPubchemResult] = useState(null);
  const [pubchemSdfReady, setPubchemSdfReady] = useState(false);
  const [pubchemPdbqtReady, setPubchemPdbqtReady] = useState(false);
  const [preparingFormat, setPreparingFormat] = useState("");
  const [smarts, setSmarts] = useState("");
  const [libraryText, setLibraryText] = useState("");
  const [savedCompounds, setSavedCompounds] = useState([]);
  const [phytoQuery, setPhytoQuery] = useState("");
  const [phytoResults, setPhytoResults] = useState(null);
  const [phytoSearching, setPhytoSearching] = useState(false);
  const [phytoCatalogSource, setPhytoCatalogSource] = useState("application");
  const [coconutCatalogStatus, setCoconutCatalogStatus] = useState({ available: false, configured: false });
  const [compoundCsv, setCompoundCsv] = useState(null);
  const [compoundImportResult, setCompoundImportResult] = useState(null);
  const [result, setResult] = useState(null);
  const [running, setRunning] = useState(false);
  const [screenFilters, setScreenFilters] = useState({
    min_molecular_weight: "",
    max_molecular_weight: "",
    max_logp: "",
    max_tpsa: "",
    max_h_bond_donors: "",
    max_h_bond_acceptors: "",
    max_rotatable_bonds: "",
  });

  const refreshSaved = useCallback(async () => {
    try {
      setSavedCompounds(await listCompoundRecords());
    } catch (error) {
      onError(error.message);
    }
  }, [onError]);

  useEffect(() => { refreshSaved(); }, [refreshSaved]);
  useEffect(() => {
    let active = true;
    getCoconutCatalogStatus().then((status) => { if (active) setCoconutCatalogStatus(status); })
      .catch(() => { if (active) setCoconutCatalogStatus({ available: false, configured: false }); });
    return () => { active = false; };
  }, []);

  function parseLibrary() {
    return libraryText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line, index) => {
        const [name, structure] = line.split(/\s+/);
        return { name: name && structure ? name : `Compound ${index + 1}`, smiles: structure || name };
      });
  }

  async function run(action) {
    setRunning(true);
    try {
      const data = await action();
      setResult(data);
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  async function saveCompound(event) {
    event.preventDefault();
    setRunning(true);
    try {
      await createCompoundRecord({
        name: compoundName.trim(),
        smiles: smiles.trim(),
        source: compoundSource,
        source_identifier: sourceIdentifier,
      });
      setCompoundName("");
      setCompoundSource("manual");
      setSourceIdentifier("");
      await refreshSaved();
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  async function lookupPubChem() {
    setRunning(true);
    setPubchemResult(null);
    setPubchemSdfReady(false);
    setPubchemPdbqtReady(false);
    try {
      const record = await searchPubChemCompound(pubchemName.trim());
      setPubchemResult(record);
      setCompoundName(record.iupac_name || record.query);
      setSmiles(record.canonical_smiles || "");
      setCompoundSource(record.source || "PubChem");
      setSourceIdentifier(String(record.cid));
    } catch (error) {
      onError(error.message);
    } finally {
      setRunning(false);
    }
  }

  async function downloadPubChemStructure() {
    if (!pubchemResult?.cid) return;
    setPreparingFormat("sdf");
    try {
      await fetchPubChemSdf(pubchemResult.cid);
      await downloadCompoundFile(pubchemResult.cid, "sdf");
      setPubchemSdfReady(true);
    } catch (error) {
      onError(error.message);
    } finally {
      setPreparingFormat("");
    }
  }

  async function convertPubChemStructure() {
    if (!pubchemResult?.cid || !pubchemSdfReady) return;
    setPreparingFormat("pdbqt");
    try {
      await convertPubChemToPdbqt(pubchemResult.cid);
      await downloadCompoundFile(pubchemResult.cid, "pdbqt");
      setPubchemPdbqtReady(true);
    } catch (error) {
      onError(error.message);
    } finally {
      setPreparingFormat("");
    }
  }

  async function removeCompound(id) {
    try {
      await deleteCompoundRecord(id);
      await refreshSaved();
    } catch (error) {
      onError(error.message);
    }
  }

  async function importCompoundCsv() {
    if (!compoundCsv) return;
    setRunning(true);
    setCompoundImportResult(null);
    try {
      const outcome = await importCompoundLibraryCsv(compoundCsv);
      setCompoundImportResult(outcome);
      await refreshSaved();
    } catch (error) {
      onError(error.message || "Compound library import failed.");
    } finally {
      setRunning(false);
    }
  }

  async function searchPhytochemicals(event) {
    event.preventDefault();
    setPhytoSearching(true);
    try {
      const search = phytoCatalogSource === "coconut-local" ? searchReadOnlyCoconutCatalog : searchPhytochemicalCatalog;
      setPhytoResults(await search({ q: phytoQuery.trim(), limit: 50 }));
    } catch (error) {
      onError(error.message || "Phytochemical catalog search failed.");
    } finally {
      setPhytoSearching(false);
    }
  }

  async function loadMorePhytochemicals() {
    if (!phytoResults?.has_more || phytoSearching) return;
    setPhytoSearching(true);
    try {
      const search = phytoCatalogSource === "coconut-local" ? searchReadOnlyCoconutCatalog : searchPhytochemicalCatalog;
      const page = await search({ q: phytoQuery.trim(), limit: 50, offset: phytoResults.next_offset });
      setPhytoResults((current) => current ? { ...page, items: [...current.items, ...page.items] } : page);
    } catch (error) {
      onError(error.message || "Could not load the next catalog page.");
    } finally {
      setPhytoSearching(false);
    }
  }

  async function savePhytochemical(compound) {
    try {
      await createCompoundRecord({ name: compound.name, smiles: compound.canonical_smiles,
        source: compound.provider, source_identifier: compound.provider_record_id });
      await refreshSaved();
    } catch (error) {
      onError(error.message || "Could not add phytochemical to your library.");
    }
  }

  function updateScreenFilter(key, value) {
    setScreenFilters((current) => ({ ...current, [key]: value }));
  }

  function runScreen() {
    const filters = Object.fromEntries(
      Object.entries(screenFilters).filter(([, value]) => value.trim() !== ""),
    );
    run(() => screenCompoundLibrary(filters));
  }

  function addToScreen(compound) {
    setLibraryText((current) => `${current}${current.trim() ? "\n" : ""}${compound.name.replace(/\s+/g, "_")} ${compound.canonical_smiles}`);
  }

  return (
    <section className="panel-grid">
      <section className="surface">
        <PanelTitle icon={TestTube} title="RDKit cheminformatics" />
        <p className="muted-copy">Calculate molecular descriptors, rank a supplied compound list by Morgan fingerprint similarity, or match a SMARTS substructure query.</p>
        <div className="chemistry-result">
          <PanelTitle icon={Database} title="Retrieve from PubChem" />
          <label>Compound name or synonym<input maxLength={200} value={pubchemName} disabled={Boolean(preparingFormat)} onChange={(event) => {
            setPubchemName(event.target.value);
            setPubchemResult(null);
            setPubchemSdfReady(false);
            setPubchemPdbqtReady(false);
          }} placeholder="For example, aspirin" /></label>
          <button className="icon-button" type="button" disabled={running || Boolean(preparingFormat) || !pubchemName.trim()} onClick={lookupPubChem}>
            {running ? "Retrieving…" : "Search PubChem"}
          </button>
          {pubchemResult && <p className="eyebrow">Source record CID {pubchemResult.cid}: <a href={pubchemResult.source_url} target="_blank" rel="noreferrer">PubChem record</a>. Retrieved structure metadata; verify the record before research use.</p>}
          {pubchemResult && <div className="button-row">
            <button className="icon-button" type="button" disabled={Boolean(preparingFormat)} onClick={downloadPubChemStructure}>
              {preparingFormat === "sdf" ? "Preparing 3D SDF…" : pubchemSdfReady ? "Download 3D SDF again" : "Download 3D SDF"}
            </button>
            <button className="icon-button" type="button" disabled={Boolean(preparingFormat) || !pubchemSdfReady} onClick={convertPubChemStructure}>
              {preparingFormat === "pdbqt" ? "Converting ligand…" : pubchemPdbqtReady ? "Download PDBQT again" : "Convert and download PDBQT"}
            </button>
          </div>}
          {pubchemPdbqtReady && <p className="eyebrow">PDBQT prepared with Open Babel. Verify the structure and preparation assumptions before docking.</p>}
        </div>
        <div className="chemistry-result">
          <PanelTitle icon={Database} title="Phytochemical intelligence" />
          <p className="muted-copy">Search saved natural-product research records. For online natural-product occurrence evidence, select LOTUS in the Scientific Data Gateway; use ChEMBL for source-linked experimental activity records. Record types are not interchangeable.</p>
          <form className="button-row" onSubmit={searchPhytochemicals}>
            <label>Catalog source<select value={phytoCatalogSource} onChange={(event) => { setPhytoCatalogSource(event.target.value); setPhytoResults(null); }}><option value="application">Application catalog</option><option value="coconut-local" disabled={!coconutCatalogStatus.available}>Configured COCONUT source (read only)</option></select></label>
            <label className="wide-field">Compound, structure, or InChIKey<input maxLength={300} value={phytoQuery} onChange={(event) => setPhytoQuery(event.target.value)} placeholder="Search phytochemicals" /></label>
            <button className="icon-button" type="submit" disabled={phytoSearching}>{phytoSearching ? "Searching…" : "Search catalog"}</button>
          </form>
          <small>{coconutCatalogStatus.available ? `Read-only COCONUT source available · ${coconutCatalogStatus.record_count.toLocaleString()} records · ${coconutCatalogStatus.source_releases?.[0]?.provider_version || "release unreported"}.` : coconutCatalogStatus.reason || "COCONUT is optional; use LOTUS and ChEMBL in the Scientific Data Gateway. ONLINE_ONLY never uses a local catalogue."}</small>
          {phytoResults?.source === "configured_read_only_coconut_catalog" && <small>Source file remains separate and read only. Structures were not revalidated here. License flags are source metadata, not independent legal clearance; these records have no imported occurrence or activity evidence.</small>}
          {phytoResults && (phytoResults.items.length ? <div className="record-list">{phytoResults.items.map((compound) => <article className="record-card" key={compound.id}>
            <strong>{compound.name}</strong><small>{compound.molecular_formula || "Formula unavailable"}{compound.molecular_weight ? ` · ${compound.molecular_weight} g/mol` : ""} · {compound.provider} {compound.provider_record_id}</small>
            {compound.canonical_smiles && <code>{compound.canonical_smiles}</code>}
            <small>License: {compound.license_id} · {compound.attribution}</small>
            {compound.provenance && Object.keys(compound.provenance).length > 0 && <details><summary>Source provenance</summary><code>{JSON.stringify(compound.provenance)}</code></details>}
            {(compound.occurrences || []).map((occurrence, index) => <small key={`${occurrence.provider}-${index}`}>{occurrence.botanical_name}{occurrence.plant_part ? ` · ${occurrence.plant_part}` : ""}{occurrence.evidence_reference ? ` · ${occurrence.evidence_reference}` : ""}</small>)}
            {compound.occurrences_truncated && <small>Showing 20 of {compound.occurrence_count} source occurrence records.</small>}
            {(compound.activities || []).map((activity, index) => <small key={`${activity.provider}-${index}`}><strong>Source-reported activity:</strong> {activity.activity_name}{activity.dosage_or_observation ? ` · ${activity.dosage_or_observation}` : ""}{activity.evidence_reference ? ` · ${activity.evidence_reference}` : ""} · verify citation against source</small>)}
            {compound.activities_truncated && <small>Showing 20 of {compound.activity_count} source activity records.</small>}
            {phytoCatalogSource === "application" && <div className="button-row"><button className="icon-button" type="button" disabled={!compound.canonical_smiles} onClick={() => savePhytochemical(compound)}>Add to my compound library</button></div>}
          </article>)}</div> : <EmptyState text={phytoCatalogSource === "coconut-local" ? "No COCONUT source records match this search" : "No redistributable catalog records match this search"} />)}
          {phytoResults?.has_more && <button className="secondary-button" type="button" disabled={phytoSearching} onClick={loadMorePhytochemicals}>{phytoSearching ? "Loading catalog…" : "Load more records"}</button>}
        </div>
        <label>
          Query SMILES
          <input value={smiles} onChange={(event) => { setSmiles(event.target.value); setCompoundSource("manual"); setSourceIdentifier(""); }} placeholder="Paste a SMILES structure" />
        </label>
        <div className="button-row">
          <button className="primary-button" type="button" disabled={running || !smiles.trim()} onClick={() => run(() => runChemistryDescriptors(smiles.trim()))}>
            <Beaker size={18} /><span>{running ? "Calculating…" : "Calculate descriptors"}</span>
          </button>
        </div>
        <form className="form-grid" onSubmit={saveCompound}>
          <label>
            Save query to your library
            <input required maxLength={200} value={compoundName} onChange={(event) => setCompoundName(event.target.value)} placeholder="Compound name" />
          </label>
          <div className="button-row chemistry-actions">
            <button className="icon-button" type="submit" disabled={running || !compoundName.trim() || !smiles.trim()}>Save compound</button>
          </div>
        </form>
        <label>
          Compound list (one per line: name, then a space, then SMILES)
          <textarea rows={6} value={libraryText} onChange={(event) => setLibraryText(event.target.value)} placeholder={"ethanol CCO\nbenzene c1ccccc1"} />
        </label>
        <div className="form-grid">
          <label>
            SMARTS query
            <input value={smarts} onChange={(event) => setSmarts(event.target.value)} placeholder="For example: [OX2H]" />
          </label>
          <div className="button-row chemistry-actions">
            <button className="icon-button" type="button" disabled={running || !smiles.trim() || !libraryText.trim()} onClick={() => run(() => runSimilaritySearch(smiles.trim(), parseLibrary()))}>
              Similarity search
            </button>
            <button className="icon-button" type="button" disabled={running || !smarts.trim() || !libraryText.trim()} onClick={() => run(() => runSubstructureSearch(smarts.trim(), parseLibrary()))}>
              Substructure search
            </button>
          </div>
        </div>
        {result && (
          <div className="chemistry-result">
            <PanelTitle icon={FileText} title="Calculation result" />
            <pre>{JSON.stringify(result, null, 2)}</pre>
            <p className="eyebrow">Similarity and descriptors support structure prioritization; they do not establish activity, binding, safety, or clinical benefit.</p>
          </div>
        )}
        <div className="chemistry-result">
          <PanelTitle icon={Upload} title="Import compound library CSV" />
          <p className="muted-copy">UTF-8 CSV columns: name, smiles, and optional source/source_identifier. Up to 500 rows and 2 MiB. Structures are sanitized and descriptors calculated before owner-scoped persistence; invalid rows and canonical duplicates are reported.</p>
          <label>Compound CSV<input type="file" accept=".csv,text/csv" onChange={(event) => { setCompoundCsv(event.target.files?.[0] || null); setCompoundImportResult(null); }} /></label>
          {compoundCsv && <small>{compoundCsv.name} · {(compoundCsv.size / 1024).toFixed(1)} KiB</small>}
          <button className="icon-button" type="button" disabled={running || !compoundCsv} onClick={importCompoundCsv}>{running ? "Validating and importing…" : "Validate and import compounds"}</button>
          {compoundImportResult && <div role="status" className="science-callout"><strong>{compoundImportResult.status}</strong><span>Imported {compoundImportResult.imported_count}; duplicates {compoundImportResult.duplicate_count}; invalid rows {compoundImportResult.failed_count}. Source SHA-256: <code>{compoundImportResult.input_sha256}</code></span></div>}
          {compoundImportResult?.failures?.length > 0 && <details><summary>Invalid rows</summary><ul>{compoundImportResult.failures.map((row) => <li key={row.row}>Row {row.row} ({row.name || "unnamed"}): {row.reason}</li>)}</ul></details>}
          {compoundImportResult?.duplicates?.length > 0 && <details><summary>Duplicate structures</summary><ul>{compoundImportResult.duplicates.map((row, index) => <li key={`${row.row}-${index}`}>Row {row.row} ({row.name}): {row.reason || "canonical structure duplicate"}</li>)}</ul></details>}
        </div>
        <div className="chemistry-result">
          <div className="panel-heading">
            <PanelTitle icon={Database} title="Saved compound library" />
            <button className="icon-button" type="button" onClick={refreshSaved}><RefreshCw size={17} />Refresh</button>
          </div>
          {savedCompounds.length ? <div className="record-list">{savedCompounds.map((compound) => <article className="record-card" key={compound.id}><strong>{compound.name}</strong><code>{compound.canonical_smiles}</code><small>{compound.source}{compound.source_identifier ? ` · ${compound.source_identifier}` : ""}</small><div className="button-row"><button className="icon-button" type="button" onClick={() => addToScreen(compound)}>Add to screening list</button><button className="icon-button" type="button" onClick={() => removeCompound(compound.id)}>Remove</button></div></article>)}</div> : <EmptyState text="No compounds saved yet" />}
          <p className="eyebrow">Library structures and descriptor metadata are stored with your research records.</p>
        </div>
        <div className="chemistry-result">
          <PanelTitle icon={ListChecks} title="Filter saved compounds" />
          <p className="muted-copy">Set one or more explicit descriptor thresholds. This filters stored RDKit calculations; it does not predict ADMET, toxicity, efficacy, or binding.</p>
          <div className="form-grid">
            <label>Minimum molecular weight (g/mol)<input type="number" min="0" max="5000" step="any" value={screenFilters.min_molecular_weight} onChange={(event) => updateScreenFilter("min_molecular_weight", event.target.value)} /></label>
            <label>Maximum molecular weight (g/mol)<input type="number" min="0.001" max="5000" step="any" value={screenFilters.max_molecular_weight} onChange={(event) => updateScreenFilter("max_molecular_weight", event.target.value)} /></label>
            <label>Maximum calculated LogP<input type="number" min="-20" max="50" step="any" value={screenFilters.max_logp} onChange={(event) => updateScreenFilter("max_logp", event.target.value)} /></label>
            <label>Maximum TPSA (Å²)<input type="number" min="0" max="2000" step="any" value={screenFilters.max_tpsa} onChange={(event) => updateScreenFilter("max_tpsa", event.target.value)} /></label>
            <label>Maximum H-bond donors<input type="number" min="0" max="100" step="1" value={screenFilters.max_h_bond_donors} onChange={(event) => updateScreenFilter("max_h_bond_donors", event.target.value)} /></label>
            <label>Maximum H-bond acceptors<input type="number" min="0" max="100" step="1" value={screenFilters.max_h_bond_acceptors} onChange={(event) => updateScreenFilter("max_h_bond_acceptors", event.target.value)} /></label>
            <label>Maximum rotatable bonds<input type="number" min="0" max="200" step="1" value={screenFilters.max_rotatable_bonds} onChange={(event) => updateScreenFilter("max_rotatable_bonds", event.target.value)} /></label>
          </div>
          <button className="icon-button" type="button" disabled={running || !Object.values(screenFilters).some((value) => value.trim())} onClick={runScreen}>
            <ListChecks size={17} />{running ? "Screening…" : "Screen saved library"}
          </button>
        </div>
      </section>
    </section>
  );
}

function RDPLMIPanel({ onError }) {
  const [records, setRecords] = useState([]);
  const [projects, setProjects] = useState([]);
  const [activeProject, setActiveProject] = useState(null);
  const [workflowPlan, setWorkflowPlan] = useState(null);
  const [workflowRationale, setWorkflowRationale] = useState("");
  const [workflowBusy, setWorkflowBusy] = useState(false);
  const [automationOperations, setAutomationOperations] = useState([]);
  const [workflowRunSelections, setWorkflowRunSelections] = useState({});
  const [workflowCampaignSelection, setWorkflowCampaignSelection] = useState("");
  const [screeningCampaigns, setScreeningCampaigns] = useState([]);
  const [discoveryRuns, setDiscoveryRuns] = useState([]);
  const [candidateShortlist, setCandidateShortlist] = useState([]);
  const [coconutQuery, setCoconutQuery] = useState("");
  const [coconutResults, setCoconutResults] = useState([]);
  const [coconutCatalogAvailable, setCoconutCatalogAvailable] = useState(false);
  const [libraryQuery, setLibraryQuery] = useState("");
  const [libraryResults, setLibraryResults] = useState([]);
  const [candidateReviewNotes, setCandidateReviewNotes] = useState({});
  const [candidateEvidenceRecords, setCandidateEvidenceRecords] = useState({});
  const [candidateEvidenceRelations, setCandidateEvidenceRelations] = useState({});
  const [candidateEvidenceNotes, setCandidateEvidenceNotes] = useState({});
  const [candidateSearchBusy, setCandidateSearchBusy] = useState(false);
  const [investigationStatus, setInvestigationStatus] = useState("");
  const [workspaceBusy, setWorkspaceBusy] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");
  const [recordsError, setRecordsError] = useState("");
  const [projectsError, setProjectsError] = useState("");
  const [saving, setSaving] = useState(false);
  const [discoveryInput, setDiscoveryInput] = useState("");
  const [discoveryType, setDiscoveryType] = useState("unknown");
  const [discoveryTypeConfirmed, setDiscoveryTypeConfirmed] = useState(false);
  const classification = classifyRDPLMIInput(discoveryInput);
  const [form, setForm] = useState({
    knowledge_system: "published_literature",
    rare_disease_name: "",
    botanical_name: "",
    plant_part: "",
    compound_name: "",
    smiles: "",
    target_gene_symbol: "",
    target_uniprot_id: "",
    structure_pdb_id: "",
    evidence_type: "review",
    source_title: "",
    source_url: "",
    evidence_summary: "",
    limitations: "",
  });

  const refresh = useCallback(async () => {
    setRecordsError("");
    setProjectsError("");
    const [recordResult, projectResult] = await Promise.allSettled([listRDPLMIRecords(), listRDPLMIProjects()]);
    if (recordResult.status === "fulfilled") setRecords(recordResult.value);
    else { const message = recordResult.reason?.message || "Could not load RDPLMI evidence records."; setRecordsError(message); onError(message); }
    if (projectResult.status === "fulfilled") {
      setProjects(projectResult.value);
      const selectedId = window.sessionStorage.getItem("rdplmi-active-project-id");
      const selectedProject = projectResult.value.find((project) => project.id === selectedId);
      if (selectedProject) {
        setActiveProject(selectedProject);
        const [runsResult, shortlistResult, workflowResult] = await Promise.allSettled([
          listRDPLMIProjectDiscoveries(selectedProject.id), listRDPLMIProjectShortlist(selectedProject.id), getRDPLMIWorkflow(selectedProject.id),
        ]);
        if (runsResult.status === "fulfilled") setDiscoveryRuns(runsResult.value);
        else setWorkspaceError(runsResult.reason?.message || "Project reopened, but saved discovery runs could not be loaded.");
        if (shortlistResult.status === "fulfilled") setCandidateShortlist(shortlistResult.value.items || []);
        else setWorkspaceError(shortlistResult.reason?.message || "Project reopened, but its saved candidate shortlist could not be loaded.");
        if (workflowResult.status === "fulfilled") { setWorkflowPlan(workflowResult.value); setAutomationOperations(workflowResult.value.mode?.approved_operations || []); }
        else setWorkspaceError(workflowResult.reason?.message || "Project reopened, but its workflow plan could not be loaded.");
      } else if (selectedId) {
        window.sessionStorage.removeItem("rdplmi-active-project-id");
        setActiveProject(null);
        setDiscoveryRuns([]);
        setCandidateShortlist([]);
        setWorkflowPlan(null);
      }
    } else {
      const message = projectResult.reason?.message || "Could not load saved RDPLMI projects.";
      setProjectsError(message);
      setWorkspaceError(message);
    }
  }, [onError]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    let active = true;
    listScreeningCampaigns().then((rows) => { if (active && Array.isArray(rows)) setScreeningCampaigns(rows); }).catch(() => { if (active) setScreeningCampaigns([]); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    getCoconutCatalogStatus().then((status) => { if (active) setCoconutCatalogAvailable(Boolean(status.available)); }).catch(() => { if (active) setCoconutCatalogAvailable(false); });
    return () => { active = false; };
  }, []);

  function update(key, value) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function applyDiscoveryInput() {
    const value = discoveryInput.trim();
    if (!value) return;
    if (["rare_disease", "disease"].includes(discoveryType)) update("rare_disease_name", value);
    else if (discoveryType === "gene_symbol") update("target_gene_symbol", value);
    else if (discoveryType === "uniprot_accession") update("target_uniprot_id", value.toUpperCase());
    else if (discoveryType === "pdb_id") update("structure_pdb_id", value.toUpperCase());
    else if (discoveryType === "compound_name") update("compound_name", value);
    else if (discoveryType === "smiles") update("smiles", value);
    else if (discoveryType === "botanical_name") update("botanical_name", value);
  }

  async function createDiscoveryProject() {
    setWorkspaceBusy(true); setWorkspaceError("");
    setInvestigationStatus("");
    try {
      const value = discoveryInput.trim();
      const project = await createRDPLMIProject({ title: `${labelFor(discoveryType)}: ${value}`.slice(0, 200), objective: "", input_type: discoveryType, input_value: value });
      setProjects((current) => [project, ...current.filter((item) => item.id !== project.id)]);
      window.sessionStorage.setItem("rdplmi-active-project-id", project.id);
      setActiveProject(project); setDiscoveryRuns([]);
      setCandidateShortlist([]);
      const plan = await getRDPLMIWorkflow(project.id); setWorkflowPlan(plan); setAutomationOperations(plan.mode?.approved_operations || []);
      setCoconutResults([]); setLibraryResults([]);
    } catch (error) { setWorkspaceError(error.message || "Could not save the RDPLMI project."); }
    finally { setWorkspaceBusy(false); }
  }

  async function openDiscoveryProject(project) {
    window.sessionStorage.setItem("rdplmi-active-project-id", project.id);
    setActiveProject(project); setWorkspaceError(""); setInvestigationStatus("");
    const [runsResult, shortlistResult, workflowResult] = await Promise.allSettled([
      listRDPLMIProjectDiscoveries(project.id), listRDPLMIProjectShortlist(project.id), getRDPLMIWorkflow(project.id),
    ]);
    if (runsResult.status === "fulfilled") setDiscoveryRuns(runsResult.value);
    else setWorkspaceError(runsResult.reason?.message || "Could not load saved project searches.");
    if (shortlistResult.status === "fulfilled") setCandidateShortlist(shortlistResult.value.items || []);
    else setWorkspaceError(shortlistResult.reason?.message || "Could not load this project's candidate shortlist.");
    if (workflowResult.status === "fulfilled") { setWorkflowPlan(workflowResult.value); setAutomationOperations(workflowResult.value.mode?.approved_operations || []); }
    else setWorkspaceError(workflowResult.reason?.message || "Could not load this project's workflow plan.");
    setCoconutResults([]); setLibraryResults([]);
  }

  async function updateRDPLMIWorkflowMode(mode) {
    if (!activeProject) return;
    const payload = { mode, approved_operations: mode === "automated" ? automationOperations : [], max_jobs: 1, max_runtime_minutes: 30 };
    setWorkflowBusy(true);
    try { const plan = await setRDPLMIWorkflowMode(activeProject.id, payload); setWorkflowPlan(plan); setAutomationOperations(plan.mode?.approved_operations || []); }
    catch (error) { setWorkspaceError(error.message || "Could not update the research mode."); }
    finally { setWorkflowBusy(false); }
  }

  async function reviewRDPLMIStage(stageId, decision) {
    if (!activeProject || workflowRationale.trim().length < 8) return;
    setWorkflowBusy(true);
    try {
      setWorkflowPlan(await reviewRDPLMIWorkflowStage(activeProject.id, stageId, { decision, rationale: workflowRationale.trim() }));
      setWorkflowRationale("");
    } catch (error) { setWorkspaceError(error.message || "Could not save the stage review."); }
    finally { setWorkflowBusy(false); }
  }

  async function attachRDPLMIDiscoveryOutput(stageId) {
    const runId = workflowRunSelections[stageId];
    if (!activeProject || !runId) return;
    setWorkflowBusy(true);
    try { setWorkflowPlan(await attachRDPLMIWorkflowDiscoveryOutput(activeProject.id, stageId, runId)); }
    catch (error) { setWorkspaceError(error.message || "Could not attach this result to the workflow stage."); }
    finally { setWorkflowBusy(false); }
  }

  async function attachRDPLMIScreeningCampaign() {
    if (!activeProject || !workflowCampaignSelection) return;
    setWorkflowBusy(true);
    try {
      const plan = await attachRDPLMIWorkflowResult(activeProject.id, "screening", "screening_campaign", workflowCampaignSelection);
      setWorkflowPlan(plan);
    } catch (error) { setWorkspaceError(error.message || "Could not attach this screening campaign."); }
    finally { setWorkflowBusy(false); }
  }

  async function searchRDPLMICoconut() {
    if (coconutQuery.trim().length < 2) return;
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = await searchReadOnlyCoconutCatalog({ q: coconutQuery.trim(), limit: 20, offset: 0 });
      setCoconutResults(result.items || []);
    } catch (error) {
      setCoconutResults([]);
      setWorkspaceError(error.message || "The configured read-only COCONUT catalog could not be searched.");
    } finally { setCandidateSearchBusy(false); }
  }

  async function searchRDPLMILibrary() {
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = await listCompoundRecords(libraryQuery.trim());
      setLibraryResults(Array.isArray(result) ? result.slice(0, 20) : []);
    } catch (error) {
      setLibraryResults([]);
      setWorkspaceError(error.message || "Your saved compound library could not be searched.");
    } finally { setCandidateSearchBusy(false); }
  }

  async function addRDPLMICandidate(kind, record) {
    if (!activeProject) return;
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = kind === "coconut"
        ? await addRDPLMICoconutCandidate(activeProject.id, record.id)
        : await addRDPLMILibraryCandidate(activeProject.id, record.id);
      setCandidateShortlist(result.items || []);
      setInvestigationStatus(`${result.created ? "Added" : "Already saved"}: ${record.name}. Candidate identity and research relevance still require review.`);
    } catch (error) { setWorkspaceError(error.message || "Could not add this candidate to the project shortlist."); }
    finally { setCandidateSearchBusy(false); }
  }

  async function removeRDPLMICandidateFromProject(candidate) {
    if (!activeProject) return;
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = await removeRDPLMICandidate(activeProject.id, candidate.candidate_id);
      setCandidateShortlist(result.items || []);
    } catch (error) { setWorkspaceError(error.message || "Could not remove this project candidate."); }
    finally { setCandidateSearchBusy(false); }
  }

  async function saveRDPLMICandidateReview(candidate, reviewStatus) {
    if (!activeProject) return;
    const rationale = (candidateReviewNotes[candidate.candidate_id] || "").trim();
    if (rationale.length < 10) {
      setWorkspaceError("Add at least 10 characters explaining this candidate review decision.");
      return;
    }
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = await reviewRDPLMICandidate(activeProject.id, candidate.candidate_id, reviewStatus, rationale);
      setCandidateShortlist(result.items || []);
      setInvestigationStatus(`Saved researcher decision for ${candidate.name}. This does not validate biological activity or therapeutic value.`);
    } catch (error) { setWorkspaceError(error.message || "Could not save the candidate review decision."); }
    finally { setCandidateSearchBusy(false); }
  }

  async function assignRDPLMICandidateFollowup(candidate, targetId) {
    if (!activeProject) return;
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      const result = await assignRDPLMICandidateTarget(activeProject.id, candidate.candidate_id, targetId);
      setCandidateShortlist(result.items || []);
      setInvestigationStatus(targetId
        ? `Assigned ${candidate.name} for researcher-supervised follow-up against ${targetId}. No compound-target interaction was inferred.`
        : `Cleared the planned target follow-up for ${candidate.name}.`);
    } catch (error) { setWorkspaceError(error.message || "Could not update this planned target follow-up."); }
    finally { setCandidateSearchBusy(false); }
  }

  async function linkRDPLMICandidateSource(candidate) {
    if (!activeProject) return;
    const recordId = candidateEvidenceRecords[candidate.candidate_id] || "";
    const relationType = candidateEvidenceRelations[candidate.candidate_id] || "disease_compound_association";
    const interpretation = (candidateEvidenceNotes[candidate.candidate_id] || "").trim();
    if (!recordId || interpretation.length < 10) {
      setWorkspaceError("Select an owned evidence record and add at least 10 characters explaining its relevance.");
      return;
    }
    setCandidateSearchBusy(true); setWorkspaceError("");
    try {
      await linkRDPLMICandidateEvidence(activeProject.id, {
        candidate_id: candidate.candidate_id,
        record_id: recordId,
        relation_type: relationType,
        target_id: relationType === "compound_target_activity" ? candidate.planned_target_followup?.target_id || "" : "",
        researcher_interpretation: interpretation,
      });
      const refreshed = await listRDPLMIProjectShortlist(activeProject.id);
      setCandidateShortlist(refreshed.items || []);
      setInvestigationStatus(`Source record linked to ${candidate.name} for researcher review. The source claim remains unverified.`);
    } catch (error) { setWorkspaceError(error.message || "Could not link this evidence record to the candidate."); }
    finally { setCandidateSearchBusy(false); }
  }

  async function updateProjectConsent(consented) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const updated = await setRDPLMIProjectConsent(activeProject.id, consented);
      setActiveProject(updated); setProjects((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (error) { setWorkspaceError(error.message || "Could not update provider consent."); }
    finally { setWorkspaceBusy(false); }
  }

  async function searchActiveProject() {
    if (!activeProject?.external_data_consent) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const run = await searchRDPLMIProjectLiterature(activeProject.id, activeProject.input_value, 10);
      setDiscoveryRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      if (run.status === "failed") setWorkspaceError("PubMed search failed. The failed attempt and provenance were saved; no results were generated.");
    } catch (error) { setWorkspaceError(error.message || "Could not search PubMed."); }
    finally { setWorkspaceBusy(false); }
  }

  async function resolveActiveDisease() {
    if (!activeProject?.external_data_consent) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const run = await resolveRDPLMIProjectDisease(activeProject.id);
      setDiscoveryRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      if (run.status === "failed") setWorkspaceError("MONDO lookup failed. The failed attempt was saved with provenance; no disease candidate was generated.");
      else if (run.status === "empty") setWorkspaceError("MONDO returned no candidate for this query. No disease identity was selected.");
    } catch (error) { setWorkspaceError(error.message || "Could not search MONDO."); }
    finally { setWorkspaceBusy(false); }
  }

  async function initiateActiveInvestigation() {
    if (!activeProject || (!activeProject.external_data_consent && activeProject.input_type !== "smiles")) return;
    setWorkspaceBusy(true); setWorkspaceError(""); setInvestigationStatus("");
    try {
      const result = await initiateRDPLMIProjectInvestigation(activeProject.id);
      setInvestigationStatus(`${result.status.replaceAll("_", " ")}: ${result.next_action}`);
      setDiscoveryRuns(await listRDPLMIProjectDiscoveries(activeProject.id));
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((item) => item.id === refreshed.id ? refreshed : item)); }
    } catch (error) { setWorkspaceError(error.message || "Could not initiate this research investigation."); }
    finally { setWorkspaceBusy(false); }
  }

  async function saveTargetReview(run, item, review) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      await reviewRDPLMIProjectTarget(activeProject.id, { run_id: run.id, target_id: item.target_id, ...review });
      const updated = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (updated) { setActiveProject(updated); setProjects((current) => current.map((project) => project.id === updated.id ? updated : project)); }
      setInvestigationStatus(`Saved researcher review for ${item.gene_symbol}. This remains a hypothesis and is not a therapeutic recommendation.`);
    } catch (error) { setWorkspaceError(error.message || "Could not save the target review."); }
    finally { setWorkspaceBusy(false); }
  }

  async function discoverActiveDiseaseTargets() {
    if (!activeProject?.external_data_consent || !activeProject?.resolved_disease_identifier) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const run = await discoverRDPLMIProjectTargets(activeProject.id);
      setDiscoveryRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((item) => item.id === refreshed.id ? refreshed : item)); }
      if (run.status === "failed") setWorkspaceError("Open Targets lookup failed. The attempt was saved; no target association was generated.");
      else if (run.status === "empty") setWorkspaceError("Open Targets returned no records for this query; that is not evidence that associations are absent.");
    } catch (error) { setWorkspaceError(error.message || "Could not retrieve disease-target association evidence."); }
    finally { setWorkspaceBusy(false); }
  }

  async function discoverStructuresForTarget(run, item) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const result = await discoverRDPLMITargetStructures(activeProject.id, item.target_id);
      setDiscoveryRuns((current) => [result, ...current.filter((entry) => entry.id !== result.id)]);
      if (result.status === "failed") setWorkspaceError("UniProtKB and RCSB structure searches were unavailable; no structure candidate was generated.");
      else if (result.status === "empty") setWorkspaceError("No protein or PDB candidates were returned. This does not establish that the target has no structure.");
    } catch (error) { setWorkspaceError(error.message || "Could not search protein and structure providers."); }
    finally { setWorkspaceBusy(false); }
  }

  async function selectTargetStructure(run, item) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      await selectRDPLMITargetStructure(activeProject.id, { run_id: run.id, target_id: item.target_id, pdb_id: item.source_identifier });
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((project) => project.id === refreshed.id ? refreshed : project)); }
      setInvestigationStatus(`Selected PDB ${item.source_identifier} as a structure candidate. Chain identity and structure quality still require review.`);
    } catch (error) { setWorkspaceError(error.message || "Could not save the selected structure candidate."); }
    finally { setWorkspaceBusy(false); }
  }

  async function discoverActiveCompound() {
    if (!activeProject?.external_data_consent || activeProject?.input_type !== "compound_name") return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const run = await discoverRDPLMIProjectCompound(activeProject.id);
      setDiscoveryRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((item) => item.id === refreshed.id ? refreshed : item)); }
      if (run.status === "failed" || run.status === "empty") setWorkspaceError(rdplmiPubChemFailureMessage(run.provenance?.failure_category));
    } catch (error) { setWorkspaceError(error.message || "Could not resolve this compound through PubChem."); }
    finally { setWorkspaceBusy(false); }
  }

  async function confirmDiseaseCandidate(identifier) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      const updated = await selectRDPLMIProjectDisease(activeProject.id, identifier);
      setActiveProject(updated); setProjects((current) => current.map((item) => item.id === updated.id ? updated : item));
      setInvestigationStatus(`Disease identity confirmed by researcher: ${updated.resolved_disease_profile?.preferred_name || identifier} (${identifier}).`);
    } catch (error) { setWorkspaceError(error.message || "Could not save the selected disease candidate."); }
    finally { setWorkspaceBusy(false); }
  }

  async function confirmCompoundCandidate(pubchemCid) {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      await selectRDPLMIProjectCompound(activeProject.id, pubchemCid);
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((item) => item.id === refreshed.id ? refreshed : item)); }
      setInvestigationStatus(`Researcher confirmed PubChem CID ${pubchemCid}. Structure preparation remains a separate, reviewable step.`);
    } catch (error) { setWorkspaceError(error.message || "Could not confirm this compound identity candidate."); }
    finally { setWorkspaceBusy(false); }
  }

  async function confirmSmilesCandidate(canonicalIsomericSmiles) {
    if (!activeProject || activeProject.input_type !== "smiles") return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      await selectRDPLMIProjectSmiles(activeProject.id, canonicalIsomericSmiles);
      const refreshed = (await listRDPLMIProjects()).find((project) => project.id === activeProject.id);
      if (refreshed) { setActiveProject(refreshed); setProjects((current) => current.map((item) => item.id === refreshed.id ? refreshed : item)); }
      setInvestigationStatus("Researcher confirmed the locally normalized isomeric SMILES. No external identity source or disease relationship was inferred.");
    } catch (error) { setWorkspaceError(error.message || "Could not confirm this local structure identity."); }
    finally { setWorkspaceBusy(false); }
  }

  async function archiveActiveProject() {
    if (!activeProject) return;
    setWorkspaceBusy(true); setWorkspaceError("");
    try {
      await archiveRDPLMIProject(activeProject.id);
      window.sessionStorage.removeItem("rdplmi-active-project-id");
      setProjects((current) => current.filter((item) => item.id !== activeProject.id));
      setActiveProject(null); setDiscoveryRuns([]);
    } catch (error) { setWorkspaceError(error.message || "Could not archive this project."); }
    finally { setWorkspaceBusy(false); }
  }

  async function attachEvidenceToProject(recordId) {
    if (!activeProject) return;
    try {
      await attachRDPLMIProjectEvidence(activeProject.id, recordId);
      setWorkspaceError("Evidence record linked to the selected project.");
    } catch (error) { setWorkspaceError(error.message || "Could not attach this evidence record."); }
  }

  async function submit(event) {
    event.preventDefault();
    setSaving(true);
    try {
      await createRDPLMIRecord(form);
      setForm((current) => ({ ...current, rare_disease_name: "", source_title: "", source_url: "", evidence_summary: "", limitations: "" }));
      await refresh();
    } catch (error) {
      onError(error.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel-grid rdplmi-workbench">
      <section className="surface rdplmi-discovery" aria-label="RDPLMI discovery workspace">
        <PanelTitle icon={Network} title="Discovery workspace" />
        <p className="muted-copy">Start with a disease, gene, protein, accession, structure, compound, SMILES, or botanical name. Format detection is a hint only; it does not resolve identity or retrieve evidence.</p>
        <div className="rdplmi-discovery-controls">
          <label htmlFor="rdplmi-discovery-input">Discovery input</label>
          <input id="rdplmi-discovery-input" value={discoveryInput} maxLength={4000} onChange={(event) => { const value = event.target.value; setDiscoveryInput(value); setDiscoveryType(classifyRDPLMIInput(value).detectedType); setDiscoveryTypeConfirmed(false); }} placeholder="Disease, gene, UniProt ID, PDB ID, compound, SMILES, or botanical name" />
          <label htmlFor="rdplmi-discovery-type">Detected type (correct if needed)</label>
          <select id="rdplmi-discovery-type" value={discoveryType} onChange={(event) => { setDiscoveryType(event.target.value); setDiscoveryTypeConfirmed(true); }}>
            {RDPLMI_INPUT_TYPES.map((value) => <option key={value} value={value}>{labelFor(value)}</option>)}
          </select>
          <p role="status" className={classification.ambiguous ? "rdplmi-ambiguity" : "muted-copy"}>{classification.reason}</p>
          {discoveryType === "protein_name" && <p className="rdplmi-ambiguity">The current evidence schema has no dedicated protein-name field. Use the gene symbol or UniProt accession when verified.</p>}
          <button className="secondary-button" type="button" disabled={!discoveryInput.trim() || discoveryType === "unknown" || discoveryType === "protein_name" || (classification.ambiguous && !discoveryTypeConfirmed)} onClick={applyDiscoveryInput}>Use in evidence entry</button>
          <button className="primary-button" type="button" disabled={!discoveryInput.trim() || discoveryType === "unknown" || (classification.ambiguous && !discoveryTypeConfirmed) || workspaceBusy} onClick={createDiscoveryProject}>{workspaceBusy ? "Saving project…" : "Create private research project"}</button>
        </div>
        <p className="rdplmi-limit">Create a private project for the selected input type. Disease projects resolve candidate identities before target association retrieval; compound-name projects resolve a PubChem identity candidate. Literature searches are separate. No docking or AI job starts here.</p>
        {workspaceError && <div className="rdplmi-workspace-message" role="alert">{workspaceError}<button className="secondary-button" type="button" onClick={refresh}>Retry loading RDPLMI</button></div>}
        <div className="rdplmi-project-grid">
          <section aria-label="Saved research projects"><h3>Saved projects</h3>{projects.length ? projects.map((project) => <button className={`rdplmi-project-item${activeProject?.id === project.id ? " selected" : ""}`} key={project.id} type="button" onClick={() => openDiscoveryProject(project)}><strong>{project.title}</strong><span>{labelFor(project.input_type)} | {project.input_value}</span><small>Created {new Date(project.created_at).toLocaleString()} | ID {project.id.slice(0, 8)} | {project.resolved_disease_identifier ? `Confirmed ${project.resolved_disease_identifier}` : "Select to load progress"}{activeProject?.id === project.id ? ` | ${discoveryRuns.reduce((total, run) => total + run.result_count, 0)} returned records` : ""}</small></button>) : projectsError ? <p className="muted-copy" role="alert">Projects unavailable: {projectsError}</p> : <EmptyState text="No RDPLMI projects saved" />}</section>
            {activeProject && <section aria-label="Selected research project"><div className="rdplmi-project-heading"><div><h3>{activeProject.title}</h3><p>{labelFor(activeProject.input_type)} | {activeProject.input_value}</p><small>Project ID {activeProject.id} | Created {new Date(activeProject.created_at).toLocaleString()}</small></div><button className="secondary-button" type="button" onClick={archiveActiveProject} disabled={workspaceBusy}>Archive</button></div>
            <p className="rdplmi-project-progress" role="status">{rdplmiProjectProgress(activeProject, discoveryRuns)}</p>
            <section className="rdplmi-orchestrator" aria-label="Persistent research workflow">
              <div className="rdplmi-orchestrator-header"><div><h4>Research workflow</h4><p>Dependency-aware plan across the six MoliDock environments. Each stage requires its real operation output before it can be reviewed as complete.</p></div>
                <label>Research mode<select value={workflowPlan?.mode?.mode || "guided"} disabled={workflowBusy || !workflowPlan} onChange={(event) => updateRDPLMIWorkflowMode(event.target.value)}><option value="manual">Manual Research</option><option value="guided">Guided Research</option><option value="automated" disabled={!automationOperations.length && workflowPlan?.mode?.mode !== "automated"}>Automated Research</option></select></label>
              </div>
              {workflowPlan ? <>
                <details className="rdplmi-automation-permissions"><summary>Automated operation permissions</summary><p>Select allowed operations before enabling Automated Research. This permission records a bounded plan only; execution is not yet submitted from RDPLMI. Consequential decisions still pause for researcher review.</p><div className="rdplmi-operation-list">{workflowPlan.stages.map((stage) => <label key={stage.id}><input type="checkbox" checked={automationOperations.includes(stage.operation_id)} onChange={(event) => setAutomationOperations((current) => event.target.checked ? [...new Set([...current, stage.operation_id])] : current.filter((item) => item !== stage.operation_id))} />{stage.label}</label>)}</div><button className="secondary-button" type="button" disabled={workflowBusy || !automationOperations.length} onClick={() => updateRDPLMIWorkflowMode("automated")}>Enable with these approvals</button></details>
                <div className="rdplmi-review-rationale"><label htmlFor="rdplmi-stage-rationale">Researcher decision rationale</label><textarea id="rdplmi-stage-rationale" rows={2} maxLength={1000} minLength={8} value={workflowRationale} onChange={(event) => setWorkflowRationale(event.target.value)} placeholder="Explain an approval or why an optional branch is skipped." /></div>
                <ol className="rdplmi-stage-grid">{workflowPlan.stages.map((stage) => <li className={`rdplmi-stage-card state-${stage.status}`} key={stage.id}>
                  <div><span className="rdplmi-workflow-state">{labelFor(stage.status)}</span><strong>{stage.label}</strong></div>
                  <p>{stage.reason}</p>
                  <small>{stage.operation_route ? `Existing operation: ${stage.operation_route}` : `Operation capability: ${stage.operation_id}`} · prerequisites: {stage.prerequisites.length ? stage.prerequisites.join(", ") : "none"}</small>
                  {stage.output_reference && <small className="rdplmi-output-reference">Result {stage.output_reference.result_id} · SHA-256 {stage.output_reference.digest_sha256?.slice(0, 16)}… · {stage.output_reference.result_count} records</small>}
                  {stage.review?.rationale && <blockquote>{stage.review.rationale}</blockquote>}
                  {stage.eligible_discovery_capabilities?.length > 0 && <div className="rdplmi-output-attach"><label htmlFor={`rdplmi-output-${stage.id}`}>Attach compatible project result<select id={`rdplmi-output-${stage.id}`} value={workflowRunSelections[stage.id] || ""} onChange={(event) => setWorkflowRunSelections((current) => ({ ...current, [stage.id]: event.target.value }))}><option value="">Select a completed result</option>{discoveryRuns.filter((run) => run.status === "completed" && stage.eligible_discovery_capabilities.includes(run.capability)).map((run) => <option key={run.id} value={run.id}>{run.provider} · {run.capability} · {run.result_count} records · {new Date(run.retrieved_at).toLocaleString()}</option>)}</select></label><button className="secondary-button" type="button" disabled={workflowBusy || !workflowRunSelections[stage.id]} onClick={() => attachRDPLMIDiscoveryOutput(stage.id)}>Attach for scientific review</button></div>}
                  {stage.id === "screening" && <div className="rdplmi-output-attach"><label htmlFor="rdplmi-screening-campaign">Attach completed screening campaign<select id="rdplmi-screening-campaign" value={workflowCampaignSelection} onChange={(event) => setWorkflowCampaignSelection(event.target.value)}><option value="">Select a completed campaign</option>{screeningCampaigns.filter((campaign) => ["completed", "completed_with_failures"].includes(campaign.status)).map((campaign) => <option key={campaign.id} value={campaign.id}>{campaign.title} · {campaign.status} · {new Date(campaign.updated_at).toLocaleString()}</option>)}</select></label><button className="secondary-button" type="button" disabled={workflowBusy || !workflowCampaignSelection || !["ready_for_execution", "stale_reference"].includes(stage.status)} onClick={attachRDPLMIScreeningCampaign}>Attach for scientific review</button></div>}
                  {(stage.status === "awaiting_scientific_review" || stage.status === "awaiting_researcher_approval" || stage.status === "awaiting_input" || stage.status === "ready_for_execution") && <div className="button-row"><button className="secondary-button" type="button" disabled={workflowBusy || workflowRationale.trim().length < 8 || (stage.status === "awaiting_scientific_review" && !stage.output_reference)} onClick={() => reviewRDPLMIStage(stage.id, "approve")}>{stage.status === "awaiting_scientific_review" ? "Approve reviewed output" : "Approve stage"}</button>{stage.status !== "awaiting_scientific_review" && <button className="icon-button" type="button" disabled={workflowBusy || workflowRationale.trim().length < 8} onClick={() => reviewRDPLMIStage(stage.id, "skip")}>Skip with rationale</button>}</div>}
                </li>)}</ol>
                <small className="rdplmi-workflow-guardrail">{workflowPlan.guardrails.join(" ")}</small>
              </> : <p role="status">Loading project workflow…</p>}
            </section>
            <ol className="rdplmi-workflow" aria-label="Evidence-based research workflow">
              {rdplmiResearchWorkflow(activeProject, discoveryRuns).map((step) => <li key={step.id} className={`rdplmi-workflow-step state-${step.state}`}>
                <span className="rdplmi-workflow-state">{labelFor(step.state)}</span>
                <strong>{step.label}</strong>
                <small>{step.detail}</small>
              </li>)}
            </ol>
            {activeProject.investigation_state?.current_stage && <div className="rdplmi-stage-summary"><strong>Investigation: {activeProject.investigation_state.current_stage.replaceAll("_", " ")}</strong><span>{activeProject.investigation_state.status?.replaceAll("_", " ")}</span><small>{activeProject.investigation_state.detail}</small></div>}
            <label className="rdplmi-consent"><input type="checkbox" checked={activeProject.external_data_consent} onChange={(event) => updateProjectConsent(event.target.checked)} disabled={workspaceBusy} /> {rdplmiConsentDescription(activeProject.input_type)}</label>
            <small className="rdplmi-limit">{rdplmiEvidenceLimitations(activeProject.input_type)}</small><p role="status">{investigationStatus}</p>
            {["rare_disease", "disease"].includes(activeProject.input_type) && <><button className="secondary-button" type="button" onClick={initiateActiveInvestigation} disabled={workspaceBusy || (!activeProject.external_data_consent && activeProject.input_type !== "smiles")}>{workspaceBusy ? "Initiating investigation…" : "Initiate Research Investigation"}</button>{activeProject.resolved_disease_identifier && <p className="rdplmi-resolved-disease" role="status">Researcher-selected: <strong>{activeProject.resolved_disease_profile.preferred_name}</strong> · {activeProject.resolved_disease_identifier}. Disease mechanisms and gene associations are not implied.</p>}</>}
            {!["rare_disease", "disease"].includes(activeProject.input_type) && <button className="secondary-button" type="button" onClick={initiateActiveInvestigation} disabled={workspaceBusy || (!activeProject.external_data_consent && activeProject.input_type !== "smiles")}>{workspaceBusy ? "Initiating investigation…" : "Initiate Research Investigation"}</button>}
            {activeProject.resolved_disease_identifier && <button className="secondary-button" type="button" onClick={discoverActiveDiseaseTargets} disabled={workspaceBusy || !activeProject.external_data_consent}>{workspaceBusy ? "Retrieving target associations…" : "Review Open Targets disease associations"}</button>}
            {activeProject.input_type === "compound_name" && <button className="secondary-button" type="button" onClick={discoverActiveCompound} disabled={workspaceBusy || !activeProject.external_data_consent}>{workspaceBusy ? "Resolving compound…" : "Resolve compound identity in PubChem"}</button>}
            <button className="secondary-button" type="button" onClick={searchActiveProject} disabled={workspaceBusy || !activeProject.external_data_consent || activeProject.input_type === "smiles"}>{workspaceBusy ? "Searching…" : "Search PubMed for project input"}</button>
            <section className="rdplmi-candidate-shortlist" aria-label="Project candidate shortlist">
              <div className="panel-heading"><div><h4>Compound candidate shortlist</h4><small>{candidateShortlist.length}/100 saved candidates · private to this research project</small></div></div>
              <p className="muted-copy">COCONUT lookup is optional and available only in explicitly configured SERVER_HOSTED mode. Use LOTUS in the Scientific Data Gateway for public natural-product searches; source records require scientific review.</p>
              <div className="rdplmi-candidate-search">
                <label htmlFor="rdplmi-coconut-query">COCONUT name, identifier, InChIKey, formula, or structure</label>
                <div className="button-row"><input id="rdplmi-coconut-query" value={coconutQuery} maxLength={300} onChange={(event) => setCoconutQuery(event.target.value)} placeholder="Search the read-only natural-product catalog" /><button className="secondary-button" type="button" disabled={candidateSearchBusy || !coconutCatalogAvailable || coconutQuery.trim().length < 2} onClick={searchRDPLMICoconut}>{candidateSearchBusy ? "Searching…" : "Search optional COCONUT"}</button></div>
                <small>Optional server-hosted source only; unavailable in normal ONLINE_ONLY operation. LOTUS public searches are available in the Scientific Data Gateway.</small>
              </div>
              {coconutResults.length > 0 && <div className="rdplmi-candidate-results" aria-label="COCONUT results">
                {coconutResults.map((record) => {
                  const saved = candidateShortlist.some((candidate) => candidate.candidate_id === `coconut:${record.id}`);
                  return <article className="rdplmi-candidate-result" key={record.id}>
                    <div><strong>{record.name}</strong><small>{record.provider} {record.provider_record_id} · release {record.provider_version || "unknown"} · {record.molecular_formula || "formula unavailable"} · {record.molecular_weight ?? "molecular weight unavailable"} g/mol</small><small>{record.occurrence_count || 0} catalog occurrence records · source license {record.license_id || "unreported"}; review release terms before reuse.</small></div>
                    <button className="secondary-button" type="button" disabled={candidateSearchBusy || saved || activeProject.status !== "active"} onClick={() => addRDPLMICandidate("coconut", record)}>{saved ? "In shortlist" : "Add candidate"}</button>
                  </article>;
                })}
              </div>}
              <details className="rdplmi-library-search">
                <summary>Add from my saved compound library</summary>
                <div className="rdplmi-candidate-search"><label htmlFor="rdplmi-library-query">Filter your owner-scoped compounds</label><div className="button-row"><input id="rdplmi-library-query" value={libraryQuery} maxLength={200} onChange={(event) => setLibraryQuery(event.target.value)} placeholder="Compound name or source identifier" /><button className="secondary-button" type="button" disabled={candidateSearchBusy} onClick={searchRDPLMILibrary}>{candidateSearchBusy ? "Searching…" : "Search my library"}</button></div></div>
                {libraryResults.map((record) => {
                  const saved = candidateShortlist.some((candidate) => candidate.candidate_id === `library:${record.id}`);
                  return <article className="rdplmi-candidate-result" key={record.id}><div><strong>{record.name}</strong><small>{record.source || "owner library"}{record.source_identifier ? ` · ${record.source_identifier}` : ""}</small><code>{record.canonical_smiles}</code></div><button className="secondary-button" type="button" disabled={candidateSearchBusy || saved || activeProject.status !== "active"} onClick={() => addRDPLMICandidate("library", record)}>{saved ? "In shortlist" : "Add candidate"}</button></article>;
                })}
                {libraryResults.length === 0 && <small>No library results loaded yet. Search only reads compounds owned by your account.</small>}
              </details>
              {candidateShortlist.length > 0 ? <div className="rdplmi-candidate-results" aria-label="Saved project candidates">
                {candidateShortlist.map((candidate) => <article className="rdplmi-candidate-result" key={candidate.candidate_id}>
                  <div><strong>{candidate.name}</strong><small>{candidate.provider || candidate.source || candidate.source_kind} {candidate.provider_record_id || candidate.source_identifier || candidate.source_record_id} · {candidate.provider_version || "version not reported"} · {candidate.structure_identity_status}</small><small>Researcher review: {candidate.review_status?.replaceAll("_", " ")}</small><code>{candidate.canonical_smiles || "No structure was provided by the source."}</code><small>{candidate.provenance?.limitations}</small>
                    {candidate.source_kind === "read_only_coconut_catalog" && <small>Catalog occurrences are source metadata and are not linked here to the selected disease.</small>}
                    <label className="rdplmi-target-assignment">Planned target follow-up<select value={candidate.planned_target_followup?.target_id || ""} onChange={(event) => assignRDPLMICandidateFollowup(candidate, event.target.value)} disabled={candidateSearchBusy || activeProject.status !== "active" || !activeProject.resolved_disease_identifier}><option value="">No target assigned</option>{Object.entries(activeProject.investigation_state?.target_reviews || {}).filter(([, review]) => review?.approved_for_structure_review).map(([targetId, review]) => <option key={targetId} value={targetId}>{targetId} · {review.classification} · {review.intervention_direction || "direction unknown"}</option>)}</select></label>
                    <small>{candidate.planned_target_followup?.meaning || "Only researcher-approved target associations can be assigned; assignment does not establish compound-target activity."}</small>
                    <details className="rdplmi-evidence-link">
                      <summary>Link owned evidence to this candidate</summary>
                      <label>Source record<select value={candidateEvidenceRecords[candidate.candidate_id] || ""} onChange={(event) => setCandidateEvidenceRecords((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} disabled={candidateSearchBusy || activeProject.status !== "active" || !activeProject.resolved_disease_identifier}><option value="">Select an owned research record</option>{records.map((record) => <option key={record.id} value={record.id}>{record.rare_disease_name} · {record.compound_name || "compound not specified"} · {record.source_title}</option>)}</select></label>
                      <label>Evidence relationship<select value={candidateEvidenceRelations[candidate.candidate_id] || "disease_compound_association"} onChange={(event) => setCandidateEvidenceRelations((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} disabled={candidateSearchBusy || activeProject.status !== "active"}><option value="disease_compound_association">Disease–compound claim</option><option value="compound_target_activity">Compound–target activity</option><option value="botanical_occurrence">Botanical occurrence</option><option value="other">Other source relationship</option></select></label>
                      {(candidateEvidenceRelations[candidate.candidate_id] || "disease_compound_association") === "compound_target_activity" && <small>Requires the approved target selected above and a matching gene or UniProt identifier in the evidence record.</small>}
                      <label>Researcher interpretation<textarea rows={2} maxLength={1500} value={candidateEvidenceNotes[candidate.candidate_id] || ""} onChange={(event) => setCandidateEvidenceNotes((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} placeholder="Explain why this source should be reviewed for this candidate" /></label>
                      <button className="secondary-button" type="button" disabled={candidateSearchBusy || activeProject.status !== "active" || !activeProject.resolved_disease_identifier || !(candidateEvidenceRecords[candidate.candidate_id] || "") || (candidateEvidenceNotes[candidate.candidate_id] || "").trim().length < 10 || ((candidateEvidenceRelations[candidate.candidate_id] || "disease_compound_association") === "compound_target_activity" && !candidate.planned_target_followup?.target_id)} onClick={() => linkRDPLMICandidateSource(candidate)}>Link source for review</button>
                      <small>Exact identity anchors are checked where available. A link records a researcher claim for review; it does not verify causality, compound activity, treatment value, or efficacy.</small>
                      {(candidate.evidence_links || []).map((link) => <div className="rdplmi-linked-evidence" key={link.link_id}><a href={link.source?.url} target="_blank" rel="noreferrer">{link.source?.title || "Source record"}</a><small>{link.relation_type.replaceAll("_", " ")} · {link.evidence_type} · {link.status.replaceAll("_", " ")}</small><small>{link.identity_anchors?.compound} / {link.identity_anchors?.disease}</small></div>)}
                    </details>
                  </div>
                  <div className="rdplmi-candidate-review"><label htmlFor={`rdplmi-review-${candidate.candidate_id}`}>Researcher review rationale</label><textarea id={`rdplmi-review-${candidate.candidate_id}`} minLength={10} maxLength={1500} rows={2} value={candidateReviewNotes[candidate.candidate_id] ?? candidate.researcher_review?.rationale ?? ""} onChange={(event) => setCandidateReviewNotes((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} placeholder="Record why this candidate should be followed up, held, or rejected" />
                    <div className="button-row"><button className="secondary-button" type="button" disabled={candidateSearchBusy || activeProject.status !== "active" || (candidateReviewNotes[candidate.candidate_id] ?? candidate.researcher_review?.rationale ?? "").trim().length < 10} onClick={() => saveRDPLMICandidateReview(candidate, "prioritize_for_followup")}>Prioritize for follow-up</button><button className="secondary-button" type="button" disabled={candidateSearchBusy || activeProject.status !== "active" || (candidateReviewNotes[candidate.candidate_id] ?? candidate.researcher_review?.rationale ?? "").trim().length < 10} onClick={() => saveRDPLMICandidateReview(candidate, "hold")}>Hold</button><button className="secondary-button" type="button" disabled={candidateSearchBusy || activeProject.status !== "active" || (candidateReviewNotes[candidate.candidate_id] ?? candidate.researcher_review?.rationale ?? "").trim().length < 10} onClick={() => saveRDPLMICandidateReview(candidate, "rejected")}>Reject</button><button className="icon-button" type="button" disabled={candidateSearchBusy || activeProject.status !== "active"} onClick={() => removeRDPLMICandidateFromProject(candidate)}>Remove</button></div>
                    {candidate.researcher_review && <small>Reviewed {new Date(candidate.researcher_review.reviewed_at).toLocaleString()} · decision records prioritization only.</small>}
                  </div>
                </article>)}
              </div> : <EmptyState text="No compounds have been shortlisted for this project." />}
            </section>
            {discoveryRuns.map((run) => <RDPLMIDiscoveryRunCard key={run.id} run={run} workspaceBusy={workspaceBusy} onSelectDisease={confirmDiseaseCandidate} onSelectCompound={confirmCompoundCandidate} resolvedCompoundCid={activeProject.investigation_state?.resolved_compound_profile?.pubchem_cid} onSelectSmiles={confirmSmilesCandidate} resolvedSmiles={activeProject.investigation_state?.resolved_compound_profile?.canonical_isomeric_smiles} onReviewTarget={saveTargetReview} onDiscoverStructures={discoverStructuresForTarget} onSelectStructure={selectTargetStructure} externalDataConsent={activeProject.external_data_consent} selectedTargetStructures={activeProject.investigation_state?.selected_target_structures || {}} targetReviews={activeProject.investigation_state?.target_reviews || {}} diseaseName={activeProject.resolved_disease_profile?.preferred_name || activeProject.input_value} />)}
          </section>}
        </div>
        {activeProject && records.length > 0 && <details className="rdplmi-attach"><summary>Attach existing owned evidence to this project</summary>{records.map((record) => <button type="button" key={record.id} onClick={() => attachEvidenceToProject(record.id)}>{record.rare_disease_name} · {record.source_title}</button>)}</details>}
      </section>
      <form className="surface" onSubmit={submit}>
        <details className="rdplmi-advanced"><summary>Advanced Evidence Entry</summary>
        <PanelTitle icon={Network} title="Manual research evidence intake" />
        <p className="muted-copy">Record source-linked research context and explicit limitations. These records are owner-scoped; intake validation does not verify claims or establish efficacy.</p>
        <div className="form-grid">
          <Field label="Rare disease name" required value={form.rare_disease_name} onChange={(value) => update("rare_disease_name", value)} />
          <label>Knowledge system<select value={form.knowledge_system} onChange={(event) => update("knowledge_system", event.target.value)}><option value="published_literature">Published literature</option><option value="IKS">Indian Knowledge System</option><option value="other_traditional_knowledge">Other traditional knowledge</option></select></label>
          <label>Evidence type<select value={form.evidence_type} onChange={(event) => update("evidence_type", event.target.value)}>{["traditional_knowledge_documentation", "ethnobotanical_observation", "in_vitro", "in_vivo", "computational", "clinical", "review", "other"].map((value) => <option key={value} value={value}>{labelFor(value)}</option>)}</select></label>
          <Field label="Botanical name (optional)" value={form.botanical_name} onChange={(value) => update("botanical_name", value)} />
          <Field label="Plant part (optional)" value={form.plant_part} onChange={(value) => update("plant_part", value)} />
          <Field label="Compound name (optional)" value={form.compound_name} onChange={(value) => update("compound_name", value)} />
          <Field label="SMILES (optional)" value={form.smiles} onChange={(value) => update("smiles", value)} />
          <Field label="Target gene (optional)" value={form.target_gene_symbol} onChange={(value) => update("target_gene_symbol", value)} />
          <Field label="UniProt ID (optional)" value={form.target_uniprot_id} onChange={(value) => update("target_uniprot_id", value)} />
          <Field label="PDB ID (optional)" value={form.structure_pdb_id} onChange={(value) => update("structure_pdb_id", value)} />
          <Field label="Source title" required value={form.source_title} onChange={(value) => update("source_title", value)} />
          <Field label="Source URL" required value={form.source_url} onChange={(value) => update("source_url", value)} />
        </div>
        <label>Evidence summary<textarea required minLength={5} maxLength={3000} rows={3} value={form.evidence_summary} onChange={(event) => update("evidence_summary", event.target.value)} /></label>
        <label>Limitations<textarea required minLength={5} maxLength={2000} rows={3} value={form.limitations} onChange={(event) => update("limitations", event.target.value)} placeholder="State what this evidence does not establish." /></label>
        <button className="primary-button" type="submit" disabled={saving}><Network size={18} /><span>{saving ? "Saving record…" : "Save research record"}</span></button>
        </details>
      </form>
      <section className="surface">
        <div className="panel-heading"><PanelTitle icon={Database} title="Saved records" /><button className="icon-button" onClick={refresh}><RefreshCw size={17} />Refresh</button></div>
        {records.length ? <div className="record-list">{records.map((record) => <article className="record-card" key={record.id}><strong>{record.rare_disease_name}</strong><span>{labelFor(record.evidence_type)} · {record.source_title}</span><a href={record.source_url} target="_blank" rel="noreferrer">Open source</a><p>{record.evidence_summary}</p><small>Limitations: {record.limitations}</small></article>)}</div> : recordsError ? <p className="muted-copy" role="alert">Research records unavailable: {recordsError}</p> : <EmptyState text="No research records saved yet" />}
      </section>
    </section>
  );
}

function RDPLMIDiscoveryRunCard({ run, workspaceBusy, onSelectDisease, onSelectCompound, resolvedCompoundCid, onSelectSmiles, resolvedSmiles, onReviewTarget, onDiscoverStructures, onSelectStructure, externalDataConsent = false, selectedTargetStructures = {}, targetReviews = {}, diseaseName = "" }) {
  const pubchemFailure = run.provider === "PubChem" && run.provenance?.failure_category;
  return (
    <details className="rdplmi-run">
      <summary>{run.provider} · {run.capability} · {run.status} · {run.result_count} records</summary>
      <small>Query: {run.query} · Retrieved {new Date(run.retrieved_at).toLocaleString()}</small>
      {pubchemFailure && <p role="status">{rdplmiPubChemFailureMessage(pubchemFailure)}</p>}
      {!pubchemFailure && run.provenance?.failure && <p role="status">Provider detail: {run.provenance.failure}</p>}
      {run.capability === "disease_resolution" && run.results.map((item) => <div key={item.obo_id} className="rdplmi-source-result"><strong>{item.label} · {item.obo_id}</strong>{item.synonyms?.length > 0 && <small>Synonyms: {item.synonyms.join(", ")}</small>}{item.description && <p>{item.description}</p>}<a href={item.source_url} target="_blank" rel="noreferrer">Open MONDO source record</a><button className="secondary-button" type="button" disabled={workspaceBusy} onClick={() => onSelectDisease(item.obo_id)}>Select this disease candidate</button></div>)}
      {run.capability === "disease_target_associations" && run.results.map((item) => <RDPLMITargetReviewCard key={item.target_id} run={run} item={item} saved={targetReviews[item.target_id]} busy={workspaceBusy} onSave={onReviewTarget} onDiscoverStructures={onDiscoverStructures} diseaseName={diseaseName} />)}
      {run.capability === "disease_target_associations" && run.results.filter((item) => targetReviews[item.target_id]?.approved_for_structure_review).map((item) => <button key={`structure-search-${item.target_id}`} className="secondary-button" type="button" disabled={workspaceBusy || !externalDataConsent} onClick={() => onDiscoverStructures(run, item)}>Search UniProt and RCSB PDB for {item.gene_symbol} candidates</button>)}
      {run.capability === "target_structure_candidates" && run.results.map((item, index) => <div className="rdplmi-source-result" key={`${item.mapping_kind}-${item.source_identifier}-${index}`}><a href={item.url} target="_blank" rel="noreferrer">{item.title || item.source_identifier}</a><small>{item.mapping_kind === "pdb_structure_candidate" ? "RCSB PDB structure candidate" : "UniProt protein mapping candidate"} · {item.source_identifier} · {item.organism || item.metadata?.organism || "organism unreported"}</small><small>Target {item.target_id}. Check the sequence, construct, chain mapping, mutations and structure quality at the source.</small>{item.mapping_kind === "pdb_structure_candidate" && <button className="secondary-button" type="button" disabled={workspaceBusy || selectedTargetStructures[item.target_id]?.pdb_id === item.source_identifier} onClick={() => onSelectStructure(run, item)}>{selectedTargetStructures[item.target_id]?.pdb_id === item.source_identifier ? "Selected for review" : "Select PDB candidate for review"}</button>}</div>)}
      {run.capability === "compound_identity_resolution" && run.results.map((item) => <div key={item.pubchem_cid} className="rdplmi-source-result"><a href={item.source_url} target="_blank" rel="noreferrer">PubChem CID {item.pubchem_cid} · {item.name}</a><small>{item.iupac_name || "IUPAC name unavailable"} · {item.molecular_formula || "Formula unavailable"} · {item.molecular_weight ?? "Molecular weight unavailable"} g/mol</small>{item.canonical_smiles && <><small>{item.smiles_representation === "stereochemical" ? "SMILES with stereochemistry as returned by PubChem" : "Connectivity-only SMILES; PubChem response did not include stereochemistry"} ({item.smiles_source_field || "source field unknown"})</small><code>{item.canonical_smiles}</code></>}<p>{item.limitations}</p><button className="secondary-button" type="button" disabled={workspaceBusy || !onSelectCompound} onClick={() => onSelectCompound(item.pubchem_cid)}>{resolvedCompoundCid === item.pubchem_cid ? "Confirmed by researcher" : "Confirm this compound identity"}</button></div>)}
      {run.capability === "smiles_identity_resolution" && run.results.map((item) => <div key={item.canonical_isomeric_smiles} className="rdplmi-source-result"><strong>Locally normalized structure · RDKit {run.provenance?.software_version || "version unavailable"}</strong><small>{item.molecular_formula} · {item.molecular_weight} g/mol · input stereochemistry {item.stereochemistry_present ? "specified and retained" : "unspecified"}</small><code>{item.canonical_isomeric_smiles}</code><p>{item.limitations}</p><button className="secondary-button" type="button" disabled={workspaceBusy || !onSelectSmiles} onClick={() => onSelectSmiles(item.canonical_isomeric_smiles)}>{resolvedSmiles === item.canonical_isomeric_smiles ? "Confirmed by researcher" : "Confirm this structure identity"}</button></div>)}
      {run.capability === "literature_search" || run.capability === "input_term_literature_discovery" ? run.results.map((item) => <div key={item.source_identifier} className="rdplmi-source-result"><a href={item.url} target="_blank" rel="noreferrer">{item.title}</a><small>{item.year || "Year unknown"} · PMID {item.source_identifier}</small>{item.snippet && <p>{item.snippet}</p>}</div>) : null}
      {run.result_count === 0 && !run.provenance?.failure && <p>No records were returned. This is not evidence that an association or compound is absent.</p>}
    </details>
  );
}

function RDPLMITargetReviewCard({ run, item, saved, busy, onSave, onDiscoverStructures, diseaseName }) {
  const [classification, setClassification] = useState(saved?.classification || "associated");
  const [direction, setDirection] = useState(saved?.intervention_direction || "unknown");
  const [rationale, setRationale] = useState(saved?.rationale || "");
  const [structureReview, setStructureReview] = useState(Boolean(saved?.approved_for_structure_review));
  const isDuchenneDystrophin = /duchenne/i.test(diseaseName) && /^DMD$/i.test(item.gene_symbol);
  return <div className="rdplmi-source-result"><a href={item.source_url} target="_blank" rel="noreferrer">{item.gene_symbol} · {item.target_name}</a><small>{item.target_id} · {item.organism} · Open Targets association score {Number(item.association_score).toFixed(3)}</small><p>{item.association_score_interpretation}</p><a href={item.target_source_url} target="_blank" rel="noreferrer">Open target record</a><p>Association evidence only. Classification and therapeutic direction require source review; no inhibition is inferred.</p>{isDuchenneDystrophin && <p className="rdplmi-ambiguity">Duchenne muscular dystrophy is caused by dystrophin deficiency. DMD is the causal deficient gene; association does not support inhibiting dystrophin. Review downstream, compensatory, or restoration strategies separately.</p>}<div className="rdplmi-target-review"><label>Evidence relationship<select value={classification} onChange={(event) => setClassification(event.target.value)}>{["causal", "associated", "biomarker", "downstream", "established_therapeutic", "hypothetical"].map((option) => <option key={option} value={option}>{option.replaceAll("_", " ")}</option>)}</select></label><label>Proposed intervention direction<select value={direction} onChange={(event) => setDirection(event.target.value)}>{["increase", "decrease", "modulate", "unknown"].map((option) => <option key={option} value={option}>{option}</option>)}</select></label><label>Evidence-based rationale<textarea value={rationale} minLength={10} maxLength={1500} onChange={(event) => setRationale(event.target.value)} placeholder="Summarize the supporting evidence and limitations" /></label><label><input type="checkbox" checked={structureReview} onChange={(event) => setStructureReview(event.target.checked)} /> Approve for structure suitability review</label><button className="secondary-button" type="button" disabled={busy || rationale.trim().length < 10} onClick={() => onSave(run, item, { classification, intervention_direction: direction, rationale: rationale.trim(), approved_for_structure_review: structureReview })}>{saved ? "Update review" : "Save target review"}</button>{saved && <small>Reviewed {new Date(saved.reviewed_at).toLocaleString()} · {saved.limitations}</small>}</div></div>;
}

function JobsPanel({ jobs, jobsError = "", jobsLoading = false, selectedJob, onSelect, onRefresh, onCancel, onRetry }) {
  return (
    <section className="surface">
      <div className="panel-heading">
        <PanelTitle icon={Database} title="Docking jobs" />
        <button className="icon-button" onClick={onRefresh}>
          <RefreshCw size={18} />
          <span>Refresh</span>
        </button>
      </div>

      <div className="table-wrap">
        <p className="muted-copy">Queued jobs can be canceled before execution. Running subprocesses can be interrupted by the API worker that owns the process.</p>
        <table>
          <thead>
            <tr>
              <th>Status</th>
              <th>Protein</th>
              <th>Ligand</th>
              <th>Affinity</th>
              <th>Seed</th>
              <th>Batch</th>
              <th>Created</th>
              <th>Action</th>
            </tr>
          </thead>

          <tbody>
            {jobs.map((job) => (
              <tr
                key={job.id}
                className={selectedJob?.id === job.id ? "selected-row" : ""}
                onClick={() => onSelect(job)}
              >
                <td>
                  <StatusBadge status={job.status} />
                </td>
                <td>{job.protein_name}</td>
                <td>{job.ligand_name}</td>
                <td>{job.best_affinity_kcal_mol ?? "--"}</td>
                <td>{job.seed ?? "--"}</td>
                <td>{job.batch_id ? `${job.batch_id.slice(0, 8)} · ${job.batch_index}/${job.batch_size}` : "--"}</td>
                <td>{new Date(job.created_at).toLocaleString()}</td>
                <td>
                  <button
                    className="icon-button"
                    type="button"
                    disabled={!(["queued", "running"].includes(job.status))}
                    onClick={(event) => {
                      event.stopPropagation();
                      onCancel(job.id);
                    }}
                  >
                    {job.status === "running" ? "Cancel running job" : "Cancel queued job"}
                  </button>
                  {(["failed", "canceled"].includes(job.status)) && <button
                    className="icon-button"
                    type="button"
                    onClick={(event) => { event.stopPropagation(); onRetry(job.id); }}
                  >Retry as new job</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {jobsError ? <div className="science-callout" role="alert">Jobs could not be loaded: {jobsError}<button className="secondary-button" type="button" onClick={onRefresh}>Retry</button></div> : jobsLoading && jobs.length === 0 ? <p className="muted-copy" role="status">Loading jobsâ€¦</p> : jobs.length === 0 ? <EmptyState text="No jobs available" /> : null}
      </div>
    </section>
  );
}

function BillingPanel({ user, onError }) {
  async function checkout(plan) {
    try {
      const response = await createCheckout(plan);
      window.location.href = response.checkout_url;
    } catch (error) {
      onError(error.message);
    }
  }

  async function manageBilling() {
    try {
      const response = await createBillingPortal();
      window.location.href = response.portal_url;
    } catch (error) {
      onError(error.message);
    }
  }

  return (
    <section className="billing-grid">
      {[
        ["free", "5 jobs/month", "Included"],
        ["pro", "100 jobs/month", "Subscribe"],
        ["lab", "1000 jobs/month", "Subscribe"],
      ].map(([plan, quota, action]) => (
        <div className="plan-box" key={plan}>
          <h2>{plan}</h2>
          <p>{quota}</p>
          <StatusBadge status={user.plan === plan ? "active" : "available"} />
          <button className="primary-button" disabled={user.plan === plan || plan === "free"} onClick={() => checkout(plan)}>
            <CreditCard size={18} />
            <span>{action}</span>
          </button>
        </div>
      ))}
      {user.plan !== "free" && (
        <div className="plan-box">
          <h2>Manage subscription</h2>
          <p>Update payment details or request cancellation through Stripe’s billing portal.</p>
          <button className="icon-button" onClick={manageBilling}>
            <CreditCard size={18} />
            <span>Open billing portal</span>
          </button>
        </div>
      )}
    </section>
  );
}

function DockingReadiness({ health: systemHealth }) {
  const engine = systemHealth?.engine_capabilities?.autodock_vina;
  const preparationAvailable = Boolean(systemHealth?.capabilities?.receptor_preparation_available);
  const runtimeText = engine?.state === "execution_verified"
    ? "Docking execution verified for this service session"
    : engine?.state === "version_verified"
      ? "Vina detected; the first successful job will verify execution"
      : "Docking runtime unavailable";
  return (
    <div className="docking-readiness" aria-live="polite">
      <p><strong>Docking:</strong> {runtimeText}</p>
      <p><strong>Inputs:</strong> {preparationAvailable ? "Preparation tool available; validate generated structures before use" : "Prepared receptor and ligand PDBQT required"}</p>
      <p className="muted-copy">Runtime detection does not guarantee a successful docking run. Each result records its actual execution and provenance.</p>
    </div>
  );
}

function JobSummary({ job }) {
  return (
    <div className="summary-grid">
      <Metric label="Status" value={<StatusBadge status={job.status} />} />
      <Metric label="Protein" value={job.protein_name} />
      <Metric label="Ligand" value={job.ligand_name} />
      <Metric label="Best affinity" value={job.best_affinity_kcal_mol ? `${job.best_affinity_kcal_mol} kcal/mol` : "--"} />
      <Metric label="Vina random seed" value={job.seed ?? "--"} />
      {job.error_message && <Metric label="Error" value={job.error_message} tone="danger" />}
      {job.warnings?.length > 0 && <Metric label="Warnings" value={job.warnings.join(" ")} tone="warning" />}
    </div>
  );
}

function ContactsTable({ contacts, onSelect = () => {}, selectedContact }) {
  const [interactionFilter, setInteractionFilter] = useState("all");
  const candidateTypes = new Set(["possible_hbond", "ionic_interaction_candidate", "hydrophobic_contact"]);
  const candidates = contacts.filter((contact) => candidateTypes.has(contact.interaction_type));
  const clashes = contacts.filter((contact) => contact.steric_clash_candidate);
  const visibleCandidates = interactionFilter === "all"
    ? candidates
    : candidates.filter((contact) => contact.interaction_type === interactionFilter);

  if (!contacts.length) return <EmptyState text="No contacts parsed yet" />;

  return (
    <div className="contacts-review">
      <p className="muted-copy">Provisional geometry-based candidates only. Donor–acceptor angles, full protonation and aromatic ring geometry are not validated by this screen; these labels do not establish binding interactions.</p>
      {clashes.length > 0 && <p className="warning-banner" role="status">Steric overlap warning: {clashes.length} atom pair{clashes.length === 1 ? "" : "s"} exceed the conservative overlap threshold. Review the pose and atom typing.</p>}
      <div className="project-controls">
        <label>Candidate type
          <select value={interactionFilter} onChange={(event) => setInteractionFilter(event.target.value)}>
            <option value="all">All candidate types</option>
            <option value="possible_hbond">Possible hydrogen bonds</option>
            <option value="ionic_interaction_candidate">Possible ionic contacts</option>
            <option value="hydrophobic_contact">Hydrophobic proximity</option>
          </select>
        </label>
        <span>{visibleCandidates.length} candidate row{visibleCandidates.length === 1 ? "" : "s"}; {contacts.length} raw contact rows</span>
      </div>
      {visibleCandidates.length ? <div className="table-wrap">
        <table>
          <thead><tr><th>Protein residue</th><th>Ligand atom</th><th>Receptor atom</th><th>Distance</th><th>Provisional type and evidence</th></tr></thead>
          <tbody>{visibleCandidates.map((contact, index) => (
            <tr key={`${contact.residue}-${contact.chain}-${contact.residue_number}-${contact.ligand_atom}-${contact.receptor_atom}-${index}`} className={selectedContact === contact ? "contact-row-selected" : ""} onClick={() => onSelect(contact)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(contact); } }} tabIndex={0} aria-selected={selectedContact === contact}>
              <td>{contact.residue} {contact.chain || "—"}{contact.residue_number}</td>
              <td>{contact.ligand_atom}</td><td>{contact.receptor_atom}</td><td>{contact.distance_angstrom} Å</td>
              <td>{contact.interaction_type.replaceAll("_", " ")}<small>{contact.interaction_evidence?.basis || "distance screen only"}</small></td>
            </tr>
          ))}</tbody>
        </table>
      </div> : <EmptyState text="No rows match the selected provisional interaction filter." />}
      <details className="rdplmi-advanced">
        <summary>Advanced analysis: all raw proximity rows ({contacts.length})</summary>
        <p className="muted-copy">Includes generic polar/van der Waals and nearby contacts. Classifications are screening heuristics and are not a validated interaction profiler.</p>
        <div className="table-wrap"><table>
          <thead><tr><th>Protein residue</th><th>Ligand atom</th><th>Receptor atom</th><th>Distance</th><th>Raw class</th><th>Clash flag</th></tr></thead>
          <tbody>{contacts.map((contact, index) => (
            <tr key={`raw-${contact.residue}-${contact.chain}-${contact.residue_number}-${contact.ligand_atom}-${contact.receptor_atom}-${index}`}>
              <td>{contact.residue} {contact.chain || "—"}{contact.residue_number}</td><td>{contact.ligand_atom}</td><td>{contact.receptor_atom}</td>
              <td>{contact.distance_angstrom} Å</td><td>{contact.interaction_type}</td><td>{contact.steric_clash_candidate ? "Warning" : "—"}</td>
            </tr>
          ))}</tbody>
        </table></div>
      </details>
    </div>
  );
}

function FileButtons({ job, onError }) {
  if (!job) return null;

  async function download(kind, filename) {
    try {
      await downloadFile(job.files[kind], filename);
    } catch (error) {
      onError(error.message);
    }
  }

  return (
    <>
      <button className="icon-button" disabled={!job.files?.report} onClick={() => download("report", `${job.id}-report.md`)}>
        <Download size={18} />
        <span>Report</span>
      </button>

      <button className="icon-button" disabled={!job.files?.pose} onClick={() => download("pose", `${job.id}-pose.pdbqt`)}>
        <Download size={18} />
        <span>Pose</span>
      </button>
    </>
  );
}

function FilePicker({ label, file, onChange, required, disabled = false }) {
  return (
    <label className="file-picker">
      <Upload size={18} />
      <span>{file ? file.name : label}</span>
      <input type="file" required={required && !file} disabled={disabled} onChange={(event) => onChange(event.target.files?.[0] || null)} />
    </label>
  );
}

function Field({ label, value, onChange, required = false }) {
  return (
    <label>
      {label}
      <input required={required} value={value} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

function Metric({ label, value, tone = "" }) {
  return (
    <div className={`metric ${tone}`}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function PanelTitle({ icon: Icon, title }) {
  return (
    <div className="panel-title">
      <Icon size={20} />
      <h2>{title}</h2>
    </div>
  );
}

function StatusBadge({ status }) {
  return <span className={`status-badge ${status}`}>{status}</span>;
}

function EmptyState({ text }) {
  return (
    <div className="empty-state">
      <AlertTriangle size={18} />
      <span>{text}</span>
    </div>
  );
}

function labelFor(key) {
  return key
    .split(/[_-]/)
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(" ");
}

function printResearchReport(report, setError) {
  const printWindow = window.open("", "_blank");
  if (!printWindow) {
    setError("Allow the report print window, then choose Save as PDF in your browser print dialog.");
    return;
  }
  printWindow.opener = null;
  printWindow.document.open();
  printWindow.document.write(buildResearchReportPrintHTML(report));
  printWindow.document.close();
  printWindow.setTimeout(() => { printWindow.focus(); printWindow.print(); }, 150);
}

function cleanProteinSequence(value) {
  return value
    .split("\n")
    .filter((line) => !line.trim().startsWith(">"))
    .join("")
    .replace(/[^A-Za-z]/g, "")
    .toUpperCase();
}

function AutoDockPanel({ onCreated, onError }) {
  const [protein, setProtein] = useState("");
  const [compound, setCompound] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e) {
    e.preventDefault();
    setLoading(true);
    try {
      const job = await runAutoDock(protein, compound);
      onCreated(job);
    } catch (err) {
      onError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="surface full-width">
      <PanelTitle icon={Zap} title="Auto-Docking Workflow" />
      <p className="eyebrow" style={{ marginBottom: '20px' }}>
        Enter names to automatically fetch structures from PubChem/RCSB and predict docking grids.
      </p>

      <form onSubmit={handleSubmit} className="docking-form">
        <div className="form-grid">
          <label>
            Target Protein (Name or PDB ID)
            <input
              placeholder="e.g. Mpro or 7BQY"
              value={protein}
              onChange={e => setProtein(e.target.value)}
              required
            />
          </label>
          <label>
            Ligand (Common Name)
            <input
              placeholder="e.g. Paxlovid or Aspirin"
              value={compound}
              onChange={e => setCompound(e.target.value)}
              required
            />
          </label>
        </div>

        <div style={{ marginTop: '20px' }}>
          <button className="primary-button" disabled={loading || !protein || !compound} type="submit">
            <Zap size={18} />
            <span>{loading ? "Fetching & Preparing..." : "Launch Auto-Dock"}</span>
          </button>
        </div>
      </form>

      <div className="toast" style={{ marginTop: '20px', background: '#1a222d', borderColor: '#252b38', color: '#8b99ad' }}>
        <small>
          <strong>Note:</strong> This workflow uses the protein centroid for the docking grid.
          For specific binding pockets, use Manual Docking.
        </small>
      </div>
    </section>
  );
}
