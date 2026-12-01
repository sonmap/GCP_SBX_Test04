"""pip packages without internet: the platform PyPI repository (Artifact Registry),
the token handed to pip, and the install result reported back."""
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import ENV, make_request
from test_portal_api import PREFIX, REQUEST_ID, FakeBlob, FakeBucket, build, p, storage_with

ROOT = Path(__file__).resolve().parents[1]
WORKLOAD = ROOT / '03.sandbox_deploy/03.2.terraform/deployments/50-workload'
spec = importlib.util.spec_from_file_location('reconcile_pip', ROOT / '03.sandbox_deploy/03.3.gke/reconcile_postdeploy.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

REPOSITORY = 'projects/gcp-prod-edp-edge-509423/locations/asia-northeast3/repositories/ar-sbxtest01-pypi'
INDEX = 'https://asia-northeast3-python.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-pypi/simple/'


def with_packages(**packages):
    request = make_request()
    request['workload']['packages'] = packages
    return request


@mock.patch.dict(os.environ, {**ENV, 'PIP_REPOSITORY': REPOSITORY})
class IndexTests(unittest.TestCase):
    def test_platform_repository_is_the_default_index(self):
        variables = p.workload_variables(with_packages(pip=['tabulate==0.9.0']))
        self.assertEqual(variables['pip_index_url'], INDEX)
        self.assertEqual(variables['pip_repository'], REPOSITORY)

    def test_request_index_wins_and_no_packages_means_no_index(self):
        variables = p.workload_variables(with_packages(pip=['x'], index_url='https://pypi.internal/simple'))
        self.assertEqual(variables['pip_index_url'], 'https://pypi.internal/simple')
        self.assertEqual(p.workload_variables(make_request())['pip_index_url'], '')

    def test_bad_setting_is_reported(self):
        with mock.patch.dict(os.environ, {'PIP_REPOSITORY': 'ar-sbxtest01-pypi'}):
            with self.assertRaisesRegex(ValueError, 'PIP_REPOSITORY'):
                p.workload_variables(with_packages(pip=['x']))

    def test_without_a_repository_nothing_changes(self):
        with mock.patch.dict(os.environ, {'PIP_REPOSITORY': ''}):
            self.assertEqual(p.workload_variables(with_packages(pip=['x']))['pip_index_url'], '')


class TerraformTests(unittest.TestCase):
    def test_task_account_may_read_the_repository(self):
        text = (WORKLOAD / 'main.tf').read_text()
        self.assertIn('resource "google_artifact_registry_repository_iam_member" "pip"', text)
        self.assertIn('role       = "roles/artifactregistry.reader"', text)
        self.assertIn('variable "pip_repository"', (WORKLOAD / 'variables.tf').read_text())

    def script(self, folder):
        text = (WORKLOAD / 'main.tf').read_text()
        start = text.index('pip_script = <<-EOT') + len('pip_script = <<-EOT\n')
        body = text[start:text.index('  EOT\n}', start)]
        lines = body.splitlines()
        indent = min(len(line) - len(line.lstrip()) for line in lines if line.strip())
        body = '\n'.join(line[indent:] for line in lines)
        body = (body.replace('${local.pip_target}', f'{folder}/data/.sandbox/site-packages')
                .replace('${var.data_mount_path}', f'{folder}/data').replace('${var.request_id}', 'REQ-T-1'))
        self.assertNotIn('${', body.replace('$${', ''))
        return (body.replace('$${', '${').replace('/dev/termination-log', f'{folder}/termination')
                .replace('/etc/sandbox/pip/requirements.txt', f'{folder}/requirements.txt')
                .replace('/tmp/pip-install.out', f'{folder}/out'))

    def run_script(self, index, fail):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'bin').mkdir()
            Path(folder, 'requirements.txt').write_text('tabulate==0.9.0\n')
            fake = Path(folder, 'bin', 'python3')
            fake.write_text('#!/bin/sh\nif [ "$1" = "-c" ]; then echo TOKEN123; exit 0; fi\n'
                            'echo "index=$PIP_INDEX_URL" > "$(dirname "$0")/../seen"\n'
                            'if [ -n "$FAIL" ]; then echo "ERROR: No matching distribution found for tabulate==0.9.0"; exit 1; fi\n'
                            'echo "Successfully installed tabulate-0.9.0"\n')
            fake.chmod(0o755)
            env = {'PATH': f'{folder}/bin:/usr/bin:/bin', 'PIP_INDEX_URL': index, **({'FAIL': '1'} if fail else {})}
            done = subprocess.run(['sh', '-c', self.script(folder)], env=env, capture_output=True, text=True)
            return done.returncode, Path(folder, 'termination').read_text(), Path(folder, 'seen').read_text(), \
                Path(folder, 'data/.sandbox/pip-install.log').read_text()

    def test_token_is_added_for_artifact_registry(self):
        code, termination, seen, log = self.run_script(INDEX, fail=True)
        self.assertEqual(code, 0)  # the notebook still starts
        self.assertIn('https://oauth2accesstoken:TOKEN123@asia-northeast3-python.pkg.dev/', seen)
        self.assertEqual(termination.splitlines()[0], 'exit=1')
        self.assertIn('No matching distribution', termination)
        self.assertIn('pip exit code: 1', log)

    def test_other_indexes_are_used_as_given(self):
        code, termination, seen, _ = self.run_script('https://pypi.internal/simple', fail=False)
        self.assertEqual(seen.strip(), 'index=https://pypi.internal/simple')
        self.assertEqual(termination.splitlines(), ['exit=0', 'Successfully installed tabulate-0.9.0'])


def pod(name, message, created='2026-12-01T00:00:00Z', label=None):
    return {'metadata': {'name': name, 'creationTimestamp': created, 'labels': {'sandbox/pod': label} if label else {}},
            'status': {'initContainerStatuses': [{'name': 'pip-packages', 'state': {'terminated': {'exitCode': 0, 'message': message}}}]},
            'spec': {'containers': []}}


class RunnerTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(runner.parse_package_result('exit=1\nERROR: x\n'), {'exit_code': 1, 'ok': False, 'message': 'ERROR: x'})
        self.assertTrue(runner.parse_package_result('exit=0\n')['ok'])
        self.assertIsNone(runner.parse_package_result(''))
        self.assertIsNone(runner.parse_package_result('exit=abc'))

    def test_newest_pod_result_is_reported(self):
        listing = {'items': [pod('old', 'exit=1\nERROR: old', '2026-11-30T00:00:00Z'), pod('new', 'exit=0\nSuccessfully installed x')]}
        with mock.patch.object(runner, 'run', return_value=json.dumps(listing)):
            results = runner.package_results(with_packages(pip=['x']), {})
        self.assertEqual(results, [{'pod': '', 'exit_code': 0, 'ok': True, 'message': 'Successfully installed x'}])

    def test_pods_mode_and_stopped_pods(self):
        request = make_request()
        workload = request['workload']
        container = workload.pop('containers')[0]
        for key in ('cpu', 'memory_gib', 'storage'):
            workload.pop(key)
        storage = {'size_gb': 10, 'zone': 'asia-northeast3-a'}
        workload['pods'] = [
            {'name': 'a1', 'cpu': 1, 'memory_gib': 2, 'storage': storage, 'containers': [container], 'packages': {'pip': ['x']}},
            {'name': 'b1', 'running': False, 'cpu': 1, 'memory_gib': 2, 'storage': storage, 'containers': [container],
             'packages': {'pip': ['y']}},
        ]
        listing = {'items': [pod('p1', 'exit=1\nERROR: x', label='a1')]}
        with mock.patch.object(runner, 'run', return_value=json.dumps(listing)):
            results = runner.package_results(request, {})
        self.assertEqual([(item['pod'], item['ok']) for item in results], [('a1', False)])

    def test_no_packages_no_lookup(self):
        with mock.patch.object(runner, 'run') as run:
            self.assertEqual(runner.package_results(make_request(), {}), [])
        run.assert_not_called()


@mock.patch.dict(os.environ, ENV)
class StatusTests(unittest.TestCase):
    def status(self, postdeploy):
        payload = json.dumps(make_request()).encode()
        bundles = {
            f'{PREFIX}/dispatch.json': FakeBlob(f'{PREFIX}/dispatch.json', json.dumps({'status': 'DISPATCHED', 'build_id': 'build-1'}).encode()),
            f'{PREFIX}/approved-request.json': FakeBlob('a', payload),
        }
        if postdeploy is not None:
            bundles[f'{PREFIX}/postdeploy.json'] = FakeBlob('p', json.dumps(postdeploy).encode())
        buckets = {ENV['BUNDLE_BUCKET']: FakeBucket(bundles), ENV['REQUEST_BUCKET']: FakeBucket({})}
        with storage_with(buckets), mock.patch.object(p, 'find_build', return_value=build('SUCCESS', [('alb', 'SUCCESS')])), \
                mock.patch.object(p, 'stage_states', return_value=[]):
            return p.request_status(REQUEST_ID)[0]

    def test_failed_install_is_a_warning(self):
        body = self.status({'packages': [{'pod': '', 'exit_code': 1, 'ok': False, 'message': 'ERROR: No matching distribution'}]})
        self.assertEqual(body['status'], 'SUCCEEDED')
        self.assertEqual(body['warnings'], ['pip install failed in jupyter: ERROR: No matching distribution'])

    def test_success_has_no_warning(self):
        body = self.status({'packages': [{'pod': '', 'exit_code': 0, 'ok': True, 'message': ''}]})
        self.assertNotIn('warnings', body)
        self.assertTrue(body['packages'][0]['ok'])
        self.assertNotIn('packages', self.status(None))

    def test_resources_show_the_install_result(self):
        session = mock.Mock()
        session.get.return_value.json.return_value = {'items': [pod('jupyter-1', 'exit=1\nERROR: x')]}
        with mock.patch.object(p, 'google_session', return_value=session), \
                mock.patch.object(p, 'cluster_host', return_value='https://gke'):
            body = p.task_resources(make_request())
        self.assertEqual(body['pods'][0]['packages'], {'ok': False, 'exit_code': 1, 'message': 'ERROR: x'})



class TerraformErrorTests(unittest.TestCase):
    DEPLOYMENT = {'state': 'FAILED', 'stateDetail': 'Revision failed', 'tfErrors': [
        {'error': {'code': 400, 'details': [{'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [
            {'description': 'Cloud billing quota exceeded: https://support.google.com/code/contact/billing_quota_increase',
             'subject': 'billingAccounts/X'}]}]},
         'errorDescription': 'Error: Error setting billing account "X" for\n  project "projects/p": googleapi: Error 400: Precondition check failed.'},
        {'errorDescription': 'Error: Cannot destroy project as deletion_policy is set to PREVENT.'}]}

    def test_error_text(self):
        text = p.terraform_error_text(self.DEPLOYMENT)
        self.assertIn('Error setting billing account "X" for project', text)
        self.assertIn('[Cloud billing quota exceeded', text)
        self.assertIn('deletion_policy is set to PREVENT', text)
        self.assertEqual(p.terraform_error_text({'stateDetail': 'apply   failed'}), 'apply failed')

    @mock.patch.dict(os.environ, ENV)
    def test_failed_status_carries_the_terraform_error(self):
        stages = [{'stage': 'group', 'state': 'ACTIVE'},
                  {'stage': 'project', 'state': 'FAILED', 'error': p.terraform_error_text(self.DEPLOYMENT)}]
        payload = json.dumps(make_request()).encode()
        bundles = {f'{PREFIX}/dispatch.json': FakeBlob(f'{PREFIX}/dispatch.json', json.dumps({'build_id': 'build-1'}).encode()),
                   f'{PREFIX}/approved-request.json': FakeBlob('a', payload)}
        buckets = {ENV['BUNDLE_BUCKET']: FakeBucket(bundles), ENV['REQUEST_BUCKET']: FakeBucket({})}
        for given, expected in ((stages, 'billing quota exceeded'), ([], 'roles/config.viewer')):
            with storage_with(buckets), \
                    mock.patch.object(p, 'find_build', return_value=build('FAILURE', [('terraform', 'FAILURE'), ('alb', 'QUEUED')])), \
                    mock.patch.object(p, 'stage_states', return_value=given):
                body = p.request_status(REQUEST_ID)[0]
            self.assertEqual(body['status'], 'FAILED')
            self.assertIn(expected, body['error']['message'])


if __name__ == '__main__':
    unittest.main()
