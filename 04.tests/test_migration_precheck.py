"""Pre-migration check (improvements 8 · 9): 05.migration/00_precheck.py decisions,
with the gcloud answers as fixtures. Nothing calls Google."""
import importlib.util
import json
import subprocess
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('precheck', ROOT / '05.migration/00_precheck.py')
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

DIGEST = 'sha256:' + 'ab' * 32
VM = {
    'name': 'vm-sbx-rsch-notebook-4', 'status': 'TERMINATED',
    'lastStartTimestamp': '2026-12-01T09:00:00.000-08:00', 'lastStopTimestamp': '2026-12-01T09:20:00.000-08:00',
    'serviceAccounts': [{'email': 'sa-vm@gcp-sbx-edp-rsch.iam.gserviceaccount.com',
                         'scopes': ['https://www.googleapis.com/auth/cloud-platform']}],
    'disks': [{'boot': True, 'deviceName': 'persistent-disk-0', 'source': '.../disks/vm-sbx-rsch-notebook-4'},
              {'boot': False, 'deviceName': 'data', 'source': '.../disks/vm-sbx-rsch-data'}],
    'metadata': {'items': [{'key': 'startup-script', 'value': (
        'SBXCD=$(hostname | cut -d- -f3)\n'
        'docker run -d --restart always -p 8081:8081 -v /home/jupyter:/home/jupyter '
        '--add-host l4tcp-prod-edge-sso.example.com:172.31.94.24 '
        '-e DLK_SBX_IP=${IP} -e DLK_SBX_PORT=8081 -e DLK_SSO_IP=lguplus.okta.com -e DLK_SSO_PORT=443 image\n')}]},
}


def at(text):
    return datetime.fromisoformat(text).astimezone(timezone.utc)


class ImageTests(unittest.TestCase):
    def tags(self, *names):
        return {name: {'digest': DIGEST, 'updated': '2026-12-01T17:05:00Z'} for name in names}

    def test_task_image_merged_needs_merge_and_fallback(self):
        self.assertEqual(pc.pick_image(self.tags('2.3', '2.3-rsch'), 'rsch')['tag'], '2.3-rsch')
        merged = pc.pick_image(self.tags('2.3-rsch', '2.3-rsch-merged', '2.3-rsch-needs-merge'), 'rsch')
        self.assertEqual((merged['verdict'], merged['tag']), ('OK', '2.3-rsch-merged'))
        waiting = pc.pick_image(self.tags('2.3-rsch', '2.3-rsch-needs-merge'), 'rsch')
        self.assertEqual(waiting['verdict'], 'FAIL')
        shared = pc.pick_image(self.tags('2.3'), 'rsch')
        self.assertEqual((shared['verdict'], shared['tag']), ('WARN', '2.3'))
        self.assertEqual(pc.pick_image({}, 'rsch')['verdict'], 'FAIL')

    def test_tags_from_gcloud_list_or_string(self):
        listed = [{'version': DIGEST, 'tags': ['2.3-rsch', 'latest'], 'updateTime': 't1'},
                  {'version': 'sha256:' + 'cd' * 32, 'tags': '2.3-rsch-merged, other', 'updateTime': 't2'},
                  {'version': 'sha256:' + 'ef' * 32, 'tags': ['2.3-rsch2'], 'updateTime': 't3'}]
        gcloud = mock.Mock()
        gcloud.json.return_value = listed
        found = pc.image_tags(gcloud, pc.DEFAULT_IMAGE, 'rsch', '2.3')
        self.assertEqual(set(found), {'2.3-rsch', '2.3-rsch-merged'})
        self.assertEqual(found['2.3-rsch-merged']['digest'], 'sha256:' + 'cd' * 32)

    def test_image_mode_prints_the_digest_reference(self):
        gcloud = mock.Mock()
        gcloud.json.return_value = [{'version': DIGEST, 'tags': ['2.3-rsch'], 'updateTime': 't'}]
        with mock.patch.object(pc, 'Gcloud', return_value=gcloud), mock.patch('builtins.print') as printed:
            code = pc.main(['image', '--task-code', 'rsch'])
        self.assertEqual(code, 0)
        printed.assert_called_once_with(f'{pc.DEFAULT_IMAGE}@{DIGEST}')


class PushTests(unittest.TestCase):
    def test_pushed_at_the_last_boot(self):
        verdict, _, _ = pc.push_verdict(at('2026-12-01T09:05:00-08:00'), VM)
        self.assertEqual(verdict, 'OK')

    def test_last_boot_did_not_push(self):
        verdict, _, action = pc.push_verdict(at('2026-11-28T10:00:00-08:00'), VM)
        self.assertEqual(verdict, 'FAIL')
        self.assertIn('push', action)

    def test_used_after_the_push(self):
        vm = dict(VM, lastStopTimestamp='2026-12-01T18:00:00.000-08:00')
        verdict, detail, _ = pc.push_verdict(at('2026-12-01T09:05:00-08:00'), vm)
        self.assertEqual(verdict, 'WARN')
        self.assertIn('분 사용', detail)

    def test_running_vm(self):
        verdict, _, _ = pc.push_verdict(at('2026-12-01T09:05:00-08:00'), dict(VM, status='RUNNING'))
        self.assertEqual(verdict, 'WARN')


class DiskTests(unittest.TestCase):
    def guest(self, source, target):
        return (f'{source} {target}\n---\ngoogle-persistent-disk-0 ../../sda\ngoogle-persistent-disk-0-part1 ../../sda1\n'
                f'google-data ../../sdb\n---\n{source} 103080888 1 2 1% {target}\n')

    def test_data_disk_on_home(self):
        verdict, _, _, disk = pc.disk_location(self.guest('/dev/sdb', '/home/jupyter'), VM)
        self.assertEqual((verdict, disk), ('OK', 'vm-sbx-rsch-data'))

    def test_home_on_the_boot_disk_is_left_behind(self):
        verdict, detail, _, _ = pc.disk_location(self.guest('/dev/sda1', '/'), VM)
        self.assertEqual(verdict, 'FAIL')
        self.assertIn('부팅 디스크', detail)

    def test_home_below_the_mount_needs_subpath(self):
        verdict, detail, action, _ = pc.disk_location(self.guest('/dev/sdb', '/data'), VM)
        self.assertEqual(verdict, 'WARN')
        self.assertIn('subPath', action)

    def test_unreadable_output(self):
        self.assertEqual(pc.disk_location('nothing', VM)[0], 'WARN')


class RoleAndScriptTests(unittest.TestCase):
    def test_roles_the_notebook_account_lacks(self):
        policy = {'bindings': [
            {'role': 'roles/bigquery.dataEditor', 'members': ['serviceAccount:vm@p.iam.gserviceaccount.com']},
            {'role': 'roles/storage.objectAdmin', 'members': ['serviceAccount:vm@p.iam.gserviceaccount.com',
                                                             'serviceAccount:nb@p.iam.gserviceaccount.com']},
            {'role': 'roles/viewer', 'members': ['serviceAccount:vm@p.iam.gserviceaccount.com'],
             'condition': {'expression': 'x'}}]}
        self.assertEqual(pc.missing_roles(policy, 'vm@p.iam.gserviceaccount.com', 'nb@p.iam.gserviceaccount.com'),
                         ['roles/bigquery.dataEditor'])

    def test_resource_roles_from_cloud_asset(self):
        results = [{'resource': '//storage.googleapis.com/bkt', 'policy': {'bindings': [
            {'role': 'roles/storage.objectViewer', 'members': ['serviceAccount:vm@p']}]}}]
        self.assertEqual(pc.resource_roles(results, 'serviceAccount:vm@p'),
                         {('//storage.googleapis.com/bkt', 'roles/storage.objectViewer')})

    def test_startup_script_values_become_request_suggestions(self):
        values = pc.startup_values(pc.metadata_value(VM, 'startup-script'))
        self.assertEqual(values['host_aliases'], [{'ip': '172.31.94.24', 'hostnames': ['l4tcp-prod-edge-sso.example.com']}])
        self.assertEqual(values['env']['DLK_SSO_IP'], 'lguplus.okta.com')
        self.assertTrue(values['uses_hostname'])

    def test_full_run_reports_and_fails_on_a_fail(self):
        gcloud = mock.Mock()
        gcloud.json.side_effect = lambda *args, **kw: VM if args[:2] == ('compute', 'instances') else [
            {'version': DIGEST, 'tags': ['2.3-rsch-needs-merge'], 'updateTime': '2026-12-01T17:05:00Z'}]
        with mock.patch.object(pc, 'Gcloud', return_value=gcloud), mock.patch('builtins.print') as printed:
            code = pc.main(['--project', 'gcp-sbx-edp-rsch', '--vm', 'vm-sbx-rsch-notebook-4',
                            '--zone', 'asia-northeast3-a', '--json'])
        self.assertEqual(code, 1)
        result = json.loads(printed.call_args.args[0])
        self.assertEqual(result['task_code'], 'rsch')
        self.assertEqual(result['rows'][0]['verdict'], 'FAIL')
        self.assertEqual(result['suggest']['hostname'], 'vm-sbx-rsch-notebook-4')


class MigrateScriptTests(unittest.TestCase):
    def test_script_parses_and_lists_the_new_options(self):
        script = ROOT / '03.sandbox_deploy/migrate-task.sh'
        subprocess.run(['bash', '-n', str(script)], check=True)
        text = script.read_text(encoding='utf-8')
        for option in ('--task-code', '--env', '--host', '--hostname', '--notebook-pip', '--repository'):
            self.assertIn(f'#   {option}', text)
        self.assertIn('05.migration/00_precheck.py', text)


if __name__ == '__main__':
    unittest.main()
