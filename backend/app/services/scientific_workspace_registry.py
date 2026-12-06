"""Authoritative workspace/module metadata for the scientific application shell.

This registry describes existing routes and their evidenced execution scope. It
does not grant access; API authentication, authorization, and quotas remain
enforced by their existing backend dependencies.
"""

from __future__ import annotations

from copy import deepcopy


_MODULES = [
    {"id": "dashboard", "name": "Research dashboard", "workspace_ids": ["docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"], "category": "Research overview", "status": "IMPLEMENTED BUT UNVERIFIED", "operation_ids": [], "inputs": ["authenticated account"], "result_types": ["account-owned job and research summaries"], "rdplmi": True},
    {"id": "docking", "name": "Molecular docking", "workspace_ids": ["docking"], "category": "Docking", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["molecular_docking"], "inputs": ["prepared receptor", "prepared ligand"], "result_types": ["docking job", "poses", "logs"], "rdplmi": True},
    {"id": "viewer", "name": "3D structure viewer", "workspace_ids": ["docking", "modelling"], "category": "Structure review", "status": "IMPLEMENTED BUT UNVERIFIED", "operation_ids": [], "inputs": ["PDB/PDBQT structure", "docking result"], "result_types": ["interactive structure view"], "rdplmi": True},
    {"id": "pockets", "name": "Binding-site analysis", "workspace_ids": ["docking"], "category": "Docking", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["protein structure"], "result_types": ["pocket-specific docking jobs"], "rdplmi": True},
    {"id": "screening", "name": "Virtual screening", "workspace_ids": ["docking", "discovery"], "category": "Screening", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["prepared receptor", "bounded ligand batch"], "result_types": ["screening campaign"], "rdplmi": True},
    {"id": "bioinformatics", "name": "Bioinformatics", "workspace_ids": ["bioinformatics"], "category": "Sequence and omics", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["sequence_analysis", "pairwise_global_alignment", "pairwise_local_alignment", "fastq_quality", "fastq_file_quality", "sanger_ab1_chromatogram", "bounded_vcf_snv_validation", "processed_multiomics_exploration", "gene_set_overrepresentation"], "inputs": ["DNA/RNA/protein sequences", "FASTQ", "AB1", "VCF", "processed matrices"], "result_types": ["sequence summaries", "alignment", "QC", "variant validation", "omics summaries"], "rdplmi": True},
    {"id": "chemistry", "name": "Cheminformatics", "workspace_ids": ["discovery"], "category": "Molecules", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["chembl_molecule_search", "lotus_natural_product_search"], "inputs": ["SMILES", "InChI", "molecular structures", "provider identifiers"], "result_types": ["compound records", "structure files"], "rdplmi": True},
    {"id": "studio", "name": "Design Studio", "workspace_ids": ["discovery"], "category": "Molecules", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["research workflow choices", "molecular structures"], "result_types": ["workflow inputs", "design records"], "rdplmi": True},
    {"id": "design", "name": "Molecular design", "workspace_ids": ["discovery", "modelling"], "category": "Molecules", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["molecular_mechanics_minimization"], "inputs": ["molecular structures", "SMILES"], "result_types": ["edited structures", "minimization jobs"], "rdplmi": True},
    {"id": "hits", "name": "Hit identification", "workspace_ids": ["discovery"], "category": "Candidate assessment", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["chembl_experimental_activities"], "inputs": ["compound identifiers", "assay records", "external datasets"], "result_types": ["candidate analyses", "researcher reviews"], "rdplmi": True},
    {"id": "leads", "name": "Lead identification", "workspace_ids": ["discovery"], "category": "Candidate assessment", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["chembl_experimental_activities"], "inputs": ["external hit candidates", "assay records"], "result_types": ["candidate analyses", "researcher reviews"], "rdplmi": True},
    {"id": "optimization", "name": "Lead optimization", "workspace_ids": ["discovery"], "category": "Candidate assessment", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["molecular_mechanics_minimization", "chembl_experimental_activities"], "inputs": ["lead structures", "analogue structures", "assay records"], "result_types": ["candidate analyses", "design history"], "rdplmi": True},
    {"id": "admet", "name": "ADMET and toxicity", "workspace_ids": ["discovery"], "category": "Candidate assessment", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["SMILES", "compound identifier"], "result_types": ["property evidence", "toxicity assessments"], "rdplmi": True},
    {"id": "qsar", "name": "SAR and QSAR", "workspace_ids": ["discovery"], "category": "Candidate assessment", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["qsar_ridge"], "inputs": ["structures", "activity dataset"], "result_types": ["model and evaluation"], "rdplmi": True},
    {"id": "trajectory", "name": "Trajectory analysis", "workspace_ids": ["modelling"], "category": "Molecular simulation", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["uploaded_pdb_trajectory_analysis"], "inputs": ["multi-model PDB trajectory"], "result_types": ["frame analysis"], "rdplmi": True},
    {"id": "validation", "name": "Scientific validation", "workspace_ids": ["docking", "modelling"], "category": "Results", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["completed scientific jobs"], "result_types": ["validation reports"], "rdplmi": True},
    {"id": "vaccine", "name": "Vaccine design and immunoinformatics", "workspace_ids": ["vaccine"], "category": "Antigen research", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["sequence_analysis"], "inputs": ["antigen FASTA", "pathogen accession"], "result_types": ["sequence QC", "construct records", "evidence reports"], "rdplmi": True},
    {"id": "rdplmi", "name": "RDPLMI research", "workspace_ids": ["rdplmi"], "category": "Research orchestration", "status": "PARTIALLY IMPLEMENTED", "operation_ids": ["rdplmi_candidate_shortlist", "rdplmi_candidate_evidence_links", "rdplmi_target_structure_candidates"], "inputs": ["disease and target evidence", "selected structures", "candidate records"], "result_types": ["owner-scoped research projects", "shortlists", "evidence links"], "rdplmi": True},
    {"id": "research", "name": "AI Research", "workspace_ids": ["docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"], "category": "Research support", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["research question", "authorized evidence"], "result_types": ["research notes", "hypotheses", "reports"], "rdplmi": True},
    {"id": "data", "name": "Scientific Data Gateway", "workspace_ids": ["docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"], "category": "Online data", "status": "VERIFIED LIVE", "operation_ids": ["federated_scientific_search", "chembl_molecule_search", "chembl_experimental_activities", "lotus_natural_product_search", "selected_record_retrieval"], "inputs": ["scientific query", "provider record identifier"], "result_types": ["provider-specific records", "selected structure or sequence"], "rdplmi": True},
    {"id": "jobs", "name": "Scientific jobs", "workspace_ids": ["docking", "bioinformatics", "discovery", "modelling", "vaccine", "rdplmi"], "category": "Results", "status": "PARTIALLY IMPLEMENTED", "operation_ids": [], "inputs": ["authenticated job ownership"], "result_types": ["job status", "logs", "result files"], "rdplmi": True},
]

_WORKSPACES = [
    {"id": "docking", "name": "Molecular Docking", "description": "Protein and ligand preparation, docking, screening, pose review, and structural analysis.", "icon": "Atom", "default_module": "docking"},
    {"id": "bioinformatics", "name": "Bioinformatics", "description": "Sequence analysis, sequencing QC, variants, processed omics, pathways, and biological statistics.", "icon": "Dna", "default_module": "bioinformatics"},
    {"id": "discovery", "name": "Drug Discovery", "description": "Chemical records, natural products, screening, hit and lead assessment, optimization, and ADMET.", "icon": "Pill", "default_module": "chemistry"},
    {"id": "modelling", "name": "Molecular Modelling", "description": "Molecular design, supported minimization, structure review, and trajectory analysis.", "icon": "Waves", "default_module": "design"},
    {"id": "vaccine", "name": "Vaccine Design and Immunoinformatics", "description": "Antigen sequence research, evidence review, epitope planning, and construct workflows.", "icon": "Syringe", "default_module": "vaccine"},
    {"id": "rdplmi", "name": "RDPLMI", "description": "Owner-scoped multidisciplinary research organization with optional reuse of scientific evidence.", "icon": "Network", "default_module": "rdplmi"},
]


def scientific_workspace_registry(scientific_registry: dict, *, include_rdplmi: bool = True) -> dict:
    """Return workspace navigation metadata joined to runtime operation evidence."""
    operations = {item.get("id"): item for item in scientific_registry.get("operations", [])}
    modules = []
    for module in _MODULES:
        if not include_rdplmi and module["id"] == "rdplmi":
            continue
        item = deepcopy(module)
        if not include_rdplmi:
            item["workspace_ids"] = [workspace_id for workspace_id in item["workspace_ids"] if workspace_id != "rdplmi"]
        linked = [operations[op] for op in item["operation_ids"] if op in operations]
        item["capabilities"] = [
            {"id": op.get("id"), "status": op.get("state"), "available": op.get("available", False)}
            for op in linked
        ]
        if item["status"] == "VERIFIED LIVE" and not linked:
            item["status"] = "IMPLEMENTED BUT UNVERIFIED"
        item["capability_summary"] = (
            f"{sum(bool(op.get('available')) for op in linked)} of {len(linked)} linked operations available"
            if linked else "No linked runtime operation in the capability registry"
        )
        item["subscription"] = "Existing endpoint subscription/quota policy applies"
        item["file_formats"] = []
        item["prerequisites"] = []
        item["resource_requirements"] = "Use the linked operation limits; see capability registry"
        item["execution_capability"] = "Execution claims are limited to linked runtime operations"
        item["export_capabilities"] = []
        modules.append(item)
    workspaces = []
    for workspace in _WORKSPACES:
        if not include_rdplmi and workspace["id"] == "rdplmi":
            continue
        item = deepcopy(workspace)
        item["modules"] = [module["id"] for module in modules if item["id"] in module["workspace_ids"]]
        item["module_count"] = len(item["modules"])
        available = sum(
            any(capability["available"] for capability in module["capabilities"])
            for module in modules if module["id"] in item["modules"]
        )
        item["available_module_count"] = available
        item["availability"] = "available_with_limits" if available else "no_linked_operation_available"
        workspaces.append(item)
    return {"modules": modules, "workspaces": workspaces}


