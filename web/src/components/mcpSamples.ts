const fasta = ">gene_A\nATGCGTACGTAGCTAGCTAG\n>gene_B\nATGGGCTAACCGGTTAA\n";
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
};
export const QUICK_TOOLS = ["fasta_stats","fasta_transform","gff3_summary","motif_scan","gene_set_venn","deg_filter_summary"];
