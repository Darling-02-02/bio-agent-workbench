"""Small end-to-end numerical and artifact tests; no downloads or pandas required."""
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from scipy import stats

from app.bio_pipelines import (PIPELINE_CATALOG, BUILTIN_GENE_SETS, run_pipeline,
                               _bh, _km, _logrank)


def table(path, header, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f, delimiter='\t'); w.writerow(header); w.writerows(rows)


def read(path):
    with Path(path).open(encoding='utf-8') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def artifacts(result, names):
    out = Path(result['output_dir'])
    manifest = json.loads((out/'sop_run_manifest.json').read_text(encoding='utf-8'))
    for name in names:
        assert (out/name).stat().st_size > 20
        assert name in manifest['output_files']
    assert manifest['pipeline_id'] == result['pipeline_id']
    assert manifest['started_at'] <= manifest['completed_at']
    assert manifest['package_versions']['numpy']
    for audit in manifest['figure_audits'].values():
        assert audit['background_ok'], audit
        assert not audit['viridis_rainbow_detected'], audit
        assert audit['passed'], audit
        assert audit['resolution_ok']
    for name in names:
        if name.endswith('.svg'):
            svg = (out/name).read_text(encoding='utf-8')
            assert '<text' in svg  # editable typography
            assert 'Source:' not in svg
            assert str(out) not in svg
    return out, manifest


def bulk_input(tmp_path, glucocorticoid=False):
    rng = np.random.default_rng(42)
    genes = ['ZBTB16', 'FKBP5', 'TSC22D3', 'PER1', 'SGK1', 'DUSP1'] if glucocorticoid else []
    genes += [f'G{i:03}' for i in range(120-len(genes))]
    counts = rng.poisson(100, (120, 8))
    counts[:12, 4:] = rng.poisson(1800, (12, 4))
    counts[12:24, :4] = rng.poisson(1800, (12, 4))
    samples = [f'S{i}' for i in range(8)]
    table(tmp_path/'counts.tsv', ['gene', *samples], [(g, *r) for g, r in zip(genes, counts)])
    # Deliberately shuffled metadata tests sample alignment.
    table(tmp_path/'meta.tsv', ['sample', 'condition'], [(samples[i], 'case' if i >= 4 else 'control') for i in [7, 1, 4, 3, 0, 6, 2, 5]])
    return dict(counts_path='counts.tsv', meta_path='meta.tsv', case_group='case', control_group='control')


def test_bulk_end_to_end(tmp_path):
    result = run_pipeline('bulk_rnaseq_deg', tmp_path, bulk_input(tmp_path))
    out, manifest = artifacts(result, ['deg_all.tsv', 'deg_sig.tsv', 'pca_scores.tsv', 'qc_summary.json',
                                      'volcano_deg.png', 'volcano_deg.svg', 'pca_heatmap.png', 'pca_heatmap.svg'])
    sig = read(out/'deg_sig.tsv')
    assert len(sig) >= 20
    assert {r['classification'] for r in sig} == {'Up', 'Down'}
    assert len(read(out/'pca_scores.tsv')) == 8
    assert result['qc_summary']['n_genes_tested'] == 120
    assert manifest['input_files']['counts_path']['sha256'] == hashlib.sha256((tmp_path/'counts.tsv').read_bytes()).hexdigest()
    assert out.parent == tmp_path/'results'
    assert out.name.startswith('sop_bulk_rnaseq_')


def test_glucocorticoid_bulk_to_ora(tmp_path):
    bulk = run_pipeline('bulk_rnaseq_deg', tmp_path, bulk_input(tmp_path, True))
    deg_path = str((Path(bulk['output_dir'])/'deg_all.tsv').relative_to(tmp_path))
    result = run_pipeline('pathway_enrichment_sop', tmp_path, dict(deg_path=deg_path, direction='up'))
    out, _ = artifacts(result, ['enrichment_results.tsv', 'qc_summary.json', 'enrichment_dotplot.png', 'enrichment_dotplot.svg'])
    hit = next(r for r in read(out/'enrichment_results.tsv') if r['pathway'] == 'Glucocorticoid response')
    assert float(hit['padj']) < .05
    assert set(['ZBTB16', 'FKBP5', 'TSC22D3', 'PER1', 'SGK1', 'DUSP1']) <= set(hit['overlap_genes'].split(';'))
    assert len(BUILTIN_GENE_SETS) >= 25


def test_survival_end_to_end(tmp_path):
    rows = [(1+i*.2, 1, 'High risk') for i in range(35)] + [(15+i*.4, int(i < 28), 'Low risk') for i in range(35)]
    table(tmp_path/'clinical.tsv', ['os_time', 'os_status', 'cohort'], rows)
    result = run_pipeline('survival_clinical_sop', tmp_path, dict(clinical_path='clinical.tsv', group_col='cohort'))
    out, manifest = artifacts(result, ['km_curves.tsv', 'km_summary.json', 'km_survival.png', 'km_survival.svg'])
    assert result['qc_summary']['log_rank']['pvalue'] < 1e-8
    curves = read(out/'km_curves.tsv')
    for group in ['High risk', 'Low risk']:
        group_rows = [r for r in curves if r['group'] == group]
        survival = np.array([float(r['survival']) for r in group_rows])
        assert (np.diff(survival) <= 0).all()
        assert all(float(r['ci_lower']) <= float(r['survival']) <= float(r['ci_upper']) for r in group_rows)
        assert len(result['qc_summary']['groups'][group]['number_at_risk']) == 6
    assert manifest['parameters']['time_col'] == 'os_time'


def test_km_exact_ties_and_multigroup_logrank():
    km = _km(np.array([1, 2, 2, 3]), np.array([1, 1, 0, 1]))
    np.testing.assert_allclose([r[1] for r in km], [1, .75, .5, 0])
    time = np.array([1, 2, 3, 4, 5, 6]); event = np.ones(6)
    labels = np.array(['A', 'A', 'B', 'B', 'C', 'C'])
    result = _logrank(time, event, labels, ['A', 'B', 'C'])
    assert result['df'] == 2 and 0 < result['pvalue'] < 1
    # Hand calculation for A=[1,2], B=[3,4], all observed.
    result = _logrank(time[:4], event[:4], np.array(['A','A','B','B']), ['A','B'])
    assert result['statistic'] == pytest.approx((7/6)**2/(1/4+2/9))


def test_singlecell_end_to_end(tmp_path):
    rng = np.random.default_rng(21)
    counts = rng.poisson(2, (120, 42))
    counts[:2, :2] = 500
    for j in range(4): counts[2+j*12:14+j*12, 2+j*10:12+j*10] += rng.poisson(30, (12,10))
    genes = ['MT-CO1', 'mt-ND1']+[f'G{i}' for i in range(118)]
    table(tmp_path/'matrix.tsv', ['gene', *[f'C{i}' for i in range(42)]], [(g, *r) for g,r in zip(genes, counts)])
    result = run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path='matrix.tsv', n_hvg=50))
    out, _ = artifacts(result, ['cell_qc.tsv', 'hvg_genes.tsv', 'cluster_markers.tsv', 'qc_summary.json', 'scrna_qc_pca.png', 'scrna_qc_pca.svg'])
    assert result['qc_summary']['n_cells_filtered'] == 2
    assert result['qc_summary']['n_hvg'] == 50
    assert len(result['qc_summary']['cluster_sizes']) == 4
    assert any(float(r['padj']) < .05 for r in read(out/'cluster_markers.tsv'))
    qc = read(out/'cell_qc.tsv')
    assert float(qc[0]['pct_mt']) > 20 and qc[0]['passed'] == 'False'
    again = run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path='matrix.tsv', n_hvg=50))
    assert again['qc_summary']['cell_clusters'] == result['qc_summary']['cell_clusters']
    assert (Path(again['output_dir'])/'cluster_markers.tsv').read_bytes() == (out/'cluster_markers.tsv').read_bytes()


@pytest.mark.parametrize('pipeline,key', [('bulk_rnaseq_deg','counts_path'), ('pathway_enrichment_sop','gmt_path'), ('survival_clinical_sop','clinical_path'), ('singlecell_qc_sop','matrix_path')])
def test_path_traversal(tmp_path, pipeline, key):
    with pytest.raises(ValueError, match='escapes'):
        run_pipeline(pipeline, tmp_path, {key: '../../secret.tsv'})
    assert not (tmp_path/'results').exists()


def test_gmt_exact_hypergeom_and_fresh_output(tmp_path):
    (tmp_path/'sets.gmt').write_text('PathA\tNA\tA\tB\tC\nPathB\tNA\tD\tE\n')
    params = dict(genes=['A','B','a'], gmt_path='sets.gmt', background_size=100, run_slug='ora_test')
    result = run_pipeline('pathway_enrichment_sop', tmp_path, params)
    rows = read(Path(result['output_dir'])/'enrichment_results.tsv')
    assert float(rows[0]['pvalue']) == pytest.approx(stats.hypergeom.sf(1, 100, 3, 2))
    assert rows[0]['overlap_count'] == '2'
    with pytest.raises(FileExistsError): run_pipeline('pathway_enrichment_sop', tmp_path, params)
    with pytest.raises(ValueError): run_pipeline('pathway_enrichment_sop', tmp_path, dict(genes=['A'], run_slug='../bad'))


def test_bh_and_catalog():
    np.testing.assert_allclose(_bh([.01, .04, .03, 1]), [.04, .053333333333, .053333333333, 1])
    assert len(PIPELINE_CATALOG) == 4
    assert all(set(['id','name','category','description','inputs','outputs','default_params']) <= set(r) for r in PIPELINE_CATALOG)


def test_invalid_count_values(tmp_path):
    table(tmp_path/'bad.tsv', ['gene', 'a', 'b'], [['G', -1, 2]])
    with pytest.raises(ValueError, match='nonnegative'):
        run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path='bad.tsv'))


def test_survival_quartiles_and_numeric_categories(tmp_path):
    table(tmp_path/'clinical.tsv', ['time', 'event', 'expression', 'category'],
          [(i+1, int(i % 3 != 0), i, i % 3) for i in range(20)])
    result = run_pipeline('survival_clinical_sop', tmp_path,
                          dict(clinical_path='clinical.tsv', group_col='expression', split_method='quartile'))
    assert result['qc_summary']['n_excluded_middle_quartiles'] == 10
    assert set(result['qc_summary']['groups']) == {'High', 'Low'}
    result = run_pipeline('survival_clinical_sop', tmp_path,
                          dict(clinical_path='clinical.tsv', group_col='category', group_type='categorical'))
    assert len(result['qc_summary']['groups']) == 3
    assert result['qc_summary']['log_rank']['df'] == 2


def test_supplied_clusters_and_csv(tmp_path):
    (tmp_path/'matrix.csv').write_text('gene,C0,C1,C2,C3\nA,20,21,1,2\nB,1,2,20,21\nC,3,4,3,4\n')
    table(tmp_path/'clusters.tsv', ['cell', 'cluster'], [('C3','B'), ('C1','A'), ('C0','A'), ('C2','B')])
    result = run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path=Path('matrix.csv'), clusters_path='clusters.tsv', min_genes=1, n_hvg=2))
    assert result['qc_summary']['cluster_sizes'] == {'A': 2, 'B': 2}
    rows = read(Path(result['output_dir'])/'cluster_markers.tsv')
    assert next(r for r in rows if r['cluster'] == 'A')['gene'] == 'A'


def test_invalid_replicates_and_zero_library(tmp_path):
    table(tmp_path/'counts.tsv', ['gene','A','B'], [['G1',10,20], ['G2',20,10]])
    table(tmp_path/'meta.tsv', ['sample','group'], [['A','case'], ['B','control']])
    with pytest.raises(ValueError, match='replicates'):
        run_pipeline('bulk_rnaseq_deg', tmp_path, dict(counts_path='counts.tsv', meta_path='meta.tsv'))
    table(tmp_path/'matrix.tsv', ['gene','A','B','C'], [['G1',0,0,0]])
    with pytest.raises(ValueError, match='three cells'):
        run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path='matrix.tsv', min_genes=0))


def test_bulk_control_orientation_and_min_count_enforcement(tmp_path):
    # 'Case' sorts alphabetically before 'Control', yet Control must stay the denominator.
    rng = np.random.default_rng(7)
    genes = ['UP_GENE', 'NOISE_LOW', 'SINGLE_SPIKE'] + [f'BG{i:02}' for i in range(40)]
    counts = np.zeros((len(genes), 6), dtype=int)
    counts[0, :3] = [1800, 1900, 1750]   # Case
    counts[0, 3:] = [60, 55, 65]         # Control
    counts[1, :] = [1, 1, 0, 0, 0, 0]    # sum=2 < min_count=10, nonzero=2 -> must be filtered
    counts[2, :] = [500, 0, 0, 0, 0, 0]  # single-sample spike -> must be filtered
    counts[3:, :] = rng.poisson(120, (40, 6))
    samples = ['C1', 'C2', 'C3', 'N1', 'N2', 'N3']
    table(tmp_path/'counts.tsv', ['gene', *samples], [(g, *r) for g, r in zip(genes, counts)])
    table(tmp_path/'meta.tsv', ['Sample', 'Condition'], [(s, 'Case' if s.startswith('C') else 'Control') for s in samples])
    result = run_pipeline('bulk_rnaseq_deg', tmp_path, dict(counts_path='counts.tsv', meta_path='meta.tsv', case_group='', control_group='', min_count=10))
    assert result['qc_summary']['control_group'] == 'Control'
    assert result['qc_summary']['case_group'] == 'Case'
    deg = {r['gene']: r for r in read(Path(result['output_dir'])/'deg_all.tsv')}
    assert float(deg['UP_GENE']['log2FoldChange']) > 2.0
    assert deg['UP_GENE']['classification'] == 'Up'
    assert 'NOISE_LOW' not in deg and 'SINGLE_SPIKE' not in deg


def test_enrichment_supports_edger_seurat_columns_and_ensembl_hint(tmp_path):
    table(tmp_path/'edger.tsv', ['symbol', 'logFC', 'FDR'], [
        ['FKBP5', 2.4, 0.001], ['TSC22D3', 2.1, 0.002], ['ZBTB16', 1.9, 0.003],
        ['PER1', 1.8, 0.004], ['SGK1', 1.6, 0.005], ['TP53', -2.5, 0.001], ['MYC', 3.0, 0.80],
    ])
    res = run_pipeline('pathway_enrichment_sop', tmp_path, dict(deg_path='edger.tsv', direction='up', padj_cutoff=0.05))
    assert res['qc_summary']['selected_genes'] == 5
    hit = next(r for r in read(Path(res['output_dir'])/'enrichment_results.tsv') if r['pathway'] == 'Glucocorticoid response')
    assert float(hit['padj']) < 0.05
    hint_res = run_pipeline('pathway_enrichment_sop', tmp_path, dict(genes=['ENSG00000141510', 'ENSG00000146648']))
    assert 'Ensembl' in hint_res['qc_summary'].get('id_hint', '')


def test_singlecell_dot_mt_genes_and_tcga_survival_aliases(tmp_path):
    rng = np.random.default_rng(11)
    counts = rng.poisson(3, (60, 20))
    counts[0, :2] = 600  # R make.names() converts MT-CO1 -> MT.CO1
    genes = ['MT.CO1'] + [f'G{i}' for i in range(59)]
    table(tmp_path/'sc.tsv', ['gene', *[f'C{i}' for i in range(20)]], [(g, *r) for g, r in zip(genes, counts)])
    sc = run_pipeline('singlecell_qc_sop', tmp_path, dict(matrix_path='sc.tsv', min_genes=10, n_hvg=20, n_clusters=2))
    assert sc['qc_summary']['n_mitochondrial_genes'] == 1
    assert sc['qc_summary']['n_cells_filtered'] == 2

    rows = [(i + 1, 1, 'High') for i in range(15)] + [(25 + i, int(i < 10), 'Low') for i in range(15)]
    table(tmp_path/'tcga.tsv', ['OS.time', 'OS', 'risk'], rows)
    surv = run_pipeline('survival_clinical_sop', tmp_path, dict(clinical_path='tcga.tsv', group_col='risk'))
    assert surv['qc_summary']['n_total'] == 30
    assert surv['qc_summary']['log_rank']['pvalue'] < 0.01


def test_catalog_contains_structured_stages_and_skill_outline_preserved():
    from app import enhancements, chat_workflow
    for item in PIPELINE_CATALOG:
        assert len(item['stages']) >= 4
        assert item['upstream_prerequisite']
        assert item['scientific_notes']
        assert set(item['default_params']).issubset(item['param_meta'])
    prompt_text = chat_workflow.prompt(sop_id='singlecell_qc_sop')
    assert '上游前置要求' in prompt_text and '质控闸门' in prompt_text
    long_skill = '# Intro\n' + ('detail ' * 1200) + '\n## Step 4: Clustering\nBody\n## Step 5: QC Gate & Plot\nEnd\n'
    parts = enhancements.skill_prompt_parts([{'name': 'scanpy-full', 'body': long_skill}])
    assert len(parts[1].split('\n', 1)[1]) <= 6000
    assert enhancements.TRUNCATION in parts[1]
    assert 'Step 5: QC Gate & Plot' in parts[1]
