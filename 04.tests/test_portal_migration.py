"""Portal screen /tasks/migrate: check (runs migrate-task.sh --check-only) and submit."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import ENV
from test_portal_app import CONFIG, SOURCE, FakeProvisioner
from test_portal_formats import platform_check

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '06.portal'))

import migration  # noqa: E402
from app import create_app  # noqa: E402
from db import Database  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

DIGEST_IMAGE = ('asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy/base-notebook@sha256:'
                + 'cd' * 32)
FORM = {'task': 'mig01', 'display_name': '이전 시험', 'area': 'general', 'expires': '2027-12-01',
        'disk': 'disk-20261201-123837',
        'image': 'asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy/base-notebook:latest',
        'project': 'gcp-sbx-edp-task01',
        'gsa': 'sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com',
        'cpu': '4', 'memory': '16', 'mode': 'auto', 'members': 'user01@sonmap.net'}
CHECK_LOG = """== 1/5 데이터 디스크 disk-20261201-123837
zone=asia-northeast3-a size=100GB status=READY type=pd-balanced 연결된VM=0
== 2/5 이미지 digest
{image}
== 3/5 이미지 점검
uid=1000 user=jovyan
jupyterhub=-
jupyter=/opt/conda/bin/jupyter
실행 방식: IMAGE (jupyterhub=no, jupyter=yes, uid=1000)
""".format(image=DIGEST_IMAGE)


def checked_request():
    """What migrate-task.sh writes for FORM (draft id; the portal sets the real one)."""
    return {
        'schema_version': '2.1', 'request_id': 'REQ-MIG-MIG01-DRAFT', 'requested_by': 'user01@sonmap.net',
        'approval': {'status': 'APPROVED', 'approval_id': 'migrate-mig01', 'approved_at': '2026-01-01T00:00:00Z'},
        'action': 'CREATE', 'document_version': 1,
        'task': {'name': 'mig01', 'display_name': 'mig01 (VM 이전)', 'expires_on': '2027-12-01', 'origin': 'MIGRATED'},
        'identity': {'group_email': 'pgrp-gcp-dev-mig01@sonmap.net', 'manage_group': False,
                     'members': ['user01@sonmap.net'],
                     'jupyter_gsa': {'email': FORM['gsa'], 'create': False}},
        'project': {'manage': False, 'project_id': 'gcp-sbx-edp-task01'},
        'data': {'manage': False},
        'gke': {'project_id': 'gcp-sbx-gke01', 'cluster_name': 'gke-sbx-main-an3', 'location': 'asia-northeast3'},
        'workload': {
            'area': 'general', 'namespace': 'sbx-general-mig01', 'running': True, 'cpu': 4, 'memory_gib': 16,
            'storage': {'size_gb': 100, 'zone': 'asia-northeast3-a', 'existing_disk': 'disk-20261201-123837'},
            'hub_config': 'IMAGE',
            'containers': [{'name': 'jupyter', 'image': DIGEST_IMAGE, 'hub_port': 8081, 'host': 'sbx.sonmap.net',
                            'base_path': '/general/mig01/', 'command': ['jupyter', 'lab'],
                            'args': ['--ip=0.0.0.0', '--port=8081', '--ServerApp.base_url=/general/mig01/']}],
            'schedule': {'exempt_until': '2026-12-31', 'exempt_reason': '이전 직후 검증 기간'},
        },
    }


class MigrationScreenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.repo = Path(self.folder.name)
        self.db = Database(f'sqlite:///{self.folder.name}/portal.db')
        self.db.init()
        self.db.save_user('admin@sonmap.net', generate_password_hash('admin-password'), 'admin')
        self.backend = FakeProvisioner([])
        self.backend.latest_release = lambda: SOURCE
        self.calls = []

        def runner(arguments, environment):
            self.calls.append((arguments, environment.get('ADMIN_ACCOUNT')))
            (self.repo / '.local').mkdir(exist_ok=True)
            (self.repo / '.local' / 'migrate-mig01.json').write_text(json.dumps(checked_request()), encoding='utf-8')
            return 0, CHECK_LOG

        patches = (mock.patch.object(migration, 'REPO', self.repo), mock.patch.object(migration, 'RUNNER', runner))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.app = create_app(dict(CONFIG, gcloud_account='user01@sonmap.net'), self.db, self.backend)
        self.client = self.app.test_client()
        self.client.post('/login', data={'email': 'admin@sonmap.net', 'password': 'admin-password'})
        with self.client.session_transaction() as session:
            self.csrf = session['csrf']

    def tearDown(self):
        self.folder.cleanup()

    def post(self, **fields):
        return self.client.post('/tasks/migrate', data={**FORM, 'csrf': self.csrf, **fields})

    def test_check_shows_findings_and_submit_sends_the_checked_request(self):
        page = self.post(step='check').get_data(as_text=True)
        self.assertIn('통과', page)
        self.assertIn('zone=asia-northeast3-a', page)
        self.assertIn('IMAGE (jupyterhub=no', page)
        self.assertIn('pv-sbx-general-mig01-data', page)
        self.assertIn('value="submit"', page)
        arguments, account = self.calls[0]
        self.assertIn('--check-only', arguments)
        self.assertEqual(account, 'user01@sonmap.net')
        self.assertEqual(self.backend.submitted, [])

        response = self.post(step='submit')
        self.assertEqual(response.status_code, 302)
        sent = self.backend.submitted[0]
        self.assertRegex(sent['request_id'], r'^REQ-MIG01-')
        self.assertEqual(sent['requested_by'], 'admin@sonmap.net')
        self.assertEqual(sent['source'], SOURCE)
        self.assertEqual(sent['task']['display_name'], '이전 시험')
        self.assertEqual(sent['task']['origin'], 'MIGRATED')
        with mock.patch.dict(os.environ, ENV):
            self.assertEqual(platform_check(sent), [])
        self.assertEqual(self.db.requests()[0]['note'], '과제 이전')

    def test_failed_check_has_no_submit_button(self):
        migration.RUNNER = lambda arguments, environment: (1, '디스크가 VM 에 연결되어 있습니다. 먼저 분리하세요:')
        page = self.post(step='check').get_data(as_text=True)
        self.assertIn('실패', page)
        self.assertIn('먼저 분리하세요', page)
        self.assertNotIn('value="submit"', page)

    def test_submit_without_check_or_with_changed_input_is_refused(self):
        page = self.post(step='submit').get_data(as_text=True)
        self.assertIn('먼저 점검을 실행하세요', page)
        self.post(step='check')
        page = self.post(step='submit', disk='disk-other').get_data(as_text=True)
        self.assertIn('다시 점검하세요', page)
        self.assertEqual(self.backend.submitted, [])

    def test_input_rules(self):
        for fields, message in (({'task': 'Bad'}, '과제 ID'), ({'image': 'no tag'}, '이미지'),
                                ({'gsa': 'sa-sbx-task01-notebook-1-user@other-project1.iam.gserviceaccount.com'},
                                 '기존 프로젝트의 서비스 계정'),
                                ({'members': 'user03@sonamp.net'}, '허용되지 않은 도메인')):
            page = self.post(step='check', **fields).get_data(as_text=True)
            self.assertIn(message, page)
        self.assertEqual(self.calls, [])

    def test_login_token_for_image_mode_tasks(self):
        document = checked_request()
        self.backend.documents['mig01'] = document
        self.backend.get = lambda path: {'images': []} if path == '/images' else \
            {'document': document, 'summary': {'urls': [], 'running': True}}
        self.db.replace_tasks([{'task': 'mig01', 'area': 'general', 'display_name': 'x', 'compute': 'gke',
                                'running': True}], {'mig01': ['user01@sonmap.net']})
        page = self.client.get('/tasks/mig01').get_data(as_text=True)
        self.assertIn('로그인 토큰 보기', page)
        with mock.patch.object(migration, 'LOG_READER',
                               lambda namespace: f'{namespace} http://x:8081/general/mig01/lab?token=0123456789abcdef0123\n'):
            page = self.client.get('/tasks/mig01?token=1').get_data(as_text=True)
        self.assertIn('0123456789abcdef0123', page)
        with self.assertRaisesRegex(ValueError, 'Namespace'):
            migration.login_token('../x')

    def test_menu_link(self):
        self.assertIn('/tasks/migrate', self.client.get('/tasks/migrate').get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
