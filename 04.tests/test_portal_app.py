"""The portal on the infra VM: request documents it builds, the schedule rule,
and the screens (with a fake Provisioner and a throwaway SQLite database)."""
import copy
import json
import re
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from request_fixtures import DIGEST, REGISTRY, make_request

ROOT = Path(__file__).resolve().parents[1]
PORTAL = ROOT / '06.portal'
sys.path.insert(0, str(PORTAL))

import documents  # noqa: E402
import scheduler  # noqa: E402
from app import create_app  # noqa: E402
from db import Database  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from jsonschema import Draft202012Validator, FormatChecker  # noqa: E402

REQUEST_DIR = ROOT / '03.sandbox_deploy/03.1.request'
VALIDATORS = {
    action: Draft202012Validator(json.loads((REQUEST_DIR / name).read_text(encoding='utf-8')), format_checker=FormatChecker())
    for action, name in (('CREATE', 'sandbox-request.schema.json'), ('UPDATE', 'sandbox-request.schema.json'),
                         ('SCALE', 'bulk-scale.schema.json'), ('BUILD_IMAGE', 'image-build.schema.json'),
                         ('ARCHIVE', 'task-operation.schema.json'), ('DELETE', 'task-operation.schema.json'),
                         ('RETRY', 'task-operation.schema.json'), ('UPGRADE', 'task-operation.schema.json'))
}
CONFIG = json.loads((PORTAL / 'config.example.json').read_text(encoding='utf-8'))
CONFIG.update(billing_account='AAAAAA-BBBBBB-CCCCCC', folder_id='123456789012')
SOURCE = {'release_id': 'git-new', 'archive_uri': 'gs://gcp-sbx-gke01-sbxtest01-bundles/platform-releases/git-new/sandbox-source.zip',
          'generation': 2, 'sha256': 'b' * 64}
IMAGE = f'{REGISTRY}/sbxtest01-jupyter-test@{DIGEST}'
OTHER_REPO = 'asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy'
OTHER_REPO_IMAGE = f'{OTHER_REPO}/base-notebook@sha256:' + 'ef' * 32
NEW_FORM = {'task': 'task31', 'display_name': 'Churn analysis', 'area': 'general', 'expires_on': '2027-06-30',
            'members': 'user01@sonmap.net\nuser02@sonmap.net', 'compute': 'gke', 'disk_gb': '100',
            'zone': 'asia-northeast3-a', 'cpu': '4', 'memory_gib': '16', 'image': IMAGE,
            'pip': 'pandas==2.2.2\nscikit-learn', 'upgrade_pip': 'on', 'schedule_stop': '21:00', 'day_MON': 'on', 'day_TUE': 'on'}


def schema_errors(payload):
    return [error.message for error in VALIDATORS[payload['action']].iter_errors(payload)]


def summary_of(document):
    workload = document['workload']
    return {'task': document['task']['name'], 'area': workload['area'], 'display_name': document['task']['display_name'],
            'compute': workload.get('compute', 'gke'), 'running': workload['running'],
            'schedule': workload.get('schedule', {}), 'urls': ['https://sbx.sonmap.net/general/x/'],
            'expires_on': document['task']['expires_on'], 'lifecycle': document.get('lifecycle', {}).get('status', 'ACTIVE'),
            'pods': [{'name': '', 'running': workload['running'], 'cpu': workload.get('cpu', 0),
                      'memory_gib': workload.get('memory_gib', 0), 'owner': '',
                      'disk_gb': workload.get('storage', {}).get('size_gb', 0), 'zone': workload.get('storage', {}).get('zone', '')}]}


class FakeProvisioner:
    def __init__(self, tasks):
        self.documents = {document['task']['name']: document for document in tasks}
        self.submitted, self.answer = [], (202, {'status': 'ACCEPTED'})
        self.statuses, self.calls, self.repositories = {}, [], {}

    def get(self, path):
        if path == '/tasks':
            return {'tasks': [summary_of(document) for document in self.documents.values()]}
        if path == '/gpus':
            return {'region': 'asia-northeast3', 'currency': 'USD', 'updated': '2026-12-03', 'price_basis': '참고가', 'gpus': [
                {'type': 'nvidia-l4', 'name': 'NVIDIA L4', 'memory_gb': 24, 'machine': 'G2', 'use': '추론',
                 'zones': ['asia-northeast3-a', 'asia-northeast3-b'], 'counts': [1, 2, 4, 8], 'hourly_usd_per_gpu': 0.71, 'enabled': True},
                {'type': 'nvidia-tesla-a100', 'name': 'NVIDIA A100 40GB', 'memory_gb': 40, 'machine': 'A2', 'use': '학습',
                 'zones': ['asia-northeast3-b'], 'counts': [1, 2, 4, 8, 16], 'hourly_usd_per_gpu': 3.67, 'enabled': True},
                {'type': 'nvidia-h100-80gb', 'name': 'NVIDIA H100 80GB', 'memory_gb': 80, 'machine': 'A3', 'use': '대형',
                 'zones': ['asia-northeast3-c'], 'counts': [1, 2, 4, 8], 'hourly_usd_per_gpu': 11.06, 'enabled': False}]}
        if path == '/images':
            return {'images': [{'uri': IMAGE, 'name': 'sbxtest01-jupyter-test', 'tags': ['v1'], 'updated': '2026-11-30'}]}
        if path.startswith('/images?repository='):
            return {'images': [{'uri': OTHER_REPO_IMAGE, 'name': 'base-notebook', 'tags': ['latest'], 'updated': '2026-11-20'}]}
        if path == '/image-repositories':
            return {'repositories': [
                {'repository': REGISTRY, 'name': 'ar-sbxtest01-platform', 'project': 'gcp-prod-edp-edge-509423', 'build': True},
                {'repository': OTHER_REPO, 'name': 'cloud-run-source-deploy', 'project': 'gcp-prod-edp-edge-509423',
                 'build': False}], 'errors': []}
        if path == '/queue':
            return {'limit': 1, 'running': [{'build_id': 'b1', 'status': 'WORKING', 'task': 'sbx03'}],
                    'waiting': [{'position': 1, 'request_id': 'REQ-SBX04-000001', 'task': 'sbx04', 'action': 'UPDATE',
                                 'reason': '1 deployment(s) running (MAX_PARALLEL_DEPLOYMENTS=1)', 'queued_at': 'now'}]}
        if path == '/drift':
            return {'drift_id': 'drift-20261202t010000', 'status': 'ATTENTION', 'finished_at': 'now',
                    'counts': {'DRIFT': 1}, 'items': [{'task': 'sbx03', 'stage': 'workload', 'status': 'DRIFT',
                                                       'changes': [{'address': 'x.y', 'actions': ['update']}]}]}
        if path == '/alb/check':
            return {'url_map': 'urlmap', 'checked_at': 'now', 'status': 'PROBLEMS', 'problems': 1, 'orphans': [],
                    'items': [{'task': 'sbx03', 'pod': '', 'container': 'jupyter', 'url': 'https://x/', 'route': 'MISSING',
                               'backend': 'bes-sbx-sbx03-jupyter', 'routed_to': '', 'running': True, 'result': 'MISSING'}]}
        if path.startswith('/requests/'):
            return self.statuses.get(path.rsplit('/', 1)[1], {'status': 'RUNNING'})
        match = re.fullmatch(r'/tasks/([a-z0-9-]+)(/resources)?', path)
        document = self.documents[match.group(1)]
        if match.group(2):
            return {'task': match.group(1), 'compute': 'gke', 'requested': {'cpu': 4, 'memory_gib': 16},
                    'pods': [{'name': 'jupyter-7d9f-abcde', 'phase': 'Running', 'started': '2026-12-05T01:00:00Z',
                              'cpu': 4, 'memory_gib': 16, 'pod_ip': '10.20.1.23'}]}
        body = {'task': match.group(1), 'document': copy.deepcopy(document), 'summary': summary_of(document)}
        if match.group(1) in self.repositories:
            body['repository'] = self.repositories[match.group(1)]
        return body

    def submit(self, payload):
        self.submitted.append(payload)
        return self.answer

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {'/tick': (200, {'started': [{'request_id': 'REQ-X-000001'}], 'notified': 1, 'queue': 0}),
                '/drift': (202, {'drift_id': 'drift-20261202t010000', 'status': 'ACCEPTED'})}[path]

    def latest_release(self):
        return SOURCE


class DocumentTests(unittest.TestCase):
    def test_new_task_document_is_a_valid_request(self):
        document = documents.new_task_document(CONFIG, NEW_FORM, 'admin@sonmap.net', SOURCE)
        self.assertEqual(schema_errors(document), [])
        self.assertEqual(document['action'], 'CREATE')
        self.assertEqual(document['workload']['namespace'], 'sbx-general-task31')
        self.assertEqual(document['workload']['containers'][0]['base_path'], '/general/task31/')
        self.assertEqual(document['identity']['group_email'], 'pgrp-gcp-dev-task31@sonmap.net')
        self.assertEqual(document['workload']['packages'], {'pip': ['pandas==2.2.2', 'scikit-learn'], 'upgrade_pip': True})
        self.assertEqual(document['workload']['schedule'], {'stop': '21:00', 'days': ['MON', 'TUE']})
        self.assertRegex(document['request_id'], r'^REQ-[A-Z0-9-]{6,64}$')

    def test_gpu_vm_form(self):
        form = dict(NEW_FORM, compute='vm', gpu_type='nvidia-tesla-t4', gpu_count='1',
                    machine_type='n1-standard-8', boot_image='sbx-gpu-jupyter-v1')
        document = documents.new_task_document(CONFIG, form, 'admin@sonmap.net', SOURCE)
        self.assertEqual(schema_errors(document), [])
        self.assertEqual(document['workload']['compute'], 'vm')
        self.assertNotIn('containers', document['workload'])
        self.assertNotIn('packages', document['workload'])

    def test_form_mistakes_are_reported(self):
        for field, value, message in (('task', 'Bad Name', '과제 ID'), ('members', ' ', '과제원'),
                                      ('image', 'repo/image:latest', 'digest'), ('schedule_stop', '8pm', 'HH:MM')):
            with self.assertRaisesRegex(ValueError, message):
                documents.new_task_document(CONFIG, dict(NEW_FORM, **{field: value}), 'a@sonmap.net', SOURCE)

    def test_notebook_users_and_granted_roles(self):
        document = make_request()
        document['identity']['members'] = ['Kim.A@sonmap.net', 'user02@sonmap.net']
        document['data']['datalake_datasets'] = [{'project_id': 'pjt-c-admin', 'dataset_id': 'sbx_a'}]
        self.assertEqual(documents.notebook_users(document)[0],
                         {'email': 'Kim.A@sonmap.net', 'username': 'kim.a', 'home': '/home/jupyter/kim.a'})
        roles = documents.granted_roles(document, {'status': 'READY', 'secret': 'sbx-git-sbx03'})
        table = {(row['kind'], row['target'], row['role']) for row in roles}
        gsa = document['identity']['jupyter_gsa']['email']
        self.assertIn(('노트북 서비스 계정', 'BigQuery pjt-c-admin.sbx_a', 'roles/bigquery.dataViewer'), table)
        self.assertIn(('노트북 서비스 계정', 'Secret sbx-git-sbx03', 'roles/secretmanager.secretAccessor'), table)
        self.assertIn(('Pod (KSA)', gsa, 'roles/iam.workloadIdentityUser'), table)
        migrated = make_request()
        migrated['project']['manage'] = migrated['data']['manage'] = False
        self.assertEqual([row['stage'] for row in documents.granted_roles(migrated)], ['50-workload'])

    def test_granted_roles_match_the_terraform_stages(self):
        stages = ROOT / '03.sandbox_deploy/03.2.terraform/deployments'
        project_iam = (stages / '30-project-iam/main.tf').read_text()
        listed = re.search(r'project_roles = toset\(\[(.*?)\]\)', project_iam, re.S).group(1)
        self.assertEqual(set(re.findall(r'"(roles/[^"]+)"', listed)), set(documents.GROUP_PROJECT_ROLES))
        data = (stages / '40-data/main.tf').read_text()
        def role_of(resource):
            block = re.search(r'resource "[a-z_]+" "%s" \{(.*?)\n\}' % resource, data, re.S).group(1)
            return re.search(r'role\s+=\s+"([^"]+)"', block).group(1)
        self.assertEqual(role_of('jupyter_job_user'), documents.JOB_ROLE)
        self.assertEqual(role_of('datalake_reader'), documents.DATALAKE_ROLE)
        self.assertIn(f'role       = "{documents.DATASET_ROLE}"', data)
        self.assertIn(f'role   = "{documents.BUCKET_ROLE}"', data)
        workload = (stages / '50-workload/main.tf').read_text()
        self.assertIn(f'role               = "{documents.WORKLOAD_IDENTITY_ROLE}"', workload)
        self.assertIn(f'default = "{documents.DATA_MOUNT_PATH}"', (stages / '50-workload/variables.tf').read_text())
        self.assertIn('"ksa_name": f"ksa-jupyter-{task[\'name\']}"',
                      (ROOT / '03.sandbox_deploy/03.1.request/main.py').read_text())

    def test_vm_parity_fields_of_a_new_task(self):
        form = dict(NEW_FORM, env='DLK_SBX_IP=10.10.1.5\n# comment\nDLK_SBX_PORT = 8081',
                    host_aliases='172.31.94.24 ldap.sonmap.net\n172.31.94.24 sso.sonmap.net', hostname='task31',
                    notebook_pip='user', repository_shown='1', repository='on')
        document = documents.new_task_document(CONFIG, form, 'admin@sonmap.net', SOURCE)
        self.assertEqual(schema_errors(document), [])
        workload = document['workload']
        self.assertEqual(workload['containers'][0]['env'], {'DLK_SBX_IP': '10.10.1.5', 'DLK_SBX_PORT': '8081'})
        self.assertEqual(workload['host_aliases'], [{'ip': '172.31.94.24', 'hostnames': ['ldap.sonmap.net', 'sso.sonmap.net']}])
        self.assertEqual((workload['hostname'], workload['notebook_pip']), ('task31', 'user'))
        self.assertEqual(document['repository'], {'create': True})
        for field, value, message in (('env', 'NO_EQUALS', '이름=값'), ('env', 'A=1\nA=2', '두 번'),
                                      ('host_aliases', '10.0.0.300 a', 'IP'), ('hostname', 'bad_name', 'hostname')):
            with self.assertRaisesRegex(ValueError, message):
                documents.new_task_document(CONFIG, dict(form, **{field: value}), 'a@sonmap.net', SOURCE)

    def test_shared_site_packages_gcs_and_presets_from_the_forms(self):
        form = dict(NEW_FORM, vm_box='1', shared_site_packages='on', shared_site_packages_path='/opt/conda/dlk/site-packages',
                    gcs_mount='on', gcs_mount_path='/home/jupyter/gcs')
        document = documents.new_task_document(CONFIG, form, 'admin@sonmap.net', SOURCE)
        self.assertEqual(schema_errors(document), [])
        self.assertEqual(document['workload']['shared_site_packages'], '/opt/conda/dlk/site-packages')
        self.assertEqual(document['workload']['gcs_mount'], {'path': '/home/jupyter/gcs'})
        current = make_request()
        size = current['workload']
        base = {'running': 'on', 'cpu': str(size['cpu']), 'memory_gib': str(size['memory_gib']),
                'disk_gb': str(size['storage']['size_gb']), 'notebook_pip': 'image', 'vm_box': '1',
                'shared_site_packages_path': '/opt/conda/dlk/site-packages', 'gcs_mount_path': '/home/jupyter/gcs'}
        self.assertEqual(documents.changed_fields(documents.apply_task_form(current, base), current), [])
        on = documents.apply_task_form(current, {**base, 'gcs_mount': 'on', 'gcs_mount_read_only': 'on'})
        self.assertEqual(on['workload']['gcs_mount'], {'path': '/home/jupyter/gcs', 'read_only': True})
        image = documents.image_document({'name': 'vm-compat', 'tag': 'v1', 'base': IMAGE,
                                          'preset_gcc11': 'on', 'preset_gcloud-sdk': 'on'}, 'user01@sonmap.net')
        self.assertEqual(image['image']['presets'], ['gcloud-sdk', 'gcc11'])
        self.assertEqual(schema_errors(image), [])

    def test_vm_parity_box_leaves_an_existing_task_alone(self):
        current = make_request()
        size = current['workload']
        base = {'running': 'on', 'cpu': str(size['cpu']), 'memory_gib': str(size['memory_gib']),
                'disk_gb': str(size['storage']['size_gb']), 'env': '', 'host_aliases': '', 'hostname': '',
                'notebook_pip': 'image', 'repository_shown': '1'}
        self.assertEqual(documents.changed_fields(documents.apply_task_form(current, base), current), [])
        changed = documents.apply_task_form(current, {**base, 'env': 'DLK_SSO_IP=sso.sonmap.net', 'notebook_pip': 'task',
                                                      'repository': 'on'})
        self.assertEqual(documents.changed_fields(changed, current),
                         ['repository', 'workload.containers', 'workload.notebook_pip'])
        self.assertEqual(documents.env_text(changed['workload']), 'DLK_SSO_IP=sso.sonmap.net')
        off = documents.apply_task_form(changed, {**base, 'notebook_pip': 'task', 'env': 'DLK_SSO_IP=sso.sonmap.net'})
        self.assertEqual(off['repository'], {'create': False})
        # Containers with their own values (JSON edit) keep them when the box is untouched.
        two = make_request(containers=2)
        two['workload']['containers'][0]['env'] = {'A': '1'}
        two['workload']['containers'][1]['env'] = {'B': '2'}
        form = {**base, 'env': 'A=1\r\n'}
        kept = documents.apply_task_form(two, form)
        self.assertEqual([item['env'] for item in kept['workload']['containers']], [{'A': '1'}, {'B': '2'}])

    def test_stop_keeps_the_release_so_it_is_applied_directly(self):
        current = dict(make_request(), document_version=4)
        changed = copy.deepcopy(current)
        changed['workload']['running'] = False
        update = documents.update_document(current, changed, 'user01@sonmap.net', SOURCE)
        self.assertEqual(update['source'], current['source'])
        self.assertEqual((update['action'], update['document_version'], update['schema_version']), ('UPDATE', 5, '2.1'))
        self.assertEqual(schema_errors(update), [])
        self.assertEqual(documents.changed_fields(update, current), ['workload.running'])

    def test_image_from_the_list_or_typed_is_a_change(self):
        # 2026-12-02: the datalist input kept the current address, so the browser
        # only offered the current image and the request said "no change".
        current = make_request()
        size = current['workload']
        base = {'running': 'on' if size['running'] else '', 'cpu': str(size['cpu']),
                'memory_gib': str(size['memory_gib']), 'disk_gb': str(size['storage']['size_gb'])}
        new_image = IMAGE.rsplit('@', 1)[0].replace('sbxtest01-jupyter-test', 'sbx-user-jupyter-gcloud') + '@sha256:' + 'a' * 64
        for form in ({'image': new_image}, {'image': '', 'image_manual': new_image},
                     {'image': IMAGE, 'image_manual': new_image}):
            changed = documents.apply_task_form(current, {**base, **form})
            self.assertEqual(changed['workload']['containers'][0]['image'], new_image, form)
        kept = documents.apply_task_form(current, {**base, 'image': '', 'image_manual': ''})
        self.assertEqual(kept['workload']['containers'][0]['image'], current['workload']['containers'][0]['image'])

    def test_full_apply_is_set_per_request_only(self):
        current = dict(make_request(), options={'full_apply': True})   # left over in the applied document
        size = current['workload']
        base = {'running': 'on', 'cpu': '4', 'memory_gib': str(size['memory_gib']),
                'disk_gb': str(size['storage']['size_gb'])}
        self.assertNotIn('options', documents.apply_task_form(current, base))
        self.assertEqual(documents.apply_task_form(current, {**base, 'full_apply': 'on'})['options'], {'full_apply': True})

    def test_a_size_change_moves_to_the_newest_release(self):
        current = make_request()
        changed = documents.apply_task_form(current, {'running': 'on', 'cpu': '16', 'memory_gib': '64', 'disk_gb': '200',
                                                      'image': '', 'pip': 'numpy', 'members': 'tester01@sonmap.net'})
        update = documents.update_document(current, changed, 'user01@sonmap.net', SOURCE)
        self.assertEqual(update['source'], SOURCE)
        self.assertEqual(schema_errors(update), [])
        self.assertEqual(documents.changed_fields(update, current), [
            'identity.members', 'source.archive_uri', 'source.generation', 'source.release_id', 'source.sha256',
            'workload.cpu', 'workload.packages', 'workload.storage.size_gb'])

    def test_scale_and_image_documents(self):
        scale = documents.scale_document(['task11', 'task01', 'task01'], None, False, 'admin@sonmap.net', '20:00')
        self.assertEqual(schema_errors(scale), [])
        self.assertEqual(scale['tasks'], ['task01', 'task11'])
        everything = documents.scale_document(None, {'all': True, 'exclude_exempt': True}, False, 'admin@sonmap.net', '')
        self.assertEqual(schema_errors(everything), [])
        image = documents.image_document({'name': 'jupyter-ml', 'tag': 'v1', 'base': IMAGE, 'pip': 'tensorflow==2.16.1',
                                          'apt': 'openjdk-17-jre-headless', 'description': 'ML'}, 'user01@sonmap.net')
        self.assertEqual(schema_errors(image), [])
        with self.assertRaisesRegex(ValueError, 'VM 호환 작업을 하나 이상'):
            documents.image_document({'name': 'x1', 'tag': 'v1', 'base': IMAGE}, 'user01@sonmap.net')
        sudo = documents.image_document({'name': 'jupyter-r', 'tag': 'v1', 'base': IMAGE,
                                         'sudoers': '# R for every member (VM F1)\nALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R, /usr/bin/apt-get'},
                                        'user01@sonmap.net')
        self.assertEqual(sudo['image']['sudoers'], ['ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R, /usr/bin/apt-get'])
        self.assertEqual(schema_errors(sudo), [])


class ScheduleTests(unittest.TestCase):
    def due(self, summaries, clock, done=lambda *_: False):
        # 2026-11-30 is a Monday. `clock` is Seoul time.
        hour, minute = (int(part) for part in clock.split(':'))
        now = datetime(2026, 11, 30, hour, minute, tzinfo=ZoneInfo('Asia/Seoul'))
        return documents.due_actions(summaries, now, '20:00', 'Asia/Seoul', done)

    def task(self, name, running, **schedule):
        return {'task': name, 'running': running, 'schedule': schedule}

    def test_default_stop_time(self):
        tasks = [self.task('a01', True), self.task('b01', False)]
        self.assertEqual(self.due(tasks, '19:59'), {'start': [], 'stop': []})
        self.assertEqual(self.due(tasks, '20:00'), {'start': [], 'stop': ['a01']})

    def test_own_times_days_and_exemption(self):
        tasks = [self.task('late', True, stop='22:00'), self.task('weekend', True, days=['SAT', 'SUN']),
                 self.task('exempt', True, exempt_until='2026-12-01'), self.task('expired', True, exempt_until='2026-11-29'),
                 self.task('morning', False, start='08:00')]
        self.assertEqual(self.due(tasks, '21:00'), {'start': [], 'stop': ['expired']})
        self.assertEqual(self.due(tasks, '22:30')['stop'], ['late', 'expired'])
        self.assertEqual(self.due(tasks, '08:05'), {'start': ['morning'], 'stop': []})
        self.assertEqual(self.due(tasks, '07:59')['start'], [])

    def test_a_time_fires_once_a_day(self):
        tasks = [self.task('a01', True)]
        self.assertEqual(self.due(tasks, '21:00', lambda task, day, kind: (task, day, kind) == ('a01', '2026-11-30', 'stop')),
                         {'start': [], 'stop': []})

    def test_scheduler_submits_one_scale_request_and_remembers_it(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(f'sqlite:///{folder}/portal.db')
            db.init()
            first, second = make_request(), make_request()
            second['task']['name'] = 'sbx04'
            backend = FakeProvisioner([first, second])
            backend.answer = (200, {'status': 'PARTIAL', 'tasks': [{'task': 'sbx03', 'result': 'OK'},
                                                                   {'task': 'sbx04', 'result': 'FAILED'}]})
            now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)  # 21:00 in Seoul
            due = scheduler.run(CONFIG, db, backend, now)
            self.assertEqual(due['stop'], ['sbx03', 'sbx04'])
            self.assertEqual(backend.submitted[0]['action'], 'SCALE')
            self.assertEqual(schema_errors(backend.submitted[0]), [])
            # The failed task is due again; the stopped one is not asked twice.
            self.assertEqual(scheduler.run(CONFIG, db, backend, now, dry_run=True)['stop'], ['sbx04'])
            self.assertEqual(len(db.requests()), 1)


class PortalScreenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Database(f'sqlite:///{self.folder.name}/portal.db')
        self.db.init()
        self.db.save_user('admin@sonmap.net', generate_password_hash('admin-password'), 'admin')
        self.db.save_user('tester01@sonmap.net', generate_password_hash('member-password'), 'member')
        self.db.save_user('other@sonmap.net', generate_password_hash('other-password'), 'member')
        self.backend = FakeProvisioner([make_request()])
        self.app = create_app(CONFIG, self.db, self.backend)
        self.client = self.app.test_client()

    def tearDown(self):
        self.folder.cleanup()

    def login(self, email='admin@sonmap.net', password='admin-password'):
        response = self.client.post('/login', data={'email': email, 'password': password})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.csrf = session['csrf']

    def post(self, path, **data):
        return self.client.post(path, data={'csrf': self.csrf, **data})

    def test_login_is_required_and_passwords_are_checked(self):
        self.assertEqual(self.client.get('/').status_code, 302)
        response = self.client.post('/login', data={'email': 'admin@sonmap.net', 'password': 'wrong'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('맞지 않습니다', response.get_data(as_text=True))

    def test_forms_need_the_session_token(self):
        self.login()
        self.assertEqual(self.client.post('/sync', data={}).status_code, 400)

    def test_task_list_after_sync(self):
        self.login()
        self.assertEqual(self.post('/sync').status_code, 302)
        page = self.client.get('/').get_data(as_text=True)
        self.assertIn('sbx03', page)
        self.assertIn('일괄 종료', page)

    def test_members_see_only_their_tasks(self):
        self.login()
        self.post('/sync')
        self.client.post('/logout')
        self.login('tester01@sonmap.net', 'member-password')
        page = self.client.get('/').get_data(as_text=True)
        self.assertIn('sbx03', page)
        self.assertNotIn('일괄 종료', page)
        # Members apply too (Sandbox 신청 → 승인 대기); operator screens stay closed.
        self.assertEqual(self.client.get('/tasks/new').status_code, 200)
        self.assertEqual(self.client.get('/ops').status_code, 403)
        self.assertEqual(self.post('/scale', running='false', scope='all').status_code, 403)
        self.client.post('/logout')
        self.login('other@sonmap.net', 'other-password')
        self.assertNotIn('sbx03', self.client.get('/').get_data(as_text=True))
        self.assertEqual(self.client.get('/tasks/sbx03').status_code, 404)
        self.assertEqual(self.post('/tasks/sbx03/running', running='false').status_code, 404)

    def test_stop_button_submits_an_update(self):
        self.login()
        self.post('/sync')
        self.backend.answer = (200, {'status': 'SUCCEEDED', 'mode': 'direct'})
        response = self.post('/tasks/sbx03/running', running='false')
        self.assertEqual(response.status_code, 302)
        payload = self.backend.submitted[0]
        self.assertEqual((payload['action'], payload['workload']['running']), ('UPDATE', False))
        self.assertEqual(payload['source'], make_request()['source'])
        self.assertEqual(payload['requested_by'], 'admin@sonmap.net')
        self.assertEqual(self.db.requests()[0]['status'], 'SUCCEEDED')

    def test_edit_form_and_detail_page(self):
        self.login()
        self.post('/sync')
        page = self.client.get('/tasks/sbx03?resources=1').get_data(as_text=True)
        self.assertIn('JSON 직접 수정', page)
        self.assertIn('자원 현황', page)
        response = self.post('/tasks/sbx03', mode='form', running='on', cpu='16', memory_gib='64', disk_gb='100',
                             image='', pip='numpy', members='tester01@sonmap.net\ntester02@sonmap.net', schedule_stop='22:00')
        self.assertEqual(response.status_code, 302)
        payload = self.backend.submitted[0]
        self.assertEqual(schema_errors(payload), [])
        self.assertEqual(payload['workload']['cpu'], 16)
        self.assertEqual(payload['workload']['schedule'], {'stop': '22:00'})
        self.assertEqual(payload['source'], SOURCE)
        self.assertIn('workload.cpu', self.db.requests()[0]['note'])

    def test_data_section_users_permissions_access_and_spec(self):
        self.login()
        self.post('/sync')
        app_module = sys.modules['app']
        app_module._HOST_IPS.clear()
        with mock.patch.object(app_module.socket, 'gethostbyname', return_value='172.31.96.10') as resolve:
            page = self.client.get('/tasks/sbx03').get_data(as_text=True)
            self.client.get('/tasks/sbx03')
        self.assertEqual(resolve.call_count, 1)                  # cached
        section = page[page.index('id="data"'):page.index('id="model"')]
        for text in ('sbx.sonmap.net → 172.31.96.10', 'https://sbx.sonmap.net/general/x/', '>조회</a>',
                     'vCPU', '구성원 2명', 'tester01', '/home/jupyter/tester01',
                     'roles/bigquery.jobUser', 'roles/browser', 'roles/bigquery.dataEditor', 'roles/storage.objectUser',
                     'roles/iam.workloadIdentityUser', 'ksa-jupyter-sbx03'):
            self.assertIn(text, section)
        page = self.client.get('/tasks/sbx03?resources=1').get_data(as_text=True)
        self.assertIn('jupyter-7d9f-abcde → 10.20.1.23', page[page.index('id="data"'):page.index('id="model"')])
        self.assertIn('<td>10.20.1.23</td>', page)

    def test_vm_parity_box_on_the_pages(self):
        self.login()
        self.post('/sync')
        page = self.client.get('/tasks/sbx03').get_data(as_text=True)
        for text in ('VM 이전 호환', 'name="env"', 'name="host_aliases"', 'name="hostname"', '과제 Git 저장소 만들기',
                     'name="shared_site_packages"', 'name="gcs_mount"', 'docker commit 없음',
                     '<option value="image" selected>'):
            self.assertIn(text, page)
        page = self.client.get('/tasks/new').get_data(as_text=True)
        self.assertIn('<option value="user" selected>', page)
        self.assertRegex(page, r'name="repository" checked')
        self.backend.repositories['sbx03'] = {'status': 'READY', 'repository': 'sonmap/sbx-general-sbx03',
                                              'web_url': 'https://github.com/sonmap/sbx-general-sbx03'}
        page = self.client.get('/tasks/sbx03').get_data(as_text=True)
        self.assertIn('href="https://github.com/sonmap/sbx-general-sbx03"', page)
        self.backend.repositories['sbx03'] = {'status': 'ERROR', 'repository': 'sonmap/sbx-general-sbx03',
                                              'message': 'HTTP 403'}
        self.assertIn('HTTP 403', self.client.get('/tasks/sbx03').get_data(as_text=True))

    def test_gpu_attach_replace_remove_from_the_change_form(self):
        self.login()
        self.post('/sync')
        page = self.client.get('/tasks/sbx03').get_data(as_text=True)
        for text in ('GPU 모델', 'NVIDIA L4', '시간당 (1장 · USD)', '$0.71', '미사용 (플랫폼 설정)', 'GPU 없음 (Balanced)'):
            self.assertIn(text, page)
        base = dict(mode='form', running='on', cpu='8', memory_gib='64', disk_gb='100', image='',
                    members='tester01@sonmap.net\ntester02@sonmap.net')
        self.post('/tasks/sbx03', **base, pod_gpu='nvidia-l4', pod_gpu_count='2')
        attach = self.backend.submitted[-1]
        self.assertEqual(schema_errors(attach), [])
        self.assertEqual(attach['workload']['gpu'], {'type': 'nvidia-l4', 'count': 2})
        self.assertIn('workload.gpu', self.db.requests()[0]['note'])
        self.backend.documents['sbx03'] = attach
        self.post('/tasks/sbx03', **base, pod_gpu='', pod_gpu_count='1')
        self.assertNotIn('gpu', self.backend.submitted[-1]['workload'])           # removed: back to the general group

    def test_disk_zone_and_its_gpus_are_shown(self):
        self.login()
        self.post('/sync')
        detail = self.client.get('/tasks/sbx03').get_data(as_text=True)
        self.assertIn('데이터 디스크', detail)
        self.assertIn('asia-northeast3-a</b> 존', detail)
        self.assertIn('이 존에서 쓸 수 있는 GPU', detail)
        section = detail.split('이 존에서 쓸 수 있는 GPU', 1)[1].split('</div>', 1)[0]
        self.assertIn('L4', section)                       # a 존: L4 only
        self.assertNotIn('A100', section)
        form = self.client.get('/tasks/new').get_data(as_text=True)
        self.assertIn('asia-northeast3-a · GPU: L4', form)
        self.assertIn('asia-northeast3-b · GPU: L4 · A100 40GB', form)
        self.assertIn('asia-northeast3-c · GPU: 없음', form)   # H100 is not enabled
        self.assertIn('data-zones="asia-northeast3-b"', form)

    def test_gpu_that_the_disk_zone_does_not_offer_is_refused(self):
        self.login()
        self.post('/sync')
        zone = self.backend.documents['sbx03']['workload']['storage']['zone']
        self.assertEqual(zone, 'asia-northeast3-a')
        response = self.post('/tasks/sbx03', mode='form', running='on', cpu='8', memory_gib='64', disk_gb='100', image='',
                             members='tester01@sonmap.net\ntester02@sonmap.net', pod_gpu='nvidia-tesla-a100', pod_gpu_count='1')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.backend.submitted, [])
        self.assertIn('존에서만 제공됩니다', self.client.get('/tasks/sbx03').get_data(as_text=True))
        for count, model in (('3', 'nvidia-l4'), ('1', 'nvidia-h100-80gb')):          # bad count · model not enabled
            self.post('/tasks/sbx03', mode='form', running='on', cpu='8', memory_gib='64', disk_gb='100', image='',
                      members='tester01@sonmap.net\ntester02@sonmap.net', pod_gpu=model, pod_gpu_count=count)
            self.assertEqual(self.backend.submitted, [])

    def test_running_request_pages_refresh_by_themselves(self):
        # 2026-12-03: the result was only seen after pressing F5.
        self.login()
        self.post('/sync')
        self.post('/tasks/sbx03', mode='form', running='on', cpu='16', memory_gib='64', disk_gb='100', image='',
                  members='tester01@sonmap.net\ntester02@sonmap.net')
        request_id = self.backend.submitted[-1]['request_id']
        for path in (f'/requests/{request_id}', '/requests', '/tasks/sbx03'):
            page = self.client.get(path).get_data(as_text=True)
            self.assertIn('id="auto-refresh"', page, path)
            self.assertIn('초 뒤 자동 갱신', page, path)
        self.assertIn(request_id, self.client.get('/tasks/sbx03').get_data(as_text=True).split('진행 중인 요청', 1)[1][:400])
        self.backend.statuses[request_id] = {'status': 'SUCCEEDED', 'urls': ['https://sbx.sonmap.net/general/sbx03/']}
        tasks_before = self.db.tasks()
        page = self.client.get('/requests').get_data(as_text=True)     # the list reads the open request's status
        self.assertNotIn('id="auto-refresh"', page)
        self.assertEqual(self.db.request(request_id)['status'], 'SUCCEEDED')
        self.assertTrue(tasks_before)
        detail = self.client.get(f'/requests/{request_id}').get_data(as_text=True)
        self.assertNotIn('id="auto-refresh"', detail)
        self.assertNotIn('id="auto-refresh"', self.client.get('/tasks/sbx03').get_data(as_text=True))

    def test_finished_request_says_so_once(self):
        self.login()
        self.post('/sync')
        self.post('/tasks/sbx03', mode='form', running='on', cpu='16', memory_gib='64', disk_gb='100', image='',
                  members='tester01@sonmap.net\ntester02@sonmap.net')
        request_id = self.backend.submitted[-1]['request_id']
        self.backend.statuses[request_id] = {'status': 'SUCCEEDED', 'urls': ['https://sbx.sonmap.net/general/sbx03/']}
        first = self.client.get(f'/requests/{request_id}').get_data(as_text=True)
        self.assertIn('요청이 끝났습니다: SUCCEEDED', first)
        self.assertIn("document.title = '✔ SUCCEEDED", first)
        self.assertNotIn('요청이 끝났습니다', self.client.get(f'/requests/{request_id}').get_data(as_text=True))

    def test_unchanged_form_is_not_submitted(self):
        self.login()
        self.post('/sync')
        self.post('/tasks/sbx03', mode='form', running='on', cpu='8', memory_gib='64', disk_gb='100', image='',
                  members='tester01@sonmap.net\ntester02@sonmap.net')
        self.assertEqual(self.backend.submitted, [])

    def test_json_edit_is_for_operators(self):
        self.login()
        self.post('/sync')
        document = make_request()
        document['workload']['containers'][0]['hub_port'] = 8085
        self.post('/tasks/sbx03', mode='json', document_json=json.dumps(document))
        self.assertEqual(self.backend.submitted[0]['workload']['containers'][0]['hub_port'], 8085)
        self.client.post('/logout')
        self.login('tester01@sonmap.net', 'member-password')
        self.assertEqual(self.post('/tasks/sbx03', mode='json', document_json=json.dumps(document)).status_code, 403)

    def test_bulk_stop(self):
        self.login()
        self.post('/sync')
        self.backend.answer = (200, {'status': 'SUCCEEDED', 'tasks': [{'task': 'sbx03', 'result': 'OK'}]})
        self.post('/scale', running='false', scope='all', reason='night')
        self.client.post('/scale', data={'csrf': self.csrf, 'running': 'false', 'scope': 'selected', 'task': ['sbx03']})
        everything, selected = self.backend.submitted
        self.assertEqual(everything['selector'], {'all': True, 'exclude_exempt': True})
        self.assertEqual(selected['tasks'], ['sbx03'])
        self.assertEqual([schema_errors(item) for item in self.backend.submitted], [[], []])
        page = self.client.get(f"/requests/{selected['request_id']}").get_data(as_text=True)
        self.assertIn('과제별 결과', page)

    def test_new_task_and_rejection(self):
        self.login()
        self.assertEqual(self.client.get('/tasks/new').status_code, 200)
        self.backend.answer = (400, {'error': 'workload.area must be one of [general]'})
        response = self.post('/tasks/new', **NEW_FORM)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.db.requests()[0]['status'], 'REJECTED')
        page = self.client.get(response.headers['Location']).get_data(as_text=True)
        self.assertIn('workload.area must be one of', page)

    def test_member_typo_is_caught_on_the_form(self):
        self.login()
        page = self.client.get('/tasks/new').get_data(as_text=True)
        self.assertIn('자동으로 만들어지는 자원', page)
        self.assertIn('pgrp-gcp-dev-{task}@sonmap.net', page)
        self.assertIn('허용 도메인: sonmap.net', page)
        response = self.post('/tasks/new', **{**NEW_FORM, 'members': 'user01@sonmap.net\nuser03@sonamp.net'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('허용되지 않은 도메인입니다', response.get_data(as_text=True))
        self.assertIn('user03@sonamp.net', response.get_data(as_text=True))
        self.assertEqual(self.backend.submitted, [])
        self.assertEqual(self.db.requests(), [])

    def test_member_check_rules(self):
        self.assertEqual(documents.checked_members('a@sonmap.net, B@SONMAP.NET', ['sonmap.net']),
                         ['a@sonmap.net', 'B@SONMAP.NET'])
        for text, message in (('', '한 명 이상'), ('not-an-email', '형식'), ('a@sonamp.net', '도메인'),
                              ('a@sonmap.net\nA@sonmap.net', '중복')):
            with self.assertRaisesRegex(ValueError, message):
                documents.checked_members(text, ['sonmap.net'])
        self.assertEqual(documents.member_domains({'names': {'group_email': 'g-{task}@corp.example'}}), ['corp.example'])

    def test_image_build_and_status_refresh(self):
        self.login()
        self.assertIn('sbxtest01-jupyter-test', self.client.get('/images').get_data(as_text=True))
        other = self.client.get('/images', query_string={'repository': OTHER_REPO}).get_data(as_text=True)
        self.assertIn('cloud-run-source-deploy/base-notebook@sha256', other)
        self.assertIn(f'value="{OTHER_REPO}" selected', other)
        migrate = self.client.get('/tasks/migrate', query_string={'repository': OTHER_REPO}).get_data(as_text=True)
        self.assertIn('base-notebook@sha256', migrate)
        self.post('/images', name='jupyter-ml', tag='v1', base=IMAGE, pip='tensorflow==2.16.1')
        request_id = self.backend.submitted[0]['request_id']
        self.assertEqual(self.backend.submitted[0]['action'], 'BUILD_IMAGE')
        self.backend.statuses[request_id] = {'status': 'SUCCEEDED', 'image': {'uri': f'{REGISTRY}/sbx-user-jupyter-ml@{DIGEST}'}}
        page = self.client.get(f'/requests/{request_id}').get_data(as_text=True)
        self.assertIn('sbx-user-jupyter-ml@sha256', page)
        self.assertEqual(self.db.request(request_id)['status'], 'SUCCEEDED')
        self.assertIn(request_id, self.client.get('/requests').get_data(as_text=True))


    # ------------------------------------------------------------------ 2.1 task operations
    def test_archive_delete_and_restore(self):
        self.login()
        self.post('/sync')
        self.assertIn('종료·보관', self.client.get('/tasks/sbx03').get_data(as_text=True))
        self.post('/tasks/sbx03/archive', action='archive', snapshot='on', reason='만료')
        payload = self.backend.submitted[-1]
        self.assertEqual((payload['action'], payload['task'], payload['options']), ('ARCHIVE', 'sbx03', {'snapshot': True}))
        self.assertEqual(schema_errors(payload), [])
        self.assertEqual(self.db.requests()[0]['task'], 'sbx03')
        # Delete needs the task ID typed again.
        self.post('/tasks/sbx03/archive', action='delete', confirm='wrong')
        self.assertEqual(len(self.backend.submitted), 1)
        self.post('/tasks/sbx03/archive', action='delete', confirm='sbx03')
        self.assertEqual((self.backend.submitted[-1]['action'], self.backend.submitted[-1]['options']['snapshot']),
                         ('DELETE', False))
        # An archived task is restored by an UPDATE with running=true and no lifecycle.
        self.backend.documents['sbx03']['lifecycle'] = {'status': 'ARCHIVED', 'changed_at': '2026-12-02T00:00:00Z',
                                                       'request_id': 'REQ-ARC-000001', 'snapshots': ['snap-sbx03-data-x']}
        self.backend.documents['sbx03']['workload']['running'] = False
        page = self.client.get('/tasks/sbx03').get_data(as_text=True)
        self.assertIn('보관됨', page)
        self.assertIn('snap-sbx03-data-x', page)
        self.post('/tasks/sbx03/restore')
        restore = self.backend.submitted[-1]
        self.assertEqual((restore['action'], restore['workload']['running']), ('UPDATE', True))
        self.assertNotIn('lifecycle', restore)
        self.assertEqual(schema_errors(restore), [])
        # Members cannot archive.
        self.client.post('/logout')
        self.login('tester01@sonmap.net', 'member-password')
        self.assertEqual(self.post('/tasks/sbx03/archive', action='archive').status_code, 403)

    def test_failed_request_can_be_retried(self):
        self.login()
        self.post('/sync')
        self.backend.answer = (202, {'status': 'ACCEPTED'})
        self.post('/tasks/sbx03/running', running='false')
        original = self.backend.submitted[-1]['request_id']
        self.backend.statuses[original] = {'status': 'FAILED', 'error': {'message': 'quota'}}
        page = self.client.get(f'/requests/{original}').get_data(as_text=True)
        self.assertIn('다시 시도', page)
        self.post(f'/requests/{original}/retry')
        retry = self.backend.submitted[-1]
        self.assertEqual((retry['action'], retry['retry_of']), ('RETRY', original))
        self.assertEqual(schema_errors(retry), [])
        # Only a FAILED request.
        before = len(self.backend.submitted)
        self.post(f"/requests/{retry['request_id']}/retry")
        self.assertEqual(len(self.backend.submitted), before)

    def test_ops_page_queue_alb_drift_and_upgrade(self):
        self.login()
        page = self.client.get('/ops').get_data(as_text=True)
        for text in ('REQ-SBX04-000001', 'MAX_PARALLEL_DEPLOYMENTS=1', 'ATTENTION', 'x.y (update)', 'git-new'):
            self.assertIn(text, page)
        self.assertIn('MISSING', self.client.get('/ops', query_string={'alb': 1}).get_data(as_text=True))
        self.post('/ops', step='tick')
        self.post('/ops', step='drift')
        self.assertEqual([call[1] for call in self.backend.calls], ['/tick', '/drift'])
        self.post('/ops', step='upgrade', scope='tasks', tasks='sbx03, sbx04')
        upgrade = self.backend.submitted[-1]
        self.assertEqual((upgrade['action'], upgrade['tasks']), ('UPGRADE', ['sbx03', 'sbx04']))
        self.assertEqual(schema_errors(upgrade), [])
        self.post('/ops', step='upgrade', scope='general')
        self.assertEqual(self.backend.submitted[-1]['selector'], {'area': 'general'})
        self.client.post('/logout')
        self.login('tester01@sonmap.net', 'member-password')
        self.assertEqual(self.client.get('/ops').status_code, 403)

    def test_expiry_notice(self):
        today = datetime(2026, 12, 2).date()
        summaries = [{'task': 'a', 'expires_on': '2026-12-05'}, {'task': 'b', 'expires_on': '2027-06-30'},
                     {'task': 'c', 'expires_on': '2026-11-30'}, {'task': 'd', 'expires_on': '2026-12-03', 'lifecycle': 'ARCHIVED'}]
        self.assertEqual([(item['task'], item['days_left']) for item in documents.expiring(summaries, today)],
                         [('c', -2), ('a', 3)])
        self.backend.documents['sbx03']['task']['expires_on'] = datetime.now(timezone.utc).date().isoformat()
        self.login()
        self.post('/sync')
        self.assertIn('만료 임박', self.client.get('/').get_data(as_text=True))

    def test_scheduler_housekeeping_calls_tick_and_refreshes(self):
        self.login()
        self.post('/sync')
        self.backend.answer = (202, {'status': 'WAITING'})
        self.post('/tasks/sbx03/running', running='false')
        request_id = self.backend.submitted[-1]['request_id']
        self.backend.statuses[request_id] = {'status': 'SUCCEEDED'}
        result = scheduler.housekeeping(self.db, self.backend)
        self.assertEqual((result['started'], result['notified'], result['refreshed']), (1, 1, 1))
        self.assertEqual(self.db.request(request_id)['status'], 'SUCCEEDED')


    # ------------------------------------------------------------------ Sandbox 신청 (existing portal format)
    APPLY = {'task': 'task31', 'display_name': '고객 이탈 분석', 'data_type': 'MNO', 'purpose': '이탈 예측 모델',
             'plan': '월간 캠페인 대상 선정', 'period_start': '2026-12-01', 'period_end': '2027-06-30',
             'department': '데이터레이크팀', 'area': 'general', 'hub_use': 'jupyter', 'cpu': '4', 'memory_gib': '32',
             'disk_gb': '100', 'zone': 'asia-northeast3-a', 'layout': 'single', 'image': IMAGE, 'origin': 'NEW',
             'compute': 'gke'}

    def apply(self, step='request', **changes):
        from werkzeug.datastructures import MultiDict
        form = MultiDict({**self.APPLY, **changes, 'csrf': self.csrf, 'step': step})
        for email, department, delegate in (('tester01@sonmap.net', '데이터레이크팀', 'N'), ('user02@sonmap.net', '협력사', 'Y')):
            form.add('member_email', email)
            form.add('member_dept', department)
            form.add('member_delegate', delegate)
        return self.client.post('/tasks/new', data=form)

    def test_form_has_the_sections_of_the_existing_portal(self):
        self.login()
        page = self.client.get('/tasks/new').get_data(as_text=True)
        for text in ('Sandbox 신청', '임시 저장', '승인 요청', '기본 정보', '과제 코드', '중복확인', 'Sandbox명',
                     '분석 데이터 유형', 'MVNO', '분석목적', '활용계획', '분석 기간', '사업 부서', '첨부파일', '과제 인원',
                     '대표관리자', '대행 여부', 'Jupyter Hub 정보', 'BigQuery Only', 'Slot', 'vCPU', 'MEM(GB)', 'Disk(GB)',
                     '바로가기', 'admin@sonmap.net'):
            self.assertIn(text, page)

    def test_member_application_waits_for_approval(self):
        self.login('tester01@sonmap.net', 'member-password')
        response = self.apply()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.backend.submitted, [])
        self.assertEqual(self.db.application('task31')['status'], 'PENDING')
        page = self.client.get('/').get_data(as_text=True)
        for text in ('TASK31', '고객 이탈 분석', '데이터레이크팀', 'tester01@sonmap.net', 'user02@sonmap.net', 'MNO', '승인대기'):
            self.assertIn(text, page)
        self.assertIn('승인을 기다리는', self.client.get('/applications/task31').get_data(as_text=True))
        # Another member cannot see it or take the code.
        self.client.post('/logout')
        self.login('other@sonmap.net', 'other-password')
        self.assertEqual(self.client.get('/applications/task31').status_code, 404)
        self.assertFalse(self.client.get('/tasks/check?task=task31').get_json()['available'])
        # The operator approves: one CREATE as the applicant, members from the 과제 인원 rows.
        self.client.post('/logout')
        self.login()
        self.assertIn('반려', self.client.get('/applications/task31').get_data(as_text=True))
        self.post('/applications/task31/approve')
        payload = self.backend.submitted[-1]
        self.assertEqual(schema_errors(payload), [])
        self.assertEqual((payload['action'], payload['requested_by'], payload['task']['expires_on']),
                         ('CREATE', 'tester01@sonmap.net', '2027-06-30'))
        self.assertEqual(payload['identity']['members'], ['tester01@sonmap.net', 'user02@sonmap.net'])
        self.assertEqual((payload['workload']['cpu'], payload['workload']['memory_gib'], payload['workload']['running']),
                         (4, 32, True))
        self.assertEqual(self.db.application('task31')['status'], 'SUBMITTED')
        self.assertIn('발의', self.client.get('/').get_data(as_text=True))

    def test_draft_reject_and_checks(self):
        self.login('tester01@sonmap.net', 'member-password')
        self.apply(step='draft', purpose='')
        self.assertEqual(self.db.application('task31')['status'], 'DRAFT')
        page = self.client.get('/tasks/new?draft=task31').get_data(as_text=True)
        self.assertIn('value="고객 이탈 분석"', page)
        self.assertIn('user02@sonmap.net', page)
        self.assertIn('임시저장', self.client.get('/').get_data(as_text=True))
        # Required fields and the vCPU/MEM rule are checked before anything is saved as a request.
        self.assertIn('분석목적을 입력하세요', self.apply(purpose='').get_data(as_text=True))
        self.assertIn('MEM 은 vCPU 의 1~8배', self.apply(cpu='2', memory_gib='32').get_data(as_text=True))
        self.apply()
        self.client.post('/logout')
        self.login()
        self.post('/applications/task31/reject', reason='목적 보완')
        self.assertEqual(self.db.application('task31')['reason'], '목적 보완')
        self.assertIn('반려', self.client.get('/').get_data(as_text=True))
        self.assertTrue(self.client.get('/tasks/check?task=task99').get_json()['available'])
        self.assertFalse(self.client.get('/tasks/check?task=sbx03').get_json()['available'] if
                         self.post('/sync') else False)

    def test_operator_application_is_submitted_and_bigquery_only_stays_stopped(self):
        self.login()
        self.apply(hub_use='bigquery')
        payload = self.backend.submitted[-1]
        self.assertEqual(schema_errors(payload), [])
        self.assertFalse(payload['workload']['running'])
        self.assertEqual(self.db.application('task31')['request_id'], payload['request_id'])

    def test_list_filters_and_detail_sections(self):
        self.login()
        self.post('/sync')
        self.apply()
        page = self.client.get('/', query_string={'stage': '분석'}).get_data(as_text=True)
        self.assertIn('<td>SBX03</td>', page)
        self.assertIn('>과제 신청</a>', page)
        self.assertNotIn('<td>TASK31</td>', page)
        self.assertIn('<td>TASK31</td>', self.client.get('/', query_string={'q': '이탈'}).get_data(as_text=True))
        detail = self.client.get('/tasks/sbx03').get_data(as_text=True)
        for text in ('기본정보', '과제 인원', 'Sandbox 정보', '데이터 관리', '분석 모형', '진행 현황', '바로가기'):
            self.assertIn(text, detail)


if __name__ == '__main__':
    unittest.main()
