import json
import html
from pathlib import Path
import re

from app.config import get_settings
from app.models import DockingJob
from app.services.files import write_managed_text


def _markdown_text(value: object) -> str:
    """Escape untrusted display values without changing the stored result JSON."""
    text = html.escape(str(value), quote=False)
    text = " ".join(text.splitlines())
    return re.sub(r"([\\`*_{}\[\]()!|])", r"\\\1", text)


def generate_reports(
    job: DockingJob,
    result: dict,
    report_path: Path,
    json_path: Path,
    *,
    result_status: str | None = None,
    storage_settings=None,
) -> None:
    modes = result.get("modes", [])
    contacts = result.get("contacts", [])
    warnings = result.get("warnings", [])
    best = result.get("best_affinity_kcal_mol")
    provenance = result.get("provenance") or {}
    hashes = provenance.get("input_sha256") or {}
    parameters = provenance.get("parameters") or {}
    software = provenance.get("software") or {}

    lines = [
        f"# MoliDock Pro Docking Report: {_markdown_text(job.ligand_name)} vs {_markdown_text(job.protein_name)}",
        "",
        "## Summary",
        f"- Job ID: {job.id}",
        f"- Protein: {_markdown_text(job.protein_name)}",
        f"- Ligand: {_markdown_text(job.ligand_name)}",
        f"- Status: {result_status or job.status.value}",
        f"- Best affinity: {best if best is not None else 'unavailable'} kcal/mol",
        "",
        "## Computational Provenance",
        f"- Engine: {_markdown_text(software.get('engine') or result.get('engine') or 'not recorded')}",
        f"- Engine version: {_markdown_text(software.get('version') or 'not reported by executable')}",
        f"- Protein input SHA-256: {_markdown_text(hashes.get('protein') or 'not recorded')}",
        f"- Ligand input SHA-256: {_markdown_text(hashes.get('ligand') or 'not recorded')}",
        f"- Grid center (A): {_markdown_text(parameters.get('center_x', 'not recorded'))}, "
        f"{_markdown_text(parameters.get('center_y', 'not recorded'))}, {_markdown_text(parameters.get('center_z', 'not recorded'))}",
        f"- Grid size (A): {_markdown_text(parameters.get('size_x', 'not recorded'))}, "
        f"{_markdown_text(parameters.get('size_y', 'not recorded'))}, {_markdown_text(parameters.get('size_z', 'not recorded'))}",
        f"- Exhaustiveness: {_markdown_text(parameters.get('exhaustiveness', 'not recorded'))}",
        f"- Requested modes: {_markdown_text(parameters.get('num_modes', 'not recorded'))}",
        f"- CPU allocation: {_markdown_text(parameters.get('cpu', 'not recorded'))}",
        f"- Vina random seed: {_markdown_text(parameters.get('seed', 'not recorded'))}",
        "",
        "## Docking Modes",
    ]

    if modes:
        lines.extend(["| Mode | Affinity (kcal/mol) | RMSD LB | RMSD UB |", "|---:|---:|---:|---:|"])
        for mode in modes:
            lines.append(
                f"| {mode.get('mode')} | {mode.get('affinity_kcal_mol')} | "
                f"{mode.get('rmsd_lb', '')} | {mode.get('rmsd_ub', '')} |"
            )
    else:
        lines.append("No docking modes were parsed.")

    lines.extend(["", "## Geometric Contact Screen"])
    if contacts:
        lines.extend(
            [
                "| Residue | Ligand Atom | Receptor Atom | Distance (A) | Type |",
                "|---|---|---|---:|---|",
            ]
        )
        for contact in contacts[:50]:
            residue = _markdown_text(
                f"{contact.get('residue')} {contact.get('chain')}{contact.get('residue_number')}"
            )
            lines.append(
                f"| {residue} | {_markdown_text(contact.get('ligand_atom'))} | "
                f"{_markdown_text(contact.get('receptor_atom'))} | "
                f"{_markdown_text(contact.get('distance_angstrom'))} | "
                f"{_markdown_text(contact.get('interaction_type'))} |"
            )
    else:
        lines.append("No close receptor-ligand contacts were detected by the simple geometric screen.")

    lines.extend(
        [
            "",
            "## Scientific Notes",
            "- Docking scores are model outputs, not binding constants or clinical efficacy evidence.",
            "- Protein protonation, ligand tautomer state, grid placement, cofactors, waters, and receptor flexibility can change results.",
            "- The contact table is a lightweight geometric screen. Use a validated interaction profiler before publication.",
        ]
    )

    if warnings:
        lines.extend(["", "## Warnings"])
        lines.extend(f"- {_markdown_text(warning)}" for warning in warnings)

    settings = storage_settings or get_settings()
    write_managed_text(report_path, "\n".join(lines) + "\n", owner_id=getattr(job, "user_id", None), purpose="docking-report", settings=settings)
    write_managed_text(json_path, json.dumps(result, indent=2), owner_id=getattr(job, "user_id", None), purpose="docking-result-json", settings=settings)

