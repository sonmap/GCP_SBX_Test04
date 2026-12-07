import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import ENV, make_request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('provisioner_w', ROOT / '03.sandbox_deploy/03.1.request/main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
MODULE = ROOT / '03.sandbox_deploy/03.2.terraform/deployments/50-workload'


def declared_variables():
    text = (MODULE / 'variables.tf').read_text()
    names, required = set(), set()
    for match in re.finditer(r'^variable "([a-z_]+)" \{( type = \w+ \}$|\n.*?^\})', text, re.M | re.S):
        names.add(match.group(1))
        if 'default' not in match.group(2):
            required.add(match.group(1))
    return names, required


@mock.patch.dict(os.environ, ENV)
class WorkloadVariableTests(unittest.TestCase):
    def test_variables_match_the_module(self):
        names, required = declared_variables()
        for request in (make_request(), make_request(migrated=True, containers=3)):
            variables = p.workload_variables(request)
            self.assertLessEqual(set(variables), names)
            self.assertLessEqual(required, set(variables))

    def test_migrated_task_attaches_existing_disk_as_static_volume(self):
        variables = p.workload_variables(make_request(migrated=True))
        self.assertEqual(variables['existing_disk'], 'disk-sbx-rsch-data')
        self.assertEqual(variables['storage_class'], 'sbx-static-pd')
        self.assertEqual(variables['jupyter_gsa_email'], 'sa-sbx-rsch-notebook-1-user@gcp-sbx-edp-rsch.iam.gserviceaccount.com')
        self.assertEqual(variables['cluster_name'], 'gke-sbx-main-an3')

    def test_new_task_gets_dynamic_disk(self):
        variables = p.workload_variables(make_request())
        self.assertEqual(variables['existing_disk'], '')
        self.assertEqual(variables['storage_class'], 'standard-rwo')

    def test_stop_is_only_a_flag(self):
        request = make_request(migrated=True)
        request['workload']['running'] = False
        running = p.workload_variables(make_request(migrated=True))
        stopped = p.workload_variables(request)
        self.assertEqual({k for k in running if running[k] != stopped[k]}, {'running'})

    def test_login_mode_comes_from_the_environment(self):
        self.assertEqual(p.workload_variables(make_request())['hub_auth_mode'], 'oauth')
        with mock.patch.dict(os.environ, {'HUB_AUTH_MODE': 'dummy'}):
            self.assertEqual(p.workload_variables(make_request())['hub_auth_mode'], 'dummy')


class InfrastructureManagerFitTests(unittest.TestCase):
    """Infrastructure Manager owns state and runs Terraform 1.5.7."""

    def test_no_backend_and_terraform_157(self):
        for stage in ['05-group', '10-project', '30-project-iam', '40-data', '50-workload']:
            versions = (MODULE.parent / stage / 'versions.tf').read_text()
            self.assertNotRegex(versions, r'^\s*backend\s+"', stage)
            self.assertIn('>= 1.5.7', versions, stage)

    def test_cluster_access_without_kubeconfig(self):
        versions = (MODULE / 'versions.tf').read_text()
        self.assertNotIn('config_path', versions)
        self.assertIn('data.google_client_config.current.access_token', versions)
        self.assertIn('dns_endpoint_config', versions)

    def test_destroy_guard_lives_in_the_code(self):
        root = (MODULE / 'main.tf').read_text()
        pod = (MODULE / 'modules/jupyter-pod/main.tf').read_text()
        for text, resources in ((root, ['kubernetes_namespace" "task', 'kubernetes_service_account" "jupyter',
                                        'google_service_account_iam_member" "workload_identity']),
                                (pod, ['kubernetes_persistent_volume" "data', 'kubernetes_persistent_volume_claim" "data',
                                       'kubernetes_service" "jupyter'])):
            for resource in resources:
                start = text.index(f'resource "{resource}"')
                end = text.find('\nresource "', start + 1)
                self.assertIn('prevent_destroy = true', text[start:end if end > 0 else None], resource)

    def test_single_writer_disk_rules(self):
        text = (MODULE / 'modules/jupyter-pod/main.tf').read_text()
        self.assertIn('type = "Recreate"', text)
        self.assertIn('persistent_volume_reclaim_policy = "Retain"', text)

    def test_oauth_secret_only_in_oauth_mode(self):
        text = (MODULE / 'main.tf').read_text()
        self.assertIn('count = local.mount_oauth ? 1 : 0', text)
        template = (MODULE / 'templates/jupyterhub_config.py.tftpl').read_text()
        self.assertNotRegex(template, r'client_secret\s*=\s*["\']')


def render_template(text, values):
    """Enough of Terraform's templatefile for the Hub config: %{ if }, %{ else },
    %{ endif } on lines of their own (with ~), ${name} and $${ escapes."""
    def holds(expression):
        match = re.fullmatch(r'(\w+) (==|!=) "(.*)"', expression)
        if match:
            equal = str(values[match.group(1)]) == match.group(3)
            return equal if match.group(2) == '==' else not equal
        return bool(values[expression])

    lines, stack = [], []
    for line in text.splitlines(keepends=True):
        directive = re.fullmatch(r'%\{ (if (.+?)|else|endif) ~\}\n?', line)
        if directive:
            if directive.group(2) is not None:
                stack.append(holds(directive.group(2)))
            elif directive.group(1) == 'else':
                stack[-1] = not stack[-1]
            else:
                stack.pop()
            continue
        if all(stack):
            lines.append(line)
    assert not stack
    rendered = re.sub(r'(?<!\$)\$\{(\w+)\}', lambda m: str(values[m.group(1)]), ''.join(lines))
    return rendered.replace('$${', '${')


HUB_VALUES = {
    'hub_port': 8081, 'hub_internal_port': 8881, 'proxy_api_port': 8001, 'base_url': '/general/sbx03/',
    'public_url': 'https://sbx.sonmap.net/general/sbx03/', 'auth_mode': 'dummy', 'oauth_base_url': '',
    'portal_members_api': '', 'admin_users': '[]', 'task_project_id': 'gcp-sbx-edp-sbx03',
    'data_mount_path': '/home/jupyter', 'pip_target': '', 'pip_index_url': '',
    'user_env': '[]', 'gpu_enabled': False, 'notebook_pip': 'image', 'git_secret': '',
}


class PodFolderTests(unittest.TestCase):
    """Shared pip folder on the data disk and the task bucket (Cloud Storage FUSE CSI)."""
    module = (MODULE / 'modules/jupyter-pod/main.tf').read_text()

    def test_off_by_default_so_existing_pods_stay(self):
        variables = (MODULE / 'modules/jupyter-pod/variables.tf').read_text()
        self.assertRegex(variables, r'variable "shared_site_packages" \{\s*type\s*= string\s*default\s*= ""')
        self.assertRegex(variables, r'variable "gcs_mount" \{[^}]*\}\)\s*default\s*= null')
        self.assertIn('var.gcs_mount == null ? {} : {', self.module)
        self.assertIn('for_each = var.shared_site_packages != "" ? [1] : []', self.module)

    def test_mounts(self):
        self.assertIn('"gke-gcsfuse/volumes" = "true"', self.module)
        self.assertIn('driver    = "gcsfuse.csi.storage.gke.io"', self.module)
        self.assertIn('bucketName = var.gcs_mount.bucket', self.module)
        self.assertIn('sub_path   = local.shared_site_packages_dir', self.module)
        self.assertIn('spec[0].template[0].spec[0].init_container[1].security_context', self.module)

    def test_seed_script_copies_once(self):
        script = re.search(r'shared_site_packages_script = <<-EOT\n(.*?)\n\s*EOT', self.module, re.S).group(1)
        with tempfile.TemporaryDirectory() as temp:
            data, image = Path(temp, 'data'), Path(temp, 'image')
            (image / 'pkg').mkdir(parents=True)
            (image / 'pkg' / '__init__.py').write_text('x')
            text = script.replace('${var.data_mount_path}', str(data)).replace(
                '${local.shared_site_packages_dir}', '.sandbox/shared-site-packages').replace(
                '${var.shared_site_packages}', str(image))
            subprocess.run(['sh', '-c', text], check=True, capture_output=True)
            target = data / '.sandbox/shared-site-packages'
            self.assertTrue((target / 'pkg/__init__.py').exists())
            (image / 'pkg' / 'new.py').write_text('y')
            (target / 'pkg/__init__.py').write_text('changed on the disk')
            subprocess.run(['sh', '-c', text], check=True, capture_output=True)
            self.assertFalse((target / 'pkg/new.py').exists())           # seeded once
            self.assertEqual((target / 'pkg/__init__.py').read_text(), 'changed on the disk')
            self.assertEqual(oct(target.stat().st_mode & 0o777), '0o777')


class LoginSwitchTests(unittest.TestCase):
    template = (MODULE / 'templates/jupyterhub_config.py.tftpl').read_text()

    def render(self, mode, packages=False, **values):
        settings = dict(HUB_VALUES, auth_mode=mode, **values)
        if packages:
            settings.update(pip_target='x', pip_index_url='x')
        text = render_template(self.template, settings)
        self.assertNotIn('%{', text)
        compile(text, 'jupyterhub_config.py', 'exec')
        return text

    def test_dummy_mode_has_no_login_server_and_no_secret(self):
        text = self.render('dummy')
        for absent in ['oauthenticator', 'client_secret', '/etc/jupyterhub/oauth', 'oauth_callback']:
            self.assertNotIn(absent, text)

    def test_a_task_without_packages_renders_the_config_it_had_before(self):
        # An unchanged config means an unchanged hash, so existing Pods are not restarted.
        self.assertNotIn('PYTHONPATH', self.render('dummy'))
        self.assertTrue(self.render('dummy').rstrip().endswith('c.Spawner.default_url = "/lab"'))
        text = self.render('dummy', packages=True)
        self.assertIn('c.Spawner.environment.update({"PYTHONPATH": "x"})', text)
        self.assertIn('PIP_INDEX_URL', text)

    def test_new_settings_leave_the_config_of_existing_tasks_alone(self):
        # Env, GPU path, notebook pip and Git are all off by default: the config
        # (and so the Pod) of a task that uses none of them does not change.
        for mode in ('dummy', 'oauth'):
            text = self.render(mode, packages=True)
            for absent in ('NOTEBOOK_PIP', 'PIP_USER', 'GIT_SECRET', '_task_repository', '/usr/local/nvidia',
                           'LD_LIBRARY_PATH', 'import base64', 'import sys'):
                self.assertNotIn(absent, text)

    def test_oauth_mode_reads_the_mounted_secret(self):
        self.assertIn('_secret("client_secret")', self.render('oauth'))


class FakeSection:
    def __init__(self):
        self.environment = {}


class FakeConfig:
    def __getattr__(self, name):
        section = FakeSection()
        setattr(self, name, section)
        return section


class FakeSpawner:
    def __init__(self, name='kim'):
        self.user = type('User', (), {'name': name})()
        self.environment = {}
        self.log = mock.Mock()


class HubSettingsTests(unittest.TestCase):
    """Runs the rendered Hub config (dummy login) with a stand-in config object."""
    template = (MODULE / 'templates/jupyterhub_config.py.tftpl').read_text()

    def load(self, environ=None, **values):
        text = render_template(self.template, dict(HUB_VALUES, **values))
        namespace = {'get_config': FakeConfig, '__name__': 'jupyterhub_config'}
        with mock.patch.dict(os.environ, environ or {}):
            exec(compile(text, 'jupyterhub_config.py', 'exec'), namespace)
        return namespace

    def test_container_env_reaches_the_notebooks(self):
        environ = {'DLK_SBX_IP': '10.0.0.5', 'DLK_SSO_IP': 'sso.sonmap.net'}
        config = self.load(environ, user_env='["DLK_SBX_IP", "DLK_SSO_IP", "NOT_SET"]')['c']
        self.assertEqual(config.Spawner.environment, environ)

    def test_gpu_pod_finds_the_driver(self):
        environ = {'PATH': '/opt/conda/bin:/usr/bin', 'LD_LIBRARY_PATH': '/opt/lib:/usr/local/nvidia/lib64'}
        config = self.load(environ, gpu_enabled=True)['c']
        self.assertEqual(config.Spawner.environment['LD_LIBRARY_PATH'],
                         '/usr/local/nvidia/lib64:/usr/local/nvidia/lib:/opt/lib')
        self.assertEqual(config.Spawner.environment['PATH'], '/usr/local/nvidia/bin:/opt/conda/bin:/usr/bin')

    def test_notebook_pip_goes_to_the_home_on_the_data_disk(self):
        namespace = self.load({'PATH': '/opt/conda/bin:/usr/bin'}, notebook_pip='user', gpu_enabled=True)
        spawner = FakeSpawner()
        namespace['_notebook_packages'](spawner, '/home/jupyter/kim')
        self.assertEqual(spawner.environment, {
            'PIP_USER': '1', 'PYTHONUSERBASE': '/home/jupyter/kim/.local',
            'PATH': '/home/jupyter/kim/.local/bin:/usr/local/nvidia/bin:/opt/conda/bin:/usr/bin'})

    def test_notebook_pip_task_folder_is_shared(self):
        namespace = self.load({'PATH': '/usr/bin'}, notebook_pip='task')
        spawner = FakeSpawner()
        with mock.patch('os.path.isdir', return_value=False), mock.patch('subprocess.check_call') as call:
            namespace['_notebook_packages'](spawner, '/home/jupyter/kim')
        folder = '/home/jupyter/.sandbox/notebook-packages'
        call.assert_called_once_with(['sudo', 'install', '-d', '-m', '2777', '-g', 'jupyterhub', folder])
        self.assertEqual(spawner.environment['PYTHONUSERBASE'], folder)

    def test_create_user_calls_the_new_steps_only_when_enabled(self):
        text = render_template(self.template, dict(HUB_VALUES))
        body = text[text.index('def create_user'):text.index('c = get_config()')]
        self.assertNotIn('_notebook_packages', body)
        self.assertNotIn('_task_repository', body)
        text = render_template(self.template, dict(HUB_VALUES, notebook_pip='user',
                                                   git_secret='projects/p/secrets/sbx-git-sbx03'))
        body = text[text.index('def create_user'):text.index('c = get_config()')]
        self.assertIn('    _notebook_packages(spawner, home)\n', body)
        self.assertIn('    _task_repository(spawner, username)\n', body)

    def test_repository_settings_are_read_with_the_pod_identity_and_handed_to_the_member(self):
        namespace = self.load(git_secret='projects/gcp-sbx-gke01/secrets/sbx-git-sbx03')
        settings = {'clone_url': 'ssh://git@ssh.github.com:443/sonmap/sbx-general-sbx03.git', 'ssh_host': 'ssh.github.com',
                    'ssh_port': 443, 'directory': 'sbx-general-sbx03', 'private_key': 'KEY', 'email_domain': 'sonmap.net'}
        encoded = __import__('base64').b64encode(__import__('json').dumps(settings).encode()).decode()
        responses = [io.BytesIO(b'{"access_token": "t"}'), io.BytesIO(('{"payload": {"data": "%s"}}' % encoded).encode())]
        spawner = FakeSpawner()
        with mock.patch('urllib.request.urlopen', side_effect=lambda *a, **k: responses.pop(0)) as urlopen, \
                mock.patch('subprocess.run') as run:
            namespace['_task_repository'](spawner, 'kim')
        secret_url = urlopen.call_args_list[1].args[0].full_url
        self.assertEqual(secret_url, 'https://secretmanager.googleapis.com/v1/projects/gcp-sbx-gke01/secrets/sbx-git-sbx03/versions/latest:access')
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ['sudo', '-u', 'kim', '-H', sys.executable])
        handed = __import__('json').loads(run.call_args.kwargs['input'])
        self.assertEqual((handed['user.name'], handed['user.email']), ('kim', 'kim@sonmap.net'))
        spawner.log.warning.assert_not_called()

    def test_a_repository_problem_never_blocks_the_login(self):
        namespace = self.load(git_secret='projects/p/secrets/s')
        spawner = FakeSpawner()
        with mock.patch('urllib.request.urlopen', side_effect=OSError('no route')):
            namespace['_task_repository'](spawner, 'kim')
        spawner.log.warning.assert_called_once()

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_repository_script_clones_and_configures_git(self):
        namespace = self.load(git_secret='projects/p/secrets/s')
        with tempfile.TemporaryDirectory() as temp:
            origin, home = Path(temp, 'origin.git'), Path(temp, 'home')
            home.mkdir()
            subprocess.run(['git', 'init', '--quiet', '--bare', str(origin)], check=True)
            settings = {'clone_url': str(origin), 'ssh_host': 'ssh.github.com', 'ssh_port': 443,
                        'directory': 'sbx-general-sbx03', 'private_key': 'KEY', 'known_hosts': '',
                        'user.name': 'kim', 'user.email': 'kim@sonmap.net'}
            environ = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            environ.update(HOME=str(home))
            for _ in range(2):  # a second login changes nothing
                subprocess.run([sys.executable, '-c', namespace['_REPOSITORY_SCRIPT']], input=__import__('json').dumps(settings).encode(),
                               env=environ, check=True, capture_output=True)
            repo = home / 'sbx-general-sbx03'
            self.assertTrue((repo / '.git').is_dir())
            self.assertEqual(oct((home / '.ssh/sandbox_git').stat().st_mode & 0o777), '0o600')
            config = (home / '.ssh/sandbox_git_config').read_text()
            self.assertIn('Port 443', config)
            self.assertIn('StrictHostKeyChecking accept-new', config)
            ssh_command = subprocess.run(['git', '-C', str(repo), 'config', 'core.sshCommand'], env=environ,
                                         capture_output=True, text=True).stdout.strip()
            self.assertEqual(ssh_command, f'ssh -F {home}/.ssh/sandbox_git_config')
            email = subprocess.run(['git', 'config', '--global', 'user.email'], env=environ,
                                   capture_output=True, text=True).stdout.strip()
            self.assertEqual(email, 'kim@sonmap.net')


if __name__ == '__main__':
    unittest.main()
