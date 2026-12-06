import pytest

from app.services.bioinformatics import analyze_fastq_quality, analyze_sequence, analyze_small_variant_vcf, global_align, local_align, normalize_sequence


def test_fasta_sequence_analysis_reports_composition_gc_and_frame_one_translation():
    result = analyze_sequence(">demo\natg gcc n", "dna")

    assert result["sequence"] == "ATGGCCN"
    assert result["length"] == 7
    assert result["gc_content_percent"] == 66.667
    assert result["ambiguous_base_count"] == 1
    assert result["translation_frame_1"] == "MA"
    assert "forward frame 1 only" in result["translation_note"]
    assert "not predict" in result["method"]["limitations"]


def test_protein_analysis_accepts_ambiguous_residues_without_gc_claim():
    result = analyze_sequence("ACDXBZ", "protein")
    assert result["length"] == 6
    assert result["composition"]["X"] == 1
    assert "gc_content_percent" not in result
    assert result["protein_properties"]["average_molecular_weight_da"] is None
    assert result["protein_properties"]["gravy_kyte_doolittle"] is None
    assert result["protein_properties"]["properties_available"] is False


def test_protein_analysis_calculates_unmodified_peptide_mass_and_gravy():
    # Reference calculation: two glycine residue masses plus H2O for termini.
    result = analyze_sequence("GG", "protein")["protein_properties"]
    assert result["average_molecular_weight_da"] == 132.119
    assert result["gravy_kyte_doolittle"] == -0.4
    assert result["canonical_residue_count"] == 2
    # With no ionizable side chains, the modeled pI is the midpoint of the
    # existing free-terminus pKa values (2.34 and 9.69).
    assert result["theoretical_isoelectric_point_ph"] == pytest.approx(6.015, abs=0.001)
    assert "post-translational modifications" in result["limitations"]


def test_protein_gravy_uses_kyte_doolittle_arithmetic_mean():
    result = analyze_sequence("IV", "protein")["protein_properties"]
    assert result["gravy_kyte_doolittle"] == 4.35
    assert result["average_molecular_weight_da"] == 230.307


def test_rna_analysis_reports_reverse_complement_and_all_six_frames():
    result = analyze_sequence("AUGGCCUAA", "rna")
    assert result["gc_content_percent"] == 44.444
    assert result["reverse_complement"] == "UUAGGCCAU"
    assert result["translation_frames"]["+1"] == "MA*"
    assert set(result["translation_frames"]) == {"+1", "+2", "+3", "-1", "-2", "-3"}
    assert result["open_reading_frames"] == []  # Below the explicit 10 aa reporting floor.


def test_orf_candidates_are_frame_based_and_include_stop_free_peptide():
    from app.services.bioinformatics import _find_orfs

    frames = {"+1": "M" + "A" * 9 + "*", "-1": "MA"}
    result = _find_orfs(frames, minimum_amino_acids=10)
    assert result == [{
        "frame": "+1", "start_codon_index_1based": 1, "end_codon_index_1based": 33,
        "amino_acid_length": 10, "protein_sequence": "M" + "A" * 9,
    }]


def test_fastq_quality_analyzer_reports_explicit_phred33_metrics():
    fastq = "@read1\nACGTN\n+read1\nIIII!\n@read2\nGGCC\n+\n####"
    result = analyze_fastq_quality(fastq)
    assert result["record_count"] == 2
    assert result["base_count"] == 9
    assert result["read_length"] == {"minimum": 4, "maximum": 5, "mean": 4.5}
    assert result["mean_phred33_quality"] == 18.667
    assert result["q20_base_percent"] == 44.444
    assert result["q30_base_percent"] == 44.444
    assert result["gc_percent_canonical_bases"] == 75.0
    assert result["ambiguous_base_count"] == 1
    assert "not inferred" in result["quality_encoding"]


@pytest.mark.parametrize("fastq", [
    "@r\nACGT\n+\nIII",  # unequal sequence/quality lengths
    "r\nACGT\n+\nIIII",  # invalid header
    "@r\nACGT\n+other\nIIII",  # mismatched repeated identifier
    "@r\nACGU\n+\nIIII",  # U is invalid in this DNA FASTQ parser
    "@r\nACGT\n+\nII\u0100I",  # quality must be ASCII
])
def test_fastq_quality_parser_rejects_malformed_records(fastq):
    with pytest.raises(ValueError):
        analyze_fastq_quality(fastq)


def test_global_alignment_reports_identity_gaps_and_scoring_method():
    result = global_align("ACGT", "ACCT", "dna")
    assert result["aligned_sequence_1"] == "ACGT"
    assert result["aligned_sequence_2"] == "ACCT"
    assert result["identity_percent"] == 75.0
    assert result["gap_columns"] == 0
    assert result["method"]["scoring"] == {"match": 2, "mismatch": -1, "gap": -2}


def test_global_alignment_handles_insertions_deterministically():
    result = global_align("ACGTT", "ACGT", "dna")
    assert len(result["aligned_sequence_1"]) == len(result["aligned_sequence_2"])
    assert result["gap_columns"] == 1
    assert result["identity_percent"] == 100.0


def test_local_alignment_finds_shared_subsequence_and_one_based_coordinates():
    result = local_align("TTACGTGG", "CCACGTTT", "dna")
    assert result["aligned_sequence_1"] == "ACGT"
    assert result["aligned_sequence_2"] == "ACGT"
    assert result["alignment_score"] == 8
    assert (result["start_1_1based"], result["end_1_1based"]) == (3, 6)
    assert (result["start_2_1based"], result["end_2_1based"]) == (3, 6)
    assert result["method"]["name"] == "Smith-Waterman local alignment"


def test_local_alignment_reports_empty_result_when_no_positive_scoring_match():
    result = local_align("AAAA", "CCCC", "dna")
    assert result["alignment_score"] == 0
    assert result["aligned_sequence_1"] == result["aligned_sequence_2"] == ""
    assert result["start_1_1based"] is None


@pytest.mark.parametrize(
    ("sequence", "kind"),
    [("ACGU", "dna"), ("AC*D", "protein"), ("", "protein"), ("A" * 501, "dna")],
)
def test_sequence_validation_and_alignment_limits(sequence, kind):
    if len(sequence) > 500:
        with pytest.raises(ValueError, match="limited to 500"):
            global_align(sequence, "A", kind)
    else:
        with pytest.raises(ValueError):
            normalize_sequence(sequence, kind)


@pytest.mark.parametrize("kind", ["DNA", "", None])
def test_sequence_analysis_rejects_unsupported_molecule_type(kind):
    with pytest.raises(ValueError, match="Molecule type must be exactly"):
        normalize_sequence("ACGT", kind)


def test_vcf_parser_validates_snv_reference_and_genotypes():
    vcf = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\nchr1\t2\trs1\tC\tT\t42\tPASS\t.\tGT:DP\t0/1:12\n"
    result = analyze_small_variant_vcf(vcf, "ACGT", "chr1")
    assert result["record_count"] == 1
    assert result["variants"][0]["genotypes"] == [{"sample": "S1", "GT": "0/1"}]
    assert "not annotated" in result["variants"][0]["effect"]


def test_vcf_parser_rejects_reference_mismatch_and_bad_position():
    header = "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    with pytest.raises(ValueError, match="REF mismatch"):
        analyze_small_variant_vcf(header + "chr1\t2\t.\tA\tG\t.\tPASS\t.\n", "ACGT")
    with pytest.raises(ValueError, match="outside the supplied reference"):
        analyze_small_variant_vcf(header + "chr1\t5\t.\tA\tG\t.\tPASS\t.\n", "ACGT")


def test_vcf_parser_skips_non_snvs_and_filtered_calls():
    header = "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    result = analyze_small_variant_vcf(header + "chr1\t1\t.\tA\tAT\t.\tPASS\t.\nchr1\t2\t.\tC\tT\t.\tLowQual\t.\n", "ACGT")
    assert result["record_count"] == 0
    assert result["skipped_records"] == {"filtered": 1, "non_snv_or_multiallelic": 1, "other_contig": 0}
