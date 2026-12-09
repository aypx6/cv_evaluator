import io
import numpy as np
import pytest
from fastapi.testclient import TestClient
from app.ahp import calculate_ahp, SEED_MATRICES
from app.scoring import weighted_score, extract_features
from app.taxonomy import education_taxonomy, recommend_departments
from app.main import app, read_cv

client = TestClient(app)

@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CV_EVALUATOR_DB_PATH", str(tmp_path / "test_cv_evaluator.db"))

def test_seed_matrices_reciprocal_and_normalized():
    for matrix in SEED_MATRICES.values():
        assert np.allclose(matrix * matrix.T, 1)
        result = calculate_ahp(matrix)
        assert sum(result['weights']) == pytest.approx(1)
        assert result['random_index'] == 1.24

def test_ahp_rejects_nonreciprocal():
    m = np.ones((6,6)); m[0,1] = 3
    with pytest.raises(ValueError): calculate_ahp(m)

def test_score_formula_and_na_renormalization():
    weights = [0.25,0.25,0.2,0.1,0.1,0.1]
    assert weighted_score([5,5,5,5,5,5], weights) == 100
    assert weighted_score([1,1,1,1,1,1], weights) == 20
    assert weighted_score([5,None,1,None,None,None], weights) == pytest.approx(64.44, abs=.02)

def test_score_rejects_invalid_rating():
    with pytest.raises(ValueError): weighted_score([6,2,3,4,3,2],[1/6]*6)

def test_fresher_p1_uses_project_evidence():
    text = '''Projects\nBuilt a Python dashboard with SQL database. Implemented data cleaning and testing.\nSkills\nPython SQL Git\nEducation\nBachelor of Technology in Computer Science'''
    result = extract_features(text, 'fresher')
    assert result['scores'][0] >= 3
    assert result['parameter_details'][0]['manual_review_required'] is True
    assert result['parameter_details'][0]['evidence_excerpts']

def test_unknown_institution_not_penalized_or_ranked():
    result = education_taxonomy('Bachelor of Science in Computer Science, Example Unknown University')
    assert result['institution']['institution_match'] is None
    assert result['institution']['used_in_p3_score'] is False
    assert 'unclassified' in result['institution_taxonomy_status']

def test_department_suggestions_require_signals():
    assert recommend_departments('Python SQL Pandas Power BI dashboard').get('suggestions')
    assert recommend_departments('I am a motivated candidate').get('suggestions') == []

def test_file_validation_and_txt_upload():
    response = client.post('/api/evaluate', files={'file': ('cv.txt', b'Projects\n' + b'Python SQL built data dashboard. ' * 20, 'text/plain')}, data={'group':'fresher'})
    assert response.status_code == 200
    assert 'overall_ahp_score' in response.json()

def test_rejects_unsupported_upload():
    response = client.post('/api/evaluate', files={'file': ('cv.exe', b'abc', 'application/octet-stream')}, data={'group':'fresher'})
    assert response.status_code == 400

def test_docx_and_text_extraction(tmp_path):
    from docx import Document
    doc = Document(); doc.add_paragraph('Education'); doc.add_paragraph('BTech Computer Science')
    path = tmp_path / 'sample.docx'; doc.save(path)
    assert 'Computer Science' in read_cv('sample.docx', path.read_bytes())
    assert read_cv('sample.txt', b'hello') == 'hello'

def test_batch_upload_evaluates_multiple_cvs_and_reports_bad_files():
    cv = b'Projects\n' + b'Python SQL built data dashboard and tested the application. ' * 8
    response = client.post('/api/evaluate/batch', files=[
        ('files', ('first.txt', cv, 'text/plain')),
        ('files', ('bad.exe', b'nope', 'application/octet-stream')),
    ], data={'group':'fresher'})
    assert response.status_code == 200
    data = response.json()
    assert data['count'] == 2 and data['successful'] == 1 and data['failed'] == 1
    assert data['results'][0]['status'] == 'success'
    assert data['results'][1]['status'] == 'error'
    assert len(data['ranking']) == 1

def test_evidence_ledger_has_ids_mappings_and_overlap_flags():
    text = '''Projects\nDeveloped a Python classification model and evaluated it with precision and recall.\nSkills\nPython, machine learning\nEducation\nBachelor of Science in Computer Science'''
    result = extract_features(text, 'fresher', 'technology')
    ledger = result['evidence']['evidence_ledger']
    assert ledger
    assert all(row['claim_id'].startswith('CLM-') for row in ledger)
    assert all(row['parameter_ids'] for row in ledger)
    assert result['evidence']['domain_profile']['id'] == 'technology'
    assert result['rubric_version'] == '1.0.0'

def test_domain_profile_unknown_is_rejected():
    with pytest.raises(ValueError):
        extract_features('Some sufficiently long CV text', 'fresher', 'not-a-domain')

def test_read_cv_unsupported_extension_error():
    with pytest.raises(ValueError, match=r'^Unsupported file type\.'):
        read_cv('malware.exe', b'abc')

def test_years_not_counted_as_quantified_metrics():
    text_year = 'Projects\nDeveloped an internal tracking tool in 2024 using Python and SQL.'
    res_year = extract_features(text_year, 'fresher')
    assert res_year['evidence']['achievement_sentences_detected'] == []
    assert res_year['evidence']['project_quality_signals']['outcome_or_metric_evidence'] is False

    text_metric = 'Projects\nReduced query latency by 40% for 500 users using Python and SQL.'
    res_metric = extract_features(text_metric, 'fresher')
    assert res_metric['evidence']['achievement_sentences_detected']
    assert res_metric['evidence']['project_quality_signals']['outcome_or_metric_evidence'] is True

def test_p5_word_boundary_no_false_positive_on_led_substrings():
    text = 'Summary\nDetailed reports, enabled dashboards, installed packages, and scheduled jobs.'
    res = extract_features(text, 'fresher')
    assert res['scores'][4] == 1

def test_education_taxonomy_word_boundaries_and_ranking():
    noise = education_taxonomy('Built charts and combat simulations with modern tools.')
    assert noise['degree_family'] == 'unknown'
    finance_cv = education_taxonomy('Bachelor of Finance and Accounting with coursework in information technology.')
    assert finance_cv['degree_family'] == 'business_finance'

def test_compound_and_dated_headings_detected():
    text = (
        'Work Experience (2022-2025)\n'
        'Built internal reporting scripts.\n'
        'Technical Skills & Tools\n'
        'Python, SQL\n'
        'Education & Certifications\n'
        'Bachelor of Science in Computer Science\n'
    )
    res = extract_features(text, 'experienced')
    sections = res['evidence']['sections_detected']
    assert sections['experience'] is True
    assert sections['skills'] is True
    assert sections['education'] is True
    assert sections['certifications'] is True

    prose_only = 'Experience with Python and SQL was gained across assignments.\nEducation matters.'
    res_prose = extract_features(prose_only, 'experienced')
    assert res_prose['evidence']['sections_detected']['experience'] is False
    assert res_prose['evidence']['sections_detected']['education'] is False

def test_configs_are_single_source_of_truth():
    import json
    from pathlib import Path
    from app import ahp, scoring, taxonomy

    root = Path(__file__).resolve().parent.parent
    rubrics = json.loads((root / 'config' / 'rubrics.json').read_text(encoding='utf-8'))
    matrices = json.loads((root / 'data' / 'example_ahp_matrices.json').read_text(encoding='utf-8'))
    tax_json = json.loads((root / 'data' / 'education_taxonomy.json').read_text(encoding='utf-8'))

    assert scoring.PARAMETER_NAMES == [p['name'] for p in rubrics['parameters']]
    assert ahp.PARAMETERS == [f"{p['id']} {p['name']}" for p in rubrics['parameters']]
    assert np.allclose(ahp.FRESHER_MATRIX, np.array(matrices['fresher'], dtype=float))
    assert np.allclose(ahp.EXPERIENCED_MATRIX, np.array(matrices['experienced'], dtype=float))
    assert taxonomy.TAXONOMY_VERSION == tax_json['taxonomy_version']
    assert taxonomy.TAXONOMY_SOURCE == tax_json['source']

def test_config_and_ahp_endpoints():
    assert client.get('/api/health').status_code == 200
    assert client.get('/api/config/rubrics').json()['version'] == '1.0.0'
    assert 'technology' in client.get('/api/config/domains').json()['profiles']
    res = client.post('/api/ahp/weights', json={'group': 'experienced', 'matrix': SEED_MATRICES['experienced'].tolist()})
    assert res.status_code == 200
    body = res.json()
    assert body['group'] == 'experienced'
    assert body['provisional'] is False

def test_job_description_overlap_is_separate_from_ahp_score():
    from app.scoring import job_description_overlap
    assert job_description_overlap('Python SQL developer', None) is None
    assert job_description_overlap('Python SQL developer', '   ') is None

    cv_bytes = b'Projects\n' + b'Built a Python and SQL analytics pipeline with automated testing. ' * 8
    jd_text = 'Looking for Python, SQL, and Kubernetes experience with automated testing.'

    no_jd = client.post('/api/evaluate', files={'file': ('cv.txt', cv_bytes, 'text/plain')}, data={'group': 'fresher'}).json()
    with_jd = client.post(
        '/api/evaluate',
        files={'file': ('cv.txt', cv_bytes, 'text/plain')},
        data={'group': 'fresher', 'job_description': jd_text},
    ).json()

    assert no_jd['job_description_overlap'] is None
    assert with_jd['overall_ahp_score'] == no_jd['overall_ahp_score']
    overlap = with_jd['job_description_overlap']
    assert overlap['included_in_ahp_score'] is False
    assert 'python' in overlap['matched_terms']
    assert 'sql' in overlap['matched_terms']
    assert 'kubernetes' in overlap['unmatched_terms_sample']
    assert 0 < overlap['overlap_percent'] < 100

    batch_jd = client.post(
        '/api/evaluate/batch',
        files=[('files', ('cv.txt', cv_bytes, 'text/plain'))],
        data={'group': 'fresher', 'job_description': jd_text},
    ).json()
    assert batch_jd['results'][0]['result']['job_description_overlap']['matched_count'] == overlap['matched_count']


def _build_minimal_pdf(text: str) -> bytes:
    """Construct a minimal valid single-page PDF containing ASCII text."""
    escaped = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET\n".encode('ascii')
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode('ascii') + stream + b"endstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode('ascii'))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode('ascii'))
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode('ascii'))
    return bytes(out)

def test_pdf_text_extraction_and_evaluate():
    sample = "Work Experience Built Python SQL analytics dashboards and reduced processing time by 30% across 2022 and 2024. " * 3
    pdf_bytes = _build_minimal_pdf(sample)
    extracted = read_cv('resume.pdf', pdf_bytes)
    assert 'Python SQL analytics' in extracted
    res = client.post('/api/evaluate', files={'file': ('resume.pdf', pdf_bytes, 'application/pdf')}, data={'group': 'experienced'})
    assert res.status_code == 200
    assert res.json()['group'] == 'experienced'

def test_experienced_group_scoring_and_rubric_anchor():
    text = (
        'Work Experience\n'
        'Software Engineer (Jan 2020 - Dec 2023)\n'
        'Developed Python APIs and reduced deployment time by 40% for 200 users.\n'
        'Projects\n'
        'Built an internal monitoring project in 2022.\n'
        'Skills\n'
        'Python, SQL, Git, Docker, AWS, Linux\n'
        'Education\n'
        'Bachelor of Technology in Computer Science\n'
    )
    res = extract_features(text, 'experienced', 'technology')
    assert res['scores'][0] >= 4
    assert res['parameter_details'][0]['rubric_anchor_reference'] == '1.0.0:P1:experienced'
    assert 'responsibilities' in res['parameter_details'][0]['rubric_guidance'].lower()

def test_weights_endpoint_and_custom_matrix_evaluation():
    for grp in ('fresher', 'experienced'):
        r = client.get(f'/api/weights/{grp}')
        assert r.status_code == 200
        data = r.json()
        assert data['provisional'] is True
        assert len(data['provisional_matrix']) == 6
    assert client.get('/api/weights/invalid').status_code == 400

    import json
    cv_bytes = b'Projects\n' + b'Python SQL built data dashboard and tested it. ' * 8
    res = client.post(
        '/api/evaluate',
        files={'file': ('cv.txt', cv_bytes, 'text/plain')},
        data={'group': 'fresher', 'custom_matrix': json.dumps(SEED_MATRICES['experienced'].tolist())},
    )
    assert res.status_code == 200
    body = res.json()
    assert body['custom_weights_used'] is True
    assert body['ahp_weights_provisional'] is False

def test_evaluate_error_boundaries():
    assert client.post('/api/evaluate', files={'file': ('empty.txt', b'', 'text/plain')}, data={'group': 'fresher'}).status_code == 400
    assert client.post('/api/evaluate', files={'file': ('short.txt', b'Too short', 'text/plain')}, data={'group': 'fresher'}).status_code == 422
    too_big = b'a' * (15 * 1024 * 1024 + 1)
    assert client.post('/api/evaluate', files={'file': ('huge.txt', too_big, 'text/plain')}, data={'group': 'fresher'}).status_code == 413
    valid_cv = b'Projects\n' + b'Python SQL analytics dashboard. ' * 10
    assert client.post('/api/evaluate', files={'file': ('cv.txt', valid_cv, 'text/plain')}, data={'group': 'badgroup'}).status_code == 400
    assert client.post('/api/evaluate', files={'file': ('cv.txt', valid_cv, 'text/plain')}, data={'group': 'fresher', 'domain': 'unknown'}).status_code == 400
    assert client.post('/api/evaluate', files={'file': ('cv.txt', valid_cv, 'text/plain')}, data={'group': 'fresher', 'custom_matrix': 'not-json'}).status_code == 400

    batch_31 = [('files', (f'cv_{i}.txt', valid_cv, 'text/plain')) for i in range(31)]
    assert client.post('/api/evaluate/batch', files=batch_31, data={'group': 'fresher'}).status_code == 413

def test_static_ui_assets_served():
    home = client.get('/')
    assert home.status_code == 200
    assert 'id="job-description"' in home.text
    assert 'id="reviewer-score-box"' in home.text
    assert 'id="batch-folder"' in home.text
    assert 'id="candidate-meta"' in home.text
    assert client.get('/static/app.js').status_code == 200
    assert client.get('/static/style.css').status_code == 200

def test_candidate_metadata_extraction():
    from app.scoring import extract_candidate_metadata
    text = (
        "Curriculum Vitae\n"
        "Jane M. Doe\n"
        "jane.doe@example.com | +1 (415) 555-0199\n"
        "linkedin.com/in/janedoe | github.com/janedoe\n"
        "Work Experience\n"
        "Software Engineer (2020-2024)\n"
    )
    meta = extract_candidate_metadata(text)
    assert meta['name'] == 'Jane M. Doe'
    assert meta['email'] == 'jane.doe@example.com'
    assert meta['phone'] == '+1 (415) 555-0199'
    assert 'linkedin.com/in/janedoe' in meta['links']
    assert 'github.com/janedoe' in meta['links']
    assert meta['used_in_scoring'] is False

    # Year ranges must not be parsed as phone numbers
    year_only = "Projects\nBuilt a Python dashboard during 2020-2024.\n"
    meta_year = extract_candidate_metadata(year_only)
    assert meta_year['phone'] is None
    assert meta_year['name'] is None

def test_batch_zip_upload_extracts_cvs_and_skips_non_cvs():
    import zipfile
    buf = io.BytesIO()
    cv_one = "Alice Smith\nalice@example.com\nProjects\n" + "Built a Python SQL analytics dashboard and reduced latency by 30%. " * 6
    cv_two = "Bob Lee\nbob@example.com\nProjects\n" + "Implemented automated testing pipeline in Python and Git. " * 6
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('folder/alice.txt', cv_one.encode('utf-8'))
        zf.writestr('folder/bob.txt', cv_two.encode('utf-8'))
        zf.writestr('folder/photo.png', b'not-a-cv')
        zf.writestr('__MACOSX/folder/._alice.txt', b'junk')
        zf.writestr('../evil/bad.txt', b'Short')

    res = client.post(
        '/api/evaluate/batch',
        files=[('files', ('applicants.zip', buf.getvalue(), 'application/zip'))],
        data={'group': 'fresher'},
    )
    assert res.status_code == 200
    data = res.json()
    assert data['successful'] == 2
    assert data['failed'] == 1  # bad.txt had <200 chars after '..' stripping
    assert data['skipped_count'] == 2
    assert any('photo.png' in s['filename'] for s in data['skipped_files'])
    names = {r.get('candidate_name') for r in data['ranking']}
    assert {'Alice Smith', 'Bob Lee'}.issubset(names)

    bad_zip = client.post(
        '/api/evaluate/batch',
        files=[('files', ('corrupt.zip', b'not-a-zip', 'application/zip'))],
        data={'group': 'fresher'},
    )
    assert bad_zip.status_code == 200
    assert bad_zip.json()['failed'] == 1

def test_aliases_and_required_terms_matching():
    from app.scoring import job_description_overlap, required_criteria_check
    cv_text = "Projects\nBuilt a ReactJS and Postgres web service using ML and K8s pipelines.\nSkills\nJS, Postgres, ML, PM\n"
    res = extract_features(cv_text, 'fresher')
    detected_lower = {s.lower() for s in res['evidence']['skills_detected']}
    assert {'javascript', 'postgresql', 'machine learning', 'project management'}.issubset(detected_lower)

    jd = job_description_overlap(cv_text, "Looking for JavaScript, PostgreSQL, Kubernetes, and Docker.")
    assert 'javascript' in jd['matched_terms']
    assert 'postgresql' in jd['matched_terms']
    assert 'kubernetes' in jd['matched_terms']
    assert 'docker' in jd['unmatched_terms_sample']

    req = required_criteria_check(cv_text, "PostgreSQL, Machine Learning, Terraform")
    assert req['required_count'] == 3
    assert req['matched_required'] == ['PostgreSQL', 'Machine Learning']
    assert req['missing_required'] == ['Terraform']
    assert req['all_required_matched'] is False

def test_ocr_fallback_and_duplicate_detection(monkeypatch):
    from app import main as app_main
    scanned_pdf = _build_minimal_pdf("")
    ocr_sample = "Jane Candidate\nProjects\n" + "Implemented Python SQL analytics pipeline and reduced latency by 35%. " * 6
    monkeypatch.setattr(app_main, "try_ocr_pdf", lambda _data: ocr_sample)

    res = client.post('/api/evaluate', files={'file': ('scanned.pdf', scanned_pdf, 'application/pdf')}, data={'group': 'fresher'})
    assert res.status_code == 200
    body = res.json()
    assert body['ocr_used'] is True
    assert any('OCR fallback' in w for w in body['warnings'])

    dup_cv = b"Projects\n" + b"Developed a Python and SQL dashboard and improved speed by 25%. " * 6
    batch_res = client.post(
        '/api/evaluate/batch',
        files=[
            ('files', ('cand_a.txt', dup_cv, 'text/plain')),
            ('files', ('cand_a_copy.txt', dup_cv, 'text/plain')),
        ],
        data={'group': 'fresher'},
    )
    assert batch_res.status_code == 200
    bdata = batch_res.json()
    assert bdata['duplicate_count'] == 1
    assert bdata['results'][1]['duplicate_warning'] is True
    assert bdata['results'][1]['duplicate_of'] == 'cand_a.txt'

def test_saved_job_roles_and_evaluation_persistence():
    role_res = client.post('/api/roles', json={
        'title': 'Backend Engineer',
        'group': 'fresher',
        'domain': 'technology',
        'job_description': 'Python SQL Docker APIs',
        'required_terms': 'Python, SQL',
        'custom_matrix': SEED_MATRICES['fresher'].tolist(),
    })
    assert role_res.status_code == 200
    role = role_res.json()
    role_id = role['id']
    assert any(r['id'] == role_id for r in client.get('/api/roles').json()['roles'])

    cv_bytes = (
        b"Priya Nair\npriya@example.com\nProjects\n"
        + b"Built a Python SQL API service and reduced latency by 30%. " * 6
    )
    eval_res = client.post(
        '/api/evaluate',
        files={'file': ('priya.txt', cv_bytes, 'text/plain')},
        data={'group': 'fresher', 'domain': 'technology', 'role_id': role_id},
    )
    assert eval_res.status_code == 200
    ev = eval_res.json()
    assert ev['saved'] is True
    review_id = ev['review_id']

    listed = client.get(f'/api/evaluations?role_id={role_id}&q=priya').json()
    assert listed['count'] == 1
    assert listed['evaluations'][0]['role_title'] == 'Backend Engineer'

    patch_res = client.patch(f'/api/evaluations/{review_id}', json={
        'adjusted_scores': [5, 5, 5, 5, 5, 5],
        'pipeline_status': 'shortlisted',
        'reviewer_notes': 'Strong backend project evidence.',
    })
    assert patch_res.status_code == 200
    updated = patch_res.json()
    assert updated['effective_overall'] == 100.0
    assert updated['heuristic_overall'] == ev['overall_ahp_score']
    assert updated['pipeline_status'] == 'shortlisted'
    assert updated['reviewer_notes'] == 'Strong backend project evidence.'

    assert client.get('/api/evaluations?status=shortlisted').json()['count'] == 1
    assert client.delete(f'/api/evaluations/{review_id}').status_code == 200
    assert client.delete(f'/api/roles/{role_id}').status_code == 200
    assert client.get(f'/api/evaluations/{review_id}').status_code == 404

def test_blind_mode_redaction_and_calibration_and_audit():
    cv_bytes = (
        b"Rohan Verma\nrohan.verma@example.com | +91 9876543210\nProjects\n"
        + b"Rohan Verma built a Python SQL analytics dashboard and improved speed by 40%. " * 5
    )
    ev = client.post('/api/evaluate', files={'file': ('rohan_verma.txt', cv_bytes, 'text/plain')}, data={'group': 'fresher'}).json()
    rid = ev['review_id']

    blind_single = client.get(f'/api/evaluations/{rid}?blind=true').json()
    assert blind_single['candidate_name'] == f"Candidate #{rid[:6]}"
    assert blind_single['candidate_email'] is None
    assert blind_single['candidate_phone'] is None
    assert blind_single['filename'] == f"blind_cv_{rid[:6]}"
    assert 'rohan.verma@example.com' not in str(blind_single['result']['parameter_details'])
    assert 'Rohan Verma' not in str(blind_single['result']['evidence']['evidence_ledger'])

    blind_list = client.get('/api/evaluations?blind=true').json()
    assert blind_list['blind_mode'] is True
    assert blind_list['evaluations'][0]['candidate_email'] is None

    r1 = client.post(f'/api/evaluations/{rid}/reviews', json={
        'reviewer_name': 'Alice',
        'adjusted_scores': [5, 4, 4, 4, 4, 4],
        'notes': 'Strong project ownership',
    })
    assert r1.status_code == 200
    r2 = client.post(f'/api/evaluations/{rid}/reviews', json={
        'reviewer_name': 'Bob',
        'adjusted_scores': [2, 4, 4, 4, 4, 4],
        'notes': 'Needs deeper validation',
    })
    assert r2.status_code == 200
    cal = r2.json()
    assert cal['review_count'] == 2
    assert cal['overall_spread'] > 0
    assert cal['parameter_spread'][0]['spread'] == 3
    assert cal['parameter_spread'][0]['high_disagreement'] is True

    audit = client.get(f'/api/evaluations/{rid}/audit').json()
    actions = [x['action'] for x in audit['logs']]
    actors = {x['actor'] for x in audit['logs']}
    assert 'created' in actions
    assert 'calibration_submitted' in actions
    assert {'Alice', 'Bob'}.issubset(actors)

def test_auth_rbac_and_pii_redaction_and_retention_purge(monkeypatch):
    monkeypatch.setenv("CV_EVALUATOR_AUTH_ENABLED", "true")
    monkeypatch.setenv("CV_EVALUATOR_AUTH_SECRET", "test-secret-key-123456")

    status_before = client.get('/api/auth/status').json()
    assert status_before['auth_enabled'] is True
    assert status_before['has_users'] is False
    assert status_before['user'] is None

    # Unauthenticated access is blocked when auth is enabled
    assert client.get('/api/evaluations').status_code == 401

    # Bootstrap initial admin
    boot = client.post('/api/auth/bootstrap', json={'username': 'hradmin', 'password': 'Password123!'})
    assert boot.status_code == 200
    admin_token = boot.json()['token']
    admin_hdr = {'Authorization': f'Bearer {admin_token}'}

    # Second bootstrap is rejected
    assert client.post('/api/auth/bootstrap', json={'username': 'other', 'password': 'Password123!'}).status_code == 409

    # Create a hiring_manager user
    hm = client.post('/api/users', json={'username': 'hmuser', 'password': 'Password123!', 'role': 'hiring_manager'}, headers=admin_hdr)
    assert hm.status_code == 200
    hm_login = client.post('/api/auth/login', json={'username': 'hmuser', 'password': 'Password123!'}).json()
    hm_hdr = {'Authorization': f"Bearer {hm_login['token']}"}

    # Evaluate a CV as admin
    cv_bytes = b"Meera Joshi\nmeera@example.com | +91 9811122233\nProjects\n" + b"Built a Python SQL API pipeline and improved latency by 20%. " * 6
    ev = client.post('/api/evaluate', files={'file': ('meera.txt', cv_bytes, 'text/plain')}, data={'group': 'fresher'}, headers=admin_hdr)
    assert ev.status_code == 200
    rid = ev.json()['review_id']

    # Hiring manager can read and update notes, but cannot purge or list users
    assert client.get('/api/evaluations', headers=hm_hdr).status_code == 200
    assert client.post('/api/admin/purge?older_than_days=0', headers=hm_hdr).status_code == 403
    assert client.get('/api/users', headers=hm_hdr).status_code == 403

    # Permanent PII redaction
    redacted = client.post(f'/api/evaluations/{rid}/redact-pii', headers=admin_hdr)
    assert redacted.status_code == 200
    assert redacted.json()['candidate_email'] is None
    assert redacted.json()['candidate_name'] == f"Candidate #{rid[:6]}"

    # Retention purge (older_than_days=0 deletes all records up to now)
    purged = client.post('/api/admin/purge?older_than_days=0', headers=admin_hdr)
    assert purged.status_code == 200
    assert purged.json()['deleted_count'] >= 1
    assert client.get('/api/evaluations', headers=admin_hdr).json()['count'] == 0


def test_scoring_cpp_csharp_cicd_and_word_boundaries():
    from app.scoring import extract_candidate_metadata, job_description_overlap

    cv_text = (
        "José García\n"
        "https://github.com/josegarcia/analytics-engine\n"
        "Projects\n"
        "Enabled 25% faster builds with C++, C#, and CI/CD pipelines. "
        "Reduced latency by 40% for 500 users.\n"
    )
    res = extract_features(cv_text, 'fresher', 'technology')
    detected_lower = {s.lower() for s in res['evidence']['skills_detected']}
    assert {'c++', 'c#', 'ci/cd'}.issubset(detected_lower)

    # "Enabled" must not match action word "led" via substring
    ach = res['evidence']['achievement_sentences_detected']
    assert len(ach) == 1
    assert 'Reduced latency by 40%' in ach[0]

    jd = job_description_overlap(cv_text, "Looking for C++, C#, and CI/CD engineer.")
    assert 'c++' in jd['matched_terms']
    assert 'c#' in jd['matched_terms']
    assert 'ci/cd' in jd['matched_terms']

    meta = extract_candidate_metadata(cv_text)
    assert meta['name'] == 'José García'
    assert 'https://github.com/josegarcia/analytics-engine' in meta['links']


def test_blind_mode_redacts_nested_fields_and_blocks_pii_search():
    cv_bytes = (
        b"Ananya Sharma\nananya.sharma@example.com | +91 9822233344\n"
        b"https://github.com/ananyasharma/cv-project\n"
        b"Projects\n"
        + b"Ananya reduced API latency by 35% using Python and SQL and https://github.com/ananyasharma/cv-project. " * 4
    )
    ev = client.post('/api/evaluate', files={'file': ('ananya_sharma.txt', cv_bytes, 'text/plain')}, data={'group': 'fresher'}).json()
    rid = ev['review_id']
    client.patch(f'/api/evaluations/{rid}', json={'reviewer_notes': 'Follow up with Ananya Sharma'})

    blind = client.get(f'/api/evaluations/{rid}?blind=true').json()
    assert blind['reviewer_notes'] == '[Redacted in blind review]'
    assert blind['result']['evidence']['education_taxonomy']['institution_taxonomy_status'] == 'redacted for blind review'
    assert 'Ananya' not in str(blind['result']['evidence']['achievement_sentences_detected'])
    assert 'ananyasharma' not in str(blind['result']['evidence']['evidence_ledger'])

    # Blind search must not reveal candidates by matching hidden PII
    probed = client.get('/api/evaluations?blind=true&q=ananya').json()
    assert probed['count'] == 0

    blind_audit = client.get(f'/api/evaluations/{rid}/audit?blind=true').json()
    created_log = [x for x in blind_audit['logs'] if x['action'] == 'created'][0]
    assert created_log['details']['filename'] == f"blind_cv_{rid[:6]}"


def test_unknown_role_id_rejected_and_ui_fixes_present():
    cv_bytes = b'Projects\n' + b'Python SQL analytics dashboard and automated testing. ' * 8
    bad_role = client.post(
        '/api/evaluate',
        files={'file': ('cv.txt', cv_bytes, 'text/plain')},
        data={'group': 'fresher', 'role_id': 'nonexistent-role-id'},
    )
    assert bad_role.status_code == 400

    js_text = client.get('/static/app.js').text
    assert 'const customNote' in js_text
    html_text = client.get('/').text
    assert '.text' in html_text
    for cid in ('verify-links-toggle', 'use-semantic-toggle', 'verify-links-btn', 'semantic-score-card', 'verification-section'):
        assert f'id="{cid}"' in html_text
    for img_path in ('/static/images/hero-engine.jpg', '/static/images/cv-intake.jpg', '/static/images/blind-calibration.jpg'):
        assert client.get(img_path).status_code == 200


def test_ssrf_guard_and_github_project_link_verification():
    import httpx
    from app.verifier import is_safe_public_url, verify_project_links

    for bad_url in (
        'http://127.0.0.1/secret',
        'http://169.254.169.254/latest/meta-data/',
        'http://localhost:8000/api/health',
        'http://10.0.0.5/internal',
        'ftp://example.com/file',
    ):
        ok, _ = is_safe_public_url(bad_url)
        assert ok is False

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == 'https://api.github.com/repos/janedoe/ml-service':
            return httpx.Response(200, json={
                'full_name': 'janedoe/ml-service',
                'description': 'Python analytics service',
                'fork': False,
                'archived': False,
                'stargazers_count': 12,
                'forks_count': 2,
                'topics': ['python', 'fastapi'],
                'language': 'Python',
            })
        if url == 'https://api.github.com/repos/janedoe/ml-service/languages':
            return httpx.Response(200, json={'Python': 8500, 'Dockerfile': 500})
        if url == 'https://api.github.com/repos/janedoe/ml-service/contents/':
            return httpx.Response(200, json=[
                {'name': 'README.md'},
                {'name': 'tests'},
                {'name': '.github'},
                {'name': 'Dockerfile'},
                {'name': 'requirements.txt'},
            ])
        if url.startswith('https://api.github.com/repos/janedoe/ml-service/commits'):
            return httpx.Response(200, json=[
                {'author': {'login': 'janedoe'}, 'commit': {'author': {'name': 'Jane Doe', 'email': 'jane@example.com'}}}
            ])
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    cv_text = 'Jane Doe\njane@example.com\nProjects\nBuilt https://github.com/janedoe/ml-service using Python, Docker, and Kubernetes.'
    res = verify_project_links(
        cv_text,
        claimed_skills=['Python', 'Docker', 'Kubernetes'],
        candidate_name='Jane Doe',
        candidate_email='jane@example.com',
        client=mock_client,
    )
    assert res['verified_repo_count'] == 1
    assert res['original_repo_count'] == 1
    assert 'Python' in res['corroborated_skills']
    assert 'Docker' in res['corroborated_skills']
    assert 'Kubernetes' in res['uncorroborated_claimed_skills']
    assert res['github_repos'][0]['signals']['has_readme'] is True
    assert res['github_repos'][0]['signals']['has_tests'] is True
    assert res['github_repos'][0]['signals']['has_ci'] is True
    assert res['github_repos'][0]['author_match_hint'] == 'matched_name_or_handle'
    assert res['included_in_ahp_score'] is False


def test_on_demand_link_verification_and_blind_redaction(monkeypatch):
    from app import main as app_main

    def fake_verify(cv_text, claimed_skills=None, candidate_name=None, candidate_email=None):
        return {
            'links_found_count': 1,
            'verified_repo_count': 1,
            'original_repo_count': 1,
            'verified_profile_count': 0,
            'reachable_live_count': 0,
            'github_repos': [{
                'url': 'https://github.com/janedoe/ml-service',
                'full_name': 'janedoe/ml-service',
                'status': 'verified',
                'verified': True,
                'is_fork': False,
                'languages': ['Python'],
                'signals': {'has_readme': True, 'has_tests': True},
                'author_match_hint': 'matched_name_or_handle',
            }],
            'github_profiles': [],
            'live_urls': [],
            'corroborated_skills': ['Python'],
            'uncorroborated_claimed_skills': [],
            'additional_repo_skills': [],
            'verification_score': 85.0,
            'included_in_ahp_score': False,
            'note': 'Verified via mock.',
        }

    monkeypatch.setattr(app_main, 'verify_project_links', fake_verify)
    cv_bytes = (
        b"Jane Doe\njane@example.com\nhttps://github.com/janedoe/ml-service\nProjects\n"
        + b"Built a Python SQL analytics engine and automated testing suite. " * 6
    )
    ev = client.post('/api/evaluate', files={'file': ('jane.txt', cv_bytes, 'text/plain')}, data={'group': 'fresher'}).json()
    rid = ev['review_id']
    assert ev['project_links_detected']['github_repos'][0]['repo'] == 'ml-service'

    verified = client.post(f'/api/evaluations/{rid}/verify-links').json()
    assert verified['result']['project_verification']['verified_repo_count'] == 1

    blind = client.get(f'/api/evaluations/{rid}?blind=true').json()
    assert blind['result']['project_links_detected']['github_repos'] == []
    assert blind['result']['project_verification']['blind_redacted'] is True
    assert blind['result']['project_verification']['github_repos'][0]['url'] == '[REDACTED]'
    assert blind['result']['project_verification']['github_repos'][0]['full_name'] == 'repo_1'


def test_advisory_neural_semantic_analysis_and_opt_out():
    cv_bytes = (
        b"Projects\n"
        + b"Architected containerized microservices, mentored junior engineers, and reduced API latency by 40%. " * 4
    )
    jd_text = "Seeking a software engineer experienced with microservices, containerization, and latency optimization."

    with_sem = client.post(
        '/api/evaluate',
        files={'file': ('sem.txt', cv_bytes, 'text/plain')},
        data={'group': 'experienced', 'job_description': jd_text, 'use_semantic': 'true'},
    ).json()
    without_sem = client.post(
        '/api/evaluate',
        files={'file': ('sem.txt', cv_bytes, 'text/plain')},
        data={'group': 'experienced', 'job_description': jd_text, 'use_semantic': 'false'},
    ).json()

    assert without_sem['semantic_analysis'] is None
    assert with_sem['overall_ahp_score'] == without_sem['overall_ahp_score']
    sem = with_sem['semantic_analysis']
    assert sem['included_in_ahp_score'] is False
    assert 20 <= sem['advisory_semantic_score'] <= 100
    assert len(sem['criterion_alignment']) == 5
    assert sem['jd_semantic_match']['semantic_similarity_percent'] > 0


def test_car_bullet_scoring_and_timeline_recency_merging():
    from app.scoring import parse_timeline_and_recency, score_car_bullets

    cv_text = (
        "Work Experience\n"
        "Senior Engineer (Jan 2021 - Dec 2023)\n"
        "- Redesigned checkout microservice in Python across enterprise traffic, cutting p95 latency by 42%.\n"
        "- Responsible for attending weekly status meetings.\n"
        "Side Project (Jun 2021 - Dec 2022)\n"
        "- Built SQL analytics dashboard.\n"
        "Earlier Role (Jan 2016 - Dec 2017)\n"
        "- Maintained legacy Java service.\n"
    )
    car = score_car_bullets(cv_text)
    assert car['full_car_count'] >= 1
    assert car['duty_only_count'] >= 1
    assert 'Redesigned checkout microservice' in car['strong_examples'][0]

    # Jan 2021-Dec 2023 (36m) merged with Jun 2021-Dec 2022 (overlap) + Jan 2016-Dec 2017 (24m) = 60m
    tl = parse_timeline_and_recency(cv_text, ['Python', 'SQL', 'Java'], reference_year=2025)
    assert tl['net_dated_months'] == 60
    assert 'Python' in tl['recent_skills']
    assert 'Java' in tl['older_skills']


def test_topsis_hurdle_cutoffs_and_skill_taxonomy():
    import json
    from app.ahp import calculate_topsis_score
    from app.scoring import job_description_overlap, required_criteria_check
    from app.taxonomy import infer_skill_hierarchy

    w = [1 / 6] * 6
    assert calculate_topsis_score([5] * 6, w) == 100.0
    assert calculate_topsis_score([1] * 6, w) == 0.0
    # Same arithmetic mean (4.0 -> AHP 80.0), but balanced [4]*6 beats lopsided [5,5,5,5,2,2] under TOPSIS
    assert calculate_topsis_score([4] * 6, w) > calculate_topsis_score([5, 5, 5, 5, 2, 2], w)

    tax = infer_skill_hierarchy("Built FastAPI services backed by PostgreSQL and Docker.", ["Python", "PostgreSQL", "Docker"])
    parents = {n['parent_category'] for n in tax['parent_categories']}
    assert 'Relational Databases' in parents
    assert 'Python Web Frameworks' in parents

    req = required_criteria_check("Built APIs with PostgreSQL and FastAPI.", "PostgreSQL, Relational Databases, Kubernetes")
    assert 'PostgreSQL' in req['matched_required']
    assert any(r['term'] == 'Relational Databases' for r in req['taxonomy_related_matches'])
    assert 'Kubernetes' in req['missing_required']

    jd = job_description_overlap("Built APIs with PostgreSQL.", "Seeking Relational Databases experience.")
    assert any('Relational Databases' in item for item in jd['taxonomy_related_matches'])

    cv_bytes = b"Projects\n" + b"Built a Python SQL dashboard with testing. " * 6
    res = client.post(
        '/api/evaluate',
        files={'file': ('hurdle.txt', cv_bytes, 'text/plain')},
        data={
            'group': 'fresher',
            'min_scores': json.dumps([5, None, None, None, None, None]),
            'required_terms': 'Python, Terraform',
            'require_all_must_have': 'true',
        },
    ).json()
    assert 0.0 <= res['topsis_score'] <= 100.0
    assert res['hurdle_check']['passed'] is False
    gate_types = {g['type'] for g in res['hurdle_check']['failed_gates']}
    assert {'criterion_minimum', 'required_keywords'}.issubset(gate_types)







