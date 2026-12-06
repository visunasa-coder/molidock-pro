import json
import html
from pathlib import Path
import re

from app.config import get_settings
from app.models import VaccineProject
from app.services.files import write_managed_text


def write_vaccine_artifacts(project: VaccineProject, output_dir: Path, *, storage_settings=None) -> dict[str, str]:
    settings = storage_settings or get_settings()
    output_dir.mkdir(parents=True, exist_ok=True)
    result_path = output_dir / "result.json"
    report_path = output_dir / "report.md"
    antigen_path = output_dir / "antigen.fasta"
    construct_path = output_dir / "construct.fasta"
    dna_path = output_dir / "construct-dna.fasta"

    result = project.result_json or {}
    construct = result.get("construct") or {}
    write_managed_text(result_path, json.dumps(result, indent=2), owner_id=project.user_id, purpose="vaccine-result-json", settings=settings)
    write_managed_text(
        antigen_path, f">{fasta_header(project.source_accession or project.name)}\n{wrap(project.sequence)}\n",
        owner_id=project.user_id, purpose="vaccine-antigen-fasta", settings=settings,
    )
    if construct.get("proteinFasta"):
        write_managed_text(construct_path, construct["proteinFasta"] + "\n", owner_id=project.user_id, purpose="vaccine-construct-fasta", settings=settings)
    if construct.get("dnaFasta"):
        write_managed_text(dna_path, construct["dnaFasta"] + "\n", owner_id=project.user_id, purpose="vaccine-construct-dna-fasta", settings=settings)
    write_managed_text(report_path, build_markdown_report(project), owner_id=project.user_id, purpose="vaccine-research-report", settings=settings)

    return {
        "report": str(report_path),
        "resultJson": str(result_path),
        "antigenFasta": str(antigen_path),
        "constructFasta": str(construct_path) if construct_path.exists() else "",
        "dnaFasta": str(dna_path) if dna_path.exists() else "",
    }


def build_markdown_report(project: VaccineProject) -> str:
    result = project.result_json or {}
    profile = result.get("sequenceProfile") or {}
    analysis = result.get("analysisProvenance") or {}
    predictors = analysis.get("predictors") or {}
    candidates = result.get("candidates") or []
    construct = result.get("construct") or {}
    blast = result.get("blast") or {}
    lines = [
        f"# MoliDock Pro Vaccine Design Report: {markdown_text(project.name)}",
        "",
        "## Provenance",
        f"- Project ID: {project.id}",
        f"- Source accession: {markdown_text(project.source_accession or 'user supplied')}",
        f"- Antigen length: {len(project.sequence)} aa",
        f"- Project status: {project.status}",
        "",
        "## Analysis Provenance",
        f"- Analysis time (UTC): {analysis.get('analyzedAtUtc', 'not recorded')}",
        f"- Input sequence SHA-256: {analysis.get('inputSequenceSha256', 'not recorded')}",
    ]
    for key, label in (
        ("mhcI", "MHC-I"),
        ("mhcII", "MHC-II"),
        ("bcell", "B-cell"),
        ("mhcIProcessing", "MHC-I processing"),
    ):
        predictor = predictors.get(key)
        if predictor:
            lines.append(
                f"- {label}: {markdown_text(predictor.get('provider', 'not recorded'))} / "
                f"{markdown_text(predictor.get('method', 'not recorded'))}"
            )
            if predictor.get("alleles"):
                lines.append(f"  - Alleles: {markdown_text(', '.join(map(str, predictor['alleles'])))}")
            if predictor.get("peptideLength") is not None:
                lines.append(f"  - Peptide length: {predictor['peptideLength']} aa")
            if predictor.get("rankThresholdPercent") is not None:
                lines.append(f"  - Rank threshold: {predictor['rankThresholdPercent']}%")
    ranking = analysis.get("candidateRanking") or {}
    if ranking:
        lines.extend(
            [
                f"- Candidate ranking: {markdown_text(ranking.get('name', 'not recorded'))}",
                f"- Ranking formula: {markdown_text(ranking.get('formula', 'not recorded'))}",
                f"- Ranking limitation: {markdown_text(ranking.get('limitations', 'not recorded'))}",
            ]
        )
    if analysis.get("softwareVersionLimitation"):
        lines.append(f"- Version provenance: {markdown_text(analysis['softwareVersionLimitation'])}")

    lines.extend([
        "",
        "## Sequence Profile",
        f"- Molecular weight: {profile.get('molecularWeightDa', 'not calculated')} Da",
        f"- Estimated pI: {profile.get('estimatedPI', 'not calculated')}",
        f"- GRAVY: {profile.get('gravy', 'not calculated')}",
        f"- Estimated charge at pH 7: {profile.get('estimatedChargePH7', 'not calculated')}",
        "",
        "## Predictor Summary",
    ])
    for key, label in (
        ("mhcI", "IEDB MHC-I"),
        ("mhcII", "IEDB MHC-II"),
        ("processing", "IEDB MHC-I processing"),
        ("bcell", "IEDB B-cell"),
    ):
        prediction = result.get(key)
        if prediction:
            count = prediction.get("totalPredictions", prediction.get("regionCount", 0))
            lines.append(
                f"- {label}: {count} outputs using {prediction.get('method', 'provider default')}"
            )

    lines.extend(["", "## Ranked Candidates"])
    if candidates:
        lines.extend(
            [
                "| Type | Allele | Range | Sequence | Rank % | Composite |",
                "|---|---|---:|---|---:|---:|",
            ]
        )
        for item in candidates[:50]:
            item_range = markdown_text(f"{item.get('start')}-{item.get('end')}")
            lines.append(
                f"| {markdown_text(item.get('type'))} | {markdown_text(item.get('allele') or '-')} | "
                f"{item_range} | {markdown_text(item.get('sequence'))} | "
                f"{item.get('rankPercent') if item.get('rankPercent') is not None else '-'} | "
                f"{item.get('compositeScore')} |"
            )
    else:
        lines.append("No ranked candidates are available.")

    if construct:
        lines.extend(
            [
                "",
                "## Construct",
                f"- Selected epitopes: {construct.get('epitopeCount')}",
                f"- Protein length: {len(construct.get('proteinSequence', ''))} aa",
                f"- DNA length: {len(construct.get('dnaSequence', ''))} nt",
                f"- GC content: {construct.get('gcPercent')}%",
                "",
                "```text",
                construct.get("proteinSequence", ""),
                "```",
            ]
        )

    if blast:
        lines.extend(
            [
                "",
                "## NCBI BLAST",
                f"- RID: {markdown_text(blast.get('rid', ''))}",
                f"- Status: {markdown_text(blast.get('status', ''))}",
                f"- Returned hits: {len(blast.get('hits', []))}",
            ]
        )

    lines.extend(
        [
            "",
            "## Required External Validation",
            "- Verify conservation across target strains and exclude clinically significant human homology.",
            "- Run validated antigenicity, allergenicity, and toxicity models under their applicable licenses.",
            "- Calculate population coverage with an authoritative HLA frequency dataset.",
            "- Validate construct expression, folding, accessibility, immunogenicity, safety, and efficacy experimentally.",
            "- Use protein-protein docking or immune simulation only with tools appropriate to those tasks; AutoDock Vina is not a substitute.",
            "",
            "## Scientific Limitations",
            "- Predictor scores prioritize candidates and do not establish protection or clinical efficacy.",
            "- Sequence liability flags are deterministic rules, not allergenicity or toxicity predictions.",
            "- The reverse-translated DNA uses fixed preferred codons and is not vendor-grade expression optimization.",
        ]
    )
    return "\n".join(lines) + "\n"


def wrap(sequence: str, width: int = 70) -> str:
    return "\n".join(sequence[index : index + width] for index in range(0, len(sequence), width))


def fasta_header(value: str) -> str:
    """Return one safe FASTA header token; user text cannot create new records."""
    token = re.sub(r"[^A-Za-z0-9_.:-]+", "_", str(value)).strip("._:-")
    return token[:100] or "antigen"


def markdown_text(value: object) -> str:
    """Render untrusted report metadata as a single escaped Markdown text value."""
    text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(value))
    text = html.escape(text, quote=False)
    return re.sub(r"([\\`*{}\[\]()#+.!|~-])", r"\\\1", text)
