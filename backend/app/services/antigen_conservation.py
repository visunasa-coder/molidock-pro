"""Conservation summaries for researcher-supplied, already aligned proteins."""

from collections import Counter
import hashlib
import math

VALID_AMINO_ACIDS = set("ACDEFGHIKLMNPQRSTVWY")
MAX_ALIGNMENT_SEQUENCES = 100
MAX_ALIGNMENT_COLUMNS = 5000


def analyze_aligned_protein_fasta(aligned_fasta: str) -> dict:
    if not isinstance(aligned_fasta, str) or not aligned_fasta.strip():
        raise ValueError("Provide an aligned protein FASTA input.")
    if len(aligned_fasta.encode("utf-8")) > 1024 * 1024:
        raise ValueError("Aligned FASTA input is limited to 1 MiB.")

    records: list[tuple[str, list[str]]] = []
    current_id = None
    current_parts: list[str] = []
    for line_number, raw in enumerate(aligned_fasta.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(">"):
            if current_id is not None:
                records.append((current_id, current_parts))
            current_id = line[1:].strip()
            if not current_id:
                raise ValueError(f"FASTA header on line {line_number} is empty.")
            if len(current_id) > 160 or not current_id.isascii() or any(ord(character) < 32 for character in current_id):
                raise ValueError(f"FASTA identifier on line {line_number} must be ASCII and at most 160 characters.")
            current_parts = []
        else:
            if current_id is None:
                raise ValueError(f"Sequence data on line {line_number} appears before a FASTA header.")
            current_parts.append("".join(line.split()).upper())
    if current_id is not None:
        records.append((current_id, current_parts))
    if not 2 <= len(records) <= MAX_ALIGNMENT_SEQUENCES:
        raise ValueError(f"Provide 2 to {MAX_ALIGNMENT_SEQUENCES} aligned protein sequences.")

    identifiers = [identifier for identifier, _ in records]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("FASTA identifiers must be unique.")
    sequences = ["".join(parts) for _, parts in records]
    lengths = {len(sequence) for sequence in sequences}
    if len(lengths) != 1 or not sequences[0]:
        raise ValueError("Sequences must already be aligned and have equal nonzero lengths.")
    alignment_length = len(sequences[0])
    if alignment_length > MAX_ALIGNMENT_COLUMNS:
        raise ValueError(f"Aligned sequences are limited to {MAX_ALIGNMENT_COLUMNS} columns.")
    for identifier, sequence in zip(identifiers, sequences):
        invalid = sorted(set(sequence) - VALID_AMINO_ACIDS - {"-"})
        if invalid:
            raise ValueError(f"Sequence {identifier} contains unsupported symbols: {''.join(invalid)}.")
        if not sequence.replace("-", ""):
            raise ValueError(f"Sequence {identifier} contains only gaps.")

    columns = []
    variable_positions = []
    conservation_values = []
    for zero_index in range(alignment_length):
        residues = [sequence[zero_index] for sequence in sequences]
        counts = Counter(residue for residue in residues if residue != "-")
        if not counts:
            raise ValueError(f"Alignment column {zero_index + 1} contains only gaps.")
        non_gap_count = sum(counts.values())
        highest_count = max(counts.values())
        conservation = highest_count / non_gap_count
        gap_fraction = (len(sequences) - non_gap_count) / len(sequences)
        entropy = -sum((count / non_gap_count) * math.log2(count / non_gap_count) for count in counts.values())
        top_residues = sorted(residue for residue, count in counts.items() if count == highest_count)
        column = {
            "alignment_position": zero_index + 1,
            "consensus_residue": top_residues[0] if len(top_residues) == 1 else None,
            "consensus_tie": len(top_residues) > 1,
            "residue_counts": dict(sorted(counts.items())),
            "non_gap_count": non_gap_count,
            "gap_count": len(sequences) - non_gap_count,
            "gap_fraction": gap_fraction,
            "conservation_fraction": conservation,
            "shannon_entropy_bits": entropy,
        }
        columns.append(column)
        conservation_values.append(conservation)
        if len(counts) > 1 or gap_fraction > 0:
            variable_positions.append(zero_index + 1)

    normalized = "\n".join(f">{identifier}\n{sequence}" for identifier, sequence in zip(identifiers, sequences))
    return {
        "analysis": "aligned_antigen_sequence_conservation",
        "sequence_count": len(sequences),
        "alignment_length": alignment_length,
        "mean_column_conservation_fraction": sum(conservation_values) / len(conservation_values),
        "variable_alignment_positions": variable_positions,
        "columns": columns,
        "input_sha256": hashlib.sha256(normalized.encode("ascii")).hexdigest(),
        "method": {
            "software": "MoliDock Pro deterministic alignment-summary calculation",
            "operation": "per-column residue frequencies, gap fraction, majority conservation, and Shannon entropy",
            "input_requirement": "Sequences must be pre-aligned by the researcher or an explicitly selected alignment tool; this operation does not construct an alignment.",
            "limitations": "Conservation summaries do not predict antigenicity, epitope binding, immunogenicity, vaccine efficacy, safety, or clinical outcomes. Alignment quality and sequence provenance require researcher review.",
        },
    }
