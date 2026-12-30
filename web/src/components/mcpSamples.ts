const fasta = ">gene_A\nATGCGTACGTAGCTAGCTAG\n>gene_B\nATGGGCTAACCGGTTAA\n";

const pdbMini = `ATOM      1  N   ALA A  10       0.000   0.000   0.000  1.00 20.00           N
ATOM      2  CA  ALA A  10       1.458   0.000   0.000  1.00 20.00           C
ATOM      3  C   ALA A  10       2.009   1.420   0.000  1.00 20.00           C
ATOM      4  O   ALA A  10       1.251   2.390   0.000  1.00 20.00           O
ATOM      5  N   GLY A  11       3.330   1.520   0.000  1.00 20.00           N
ATOM      6  CA  GLY A  11       3.980   2.860   0.000  1.00 20.00           C
ATOM      7  C   GLY A  11       5.490   2.760   0.000  1.00 20.00           C
ATOM      8  O   GLY A  11       6.050   1.690   0.000  1.00 20.00           O
ATOM      9  N   SER A  12       6.170   3.920   0.000  1.00 20.00           N
ATOM     10  CA  SER A  12       7.620   3.980   0.000  1.00 20.00           C
ATOM     11  C   SER A  12       8.110   5.430   0.000  1.00 20.00           C
ATOM     12  O   SER A  12       7.320   6.360   0.100  1.00 20.00           O
ATOM     13  N   LYS A  13       9.430   5.600  -0.100  1.00 20.00           N
ATOM     14  CA  LYS A  13      10.020   6.980  -0.100  1.00 20.00           C
ATOM     15  C   LYS A  13      11.530   6.950  -0.100  1.00 20.00           C
ATOM     16  O   LYS A  13      12.120   5.900  -0.200  1.00 20.00           O
ATOM     17  N   LEU A  14      12.180   8.120   0.000  1.00 20.00           N
ATOM     18  CA  LEU A  14      13.630   8.200   0.000  1.00 20.00           C
ATOM     19  C   LEU A  14      14.100   9.660   0.100  1.00 20.00           C
ATOM     20  O   LEU A  14      13.310  10.590   0.300  1.00 20.00           O
TER
HETATM   21  C1  LIG A 101       4.300   4.200   1.800  1.00 25.00           C
HETATM   22  N1  LIG A 101       5.600   4.600   2.400  1.00 25.00           N
HETATM   23  O1  LIG A 101       3.700   5.300   2.600  1.00 25.00           O
HETATM   24  C2  LIG A 101       6.500   5.600   3.300  1.00 25.00           C
END`;

const vcfMini = `##fileformat=VCFv4.2
##source=bio-agent-workbench-demo
##reference=GRCh38
##contig=<ID=chr17,length=83257441>
##INFO=<ID=DP,Number=1,Type=Integer,Description="Total Depth">
##INFO=<ID=AF,Number=A,Type=Float,Description="Allele Frequency">
##INFO=<ID=ANN,Number=.,Type=String,Description="Functional annotation">
##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">
##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read Depth">
#CHROM	POS	ID	REF	ALT	QUAL	FILTER	INFO	FORMAT	SAMPLE1
chr17	7674220	rs121912651	G	A	98.5	PASS	DP=112;AF=0.482;ANN=A|missense_variant|MODERATE|TP53|TP53|transcript|ENST00000269305.9|protein_coding|11/11|c.524G>A|p.Arg175His|524|175|R/H	GT:DP	0/1:112
chr17	7675088	rs28934578	C	T	104.2	PASS	DP=96;AF=0.510;ANN=T|missense_variant|MODERATE|TP53|TP53|transcript|ENST00000269305.9|protein_coding|7/11|c.743G>A|p.Arg248Gln|743|248|R/Q	GT:DP	0/1:96
chr17	7673803	rs28934571	C	T	87.9	PASS	DP=74;AF=0.430;ANN=T|missense_variant|MODERATE|TP53|TP53|transcript|ENST00000269305.9|protein_coding|8/11|c.818G>A|p.Arg273His|818|273|R/H	GT:DP	0/1:74
chr17	7674180	rs121912656	C	T	121.0	PASS	DP=130;AF=0.570;ANN=T|stop_gained|HIGH|TP53|TP53|transcript|ENST00000269305.9|protein_coding|6/11|c.586C>T|p.Arg196Ter|586|196|R/*	GT:DP	1/1:130
chr17	7676154	rs121912654	G	A	45.6	PASS	DP=62;AF=0.310;ANN=A|splice_region_variant|LOW|TP53|TP53|transcript|ENST00000269305.9|protein_coding|2/11|c.141G>A|p.Pro72Pro|141|47|P/P	GT:DP	0/1:62
chr17	7676594	rs1042522	C	G	156.3	PASS	DP=188;AF=0.640;ANN=G|missense_variant|MODERATE|TP53|TP53|transcript|ENST00000269305.9|protein_coding|4/11|c.215C>G|p.Pro72Arg|215|72|P/R	GT:DP	0/1:188`;

const msaHuman = "FRHSVVVPYEPPEVGSDCTTIHYNYMC" + "NSSCMGGMNRRPILTIITLEDSSGNLLGRNSF" + "Q";
const msaMouse = msaHuman.replace("YEPPEVGSD", "YEPPEAGSD");
const msaRat = msaMouse.replace("NRRPILTI", "NRRPVLTI");
const msaDanre = msaHuman.replace("YEPPEVGSD", "YEPPEDGSD").replace("PILTIIT", "PILTIVT");
const msaMini = `>TP53_HUMAN\n${msaHuman}\n>TP53_MOUSE\n${msaMouse}\n>TP53_RAT\n${msaRat}\n>TP53_DANRE\n${msaDanre}`;

export const BIO_SAMPLES: Record<string, Record<string, unknown>> = {
  fasta_stats: {fasta_text: fasta},
  fasta_transform: {fasta_text: fasta, operation: "reverse_complement"},
  gff3_summary: {gff_text: "##gff-version 3\nchr1\tsample\tgene\t100\t900\t.\t+\t.\tID=gene_A;Name=GeneA\nchr1\tsample\tmRNA\t100\t900\t.\t+\t.\tID=tx1;Parent=gene_A\nchr1\tsample\texon\t100\t300\t.\t+\t.\tParent=tx1\n"},
  motif_scan: {fasta_text: fasta, pattern: "ATG", both_strands: true},
  gene_set_venn: {sets: {control: ["TP53","BRCA1","EGFR"], treatment: ["TP53","MYC","EGFR"]}},
  deg_filter_summary: {table_text: "gene\tlog2FC\tpadj\nTP53\t2.4\t0.001\nBRCA1\t-1.8\t0.02\nGAPDH\t0.1\t0.8\n", gene_col:"gene",log2fc_col:"log2FC",padj_col:"padj",fc_cutoff:1,padj_cutoff:0.05},
  ensembl_lookup: {symbol:"TP53",species:"homo_sapiens"},
  ensembl_sequence: {ensembl_id:"ENSG00000141510",type:"cds",format:"fasta"},
  kegg_get_pathway: {pathway_id:"hsa04110"},
  pubmed_search: {query:"RNA-seq differential expression",retmax:5},
  biosoft_discover: {},
  pymol_status: {},
  pymol_script_generate: { preset: "ligand_pocket", input_structure: "1STP", ligand_resn: "BTN", output_png: "results/1stp_pocket.png" },
  pdb_structure_analyze: { pdb_text: pdbMini },
  docking_box_and_config: { pdb_text: pdbMini, ligand_resn: "LIG", padding: 6.0 },
  protein_physicochem: { sequence: ">TP53_HUMAN_fragment\nMEEPQSDPSVEPPLSQETFSDLWKLLPENNVLSPLPSQAMDDLMLSPDDIEQWFTEDPGP" },
  primer_design_eval: { forward_primer: "ATGGAGGAGCCGCAGTCAGATC", reverse_primer: "TCAGTCTGAGTCAGGCCCTTCTG" },
  vcf_variant_summary: { vcf_text: vcfMini },
  msa_conservation_summary: { alignment_fasta: msaMini },
  enrich_ora_offline: {
    gene_list: ["TP53","CDKN1A","BAX","MDM2","GADD45A"],
    gene_sets: {
      p53_signaling: ["TP53","CDKN1A","BAX","MDM2","GADD45A","BBC3","PMAIP1"],
      Cell_cycle: ["CDK2","CCNE1","RB1","E2F1","TP53","CDKN1A"],
    },
    background_size: 20000,
  },
};

export const QUICK_TOOLS = ["fasta_stats","fasta_transform","gff3_summary","motif_scan","gene_set_venn","deg_filter_summary"];

export const BIO_STRUCT_TOOLS = [
  "pymol_status",
  "pymol_script_generate",
  "pdb_structure_analyze",
  "docking_box_and_config",
  "protein_physicochem",
  "primer_design_eval",
  "vcf_variant_summary",
  "msa_conservation_summary",
  "enrich_ora_offline",
];
