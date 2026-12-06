"""Researcher-facing registry of implemented operations and their real limits."""

from __future__ import annotations

import importlib.util
import shutil

from app.config import Settings
from app.services.coconut_catalog import catalog_schema_available
from app.services.engine_registry import get_engine_registry
from app.services.rdkit_diagnostics import probe_rdkit_capabilities


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def scientific_capability_registry(settings: Settings, engine_registry: dict | None = None) -> dict:
    engines = engine_registry if engine_registry is not None else get_engine_registry(settings)
    vina = next((engine for engine in engines["engines"] if engine["id"] == "autodock_vina"), {})
    openbabel = next((tool for tool in engines.get("preparation_tools", []) if tool.get("id") == "openbabel"), {})
    rdkit_runtime = probe_rdkit_capabilities()
    rdkit_capabilities = {item["id"]: item for item in rdkit_runtime.get("capabilities", [])}
    numpy_ready = _module_available("numpy")
    coconut_path = getattr(settings, "server_coconut_catalog_path", None)
    coconut_ready = bool(coconut_path and catalog_schema_available(coconut_path))

    def rdkit_state(*capability_ids: str) -> str:
        selected = [rdkit_capabilities.get(item, {}) for item in capability_ids]
        if selected and all(item.get("executable") for item in selected):
            return "ready"
        if any(item.get("security_blocked") for item in selected):
            return "security_blocked"
        if not rdkit_runtime.get("installed"):
            return "dependency_unavailable"
        return "runtime_unavailable"

    rdkit_minimization_state = rdkit_state("conformer_generation_forcefield")
    rdkit_qsar_state = rdkit_state("fingerprints_similarity", "molecular_descriptors_lipinski")
    def rdkit_diagnostic(*capability_ids: str) -> str | None:
        for capability_id in capability_ids:
            diagnostic = rdkit_capabilities.get(capability_id, {}).get("detail")
            if diagnostic and rdkit_capabilities.get(capability_id, {}).get("security_blocked"):
                return diagnostic
        return None
    operations = [
        {
            "id": "coconut_read_only_catalog",
            "state": "ready_with_provider_limits" if coconut_ready else "not_configured_or_schema_unavailable",
            "endpoint": "GET /phytochemicals/coconut-local/status; GET /phytochemicals/coconut-local/records",
            "engine": "operator-configured SQLite read-only adapter",
            "input_limit": "one bounded query; at most 100 records per page",
            "resource_control": "read-only connection, query-only mode, validated local schema, parameterized filters, two-second SQLite lock timeout",
            "scope": "catalog identity and source metadata only; no chemistry validation, occurrence evidence, or independent license clearance",
        },
        {
            "id": "rdplmi_candidate_shortlist",
            "state": "ready_with_provider_limits",
            "endpoint": "GET/POST /rdplmi/projects/{id}/shortlist; POST .../shortlist/review",
            "engine": "owner-scoped project investigation state",
            "input_limit": "at most 100 candidates per project; exact source record or owner-owned compound-library record",
            "resource_control": "project ownership checked on every request; archived projects are immutable; no catalog writes; researcher decision and rationale are persisted",
            "scope": "identity and provenance snapshots plus researcher triage only; shortlist inclusion or prioritization is not biological activity, efficacy, or treatment validation",
        },
        {
            "id": "rdplmi_candidate_evidence_links",
            "state": "ready_with_provider_limits",
            "endpoint": "POST /rdplmi/projects/{id}/shortlist/evidence-link",
            "engine": "owner-scoped source-record linkage with exact identifier/string anchors",
            "input_limit": "one owner-owned evidence record per action; at most 100 links per shortlisted candidate",
            "resource_control": "project and evidence-record ownership checks; confirmed disease; approved target required for compound-target activity links; no external fetch or computation",
            "scope": "preserves citation, evidence class, limitations and researcher interpretation; identity anchors do not validate the source claim, biological causality, activity, safety or efficacy",
        },
        {
            "id": "rdplmi_coconut_candidate_lookup",
            "state": "ready_with_provider_limits" if coconut_ready else "not_configured_or_schema_unavailable",
            "endpoint": "POST /rdplmi/projects/{id}/shortlist/coconut",
            "engine": "operator-configured SQLite catalog through read-only, query-only adapter" if coconut_ready else "configured COCONUT catalog unavailable",
            "input_limit": "one exact source-local catalog ID; project shortlist capped at 100 candidates",
            "resource_control": "local catalog is read-only; exact parameterized ID lookup; source record provenance is bounded; project ownership enforced",
            "scope": "catalog identity and source metadata only; no disease-to-compound relationship, botanical occurrence, chemical validation, activity, or independent license clearance is inferred",
        },
        {
            "id": "rdplmi_target_structure_candidates",
            "state": "ready_with_provider_limits",
            "endpoint": "POST /rdplmi/projects/{id}/target-structures; POST .../target-structures/select",
            "engine": "bounded UniProt and RCSB PDB metadata search adapters",
            "input_limit": "one researcher-approved gene target; at most 10 hits per provider; one selected PDB identifier per action",
            "resource_control": "explicit external-data consent; owned active project; confirmed disease; approved target review; bounded provider responses; selected identifiers must originate in the saved project run",
            "scope": "gene-associated protein and structure candidates for researcher review; does not establish exact gene-to-chain mapping, structure quality, binding site, or target causality; no structure download or receptor preparation is triggered",
        },
        {
            "id": "sequence_analysis", "state": "ready", "endpoint": "POST /chemistry/sequence/analyze",
            "engine": "local deterministic Python", "input_limit": "5,000 DNA, RNA, or protein symbols",
            "resource_control": "bounded input; synchronous CPU and RAM are not OS-contained",
            "scope": "composition, GC, six-frame translation, reverse complement and thresholded ORF candidates; canonical protein sequences also receive unmodified-chain average molecular mass and Kyte-Doolittle GRAVY descriptors; ambiguous or noncanonical protein residues suppress those descriptors",
        },
        {
            "id": "openbabel_structure_identity",
            "state": "ready" if openbabel.get("available") and openbabel.get("execution_supported") else "dependency_unavailable",
            "endpoint": "POST /chemistry/structure/identity",
            "engine": openbabel.get("version") or "Open Babel CLI; version detected at operation runtime",
            "input_limit": "one SMILES string up to 4,000 characters",
            "resource_control": "shell-free stdin; 10-second execution timeout; bounded response; no files or persistent reference data",
            "scope": "canonical SMILES, formula, average molecular mass, and InChIKey only; does not calculate logP, TPSA, fingerprints, ADMET, biological activity, or conformers",
        },
        {
            "id": "independent_assay_multiobjective_analysis",
            "state": "ready",
            "endpoint": "POST /discovery/analysis/assays",
            "engine": "bounded deterministic Python statistics and Deb non-dominated sorting",
            "input_limit": "5,000 measurement rows; 500 candidates; up to 10 explicitly selected objectives",
            "resource_control": "complete-case inputs; bounded O(M*N^2) ranking with at most 10 objectives and 500 candidates; owner-scoped persistence",
            "scope": "assay-context-aware normalization, replicate medians, per-group rankings, and optional explicit multiobjective Pareto fronts; no missing-value imputation or universal activity score",
        },
        {
            "id": "independent_assay_hit_selection",
            "state": "ready",
            "endpoint": "POST /discovery/analysis/assays (stage=hit; explicit selection rule)",
            "engine": "bounded deterministic Python statistics",
            "input_limit": "5,000 measurements; 500 candidates; selected endpoint group; minimum 1-100 replicates",
            "resource_control": "threshold applies to one endpoint/context/evidence/unit group; persists input rule and result under the authenticated owner",
            "scope": "reproducible threshold and replicate-count triage from supplied assay measurements; not proof of target engagement, efficacy, safety, or clinical value",
        },
        {
            "id": "rdplmi_assay_analysis_reference",
            "state": "ready",
            "endpoint": "POST/GET /rdplmi/projects/{project_id}/assay-analyses",
            "engine": "owner-scoped project reference to canonical CandidateAnalysisRun",
            "input_limit": "one owned completed assay analysis per link; at most 100 analysis references per project",
            "resource_control": "reference-only handoff with result SHA-256, duplicate detection, source ownership checks, and stale-source detection",
            "scope": "RDPLMI can inspect linked assay evidence; this action does not copy the result or mark any scientific stage complete",
        },
        {
            "id": "independent_parent_analog_assay_comparison",
            "state": "ready",
            "endpoint": "POST /discovery/analysis/assays (stage=optimization; parent and selected groups)",
            "engine": "bounded deterministic per-assay median comparison",
            "input_limit": "5,000 measurements; 500 candidates; one supplied parent; 1-10 selected groups",
            "resource_control": "requires complete candidate coverage and common evidence class; each group retains its own endpoint/context/unit",
            "scope": "reports directional measured changes and within-group potency fold ratios where applicable; no molecule generation, aggregate score, causal SAR claim, or biological validation",
        },
        {
            "id": "independent_assay_lead_selection",
            "state": "ready",
            "endpoint": "POST /discovery/analysis/assays (stage=lead; complete-case objectives and explicit criteria)",
            "engine": "bounded assay grouping, Deb Pareto ranking, and deterministic researcher-defined selection",
            "input_limit": "5,000 measurements; 500 candidates; 2-10 selected assay objectives; minimum 1-100 replicates",
            "resource_control": "complete candidate sets required for every selected objective; bounded O(M*N^2) Pareto ranking; owner-scoped persistence",
            "scope": "selects candidates by maximum Pareto layer and minimum replicates across separate measured objectives; does not infer missing values, mix evidence classes, establish lead quality, or predict efficacy",
        },
        {
            "id": "pairwise_global_alignment", "state": "ready", "endpoint": "POST /chemistry/sequence/align",
            "engine": "bounded Needleman-Wunsch implementation", "input_limit": "500 residues per sequence",
            "resource_control": "bounded quadratic DP; synchronous CPU and RAM are not OS-contained",
            "scope": "bounded global Needleman-Wunsch alignment with fixed match/mismatch/linear-gap scores; exploratory sequence similarity, not a phylogenetic model or functional prediction",
        },
        {
            "id": "pairwise_local_alignment", "state": "ready", "endpoint": "POST /chemistry/sequence/align (alignment_type=local)",
            "engine": "bounded Smith-Waterman dynamic programming", "input_limit": "500 residues per sequence",
            "resource_control": "bounded quadratic DP; synchronous CPU and RAM are not OS-contained",
            "scope": "local sequence similarity with fixed match/mismatch/linear-gap scores and 1-based aligned coordinates; not a database homology search, phylogenetic model, or functional prediction",
        },
        {
            "id": "fastq_quality", "state": "ready", "endpoint": "POST /chemistry/sequence/fastq-quality",
            "engine": "local deterministic Python", "input_limit": "2 MiB, 5,000 four-line reads, 1,000 bases/read",
            "resource_control": "bounded input; synchronous CPU and RAM are not OS-contained",
            "scope": "validation and Phred+33 QC summaries; no trimming, alignment, or calling",
        },
        {
            "id": "fastq_file_quality", "state": "ready", "endpoint": "POST /chemistry/sequence/fastq-file-quality",
            "engine": "bounded local Python parser", "input_limit": "2 MiB compressed upload and 2 MiB expanded FASTQ; 5,000 reads; 1,000 bases/read",
            "resource_control": "in-memory streaming gzip expansion cap; input not retained; no subprocess containment",
            "scope": "strict FASTQ validation and Phred+33 QC only; no adapter trimming, alignment, or variant calling",
        },
        {
            "id": "sanger_ab1_chromatogram", "state": "ready", "endpoint": "POST /chemistry/sequence/sanger-ab1",
            "engine": "bounded local ABIF parser", "input_limit": "25 MiB file; 20,000 called bases; up to 200,000 trace samples per channel; 2,000 displayed points/channel",
            "resource_control": "in-memory parsing; fixed directory/record limits; input not retained; no subprocess",
            "scope": "extracts existing PBAS/PCON/PLOC calls and DATA dye traces; no base calling, variant detection, or reference interpretation",
        },
        {
            "id": "bounded_vcf_snv_validation", "state": "ready", "endpoint": "POST /chemistry/genomics/variants/validate-vcf",
            "engine": "bounded local Python parser", "input_limit": "2 MiB VCF, 5,000 records, 200,000-base user-supplied reference excerpt",
            "resource_control": "bounded synchronous parsing; no OS subprocess containment",
            "scope": "validates biallelic SNV REF alleles and parses simple GT fields; no variant calling, normalization, annotation, or clinical classification",
        },
        {
            "id": "selected_ncbi_gene_summary", "state": "ready", "endpoint": "POST /data-gateway/records/ncbi_gene/{gene_id}",
            "engine": "NCBI E-utilities ESummary", "input_limit": "one positive Gene ID; streamed response bounded to 25 MiB",
            "resource_control": "explicit per-record retrieval; 3/10 second connect/read timeout; shared managed-storage admission",
            "scope": "selected Gene summary JSON with source URL and owner-scoped retention; NCBI terms apply",
        },
        {
            "id": "selected_clinvar_summary", "state": "ready", "endpoint": "POST /data-gateway/records/clinvar/{variation_id}",
            "engine": "NCBI ClinVar E-utilities ESummary", "input_limit": "one positive variation identifier; streamed response bounded to 25 MiB",
            "resource_control": "explicit per-record retrieval; 3/10 second connect/read timeout; shared managed-storage admission",
            "scope": "selected ClinVar summary metadata with source and submitter provenance; not a clinical interpretation",
        },
        {
            "id": "processed_multiomics_exploration", "state": "ready" if numpy_ready else "dependency_unavailable",
            "endpoint": "POST /chemistry/omics/integrate", "engine": "NumPy PCA and sample-level correlation",
            "input_limit": "2–6 processed layers; 40 samples and 300 features/layer; 50,000 total cells",
            "resource_control": "dynamic RAM admission; bounded matrix dimensions; synchronous worker is not OS-contained",
            "scope": "matched-sample exploratory normalization/PCA/correlation; no raw-data processing, batch correction, pathway inference, or causal analysis",
        },
        {
            "id": "processed_matrix_one_way_anova",
            "state": "ready",
            "endpoint": "POST /chemistry/omics/differential",
            "engine": "bounded standard-library classical F distribution and Benjamini-Hochberg adjustment",
            "input_limit": "4-40 samples; 2-10 groups with at least 2 samples/group; 1-300 features; 12,000 cells",
            "resource_control": "finite bounded input; synchronous per-feature arithmetic; input matrix is not retained",
            "scope": "per-feature one-way ANOVA on researcher-supplied processed measurements; not raw RNA-seq count modeling, normalization, batch correction, post-hoc testing, or clinical analysis",
        },
        {
            "id": "processed_matrix_welch_t_test",
            "state": "ready",
            "endpoint": "POST /chemistry/omics/differential (method=welch_t)",
            "engine": "bounded standard-library Welch-Satterthwaite t distribution and Benjamini-Hochberg adjustment",
            "input_limit": "4-40 samples; exactly 2 independent groups with at least 2 samples/group; 1-300 features; 12,000 cells",
            "resource_control": "finite bounded input; synchronous per-feature arithmetic; input matrix is not retained",
            "scope": "two-sided Welch comparisons of processed continuous measurements; no covariate adjustment or raw count modeling",
        },
        {
            "id": "processed_matrix_paired_t_test",
            "state": "ready",
            "endpoint": "POST /chemistry/omics/differential (method=paired_t)",
            "engine": "bounded standard-library paired t distribution and Benjamini-Hochberg adjustment",
            "input_limit": "4-40 samples; exactly 2 groups with at least 2 matched pairs; unique matched pair IDs; 1-300 features",
            "resource_control": "finite bounded input; synchronous per-feature arithmetic; input matrix is not retained",
            "scope": "two-sided paired comparisons of processed continuous measurements; assumes independent pairs and approximately normal paired differences",
        },
        {
            "id": "aligned_antigen_conservation_summary",
            "state": "ready",
            "endpoint": "POST /vaccine/sequence/conservation",
            "engine": "deterministic local aligned-protein column statistics",
            "input_limit": "2-100 researcher-supplied pre-aligned protein sequences; 5,000 columns; 1 MiB FASTA",
            "resource_control": "bounded synchronous parsing and per-column counts; no external calls, persistent reference data, or subprocess",
            "scope": "reports residue frequencies, gap fractions, majority conservation, and Shannon entropy for a supplied alignment; does not align sequences or predict epitope binding, antigenicity, immunogenicity, efficacy, safety, or clinical outcomes",
        },
        {
            "id": "gene_set_overrepresentation", "state": "ready",
            "endpoint": "POST /chemistry/systems-biology/enrichment", "engine": "bounded standard-library hypergeometric test and BH correction",
            "input_limit": "5,000 background identifiers; 1,000 selected; 200 researcher-supplied gene sets",
            "resource_control": "bounded input sizes and membership; lightweight synchronous calculation",
            "scope": "researcher-supplied gene-set enrichment only; no external pathway provider or causal interpretation",
        },
        {
            "id": "molecular_mechanics_minimization",
            "state": rdkit_minimization_state,
            "engine_readiness": {**{key: rdkit_runtime.get(key) for key in ("installed", "importable", "security_blocked", "scientifically_verified", "scientific_validation")}, "executable": rdkit_capabilities.get("conformer_generation_forcefield", {}).get("executable", False), "diagnostic": rdkit_diagnostic("conformer_generation_forcefield")},
            "endpoint": "POST /scientific-jobs/molecular-mechanics (queued); legacy POST /design/minimize", "engine": "RDKit MMFF94/MMFF94s/UFF" if rdkit_runtime.get("installed") else "RDKit unavailable",
            "input_limit": "1 molecule; up to 80 heavy atoms and 300 iterations",
            "resource_control": "persistent owner-scoped queue; atomic shared heavy-job lease; dynamic RAM/storage admission; OS Job Object or POSIX RLIMIT_AS child ceiling; one-thread request",
            "scope": "ETKDGv3 embedding and intramolecular force-field minimization",
        },
        {
            "id": "qsar_ridge",
            "state": rdkit_qsar_state if numpy_ready else "dependency_unavailable",
            "engine_readiness": {**{key: rdkit_runtime.get(key) for key in ("installed", "importable", "security_blocked", "scientifically_verified", "scientific_validation")}, "executable": all(rdkit_capabilities.get(item, {}).get("executable", False) for item in ("fingerprints_similarity", "molecular_descriptors_lipinski")), "numpy_available": numpy_ready, "diagnostic": rdkit_diagnostic("fingerprints_similarity", "molecular_descriptors_lipinski")},
            "endpoint": "POST /scientific-jobs/qsar (queued); legacy POST /qsar/models", "engine": "RDKit Morgan fingerprints + NumPy ridge regression",
            "input_limit": "12–1,000 measured rows; scaffold-separated fit/validation/test",
            "resource_control": "persistent owner-scoped queue; atomic shared heavy-job lease; dynamic RAM/storage admission; OS Job Object or POSIX RLIMIT_AS/RLIMIT_CPU child limits; BLAS thread caps",
            "scope": "bounded IC50/Ki/Kd/EC50 regression; model confidence/applicability domain is empirical software output",
        },
        {
            "id": "molecular_docking",
            "state": "ready" if vina.get("execution_verified") else "engine_unavailable_or_unverified",
            "engine_readiness": {"installed": vina.get("installed", vina.get("executable_detected", False)), "importable": vina.get("importable"), "executable": vina.get("executable", vina.get("version_verified", False)), "security_blocked": vina.get("security_blocked", False), "scientifically_verified": vina.get("scientifically_verified", False), "scientific_validation": vina.get("scientific_validation", "not_assessed"), "job_execution_observed": bool(vina.get("execution_verified"))},
            "endpoint": "POST /dock", "engine": "AutoDock Vina",
            "input_limit": "configured API limits, one persistent global heavy-job lease",
            "resource_control": "subprocess memory containment where supported; thread request bounded; GPU not enforced",
            "scope": "docking score and pose generation for prepared inputs; score is not experimental binding free energy",
        },
        {
            "id": "federated_scientific_search", "state": "ready_with_provider_limits",
            "endpoint": "GET /data-gateway/search", "engine": "PubMed, NCBI Gene/Protein, RCSB PDB, PubChem, ChEMBL, ChEMBL Activities, LOTUS, Europe PMC, Crossref, OpenAlex, UniProtKB adapters",
            "input_limit": "200-character query, up to 10 rows/provider/page, at most 2 pages",
            "resource_control": "request timeouts/retries and bounded result counts; provider rate limits still apply",
            "scope": "metadata search; external providers may be unavailable; full database downloads are not performed",
        },
        {
            "id": "chembl_molecule_search", "state": "ready_with_provider_limits",
            "endpoint": "GET /data-gateway/search?providers=chembl", "engine": "Official public ChEMBL molecule search API",
            "input_limit": "at most 10 molecule metadata records per page; response bounded to 1 MiB",
            "resource_control": "HTTPS, bounded timeout and response, explicit provider selection",
            "scope": "chemical identity and source metadata only; does not establish natural occurrence, assay activity, or drug efficacy",
        },
        {
            "id": "chembl_experimental_activities", "state": "ready_with_provider_limits",
            "endpoint": "GET /data-gateway/search?providers=chembl_activities", "engine": "Official public ChEMBL activity API",
            "input_limit": "at most 10 activity rows per page; molecule, target, assay, endpoint, value, units and document identifiers retained",
            "resource_control": "HTTPS, bounded timeout and response, bounded molecule selection and explicit provider selection",
            "scope": "provider-reported experimental activity rows; assay context must be checked and unlike endpoints must not be combined",
        },
        {
            "id": "lotus_natural_product_search", "state": "ready_with_provider_limits",
            "endpoint": "GET /data-gateway/search?providers=lotus", "engine": "Official LOTUS simple-search API",
            "input_limit": "query capped at 200 characters; records capped at 10 per call; provider response capped at 1 MiB",
            "resource_control": "HTTPS, bounded timeout and response; no local catalogue fallback",
            "scope": "LOTUS natural-product records and linked occurrence context where returned; verify record literature and taxonomy before treating as confirmed occurrence evidence",
        },
        {
            "id": "selected_record_retrieval", "state": "ready_with_provider_limits",
            "endpoint": "POST /data-gateway/records/{provider}/{record_id}",
            "engine": "PubChem SDF, RCSB PDB, NCBI Protein FASTA, UniProtKB FASTA adapters",
            "input_limit": "one selected record, maximum 25 MiB; managed retention quotas apply",
            "resource_control": "stream-size cap, persistent cross-worker storage admission mutex, expiring write reservation, and protected disk reserve",
            "scope": "record-level retrieval only; license notices require record-level review",
        },
        {
            "id": "uploaded_pdb_trajectory_analysis", "state": "ready",
            "endpoint": "POST /trajectory/analyze", "engine": "NumPy PDB multi-model coordinate analyzer",
            "input_limit": "bounded PDB upload; raw and Kabsch-aligned coordinate analysis only",
            "resource_control": "upload size cap; synchronous process not OS-contained",
            "scope": "reports raw and Kabsch-aligned RMSD/RMSF and radius of gyration from uploaded coordinates; does not execute molecular dynamics",
        },
    ]
    for capability in operations:
        capability["available"] = capability["state"] in {"ready", "ready_with_provider_limits"}
    detected = {
        "xtb": shutil.which("xtb") is not None,
        "openmm": _module_available("openmm"),
        "pyscf": _module_available("pyscf"),
        "psi4": _module_available("psi4"),
        "gromacs": shutil.which("gmx") is not None,
        "cp2k": shutil.which("cp2k") is not None,
    }
    return {
        "registry_version": 2,
        "scientific_data_mode": getattr(settings, "scientific_data_mode", "ONLINE_ONLY"),
        "operations": operations,
        "detected_engines_without_enabled_adapters": [
            {
                "id": name,
                "detected": detected[name],
                "installed": detected[name],
                "importable": None,
                "executable": None,
                "security_blocked": None,
                "scientifically_verified": False,
                "scientific_validation": "not_assessed",
                "state": "detected_adapter_not_enabled" if detected[name] else "not_detected",
                "diagnostic": "Presence detection only; runtime execution and scientific validation were not assessed.",
            }
            for name in ("xtb", "openmm", "pyscf", "psi4", "gromacs", "cp2k")
        ],
        "limitations": [
            "Registry availability is local dependency and adapter discovery, not validation of scientific correctness.",
            "No molecular dynamics, quantum chemistry, or QM/MM execution is enabled by this registry.",
        ],
    }
