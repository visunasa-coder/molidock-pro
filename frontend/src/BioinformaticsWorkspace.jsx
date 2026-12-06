import React, { useState } from "react";
import { AlignLeft, BarChart3, Dna, LoaderCircle } from "lucide-react";
import { alignSequences, analyzeFastqFile, analyzeFastqQuality, analyzeGeneSetEnrichment, analyzeSangerAb1, analyzeSequence, integrateProcessedOmics, analyzeProcessedDifferential, validateVariantVcf } from "./api.js";
import "./ScientificWorkspaces.css";

const sampleDNA = "ATGGCCATTGTAATGGGCCGCTGAAAGGGTGCCCGATAG";
const sampleFASTQ = "@read1\nACGTN\n+read1\nIIII!\n@read2\nGGCC\n+\n####";
const sampleOmics = JSON.stringify({ layers: [
  { modality: "transcriptomics", sample_ids: ["S1", "S2", "S3", "S4"], feature_ids: ["GENE_A", "GENE_B", "GENE_C"], values: [[8, 3, 1], [7, 4, 2], [3, 8, 5], [2, 9, 6]] },
  { modality: "proteomics", sample_ids: ["S1", "S2", "S3", "S4"], feature_ids: ["PROTEIN_A", "PROTEIN_B", "PROTEIN_C"], values: [[7, 2, 1], [8, 3, 1], [2, 7, 5], [1, 8, 6]] },
] }, null, 2);
const sampleDifferential = JSON.stringify({
  sample_ids: ["C1", "C2", "C3", "T1", "T2", "T3"],
  group_labels: ["control", "control", "control", "treated", "treated", "treated"],
  pair_ids: ["P1", "P2", "P3", "P1", "P2", "P3"],
  feature_ids: ["GENE_A", "GENE_B"],
  values: [[1.2, 4.1], [1.0, 3.8], [1.3, 4.0], [2.2, 3.9], [2.1, 4.2], [2.4, 4.0]],
}, null, 2);
const sampleEnrichment = JSON.stringify({ selected_genes: ["G1", "G2", "G3"], universe: ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"], gene_sets: { "Example set A": ["G1", "G2", "G3", "G4"], "Example set B": ["G5", "G6"] } }, null, 2);
const sampleVcf = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\nchr1\t2\trs-example\tC\tT\t42\tPASS\t.\tGT:DP\t0/1:12";

export default function BioinformaticsWorkspace({ onError = () => {} }) {
  const [kind, setKind] = useState("dna");
  const [mode, setMode] = useState("analyze");
  const [first, setFirst] = useState(sampleDNA);
  const [second, setSecond] = useState(sampleDNA.replace("GCC", "GCT"));
  const [result, setResult] = useState(null);
  const [fastqResult, setFastqResult] = useState(null);
  const [omicsResult, setOmicsResult] = useState(null);
  const [pathwayResult, setPathwayResult] = useState(null);
  const [differentialResult, setDifferentialResult] = useState(null);
  const [differentialMethod, setDifferentialMethod] = useState("one_way_anova");
  const [variantResult, setVariantResult] = useState(null);
  const [fastqFile, setFastqFile] = useState(null);
  const [sangerFile, setSangerFile] = useState(null);
  const [sangerResult, setSangerResult] = useState(null);
  const [reference, setReference] = useState("ACGT");
  const [contig, setContig] = useState("chr1");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setResult(null);
    setFastqResult(null);
    setOmicsResult(null);
    setPathwayResult(null);
    setVariantResult(null);
    setSangerResult(null);
    onError("");
    try {
      const output = mode === "differential"
        ? await analyzeProcessedDifferential({ ...JSON.parse(first), method: differentialMethod })
        : mode === "pathway"
        ? await analyzeGeneSetEnrichment(JSON.parse(first))
        : mode === "omics"
        ? await integrateProcessedOmics(JSON.parse(first).layers)
        : mode === "vcf"
        ? await validateVariantVcf(first, reference, contig)
        : mode === "fastq" && fastqFile
        ? await analyzeFastqFile(fastqFile)
        : mode === "sanger" && sangerFile
        ? await analyzeSangerAb1(sangerFile)
        : mode === "analyze"
        ? await analyzeSequence(first, kind)
        : mode === "fastq"
          ? await analyzeFastqQuality(first)
          : await alignSequences(first, second, kind, alignmentType);
      if (mode === "differential") setDifferentialResult(output);
      else if (mode === "pathway") setPathwayResult(output);
      else if (mode === "omics") setOmicsResult(output);
      else if (mode === "fastq") setFastqResult(output);
      else if (mode === "vcf") setVariantResult(output);
      else if (mode === "sanger") setSangerResult(output);
      else setResult(output);
    } catch (error) {
      onError(error.message || "Sequence analysis failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="science-workspace">
      <section className="science-card science-intro"><div className="science-icon"><Dna size={21} /></div><div><p className="science-kicker">LOCAL Â· DETERMINISTIC ANALYSIS</p><h2>Bioinformatics</h2><p>Analyze sequences with bounded global or local alignment and inspect the scored region.</p></div></section>
      <form className="science-card science-form" onSubmit={submit}>
        <div className="bioinformatics-controls">
          <label>Sequence type<select value={kind} onChange={(event) => { setKind(event.target.value); setResult(null); setFastqResult(null); }}><option value="dna">DNA</option><option value="rna">RNA</option><option value="protein">Protein</option></select></label>
          <label>Analysis<select value={mode} onChange={(event) => { const next = event.target.value; setMode(next); setResult(null); setFastqResult(null); setOmicsResult(null); setPathwayResult(null); setDifferentialResult(null); setVariantResult(null); setSangerResult(null); setFastqFile(null); setSangerFile(null); if (next === "fastq") setFirst(sampleFASTQ); else if (next === "omics") setFirst(sampleOmics); else if (next === "pathway") setFirst(sampleEnrichment); else if (next === "differential") setFirst(sampleDifferential); else if (next === "vcf") setFirst(sampleVcf); else if (["fastq", "omics", "pathway", "vcf", "sanger"].includes(mode)) setFirst(sampleDNA); }}><option value="analyze">Composition and translation</option><option value="align">Global alignment</option><option value="fastq">FASTQ quality assessment</option><option value="sanger">Sanger AB1 chromatogram</option><option value="vcf">Validate small VCF excerpt</option><option value="omics">Processed multi-omics integration</option><option value="pathway">Gene-set enrichment (researcher supplied)</option><option value="differential">Processed matrix differential analysis (one-way ANOVA)</option></select></label>
        </div>
        {mode === "align" && <label>Alignment method<select value={alignmentType} onChange={(event) => { setAlignmentType(event.target.value); setResult(null); }}><option value="global">Global (Needleman–Wunsch)</option><option value="local">Local (Smith–Waterman)</option></select></label>}<label htmlFor="bio-sequence-1">{mode === "align" ? "Sequence 1" : mode === "fastq" ? "FASTQ excerpt (Phred+33 assumed)" : mode === "omics" ? "Processed matrices (JSON)" : mode === "pathway" ? "Genes, background, and gene sets (JSON)" : mode === "differential" ? "Processed measurements, groups and feature IDs (JSON)" : mode === "vcf" ? "VCF excerpt (up to 5,000 records)" : "FASTA or sequence"}</label>
        {mode === "differential" && <label>Statistical method<select value={differentialMethod} onChange={(event) => { setDifferentialMethod(event.target.value); setDifferentialResult(null); }}><option value="one_way_anova">One-way ANOVA (2+ independent groups)</option><option value="welch_t">Welch t test (2 independent groups)</option><option value="paired_t">Paired t test (matched pair IDs)</option></select></label>}{mode === "differential" && <p className="science-limit" role="note">The prefilled values are synthetic UI examples. Replace them with your own processed measurements; they are not experimental evidence.</p>}
        <textarea id="bio-sequence-1" value={first} onChange={(event) => setFirst(event.target.value)} maxLength={mode === "fastq" || mode === "vcf" ? 2 * 1024 * 1024 : mode === "omics" || mode === "pathway" || mode === "differential" ? 1024 * 1024 : 5512} spellCheck="false" />
        {mode === "fastq" && <label htmlFor="fastq-file">Or select FASTQ file (.fastq/.fq, optionally gzip; compressed and expanded limits: 2 MiB)<input id="fastq-file" type="file" accept=".fastq,.fq,.fastq.gz,.fq.gz" onChange={(event) => setFastqFile(event.target.files?.[0] || null)} /></label>}
        {mode === "sanger" && <label htmlFor="sanger-file">Sanger chromatogram (.ab1/.abi, maximum 25 MiB; processed in memory and not retained)<input id="sanger-file" type="file" accept=".ab1,.abi" onChange={(event) => setSangerFile(event.target.files?.[0] || null)} /></label>}
        {mode === "vcf" && <><label htmlFor="variant-reference">Reference DNA excerpt (FASTA accepted; maximum 200,000 bases)</label><textarea id="variant-reference" value={reference} onChange={(event) => setReference(event.target.value)} maxLength={201024} spellCheck="false" /><label>Contig identifier <input value={contig} onChange={(event) => setContig(event.target.value)} maxLength={100} /></label></>}
        {mode === "align" && <><label htmlFor="bio-sequence-2">Sequence 2</label><textarea id="bio-sequence-2" value={second} onChange={(event) => setSecond(event.target.value)} maxLength={5512} spellCheck="false" /></>}
        <div className="science-actions"><span>{mode === "differential" ? "Processed continuous measurements Â· 4â€“40 samples Â· 2â€“10 independent groups Â· 300 features Â· no raw-count normalization" : mode === "omics" ? "2â€“6 layers Â· 40 samples and 300 features/layer Â· 50,000 total cells Â· processed data only" : mode === "pathway" ? "Up to 5,000 background identifiers Â· 200 supplied gene sets" : mode === "vcf" ? "Research QC only Â· SNV REF validation Â· no variant calling or clinical interpretation." : mode === "sanger" ? "Displays recorded base calls, quality scores, peak locations and downsampled dye traces; does not perform base calling." : "Analysis limit: 5,000 residues; alignment limit: 500 residues per sequence."}</span><button className="primary-button" type="submit" disabled={busy || mode === "sanger" && !sangerFile || mode === "fastq" && !fastqFile && !first.trim()}>{busy ? <><LoaderCircle size={16} className="spin" /> Calculatingâ€¦</> : mode === "align" ? <><AlignLeft size={16} /> Align sequences</> : <><BarChart3 size={16} /> {mode === "differential" ? "Compare groups" : mode === "omics" ? "Integrate matrices" : mode === "pathway" ? "Test enrichment" : mode === "vcf" ? "Validate VCF excerpt" : mode === "sanger" ? "Analyze chromatogram" : "Analyze sequence"}</>}</button></div>
      </form>
      {differentialResult && <section className="science-card"><h3>Processed-matrix group comparison</h3><p>{differentialResult.method.name} - Benjamini-Hochberg correction across {differentialResult.input_summary.feature_count} features</p><p>Samples: {differentialResult.input_summary.sample_count} - Groups: {Object.entries(differentialResult.input_summary.group_counts).map(([group, count]) => group + " n=" + count).join(" Â· ")}</p><div className="science-table-wrap"><table><thead><tr><th>Feature</th>{differentialMethod === "one_way_anova" ? <><th>F</th><th>df between, within</th><th>eta squared</th></> : <><th>Group means</th><th>Mean difference</th><th>95% CI</th><th>t</th><th>df</th></>}<th>p</th><th>BH q</th></tr></thead><tbody>{differentialResult.results.map((row) => <tr key={row.feature_id}><td>{row.feature_id}</td>{differentialMethod === "one_way_anova" ? <><td>{row.f_statistic == null ? "Undefined" : row.f_statistic.toPrecision(5)}</td><td>{row.degrees_of_freedom.between}, {row.degrees_of_freedom.within}</td><td>{row.eta_squared.toPrecision(4)}</td></> : <><td>{Object.entries(row.group_means).map(([group, mean]) => `${group}: ${mean.toPrecision(5)}`).join(" Â· ")}</td><td>{row.mean_difference_group_2_minus_group_1.toPrecision(5)}</td><td>{row.mean_difference_ci_95 ? `[${row.mean_difference_ci_95.lower.toPrecision(5)}, ${row.mean_difference_ci_95.upper.toPrecision(5)}]` : "Unavailable"}</td><td>{row.t_statistic == null ? "Infinite (zero variance)" : row.t_statistic.toPrecision(5)}</td><td>{row.degrees_of_freedom.toPrecision(4)}</td></>}<td>{row.p_value.toExponential(3)}</td><td>{row.q_value_bh.toExponential(3)}</td></tr>)}</tbody></table></div><p className="science-limit">{differentialResult.method.limitations} {differentialResult.provenance}</p></section>}
      {omicsResult && <section className="science-card"><h3>Exploratory multi-omics integration</h3><p>Matched samples: {omicsResult.matched_sample_ids.join(", ")}</p>{omicsResult.layers.map((layer) => <details key={layer.modality}><summary>{layer.modality} Â· {layer.sample_count} samples Â· {layer.feature_count} features</summary><p>Top variable features: {layer.top_variable_features.map((item) => item.feature_id).join(", ") || "None"}</p><p>Explained variance: {layer.pca.components.map((item) => `PC${item.component} ${item.explained_variance_percent}%`).join(" Â· ") || "Unavailable"}</p></details>)}<h4>Cross-layer sample score correlations</h4><ul>{omicsResult.cross_layer_correlations.map((item) => <li key={`${item.modality_a}-${item.modality_b}`}>{item.modality_a} â†” {item.modality_b}: {item.pearson_r_of_mean_feature_z_scores ?? "Not defined"} (n={item.matched_sample_count})</li>)}</ul><p className="science-limit">{omicsResult.scope}. {omicsResult.limitations}</p></section>}
      {pathwayResult && <section className="science-card"><h3>Gene-set over-representation</h3><p>{pathwayResult.method} Â· tested {pathwayResult.tested_gene_set_count} supplied sets</p>{pathwayResult.results.length ? <div className="science-table-wrap"><table><thead><tr><th>Gene set</th><th>Overlap</th><th>p</th><th>BH q</th></tr></thead><tbody>{pathwayResult.results.map((row) => <tr key={row.gene_set}><td>{row.gene_set}<small>{row.overlapping_identifiers.join(", ")}</small></td><td>{row.overlap_count}/{row.gene_set_size_in_universe}</td><td>{row.p_value.toExponential(3)}</td><td>{row.q_value_bh.toExponential(3)}</td></tr>)}</tbody></table></div> : <p>No supplied gene set overlapped the selected identifiers.</p>}<p className="science-limit">{pathwayResult.provenance} {pathwayResult.limitations}</p></section>}
      {result && <section className="science-card"><h3>{mode === "align" ? `${result.method.name} result` : "Sequence profile"}</h3>{mode === "align" ? <><dl className="science-details"><dt>Identical aligned residues</dt><dd>{result.identical_residues} / {result.alignment_columns} columns</dd><dt>Mismatches</dt><dd>{result.mismatches} / {result.compared_residues} gap-excluded residue pairs</dd><dt>Gap columns</dt><dd>{result.gap_columns}</dd><dt>Gap-excluded identity</dt><dd>{result.gap_excluded_identity_percent}% ({result.identical_residues}/{result.compared_residues})</dd><dt>Gap-inclusive identity</dt><dd>{result.gap_inclusive_identity_percent}% ({result.identical_residues}/{result.alignment_columns})</dd><dt>Alignment score</dt><dd>{result.alignment_score}</dd><dt>Scoring</dt><dd>Match {result.method.scoring.match}, mismatch {result.method.scoring.mismatch}, gap {result.method.scoring.gap}</dd>{result.method.name.includes("local") && <><dt>Sequence 1 region</dt><dd>{result.start_1_1based == null ? "No positive-scoring region" : `${result.start_1_1based}–${result.end_1_1based}`}</dd><dt>Sequence 2 region</dt><dd>{result.start_2_1based == null ? "No positive-scoring region" : `${result.start_2_1based}–${result.end_2_1based}`}</dd></>}</dl><pre className="bioinformatics-alignment">{result.aligned_sequence_1}{"\n"}{result.aligned_sequence_2}</pre></> : <><dl className="science-details"><dt>Length</dt><dd>{result.length} {kind === "dna" ? "bases" : "residues"}</dd>{result.gc_content_percent !== undefined && <><dt>GC content</dt><dd>{result.gc_content_percent == null ? "Not defined (ambiguous sequence)" : `${result.gc_content_percent}%`}</dd><dt>Ambiguous bases</dt><dd>{result.ambiguous_base_count}</dd><dt>Forward frame 1 translation</dt><dd>{result.translation_frame_1 || "No complete codons"}</dd></>}<dt>Composition</dt><dd>{Object.entries(result.composition).map(([symbol, count]) => `${symbol}: ${count}`).join(" Â· ")}</dd>{result.protein_properties && <><dt>Average molecular weight</dt><dd>{result.protein_properties.average_molecular_weight_da == null ? "Unavailable for ambiguous/noncanonical sequence" : `${result.protein_properties.average_molecular_weight_da} Da`}</dd><dt>GRAVY (Kyte-Doolittle)</dt><dd>{result.protein_properties.gravy_kyte_doolittle == null ? "Unavailable for ambiguous/noncanonical sequence" : result.protein_properties.gravy_kyte_doolittle}</dd><dt>Theoretical pI</dt><dd>{result.protein_properties.theoretical_isoelectric_point_ph == null ? "Unavailable for ambiguous/noncanonical sequence" : `${result.protein_properties.theoretical_isoelectric_point_ph} pH`}</dd><dt>Descriptor assumptions</dt><dd>{result.protein_properties.mass_assumption} {result.protein_properties.hydropathy_scale} {result.protein_properties.isoelectric_point_method}</dd></>}</dl></>}<p className="science-limit">{result.method.limitations} {result.translation_note || ""}</p></section>}
      {result && mode === "analyze" && kind !== "protein" && <section className="science-card"><h3>Strand analysis</h3><dl className="science-details"><dt>Reverse complement</dt><dd>{result.reverse_complement}</dd><dt>ORF candidates (â‰¥10 aa)</dt><dd>{result.open_reading_frames.length ? result.open_reading_frames.map((orf) => `${orf.frame}: ${orf.start_codon_index_1based}â€“${orf.end_codon_index_1based} (${orf.amino_acid_length} aa)`).join(" Â· ") : "None meeting the display threshold"}</dd></dl><details><summary>Show six-frame translations</summary>{Object.entries(result.translation_frames).map(([frame, peptide]) => <p key={frame}><strong>{frame}</strong> {peptide || "No complete codons"}</p>)}</details></section>}
      {fastqResult && <section className="science-card"><h3>FASTQ quality summary</h3>{fastqResult.input && <p>{fastqResult.input.filename} Â· {fastqResult.input.compressed_gzip ? "gzip decompressed in memory" : "plain FASTQ"} Â· not retained</p>}<dl className="science-details"><dt>Reads</dt><dd>{fastqResult.record_count}</dd><dt>Bases</dt><dd>{fastqResult.base_count}</dd><dt>Read length (min / mean / max)</dt><dd>{fastqResult.read_length.minimum} / {fastqResult.read_length.mean} / {fastqResult.read_length.maximum}</dd><dt>Mean Phred+33 quality</dt><dd>{fastqResult.mean_phred33_quality}</dd><dt>Q20 / Q30 bases</dt><dd>{fastqResult.q20_base_percent}% / {fastqResult.q30_base_percent}%</dd><dt>GC (canonical bases)</dt><dd>{fastqResult.gc_percent_canonical_bases == null ? "Unavailable" : `${fastqResult.gc_percent_canonical_bases}%`}</dd><dt>Ambiguous bases</dt><dd>{fastqResult.ambiguous_base_count}</dd></dl><details><summary>Mean quality by cycle</summary><p>{fastqResult.mean_quality_by_cycle_phred33.join(" Â· ")}</p></details><p className="science-limit">{fastqResult.quality_encoding}. {fastqResult.method.limitations}</p></section>}
      {variantResult && <section className="science-card"><h3>Small variant validation</h3><p>{variantResult.record_count} passing SNV records validated against {variantResult.contig || "the supplied reference"} ({variantResult.reference_length} bases).</p><div className="science-table-wrap"><table><thead><tr><th>Position</th><th>Variant</th><th>QUAL</th><th>Genotypes</th></tr></thead><tbody>{variantResult.variants.map((variant) => <tr key={`${variant.contig}-${variant.position_1based}`}><td>{variant.contig}:{variant.position_1based}</td><td>{variant.ref}&gt;{variant.alt} {variant.id || ""}</td><td>{variant.quality ?? "Not supplied"}</td><td>{variant.genotypes.map((item) => `${item.sample} ${item.GT}`).join(", ") || "Not supplied"}</td></tr>)}</tbody></table></div><p>Skipped: {Object.entries(variantResult.skipped_records).map(([key, value]) => `${key.replaceAll("_", " ")} ${value}`).join(" Â· ")}</p><p className="science-limit">{variantResult.reference_validation}. {variantResult.method.limitations}</p></section>}
      {sangerResult && <section className="science-card"><h3>Sanger chromatogram</h3><p>{sangerResult.base_count} called bases Â· {sangerResult.trace.sample_count} trace samples Â· displayed every {sangerResult.trace.sample_stride} sample(s)</p><pre className="bioinformatics-alignment">{sangerResult.sequence}</pre>{sangerResult.quality_summary && <p>Recorded Phred quality: min {sangerResult.quality_summary.minimum}, mean {sangerResult.quality_summary.mean}, max {sangerResult.quality_summary.maximum}; Q20 {sangerResult.quality_summary.q20_base_percent}% Â· Q30 {sangerResult.quality_summary.q30_base_percent}%</p>}{Object.entries(sangerResult.trace.channels).map(([base, values]) => { const max = Math.max(1, ...values); const points = values.map((value, index) => `${values.length <= 1 ? 0 : index * 1000 / (values.length - 1)},${100 - Math.max(0, value) * 90 / max}`).join(" "); const color = { A: "#26a269", C: "#3578c8", G: "#d39b17", T: "#d34d58" }[base]; return <div key={base}><small>{base} trace</small><svg viewBox="0 0 1000 100" role="img" aria-label={`${base} chromatogram trace`} preserveAspectRatio="none" style={{ width: "100%", height: 84, display: "block" }}><polyline fill="none" stroke={color} strokeWidth="2" vectorEffect="non-scaling-stroke" points={points} /></svg></div>; })}<details><summary>Peak locations and quality values</summary><p>Peak sample indices: {sangerResult.peak_locations_zero_based?.join(", ") || "Unavailable"}</p><p>Phred values: {sangerResult.quality_values_phred?.join(", ") || "Unavailable"}</p></details><p className="science-limit">{sangerResult.method.limitations}</p></section>}
    </div>
  );
}



