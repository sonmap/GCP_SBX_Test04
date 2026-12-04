"""Task Git repository (improvement 15): repo_provisioner.py with GitHub and
Secret Manager replaced by fakes. The token never leaves Secret Manager."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import make_request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('repo_provisioner', ROOT / '03.sandbox_deploy/03.3.gke/repo_provisioner.py')
repo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repo)

ENV = {'SBX_GKE_PROJECT': 'gcp-sbx-gke01', 'GCP_REGION': 'asia-northeast3', 'BUNDLE_BUCKET': 'bundles',
       'GIT_PROVIDER': 'github', 'GIT_OWNER': 'sonmap', 'GIT_TEMPLATE_REPO': 'sonmap/sbx-template',
       'GIT_TOKEN_SECRET': 'sbx-github-token', 'GIT_REPO_NAME': 'sbx-general-sbx03', 'GIT_SECRET_NAME': 'sbx-git-sbx03',
       'GIT_SSH_HOST': 'ssh.github.com', 'GIT_SSH_PORT': '443', 'MEMBER_EMAIL_DOMAINS': 'sonmap.net'}
TOKEN = 'ghp_TEST_TOKEN_VALUE'


class FakeGitHub:
    def __init__(self, exists=False):
        self.repos = {'sonmap/sbx-general-sbx03': {'html_url': 'https://github.com/sonmap/sbx-general-sbx03'}} if exists else {}
        self.keys, self.calls, self.next_id = [], [], 1

    def __call__(self, method, path, body=None, ok_missing=False):
        self.calls.append((method, path, body))
        if method == 'GET' and path.startswith('/repos/') and path.count('/') == 3:
            name = path[len('/repos/'):]
            if name in self.repos:
                return self.repos[name]
            if ok_missing:
                return None
        if method == 'POST' and path == '/repos/sonmap/sbx-template/generate':
            self.repos[f"{body['owner']}/{body['name']}"] = {'html_url': f"https://github.com/{body['owner']}/{body['name']}"}
            return {}
        if path.endswith('/keys') and method == 'GET':
            return list(self.keys)
        if path.endswith('/keys') and method == 'POST':
            self.keys.append({'id': self.next_id, 'title': body['title'], 'key': body['key']})
            self.next_id += 1
            return {}
        if '/keys/' in path and method == 'DELETE':
            self.keys = [item for item in self.keys if item['id'] != int(path.rsplit('/', 1)[1])]
            return {}
        if path == '/meta':
            return {'ssh_keys': ['ssh-ed25519 AAAAhost']}
        raise AssertionError((method, path))


class FakeGcloud:
    def __init__(self):
        self.secrets, self.calls, self.objects = {}, [], {}

    def __call__(self, *args, data=None, check=True):
        self.calls.append(args)
        result = subprocess.CompletedProcess(args, 0, b'', b'')
        flags = {item.split('=', 1)[0]: item.split('=', 1)[1] for item in args if item.startswith('--') and '=' in item}
        if args[:3] == ('secrets', 'versions', 'access'):
            name = flags['--secret']
            if name == 'sbx-github-token':
                result.stdout = TOKEN.encode()
            elif self.secrets.get(name):
                result.stdout = self.secrets[name][-1]
            else:
                result.returncode = 1
        elif args[:2] == ('secrets', 'describe'):
            result.returncode = 0 if args[2] in self.secrets else 1
        elif args[:2] == ('secrets', 'create'):
            self.secrets[args[2]] = []
        elif args[:3] == ('secrets', 'versions', 'add'):
            self.secrets[args[3]].append(data)
            result.stdout = f'projects/1/secrets/{args[3]}/versions/{len(self.secrets[args[3]])}'.encode()
        elif args[:3] == ('secrets', 'versions', 'list'):
            result.stdout = '\n'.join(f'projects/1/secrets/{args[3]}/versions/{i + 1}'
                                      for i in range(len(self.secrets[args[3]]))).encode()
        elif args[:2] == ('storage', 'cp'):
            self.objects[args[3]] = json.loads(Path(args[2]).read_text())
        if check and result.returncode:
            raise RuntimeError(f'gcloud {args[:3]} failed')
        return result


def fake_key_pair(task):
    fake_key_pair.count += 1
    return f'PRIVATE-{fake_key_pair.count}', f'ssh-ed25519 AAAAKEY{fake_key_pair.count} sandbox-{task}'


fake_key_pair.count = 0


class RepoProvisionerTests(unittest.TestCase):
    def setUp(self):
        fake_key_pair.count = 0

    def run_once(self, github, gcloud, request=None):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, 'approved-request.json')
            path.write_text(json.dumps(request or make_request()))
            with mock.patch.dict(os.environ, ENV), mock.patch.object(repo, 'gcloud', gcloud), \
                    mock.patch.object(repo.GitHubProvider, 'call', lambda self, *a, **k: github(*a, **k)), \
                    mock.patch.object(repo, 'new_key_pair', fake_key_pair), mock.patch('builtins.print') as printed:
                code = repo.main([str(path)])
        output = ' '.join(str(call) for call in printed.call_args_list)
        self.assertNotIn(TOKEN, output)
        return code

    def test_first_deploy_makes_repository_key_and_secret(self):
        github, gcloud = FakeGitHub(), FakeGcloud()
        self.assertEqual(self.run_once(github, gcloud), 0)
        generate = next(call for call in github.calls if call[1].endswith('/generate'))
        self.assertEqual((generate[2]['owner'], generate[2]['name'], generate[2]['private']), ('sonmap', 'sbx-general-sbx03', True))
        self.assertEqual([(item['title'], item['key']) for item in github.keys], [('sandbox-sbx03', 'ssh-ed25519 AAAAKEY1 sandbox-sbx03')])
        stored = json.loads(gcloud.secrets['sbx-git-sbx03'][-1])
        self.assertEqual(stored['clone_url'], 'ssh://git@ssh.github.com:443/sonmap/sbx-general-sbx03.git')
        self.assertEqual(stored['known_hosts'], '[ssh.github.com]:443 ssh-ed25519 AAAAhost\n')
        self.assertEqual((stored['directory'], stored['email_domain']), ('sbx-general-sbx03', 'sonmap.net'))
        self.assertNotIn(TOKEN, json.dumps(stored))
        create = next(call for call in gcloud.calls if call[:2] == ('secrets', 'create'))
        self.assertIn('--locations=asia-northeast3', create)
        binding = next(call for call in gcloud.calls if call[:2] == ('secrets', 'add-iam-policy-binding'))
        self.assertIn('--member=serviceAccount:sa-sbx-sbx03-notebook-1-user@gcp-sbx-edp-sbx03.iam.gserviceaccount.com', binding)
        self.assertIn('--role=roles/secretmanager.secretAccessor', binding)
        record = gcloud.objects['gs://bundles/tasks/sbx03/repository.json']
        self.assertEqual((record['status'], record['web_url']), ('READY', 'https://github.com/sonmap/sbx-general-sbx03'))

    def test_next_deploy_changes_nothing(self):
        github, gcloud = FakeGitHub(), FakeGcloud()
        self.run_once(github, gcloud)
        self.run_once(github, gcloud)
        self.assertEqual(len(gcloud.secrets['sbx-git-sbx03']), 1)
        self.assertEqual(len(github.keys), 1)
        self.assertEqual(sum(call[1].endswith('/generate') for call in github.calls), 1)

    def test_a_removed_key_is_replaced_and_old_versions_destroyed(self):
        github, gcloud = FakeGitHub(), FakeGcloud()
        self.run_once(github, gcloud)
        github.keys.clear()                         # someone removed the deploy key on GitHub
        self.run_once(github, gcloud)
        self.assertEqual(len(github.keys), 1)
        self.assertEqual(len(gcloud.secrets['sbx-git-sbx03']), 2)
        destroyed = [call for call in gcloud.calls if call[:3] == ('secrets', 'versions', 'destroy')]
        self.assertEqual([call[3] for call in destroyed], ['1'])

    def test_existing_repository_is_kept(self):
        github, gcloud = FakeGitHub(exists=True), FakeGcloud()
        self.run_once(github, gcloud)
        self.assertFalse(any(call[1].endswith('/generate') for call in github.calls))
        self.assertFalse(gcloud.objects['gs://bundles/tasks/sbx03/repository.json']['created'])

    def test_problems_are_recorded_not_raised(self):
        github, gcloud = FakeGitHub(), FakeGcloud()
        github_error = mock.Mock(side_effect=RuntimeError('GitHub POST /repos/x/generate: HTTP 403 Resource not accessible'))
        self.assertEqual(self.run_once(github_error, gcloud), 0)
        record = gcloud.objects['gs://bundles/tasks/sbx03/repository.json']
        self.assertEqual(record['status'], 'ERROR')
        self.assertIn('HTTP 403', record['message'])

    def test_ssm_is_a_named_stub(self):
        with self.assertRaisesRegex(NotImplementedError, 'SsmProvider'):
            repo.SsmProvider('t', 'o', '').ensure_repository('name', 'description')

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen is not installed')
    def test_key_pair_is_ed25519(self):
        private_key, public_key = repo.new_key_pair('sbx03')
        self.assertIn('OPENSSH PRIVATE KEY', private_key)
        self.assertTrue(public_key.startswith('ssh-ed25519 ') and public_key.endswith(' sandbox-sbx03'))
        self.assertEqual(repo.key_body(public_key + ' extra'), ' '.join(public_key.split()[:2]))


if __name__ == '__main__':
    unittest.main()
