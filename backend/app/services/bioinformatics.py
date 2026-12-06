"""Bounded, deterministic sequence analysis independent of remote services."""

from collections import Counter
import math
import re
import struct

from app.services.vaccine_design import estimate_isoelectric_point


MAX_SEQUENCE_LENGTH = 5000
MAX_ALIGNMENT_LENGTH = 500
MAX_FASTQ_BYTES = 2 * 1024 * 1024
MAX_FASTQ_RECORDS = 5000
MAX_FASTQ_READ_LENGTH = 1000
MAX_VCF_BYTES = 2 * 1024 * 1024
MAX_VCF_VARIANTS = 5000
MAX_VARIANT_REFERENCE_LENGTH = 200_000
MAX_SANGER_AB1_BYTES = 25 * 1024 * 1024
MAX_SANGER_BASES = 20_000
MAX_CHROMATOGRAM_POINTS = 200_000
MAX_CHROMATOGRAM_OUTPUT_POINTS = 2_000
DNA_ALPHABET = set("ACGTRYSWKMBDHVN")
RNA_ALPHABET = set("ACGURYSWKMBDHVN")
PROTEIN_ALPHABET = set("ACDEFGHIKLMNPQRSTVWYBXZJUO")
CODONS = {
    "TTT":"F","TTC":"F","TTA":"L","TTG":"L","TCT":"S","TCC":"S","TCA":"S","TCG":"S",
    "TAT":"Y","TAC":"Y","TAA":"*","TAG":"*","TGT":"C","TGC":"C","TGA":"*","TGG":"W",
    "CTT":"L","CTC":"L","CTA":"L","CTG":"L","CCT":"P","CCC":"P","CCA":"P","CCG":"P",
    "CAT":"H","CAC":"H","CAA":"Q","CAG":"Q","CGT":"R","CGC":"R","CGA":"R","CGG":"R",
    "ATT":"I","ATC":"I","ATA":"I","ATG":"M","ACT":"T","ACC":"T","ACA":"T","ACG":"T",
    "AAT":"N","AAC":"N","AAA":"K","AAG":"K","AGT":"S","AGC":"S","AGA":"R","AGG":"R",
    "GTT":"V","GTC":"V","GTA":"V","GTG":"V","GCT":"A","GCC":"A","GCA":"A","GCG":"A",
    "GAT":"D","GAC":"D","GAA":"E","GAG":"E","GGT":"G","GGC":"G","GGA":"G","GGG":"G",
}

# Average residue masses (Da) for an unmodified peptide chain. Add one water
# molecule for the N/C termini. Ambiguous and noncanonical residues are not
# assigned guessed masses.
PROTEIN_RESIDUE_MASS_DA = {
    "A":71.0788, "R":156.1875, "N":114.1038, "D":115.0886, "C":103.1388,
    "E":129.1155, "Q":128.1307, "G":57.0519, "H":137.1411, "I":113.1594,
    "L":113.1594, "K":128.1741, "M":131.1926, "F":147.1766, "P":97.1167,
    "S":87.0782, "T":101.1051, "W":186.2132, "Y":163.1760, "V":99.1326,
}
KYTE_DOOLITTLE_HYDROPATHY = {
    "I":4.5, "V":4.2, "L":3.8, "F":2.8, "C":2.5, "M":1.9, "A":1.8,
    "G":-0.4, "T":-0.7, "S":-0.8, "W":-0.9, "Y":-1.3, "P":-1.6,
    "H":-3.2, "E":-3.5, "Q":-3.5, "D":-3.5, "N":-3.5, "K":-3.9, "R":-4.5,
}
WATER_MASS_DA = 18.0153


def normalize_sequence(raw: str, molecule_type: str) -> str:
    if molecule_type not in {"dna", "rna", "protein"}:
        raise ValueError("Molecule type must be exactly 'dna', 'rna', or 'protein'")
    if not isinstance(raw, str) or len(raw) > MAX_SEQUENCE_LENGTH + 512:
        raise ValueError(f"Sequence input exceeds the {MAX_SEQUENCE_LENGTH}-character limit")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if lines and lines[0].startswith(">"):
        lines = lines[1:]
    sequence = re.sub(r"\s+", "", "".join(lines)).upper()
    if not sequence or len(sequence) > MAX_SEQUENCE_LENGTH:
        raise ValueError(f"Sequence must contain 1–{MAX_SEQUENCE_LENGTH} residues")
    alphabet = DNA_ALPHABET if molecule_type == "dna" else RNA_ALPHABET if molecule_type == "rna" else PROTEIN_ALPHABET
    invalid = sorted(set(sequence) - alphabet)
    if invalid:
        raise ValueError(f"Sequence contains invalid {molecule_type.upper()} symbols: {''.join(invalid)}")
    return sequence


def analyze_sequence(raw: str, molecule_type: str) -> dict:
    sequence = normalize_sequence(raw, molecule_type)
    counts = Counter(sequence)
    output = {
        "sequence": sequence,
        "molecule_type": molecule_type,
        "length": len(sequence),
        "composition": {key: counts[key] for key in sorted(counts)},
        "composition_percent": {key: round(counts[key] * 100 / len(sequence), 3) for key in sorted(counts)},
        "method": {"name": "deterministic sequence composition", "limitations": "Sequence statistics do not predict structure, function, immunogenicity, or clinical outcome."},
    }
    if molecule_type in {"dna", "rna"}:
        canonical = sum(counts[base] for base in ("ACGT" if molecule_type == "dna" else "ACGU"))
        output["gc_content_percent"] = round(100 * (counts["G"] + counts["C"]) / canonical, 3) if canonical else None
        output["ambiguous_base_count"] = len(sequence) - canonical
        coding_dna = sequence.replace("U", "T")
        reverse = coding_dna.translate(str.maketrans("ACGT", "TGCA"))[::-1]
        frames = {}
        for strand, strand_sequence in (("+", coding_dna), ("-", reverse)):
            for frame in range(3):
                codons = [strand_sequence[i:i + 3] for i in range(frame, len(strand_sequence) - 2, 3)]
                frames[f"{strand}{frame + 1}"] = "".join(CODONS.get(codon, "X") for codon in codons)
        output["translation_frames"] = frames
        output["translation_frame_1"] = frames["+1"]
        output["reverse_complement"] = reverse if molecule_type == "dna" else reverse.replace("T", "U")
        output["open_reading_frames"] = _find_orfs(frames, minimum_amino_acids=10)
        output["translation_note"] = "Standard genetic code; translation_frame_1 reports forward frame 1 only, while translation_frames contains all six frames. ORFs are frame-based ATG-to-stop candidates, not gene predictions. Ambiguous codons translate as X."
    else:
        canonical = all(residue in PROTEIN_RESIDUE_MASS_DA for residue in sequence)
        output["protein_properties"] = {
            "average_molecular_weight_da": round(sum(PROTEIN_RESIDUE_MASS_DA[residue] for residue in sequence) + WATER_MASS_DA, 3) if canonical else None,
            "gravy_kyte_doolittle": round(sum(KYTE_DOOLITTLE_HYDROPATHY[residue] for residue in sequence) / len(sequence), 3) if canonical else None,
            "theoretical_isoelectric_point_ph": round(estimate_isoelectric_point(sequence), 3) if canonical else None,
            "canonical_residue_count": len(sequence) if canonical else sum(residue in PROTEIN_RESIDUE_MASS_DA for residue in sequence),
            "properties_available": canonical,
            "mass_assumption": "Unmodified, linear peptide with free N- and C-termini; average residue masses plus one water molecule.",
            "hydropathy_scale": "Kyte-Doolittle; GRAVY is the arithmetic mean over sequence positions.",
            "isoelectric_point_method": "Theoretical pI from bisection on a Henderson-Hasselbalch residue-charge model using the existing MoliDock peptide pKa set; assumes an unmodified linear peptide with free termini and no structure-dependent pKa shifts.",
            "limitations": "Descriptors are unavailable for sequences containing ambiguous or noncanonical residues. Molecular weight excludes post-translational modifications, bound cofactors, processing, and terminal blocking; GRAVY is a sequence-level descriptor, not a solubility or membrane-localization prediction; theoretical pI is method-dependent and is not an experimental measurement.",
        }
    return output


def analyze_fastq_quality(raw: str) -> dict:
    """Validate a bounded four-line FASTQ excerpt and summarize Phred+33 quality."""
    if not isinstance(raw, str) or not raw:
        raise ValueError("FASTQ input must not be empty.")
    try:
        raw_bytes = raw.encode("ascii")
    except UnicodeEncodeError:
        raise ValueError("FASTQ input must contain ASCII sequence and quality characters.") from None
    if len(raw_bytes) > MAX_FASTQ_BYTES:
        raise ValueError("FASTQ text exceeds the 2 MiB analysis limit.")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    if not lines or len(lines) % 4:
        raise ValueError("FASTQ must contain complete four-line records.")
    count = len(lines) // 4
    if count > MAX_FASTQ_RECORDS:
        raise ValueError(f"FASTQ is limited to {MAX_FASTQ_RECORDS} reads per request.")

    read_lengths: list[int] = []
    cycle_quality_sums: list[int] = []
    cycle_counts: list[int] = []
    total_bases = total_quality = q20_bases = q30_bases = gc_bases = canonical_bases = ambiguous_bases = 0
    for offset in range(0, len(lines), 4):
        header, sequence, plus, quality = lines[offset:offset + 4]
        record_number = offset // 4 + 1
        if not header.startswith("@") or not header[1:].strip():
            raise ValueError(f"FASTQ record {record_number} has an invalid @ header.")
        if not plus.startswith("+"):
            raise ValueError(f"FASTQ record {record_number} is missing its + separator.")
        if plus[1:].strip() and plus[1:].strip().split()[0] != header[1:].split()[0]:
            raise ValueError(f"FASTQ record {record_number} has a separator identifier that does not match its header.")
        if not sequence or len(sequence) != len(quality):
            raise ValueError(f"FASTQ record {record_number} sequence and quality lengths must match and be nonzero.")
        if len(sequence) > MAX_FASTQ_READ_LENGTH:
            raise ValueError(f"FASTQ read length exceeds the {MAX_FASTQ_READ_LENGTH}-base limit.")
        sequence = sequence.upper()
        invalid = sorted(set(sequence) - DNA_ALPHABET)
        if invalid:
            raise ValueError(f"FASTQ record {record_number} contains invalid DNA symbols: {''.join(invalid)}")
        if any(not 33 <= ord(character) <= 126 for character in quality):
            raise ValueError(f"FASTQ record {record_number} has an invalid Phred+33 quality character.")
        read_lengths.append(len(sequence))
        for cycle, (base, quality_character) in enumerate(zip(sequence, quality)):
            q_score = ord(quality_character) - 33
            if cycle == len(cycle_quality_sums):
                cycle_quality_sums.append(0)
                cycle_counts.append(0)
            cycle_quality_sums[cycle] += q_score
            cycle_counts[cycle] += 1
            total_bases += 1
            total_quality += q_score
            q20_bases += q_score >= 20
            q30_bases += q_score >= 30
            if base in "ACGT":
                canonical_bases += 1
                gc_bases += base in "GC"
            else:
                ambiguous_bases += 1
    return {
        "record_count": count,
        "base_count": total_bases,
        "read_length": {"minimum": min(read_lengths), "maximum": max(read_lengths), "mean": round(sum(read_lengths) / count, 3)},
        "mean_phred33_quality": round(total_quality / total_bases, 3),
        "q20_base_percent": round(100 * q20_bases / total_bases, 3),
        "q30_base_percent": round(100 * q30_bases / total_bases, 3),
        "gc_percent_canonical_bases": round(100 * gc_bases / canonical_bases, 3) if canonical_bases else None,
        "ambiguous_base_count": ambiguous_bases,
        "mean_quality_by_cycle_phred33": [round(total / n, 3) for total, n in zip(cycle_quality_sums, cycle_counts)],
        "quality_encoding": "Phred+33 (explicit assumption; encoding is not inferred)",
        "method": {"name": "strict four-line FASTQ read-quality summary", "limitations": "Does not trim adapters, align reads, call variants, or infer the quality encoding. Analyze a representative bounded excerpt; this is not a complete sequencing workflow."},
    }


def analyze_sanger_ab1(raw: bytes) -> dict:
    """Extract base calls, quality, peak positions, and bounded processed traces from ABIF."""
    if not isinstance(raw, bytes) or len(raw) < 30:
        raise ValueError("AB1 input is empty or truncated.")
    if len(raw) > MAX_SANGER_AB1_BYTES:
        raise ValueError("AB1 file exceeds the 25 MiB analysis limit.")
    if raw[:4] != b"ABIF":
        raise ValueError("Sanger chromatogram must use the ABIF/AB1 format.")
    header = struct.unpack_from(">H4sI2H3I", raw, 4)
    entry_size, entry_count, directory_offset = header[4], header[5], header[7]
    if not 28 <= entry_size <= 256 or not 1 <= entry_count <= 10_000:
        raise ValueError("AB1 directory header has invalid entry bounds.")
    if directory_offset < 30 or directory_offset + entry_size * entry_count > len(raw):
        raise ValueError("AB1 directory points outside the uploaded file.")

    tags: dict[str, tuple[int, int, int, bytes]] = {}
    for index in range(entry_count):
        start = directory_offset + index * entry_size
        if start + 28 > len(raw):
            raise ValueError("AB1 directory entry is truncated.")
        name, number, element_type, element_size, element_count, data_size, data_offset, _handle = struct.unpack_from(">4sI2H4I", raw, start)
        if data_size > MAX_SANGER_AB1_BYTES or element_size == 0 or element_count > MAX_CHROMATOGRAM_POINTS:
            raise ValueError("AB1 directory entry exceeds supported bounds.")
        key = name.decode("ascii", errors="strict") + str(number)
        if key not in {"PBAS1", "PBAS2", "PCON1", "PCON2", "PLOC1", "PLOC2", "FWO_1", *(f"DATA{number}" for number in range(1, 13))}:
            continue
        payload_offset = start + 20 if data_size <= 4 else data_offset
        if payload_offset < 0 or payload_offset + data_size > len(raw):
            raise ValueError(f"AB1 tag {key} points outside the uploaded file.")
        payload = raw[payload_offset:payload_offset + data_size]
        if data_size != element_size * element_count:
            raise ValueError(f"AB1 tag {key} has an inconsistent element size.")
        tags[key] = (element_type, element_size, element_count, payload)

    base_tag = tags.get("PBAS2") or tags.get("PBAS1")
    if base_tag is None:
        raise ValueError("AB1 file does not contain base-called sequence data (PBAS1/PBAS2).")
    try:
        sequence = base_tag[3].decode("ascii").rstrip("\x00").upper()
    except UnicodeDecodeError:
        raise ValueError("AB1 base-call tag contains non-ASCII data.") from None
    if not sequence or len(sequence) > MAX_SANGER_BASES or set(sequence) - set("ACGTNRYKMSWBDHV"):
        raise ValueError("AB1 base calls are empty, exceed 20,000 bases, or contain unsupported symbols.")

    quality_tag = tags.get("PCON2") or tags.get("PCON1")
    qualities = list(quality_tag[3]) if quality_tag is not None else None
    if qualities is not None and len(qualities) != len(sequence):
        raise ValueError("AB1 base-call and quality lengths do not match.")
    peak_tag = tags.get("PLOC2") or tags.get("PLOC1")
    peak_locations = None
    if peak_tag is not None:
        if peak_tag[1] != 4 or peak_tag[2] != len(sequence):
            raise ValueError("AB1 peak-location data is inconsistent with base calls.")
        peak_locations = list(struct.unpack(f">{peak_tag[2]}i", peak_tag[3]))
        if any(point < 0 or point >= MAX_CHROMATOGRAM_POINTS for point in peak_locations):
            raise ValueError("AB1 peak location falls outside the supported trace range.")

    order_tag = tags.get("FWO_1")
    order = order_tag[3].decode("ascii", errors="strict").rstrip("\x00").upper() if order_tag else ""
    if len(order) != 4 or set(order) - set("ACGT") or len(set(order)) != 4:
        raise ValueError("AB1 dye-channel order is missing or invalid.")
    data_number = 9 if all(f"DATA{number}" in tags for number in range(9, 13)) else 1
    trace_channels = {}
    trace_length = None
    for channel_index, base in enumerate(order):
        trace_tag = tags.get(f"DATA{data_number + channel_index}")
        if trace_tag is None:
            continue
        if trace_tag[1] != 2:
            raise ValueError(f"AB1 processed trace channel {base} does not use 16-bit samples.")
        values = struct.unpack(f">{trace_tag[2]}h", trace_tag[3])
        if trace_length is None:
            trace_length = len(values)
        elif trace_length != len(values):
            raise ValueError("AB1 trace channels have inconsistent sample counts.")
        if len(values) > MAX_CHROMATOGRAM_POINTS:
            raise ValueError("AB1 trace exceeds the 200,000-sample limit.")
        stride = max(1, math.ceil(len(values) / MAX_CHROMATOGRAM_OUTPUT_POINTS))
        trace_channels[base] = [values[index] for index in range(0, len(values), stride)]
    trace_stride = max(1, math.ceil((trace_length or 0) / MAX_CHROMATOGRAM_OUTPUT_POINTS))
    if trace_length and not trace_channels:
        raise ValueError("AB1 file has no supported trace channels.")

    quality_summary = None
    if qualities is not None:
        quality_summary = {
            "minimum": min(qualities), "maximum": max(qualities),
            "mean": round(sum(qualities) / len(qualities), 3),
            "q20_base_percent": round(100 * sum(value >= 20 for value in qualities) / len(qualities), 3),
            "q30_base_percent": round(100 * sum(value >= 30 for value in qualities) / len(qualities), 3),
        }
    return {
        "sequence": sequence, "base_count": len(sequence), "quality_values_phred": qualities,
        "quality_summary": quality_summary, "peak_locations_zero_based": peak_locations,
        "trace": {"dye_channel_order": order, "sample_count": trace_length or 0, "sample_stride": trace_stride, "channels": trace_channels},
        "method": {"name": "bounded ABIF/AB1 base-call and chromatogram extraction", "limitations": "Extracts already-called bases and recorded per-base quality; it does not run base calling, infer variants, or validate against a reference. Trace arrays are downsampled for display, while peak locations retain the original sample coordinates."},
    }


def analyze_small_variant_vcf(raw: str, reference_sequence: str, contig: str | None = None) -> dict:
    """Validate a bounded, single-contig VCF SNV excerpt against a supplied reference.

    This is a research QC/parser, not a variant caller or clinical annotator.
    Only biallelic single-nucleotide substitutions are interpreted.
    """
    if not isinstance(raw, str) or not raw:
        raise ValueError("VCF input must not be empty.")
    try:
        encoded = raw.encode("ascii")
    except UnicodeEncodeError:
        raise ValueError("VCF input must contain ASCII text.") from None
    if len(encoded) > MAX_VCF_BYTES:
        raise ValueError("VCF input exceeds the 2 MiB analysis limit.")
    if not isinstance(reference_sequence, str) or len(reference_sequence) > MAX_VARIANT_REFERENCE_LENGTH + 1024:
        raise ValueError("Reference sequence exceeds the 200,000-base limit.")
    reference_lines = [line.strip() for line in reference_sequence.splitlines() if line.strip() and not line.startswith(">")]
    reference = re.sub(r"\s+", "", "".join(reference_lines)).upper()
    if not reference or len(reference) > MAX_VARIANT_REFERENCE_LENGTH or set(reference) - DNA_ALPHABET:
        raise ValueError("Reference sequence exceeds the 200,000-base limit.")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    columns = None
    selected_contig = contig
    seen_positions: set[tuple[str, int]] = set()
    variants = []
    record_count = 0
    skipped = {"filtered": 0, "non_snv_or_multiallelic": 0, "other_contig": 0}
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if line.startswith("##"):
            continue
        if line.startswith("#CHROM"):
            columns = line.split("\t")
            if len(columns) < 8 or columns[:8] != ["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO"]:
                raise ValueError(f"VCF header line {line_number} has invalid required columns.")
            if len(columns) > 8 and (len(columns) < 10 or columns[8] != "FORMAT" or any(not sample for sample in columns[9:]) or len(set(columns[9:])) != len(columns[9:])):
                raise ValueError(f"VCF header line {line_number} has invalid sample columns.")
            continue
        if line.startswith("#"):
            continue
        if columns is None:
            raise ValueError("VCF is missing a #CHROM header line.")
        record_count += 1
        if record_count > MAX_VCF_VARIANTS:
            raise ValueError(f"VCF is limited to {MAX_VCF_VARIANTS} records per request.")
        fields = line.split("\t")
        if len(fields) < 8 or (len(columns) > 8 and len(fields) != len(columns)) or (len(columns) == 8 and len(fields) != 8):
            raise ValueError(f"VCF record line {line_number} has fewer than 8 columns.")
        chrom, pos_text, identifier, ref, alt, quality, filter_value, info = fields[:8]
        try:
            position = int(pos_text)
        except ValueError:
            raise ValueError(f"VCF record line {line_number} has an invalid position.") from None
        if not chrom or position < 1:
            raise ValueError(f"VCF record line {line_number} has an invalid contig or position.")
        if selected_contig is None:
            selected_contig = chrom
        if chrom != selected_contig:
            skipped["other_contig"] += 1
            continue
        if filter_value not in {"PASS", "."}:
            skipped["filtered"] += 1
            continue
        if len(ref) != 1 or len(alt) != 1 or alt in {".", "*"} or "," in alt or ref not in "ACGT" or alt not in "ACGT":
            skipped["non_snv_or_multiallelic"] += 1
            continue
        key = (chrom, position)
        if key in seen_positions:
            raise ValueError(f"VCF contains duplicate position {chrom}:{position}.")
        seen_positions.add(key)
        if position > len(reference):
            raise ValueError(f"VCF position {chrom}:{position} is outside the supplied reference.")
        reference_base = reference[position - 1]
        if reference_base != ref:
            raise ValueError(f"VCF REF mismatch at {chrom}:{position}: record has {ref}, reference has {reference_base}.")
        try:
            qual = float(quality) if quality not in {".", ""} else None
        except ValueError:
            raise ValueError(f"VCF record line {line_number} has invalid QUAL.") from None
        if qual is not None and (qual < 0 or not math.isfinite(qual)):
            raise ValueError(f"VCF record line {line_number} has invalid QUAL.")
        sample_genotypes = []
        if len(fields) > 9:
            format_keys = fields[8].split(":")
            gt_index = format_keys.index("GT") if "GT" in format_keys else None
            if gt_index is not None:
                for sample_name, sample_value in zip(columns[9:], fields[9:]):
                    values = sample_value.split(":")
                    genotype = values[gt_index] if gt_index < len(values) else "."
                    if not genotype or not re.fullmatch(r"[01.]+(?:[/|][01.]+)*", genotype):
                        raise ValueError(f"VCF sample {sample_name} has an unsupported or malformed GT at {chrom}:{position}.")
                    sample_genotypes.append({"sample": sample_name, "GT": genotype})
        variants.append({"contig": chrom, "position_1based": position, "id": None if identifier == "." else identifier,
                         "ref": ref, "alt": alt, "quality": qual, "filter": filter_value,
                         "genotypes": sample_genotypes, "effect": "single-nucleotide substitution; consequence not annotated"})
    if columns is None:
        raise ValueError("VCF is missing a #CHROM header line.")
    return {"record_count": len(variants), "contig": selected_contig, "variants": variants, "skipped_records": skipped,
            "reference_length": len(reference), "reference_validation": "each emitted REF base matched the researcher-supplied reference",
            "method": {"name": "bounded VCF SNV validation", "limitations": "No variant calling, normalization, annotation, phasing, indel/SV interpretation, or clinical classification. Variants on other contigs and non-SNV records are counted as skipped. A dot FILTER is retained as unfiltered input, not independently quality-confirmed."}}


def _find_orfs(frames: dict[str, str], minimum_amino_acids: int) -> list[dict]:
    candidates = []
    for frame, peptide in frames.items():
        start = None
        for index, amino_acid in enumerate(peptide + "*"):
            if start is None and amino_acid == "M":
                start = index
            if amino_acid == "*" and start is not None:
                segment = peptide[start:index]
                if len(segment) >= minimum_amino_acids:
                    candidates.append({"frame": frame, "start_codon_index_1based": start * 3 + int(frame[1]), "end_codon_index_1based": index * 3 + int(frame[1]) + 2, "amino_acid_length": len(segment), "protein_sequence": segment})
                start = None
    return candidates


def global_align(first_raw: str, second_raw: str, molecule_type: str) -> dict:
    first = normalize_sequence(first_raw, molecule_type)
    second = normalize_sequence(second_raw, molecule_type)
    if len(first) > MAX_ALIGNMENT_LENGTH or len(second) > MAX_ALIGNMENT_LENGTH:
        raise ValueError(f"Global alignment is limited to {MAX_ALIGNMENT_LENGTH} residues per sequence")
    rows = len(first) + 1
    cols = len(second) + 1
    score = [[0] * cols for _ in range(rows)]
    trace = [[0] * cols for _ in range(rows)]
    match_score, mismatch_score, gap_score = 2, -1, -2
    for i in range(1, rows):
        score[i][0] = i * gap_score
        trace[i][0] = 1
    for j in range(1, cols):
        score[0][j] = j * gap_score
        trace[0][j] = 2
    for i in range(1, rows):
        for j in range(1, cols):
            diagonal = score[i - 1][j - 1] + (match_score if first[i - 1] == second[j - 1] else mismatch_score)
            up = score[i - 1][j] + gap_score
            left = score[i][j - 1] + gap_score
            best = max(diagonal, up, left)
            score[i][j] = best
            trace[i][j] = 0 if diagonal == best else 1 if up == best else 2
    aligned_first = []
    aligned_second = []
    i, j = len(first), len(second)
    while i or j:
        direction = trace[i][j]
        if i and j and direction == 0:
            aligned_first.append(first[i - 1]); aligned_second.append(second[j - 1]); i -= 1; j -= 1
        elif i and (j == 0 or direction == 1):
            aligned_first.append(first[i - 1]); aligned_second.append("-"); i -= 1
        else:
            aligned_first.append("-"); aligned_second.append(second[j - 1]); j -= 1
    aligned_first.reverse(); aligned_second.reverse()
    a, b = "".join(aligned_first), "".join(aligned_second)
    paired = [(x, y) for x, y in zip(a, b) if x != "-" and y != "-"]
    identities = sum(x == y for x, y in paired)
    gap_columns = sum(x == "-" or y == "-" for x, y in zip(a, b))
    alignment_columns = len(a)
    mismatches = len(paired) - identities
    return {
        "molecule_type": molecule_type,
        "aligned_sequence_1": a,
        "aligned_sequence_2": b,
        "alignment_score": score[-1][-1],
        "identical_residues": identities,
        "mismatches": mismatches,
        "compared_residues": len(paired),
        "alignment_columns": alignment_columns,
        "identity_percent": round(100 * identities / len(paired), 3) if paired else 0.0,
        "gap_excluded_identity_percent": round(100 * identities / len(paired), 3) if paired else 0.0,
        "gap_inclusive_identity_percent": round(100 * identities / alignment_columns, 3) if alignment_columns else 0.0,
        "gap_columns": gap_columns,
        "method": {"name": "Needleman–Wunsch global alignment", "scoring": {"match": match_score, "mismatch": mismatch_score, "gap": gap_score}, "limitations": "Simple match/mismatch scoring is for exploratory comparison; it is not a phylogenetic model or functional prediction."},
    }


def local_align(first_raw: str, second_raw: str, molecule_type: str) -> dict:
    """Bounded Smith-Waterman local alignment with linear gap penalties."""
    first = normalize_sequence(first_raw, molecule_type)
    second = normalize_sequence(second_raw, molecule_type)
    if len(first) > MAX_ALIGNMENT_LENGTH or len(second) > MAX_ALIGNMENT_LENGTH:
        raise ValueError(f"Local alignment is limited to {MAX_ALIGNMENT_LENGTH} residues per sequence")
    rows, cols = len(first) + 1, len(second) + 1
    scores = [[0] * cols for _ in range(rows)]
    trace = [[3] * cols for _ in range(rows)]
    match_score, mismatch_score, gap_score = 2, -1, -2
    best_score = best_i = best_j = 0
    for i in range(1, rows):
        for j in range(1, cols):
            candidates = (
                scores[i - 1][j - 1] + (match_score if first[i - 1] == second[j - 1] else mismatch_score),
                scores[i - 1][j] + gap_score,
                scores[i][j - 1] + gap_score,
                0,
            )
            best = max(candidates)
            scores[i][j] = best
            trace[i][j] = candidates.index(best) if best > 0 else 3
            if best > best_score:
                best_score, best_i, best_j = best, i, j
    aligned_first, aligned_second = [], []
    i, j = best_i, best_j
    while i > 0 and j > 0 and scores[i][j] > 0:
        direction = trace[i][j]
        if direction == 0:
            aligned_first.append(first[i - 1]); aligned_second.append(second[j - 1]); i -= 1; j -= 1
        elif direction == 1:
            aligned_first.append(first[i - 1]); aligned_second.append("-"); i -= 1
        elif direction == 2:
            aligned_first.append("-"); aligned_second.append(second[j - 1]); j -= 1
        else:
            break
    aligned_first.reverse(); aligned_second.reverse()
    a, b = "".join(aligned_first), "".join(aligned_second)
    paired = [(x, y) for x, y in zip(a, b) if x != "-" and y != "-"]
    identities = sum(x == y for x, y in paired)
    columns = len(a)
    return {
        "molecule_type": molecule_type,
        "aligned_sequence_1": a,
        "aligned_sequence_2": b,
        "alignment_score": best_score,
        "identical_residues": identities,
        "mismatches": len(paired) - identities,
        "compared_residues": len(paired),
        "alignment_columns": columns,
        "identity_percent": round(100 * identities / len(paired), 3) if paired else 0.0,
        "gap_excluded_identity_percent": round(100 * identities / len(paired), 3) if paired else 0.0,
        "gap_inclusive_identity_percent": round(100 * identities / columns, 3) if columns else 0.0,
        "gap_columns": sum(x == "-" or y == "-" for x, y in zip(a, b)),
        "start_1_1based": i + 1 if best_score else None,
        "end_1_1based": best_i if best_score else None,
        "start_2_1based": j + 1 if best_score else None,
        "end_2_1based": best_j if best_score else None,
        "method": {"name": "Smith-Waterman local alignment", "scoring": {"match": match_score, "mismatch": mismatch_score, "gap": gap_score}, "limitations": "Bounded local similarity alignment with linear gap penalties and fixed scores; it is not a homology search, phylogenetic model, or functional prediction."},
    }
