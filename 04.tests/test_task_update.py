"""update-task.sh: the UPDATE document built from `key=value` changes."""
import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator, FormatChecker

from request_fixtures import ENV, make_request

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / '03.sandbox_deploy'
spec = importlib.util.spec_from_file_location('task_update', DEPLOY / 'task_update.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
spec = importlib.util.spec_from_file_location('provisioner_update', DEPLOY / '03.1.request/main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

VALIDATOR = Draft202012Validator(
    json.loads((DEPLOY / '03.1.request/sandbox-request.schema.json').read_text(encoding='utf-8')),
    format_checker=FormatChecker())
LATEST = {'release_id': 'git-new', 'archive_uri': 'gs://gcp-sbx-gke01-sbxtest01-bundles/platform-releases/git-new/sandbox-source.zip',
          'generation': 9, 'sha256': 'c' * 64}


@mock.patch.dict(os.environ, ENV)
class UpdateTaskTests(unittest.TestCase):
    def update(self, current=None, **changes):
        current = current or make_request()
        document = tool.build_update(current, changes, LATEST)
        self.assertEqual([error.message for error in VALIDATOR.iter_errors(document)], [])
        p.validate_semantics(document)
        p.validate_against_applied(document, current)
        return current, document

    def test_gpu_is_attached_changed_and_removed(self):
        current, document = self.update(gpu='nvidia-l4:2')
        self.assertEqual(document['workload']['gpu'], {'type': 'nvidia-l4', 'count': 2})
        self.assertEqual(document['source'], LATEST)            # a build, not a direct apply
        _, single = self.update(gpu='nvidia-l4')
        self.assertEqual(single['workload']['gpu']['count'], 1)
        _, removed = self.update(current=document, gpu='')
        self.assertNotIn('gpu', removed['workload'])

    def test_vm_parity_keys(self):
        current, document = self.update(**{'env.DLK_SBX_IP': '10.10.1.5', 'host.172.31.94.24': 'ldap.sonmap.net,sso.sonmap.net',
                                           'hostname': 'sbx03', 'notebook_pip': 'user', 'repository': 'true'})
        workload = document['workload']
        self.assertEqual(workload['containers'][0]['env'], {'DLK_SBX_IP': '10.10.1.5'})
        self.assertEqual(workload['host_aliases'], [{'ip': '172.31.94.24', 'hostnames': ['ldap.sonmap.net', 'sso.sonmap.net']}])
        self.assertEqual((workload['hostname'], workload['notebook_pip'], document['repository']), ('sbx03', 'user', {'create': True}))
        self.assertEqual(document['source'], LATEST)
        _, cleared = self.update(current=document, **{'env.DLK_SBX_IP': '', 'host.172.31.94.24': '', 'hostname': ''})
        for field in ('host_aliases', 'hostname'):
            self.assertNotIn(field, cleared['workload'])
        self.assertNotIn('env', cleared['workload']['containers'][0])
        _, folders = self.update(shared_site_packages='/opt/conda/dlk/site-packages', gcs_mount='/home/jupyter/gcs')
        self.assertEqual(folders['workload']['shared_site_packages'], '/opt/conda/dlk/site-packages')
        self.assertEqual(folders['workload']['gcs_mount'], {'path': '/home/jupyter/gcs'})

    def test_stop_is_a_direct_update(self):
        current, document = self.update(running='false')
        self.assertFalse(document['workload']['running'])
        self.assertEqual(document['source'], current['source'])
        self.assertEqual((document['action'], document['document_version']), ('UPDATE', 1))
        # The Provisioner agrees that nothing has to be built.
        self.assertTrue(p.only_runtime_changes(document, current))

    def test_schedule_is_a_direct_update_and_can_be_cleared(self):
        current, document = self.update(stop='22:00', exempt_until='2026-12-31')
        self.assertEqual(document['workload']['schedule'], {'stop': '22:00', 'exempt_until': '2026-12-31'})
        self.assertTrue(p.only_runtime_changes(document, current))
        _, cleared = self.update(dict(document), stop='', exempt_until='')
        self.assertNotIn('schedule', cleared['workload'])

    def test_size_and_packages_go_through_the_build(self):
        current, document = self.update(cpu='16', memory_gib='64', disk_gb='200', pip='pandas==2.2.2, scikit-learn',
                                        upgrade_pip='true')
        workload = document['workload']
        self.assertEqual((workload['cpu'], workload['memory_gib'], workload['storage']['size_gb']), (16, 64, 200))
        self.assertEqual(workload['packages'], {'pip': ['pandas==2.2.2', 'scikit-learn'], 'upgrade_pip': True})
        self.assertEqual(document['source'], LATEST)
        self.assertFalse(p.only_runtime_changes(document, current))

    def test_document_version_moves_on(self):
        current = dict(make_request(), document_version=7)
        self.assertEqual(self.update(current, running='false')[1]['document_version'], 8)

    def test_mistakes_are_reported(self):
        with self.assertRaisesRegex(ValueError, '알 수 없는 항목'):
            tool.build_update(make_request(), {'colour': 'blue'}, LATEST)
        with self.assertRaisesRegex(ValueError, 'true 또는 false'):
            tool.build_update(make_request(), {'running': 'yes'}, LATEST)

    def test_scripts_point_at_files_that_exist(self):
        for name in ('update-task.sh', 'provisioner-get.sh', 'submit-request.sh', 'request-status.sh'):
            self.assertTrue(os.access(DEPLOY / name, os.X_OK), name)
        self.assertIn('platform-env.sh', (DEPLOY / 'update-task.sh').read_text())
        self.assertIn('task_update.py', (DEPLOY / 'update-task.sh').read_text())
        for name in ('v21-stop-task01.json', 'v21-start-task01.json'):
            payload = json.loads((DEPLOY / '03.1.request/examples' / name).read_text(encoding='utf-8'))
            self.assertEqual([error.message for error in p.VALIDATORS['SCALE'].iter_errors(payload)], [])
            self.assertEqual(payload['tasks'], ['task01'])


if __name__ == '__main__':
    unittest.main()
