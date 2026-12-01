"""Portal task form: request formats A (1 Pod · 1 container), B (1 Pod · several
containers), C (Pod per user) and migrated tasks. Every document must pass the
schema and the Provisioner's own semantic checks."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import ENV
from test_portal_app import CONFIG, IMAGE, NEW_FORM, SOURCE, FakeProvisioner, schema_errors

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '06.portal'))

import documents  # noqa: E402
from app import create_app  # noqa: E402
from db import Database  # noqa: E402
from werkzeug.datastructures import MultiDict  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

spec = importlib.util.spec_from_file_location('provisioner_formats', ROOT / '03.sandbox_deploy/03.1.request/main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

IMAGE2 = IMAGE.replace('sbxtest01-jupyter-test', 'sbx-user-jupyter-ml')
MIGRATED_IMAGE = ('asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy/base-notebook@sha256:'
                  + 'cd' * 32)


def build(**fields):
    form = MultiDict()
    for key, value in {**NEW_FORM, **fields}.items():
        for item in (value if isinstance(value, list) else [value]):
            form.add(key, item)
    return documents.new_task_document(CONFIG, form, 'admin@sonmap.net', SOURCE)


def platform_check(document):
    """Schema + Provisioner semantic validation (what the platform would answer)."""
    errors = schema_errors(document)
    if errors:
        return errors
    with mock.patch.dict(os.environ, ENV):
        try:
            p.validate_semantics(document)
        except ValueError as error:
            return [str(error)]
    return []


class FormatTests(unittest.TestCase):
    def test_a_one_pod_one_container(self):
        document = build(layout='single')
        self.assertEqual(platform_check(document), [])
        self.assertEqual([item['base_path'] for item in document['workload']['containers']], ['/general/task31/'])

    def test_b_one_pod_several_containers(self):
        document = build(layout='multi', container_name=['lab', 'ml'], container_image=[IMAGE, IMAGE2],
                         container_cpu=['1', '3'], container_memory_gib=['4', '12'])
        self.assertEqual(platform_check(document), [])
        containers = document['workload']['containers']
        self.assertEqual([item['base_path'] for item in containers], ['/general/task31/lab/', '/general/task31/ml/'])
        self.assertEqual([item['hub_port'] for item in containers], [8081, 8082])
        self.assertEqual([item['cpu'] for item in containers], [1, 3])
        self.assertEqual(document['workload']['packages']['pip'], ['pandas==2.2.2', 'scikit-learn'])

    def test_b_equal_split_and_rules(self):
        document = build(layout='multi', container_name=['lab', 'ml'], container_image=[IMAGE, IMAGE2],
                         container_cpu=['', ''], container_memory_gib=['', ''])
        self.assertEqual(platform_check(document), [])
        self.assertNotIn('cpu', document['workload']['containers'][0])
        for fields, message in (
            ({'container_name': ['lab'], 'container_image': [IMAGE]}, '2개 이상'),
            ({'container_name': ['lab', 'lab'], 'container_image': [IMAGE, IMAGE2]}, '중복'),
            ({'container_name': ['lab', 'ml'], 'container_image': [IMAGE, IMAGE2], 'container_cpu': ['1', '1']}, '합계'),
            ({'container_name': ['lab', 'ml'], 'container_image': [IMAGE, IMAGE2], 'container_cpu': ['1', '']}, '모두'),
            ({'container_name': ['lab', 'ml'], 'container_image': [IMAGE, 'no-digest']}, 'digest'),
        ):
            with self.assertRaisesRegex(ValueError, message):
                build(layout='multi', **fields)

    def test_c_pod_per_user(self):
        document = build(layout='pods', pod_name=['user01', 'user02'],
                         pod_owner=['user01@sonmap.net', 'user02@sonmap.net'], pod_cpu=['2', '4'],
                         pod_memory_gib=['8', '16'], pod_disk_gb=['50', '80'], pod_existing_disk=['', ''],
                         pod_image=[IMAGE, IMAGE2])
        self.assertEqual(platform_check(document), [])
        workload = document['workload']
        for field in ('cpu', 'memory_gib', 'storage', 'containers'):
            self.assertNotIn(field, workload)
        self.assertEqual([pod['containers'][0]['base_path'] for pod in workload['pods']],
                         ['/general/task31/user01/', '/general/task31/user02/'])
        self.assertEqual(workload['pods'][1]['storage'], {'size_gb': 80, 'zone': 'asia-northeast3-a'})
        self.assertEqual(workload['pods'][0]['packages']['pip'], ['pandas==2.2.2', 'scikit-learn'])

    def test_c_owner_must_be_a_member(self):
        with self.assertRaisesRegex(ValueError, '과제원 목록에 없습니다'):
            build(layout='pods', pod_name=['x1'], pod_owner=['other@sonmap.net'], pod_cpu=['2'],
                  pod_memory_gib=['8'], pod_disk_gb=['50'], pod_image=[IMAGE])

    def test_migrated_task(self):
        document = build(origin='MIGRATED', task='mig01', existing_project='gcp-sbx-edp-task01',
                         existing_gsa='sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com',
                         existing_disk='disk-20261201-123837', disk_gb='100', image=MIGRATED_IMAGE,
                         hub_config='IMAGE', command='jupyter\nlab',
                         args='--ip=0.0.0.0\n--port={port}\n--ServerApp.base_url={base_path}')
        self.assertEqual(platform_check(document), [])
        self.assertEqual(p.enabled_stages(document), ['50-workload'])
        self.assertEqual(document['task']['origin'], 'MIGRATED')
        self.assertEqual(document['workload']['storage']['existing_disk'], 'disk-20261201-123837')
        self.assertEqual(document['workload']['hub_config'], 'IMAGE')
        container = document['workload']['containers'][0]
        self.assertEqual(container['command'], ['jupyter', 'lab'])
        self.assertEqual(container['args'], ['--ip=0.0.0.0', '--port=8081', '--ServerApp.base_url=/general/mig01/'])

    def test_migrated_needs_disk_and_existing_project(self):
        base = dict(origin='MIGRATED', task='mig01', existing_project='gcp-sbx-edp-task01',
                    existing_gsa='sa-sbx-mig01@gcp-sbx-edp-task01.iam.gserviceaccount.com')
        with self.assertRaisesRegex(ValueError, '기존 디스크'):
            build(**base)
        with self.assertRaisesRegex(ValueError, '서비스 계정'):
            build(**dict(base, existing_gsa='sa-sbx-mig01@other-project.iam.gserviceaccount.com', existing_disk='d1'))
        document = build(layout='pods', pod_name=['user01'], pod_owner=['user01@sonmap.net'], pod_cpu=['2'],
                         pod_memory_gib=['8'], pod_disk_gb=['50'], pod_existing_disk=['disk-a'],
                         pod_image=[IMAGE], **base)
        self.assertEqual(platform_check(document), [])


class FormScreenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Database(f'sqlite:///{self.folder.name}/portal.db')
        self.db.init()
        self.db.save_user('admin@sonmap.net', generate_password_hash('admin-password'), 'admin')
        self.backend = FakeProvisioner([])
        self.app = create_app(CONFIG, self.db, self.backend)
        self.client = self.app.test_client()

    def tearDown(self):
        self.folder.cleanup()

    def test_form_offers_three_formats_and_migration(self):
        self.client.post('/login', data={'email': 'admin@sonmap.net', 'password': 'admin-password'})
        page = self.client.get('/tasks/new').get_data(as_text=True)
        for text in ('1 Pod · 1 컨테이너', '1 Pod · 여러 컨테이너', '사용자별 Pod', '이전 과제', 'existing_disk',
                     'container-rows', 'pod-rows', 'hub_config'):
            self.assertIn(text, page)

    def test_rejected_form_keeps_rows(self):
        self.client.post('/login', data={'email': 'admin@sonmap.net', 'password': 'admin-password'})
        with self.client.session_transaction() as session:
            csrf = session['csrf']
        form = MultiDict(NEW_FORM)
        form['csrf'] = csrf
        form['layout'] = 'multi'
        for name, image in (('lab', IMAGE), ('lab', IMAGE)):
            form.add('container_name', name)
            form.add('container_image', image)
        page = self.client.post('/tasks/new', data=form).get_data(as_text=True)
        self.assertIn('중복', page)
        self.assertIn('value="lab"', page)
        self.assertEqual(self.backend.submitted, [])


if __name__ == '__main__':
    unittest.main()
