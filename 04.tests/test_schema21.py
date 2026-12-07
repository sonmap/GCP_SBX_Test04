"""Request schema 2.1: one task document (containers / pods / GPU VM, packages,
schedule), bulk start/stop (SCALE) and image builds (BUILD_IMAGE)."""
import copy
import importlib.util
import json
import subprocess
import os
import re
import types
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import DIGEST, ENV, REGISTRY, make_request

ROOT = Path(__file__).resolve().parents[1]
REQUEST_DIR = ROOT / '03.sandbox_deploy/03.1.request'
DEPLOYMENTS = ROOT / '03.sandbox_deploy/03.2.terraform/deployments'
spec = importlib.util.spec_from_file_location('provisioner_21', REQUEST_DIR / 'main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
spec = importlib.util.spec_from_file_location('reconcile_21', ROOT / '03.sandbox_deploy/03.3.gke/reconcile_postdeploy.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

VM_ENV = {**ENV, 'GPU_VM_SUBNETWORK': 'projects/host/regions/asia-northeast3/subnetworks/sub', 'GPU_VM_GPU_TYPES': 'nvidia-tesla-t4'}
IMAGE_ENV = {**ENV, 'IMAGE_BUILD_REPO': REGISTRY}
APPROVAL = {'status': 'APPROVED', 'approval_id': 'test-approval', 'approved_at': '2026-01-01T00:00:00Z'}


def errors(payload):
    return [error.message for error in p.VALIDATORS[payload['action']].iter_errors(payload)]


def pods_request():
    request = make_request()
    request['schema_version'] = '2.1'
    workload = request['workload']
    container = workload['containers'][0]
    for field in ('cpu', 'memory_gib', 'storage', 'containers'):
        del workload[field]
    workload['pods'] = [
        {'name': 'user01-a', 'owner': 'tester01@sonmap.net', 'cpu': 4, 'memory_gib': 16,
         'storage': {'size_gb': 50, 'zone': 'asia-northeast3-a'},
         'containers': [dict(container, base_path='/general/sbx03/user01-a/')],
         'packages': {'pip': ['xgboost'], 'upgrade_pip': True}},
        {'name': 'user01-b', 'running': False, 'cpu': 8, 'memory_gib': 32,
         'storage': {'size_gb': 50, 'zone': 'asia-northeast3-a'},
         'containers': [dict(container, base_path='/general/sbx03/user01-b/')]},
    ]
    return request


def vm_request():
    request = make_request()
    request['schema_version'] = '2.1'
    workload = request['workload']
    for field in ('cpu', 'memory_gib', 'containers'):
        del workload[field]
    workload.update(compute='vm', gpu={'type': 'nvidia-tesla-t4', 'count': 1},
                    vm={'machine_type': 'n1-standard-8', 'boot_image': 'sbx-gpu-jupyter-v1'},
                    storage={'size_gb': 200, 'zone': 'asia-northeast3-b'})
    return request


def declared_variables(module):
    text = (DEPLOYMENTS / module / 'variables.tf').read_text()
    names, required = set(), set()
    for match in re.finditer(r'^variable "([a-z_]+)" \{( type = \w+ \}$|\n.*?^\})', text, re.M | re.S):
        names.add(match.group(1))
        if 'default' not in match.group(2):
            required.add(match.group(1))
    return names, required


@mock.patch.dict(os.environ, ENV)
class TaskDocumentTests(unittest.TestCase):
    def test_a_2_0_document_is_still_valid(self):
        request = make_request(containers=2)
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)

    def test_examples_match_their_schema(self):
        for path in sorted((REQUEST_DIR / 'examples').glob('v21-*.json')):
            payload = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(errors(payload), [], path.name)

    def test_packages_and_schedule(self):
        request = make_request()
        request['workload']['packages'] = {'pip': ['pandas==2.2.2', 'scikit-learn'], 'upgrade_pip': True}
        request['workload']['schedule'] = {'start': '08:00', 'stop': '20:00', 'days': ['MON', 'FRI']}
        self.assertEqual(errors(request), [])
        variables = p.workload_variables(request)
        self.assertEqual(variables['pip_packages'], ['pip', 'pandas==2.2.2', 'scikit-learn'])
        self.assertEqual(variables['pods'], [])

    def test_package_names_cannot_carry_shell_text(self):
        for bad in ('pandas; rm -rf /', 'a b', '$(id)', '-r /etc/passwd', 'x`id`'):
            request = make_request()
            request['workload']['packages'] = {'pip': [bad]}
            self.assertTrue(errors(request), bad)

    def test_schedule_times_are_checked(self):
        request = make_request()
        request['workload']['schedule'] = {'stop': '25:00'}
        self.assertTrue(errors(request))
        request['workload']['schedule'] = {'exempt_reason': 'no date'}
        with self.assertRaisesRegex(ValueError, 'exempt_until'):
            p.validate_semantics(request)

    def test_container_sizes_must_add_up(self):
        request = make_request(containers=2)
        request['workload']['containers'][0].update(cpu=6, memory_gib=48)
        with self.assertRaisesRegex(ValueError, 'every container'):
            p.validate_semantics(request)
        request['workload']['containers'][1].update(cpu=2, memory_gib=16)
        p.validate_semantics(request)
        self.assertEqual(p.workload_variables(request)['containers'][1]['cpu'], 2)


@mock.patch.dict(os.environ, ENV)
class VmParityTests(unittest.TestCase):
    """What the notebook VM got from docker run (-e, --add-host, --hostname),
    notebook pip on the data disk, and the task repository (items 10, 11, 15)."""

    def request(self):
        request = make_request()
        request['schema_version'] = '2.1'
        workload = request['workload']
        workload['containers'][0]['env'] = {'DLK_SBX_IP': '10.10.1.5', 'DLK_SBX_PORT': '8081',
                                            'DLK_SSO_IP': 'sso.sonmap.net'}
        workload.update(hostname='sbx03-notebook', notebook_pip='user',
                        host_aliases=[{'ip': '172.31.94.24', 'hostnames': ['ldap.sonmap.net']}])
        return request

    def test_document_and_variables(self):
        request = self.request()
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)
        variables = p.workload_variables(request)
        self.assertEqual(variables['containers'][0]['env']['DLK_SBX_PORT'], '8081')
        self.assertEqual(variables['hostname'], 'sbx03-notebook')
        self.assertEqual(variables['host_aliases'], [{'ip': '172.31.94.24', 'hostnames': ['ldap.sonmap.net']}])
        self.assertEqual(variables['notebook_pip'], 'user')
        self.assertEqual(variables['git_secret'], '')
        names, _ = declared_variables('50-workload')
        self.assertLessEqual(set(variables), names)

    def test_existing_documents_keep_their_old_settings(self):
        variables = p.workload_variables(make_request())
        self.assertEqual((variables['notebook_pip'], variables['hostname'], variables['host_aliases'],
                          variables['git_secret']), ('image', '', [], ''))
        self.assertNotIn('env', variables['containers'][0])

    def test_platform_names_cannot_be_overridden(self):
        for name in ('PATH', 'PYTHONPATH', 'PIP_INDEX_URL', 'GOOGLE_CLOUD_PROJECT', 'JUPYTERHUB_API_TOKEN', 'SANDBOX_GIT'):
            request = self.request()
            request['workload']['containers'][0]['env'] = {name: 'x'}
            with self.assertRaisesRegex(ValueError, 'set by the platform'):
                p.validate_semantics(request)
        request = self.request()
        request['workload']['containers'][0]['env'] = {'LD_LIBRARY_PATH': '/opt/lib'}
        p.validate_semantics(request)

    def test_bad_values_are_refused_by_the_schema(self):
        for field, value in (('hostname', 'Bad_Host'), ('host_aliases', [{'ip': '999.1.1.1', 'hostnames': ['a']}]),
                             ('host_aliases', [{'ip': '10.0.0.1', 'hostnames': []}]), ('notebook_pip', 'conda')):
            request = self.request()
            request['workload'][field] = value
            self.assertTrue(errors(request), field)
        request = self.request()
        request['workload']['containers'][0]['env'] = {'1BAD': 'x'}
        self.assertTrue(errors(request))

    def test_pods_mode_hostname_is_per_pod(self):
        request = pods_request()
        request['workload']['pods'][0]['hostname'] = 'user01-a'
        request['workload']['host_aliases'] = [{'ip': '10.0.0.1', 'hostnames': ['sso.sonmap.net']}]
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)
        variables = p.workload_variables(request)
        self.assertEqual([pod['hostname'] for pod in variables['pods']], ['user01-a', ''])
        request['workload']['hostname'] = 'x'
        with self.assertRaisesRegex(ValueError, 'pods\\[\\]\\.hostname'):
            p.validate_semantics(request)

    def test_shared_site_packages_and_task_bucket(self):
        request = self.request()
        request['workload']['shared_site_packages'] = '/opt/conda/dlk/site-packages'
        request['workload']['gcs_mount'] = {}
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)
        variables = p.workload_variables(request)
        self.assertEqual(variables['shared_site_packages'], '/opt/conda/dlk/site-packages')
        self.assertEqual(variables['gcs_mount'], {'bucket': request['data']['gcs_bucket'],
                                                  'path': '/home/jupyter/gcs', 'read_only': False})
        request['workload']['gcs_mount'] = {'path': '/data/gcs', 'read_only': True}
        self.assertEqual(p.workload_variables(request)['gcs_mount']['read_only'], True)
        self.assertEqual(p.workload_variables(make_request())['gcs_mount'], None)
        for field, value in (('shared_site_packages', '/home/jupyter'), ('gcs_mount', {'path': '/home/jupyter/'}),
                             ('gcs_mount', {'path': '/etc/jupyterhub'})):
            bad = self.request()
            bad['workload'][field] = value
            with self.assertRaisesRegex(ValueError, 'would hide'):
                p.validate_semantics(bad)
        bad = self.request()
        bad['workload']['gcs_mount'] = {}
        del bad['data']['gcs_bucket']
        with self.assertRaisesRegex(ValueError, 'gcs_bucket'):
            p.validate_semantics(bad)
        self.assertTrue(errors(dict(self.request(), workload=dict(self.request()['workload'], shared_site_packages='relative/path'))))

    def test_repository_only_when_asked_and_configured(self):
        request = self.request()
        request['repository'] = {'create': True}
        self.assertEqual(errors(request), [])
        self.assertEqual(p.workload_variables(request)['git_secret'], '')  # no GIT_PROVIDER
        with mock.patch.dict(os.environ, {'GIT_PROVIDER': 'github'}):
            self.assertEqual(p.workload_variables(request)['git_secret'],
                             'projects/gcp-sbx-gke01/secrets/sbx-git-sbx03')
            self.assertEqual(p.git_repo_name(request), 'sbx-general-sbx03')
            request['repository']['name'] = 'my-repo'
            self.assertEqual(p.git_repo_name(request), 'my-repo')
            request['repository']['create'] = False
            self.assertEqual(p.workload_variables(request)['git_secret'], '')
        with mock.patch.dict(os.environ, {'GIT_PROVIDER': 'gitlab'}):
            with self.assertRaisesRegex(ValueError, 'GIT_PROVIDER'):
                p.validate_semantics(request)


@mock.patch.dict(os.environ, ENV)
class PodsModeTests(unittest.TestCase):
    def test_pods_document(self):
        request = pods_request()
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)
        variables = p.workload_variables(request)
        self.assertEqual([pod['name'] for pod in variables['pods']], ['user01-a', 'user01-b'])
        self.assertEqual([pod['running'] for pod in variables['pods']], [True, False])
        self.assertEqual(variables['pods'][0]['pip_packages'], ['pip', 'xgboost'])
        self.assertEqual(variables['pods'][0]['storage_class'], 'standard-rwo')
        self.assertEqual(variables['containers'], [])
        self.assertEqual(p.request_summary(request)['urls'], [
            'https://sbx.sonmap.net/general/sbx03/user01-a/', 'https://sbx.sonmap.net/general/sbx03/user01-b/'])

    def test_task_stop_stops_every_pod(self):
        request = pods_request()
        request['workload']['running'] = False
        self.assertEqual([pod['running'] for pod in p.workload_variables(request)['pods']], [False, False])

    def test_pods_and_containers_do_not_mix(self):
        request = pods_request()
        request['workload']['containers'] = request['workload']['pods'][0]['containers']
        with self.assertRaisesRegex(ValueError, 'cannot be combined'):
            p.validate_semantics(request)

    def test_routes_are_unique_across_pods(self):
        request = pods_request()
        request['workload']['pods'][1]['containers'][0]['base_path'] = '/general/sbx03/user01-a/'
        with self.assertRaisesRegex(ValueError, 'host \\+ base_path'):
            p.validate_semantics(request)

    def test_variables_match_the_module(self):
        names, required = declared_variables('50-workload')
        for request in (make_request(), pods_request()):
            variables = p.workload_variables(request)
            self.assertLessEqual(set(variables), names)
            self.assertLessEqual(required, set(variables))

    def test_a_pod_cannot_be_removed_or_shrunk(self):
        applied, request = pods_request(), pods_request()
        request['action'] = 'UPDATE'
        del request['workload']['pods'][1]
        with self.assertRaisesRegex(ValueError, 'cannot be removed'):
            p.validate_against_applied(request, applied)
        request = dict(pods_request(), action='UPDATE')
        request['workload']['pods'][0]['storage']['size_gb'] = 20
        with self.assertRaisesRegex(ValueError, 'cannot shrink'):
            p.validate_against_applied(request, applied)
        request = dict(pods_request(), action='UPDATE')
        request['workload']['pods'].append(dict(copy.deepcopy(request['workload']['pods'][0]), name='user02-a'))
        p.validate_against_applied(request, applied)

    def test_a_task_keeps_its_shape(self):
        with self.assertRaisesRegex(ValueError, 'switch between'):
            p.validate_against_applied(dict(pods_request(), action='UPDATE'), make_request())

    def test_terraform_has_both_shapes(self):
        """Both request shapes use one module per Pod (modules/jupyter-pod)."""
        main = (DEPLOYMENTS / '50-workload/main.tf').read_text()
        pod = (DEPLOYMENTS / '50-workload/modules/jupyter-pod/main.tf').read_text()
        self.assertFalse((DEPLOYMENTS / '50-workload/pods.tf').exists())
        self.assertIn('source   = "./modules/jupyter-pod"\n  for_each = local.pod_inputs', main)
        self.assertIn('(pod.name == "" ? "_single" : pod.name)', main)
        for kind in ('kubernetes_persistent_volume_claim" "data"', 'kubernetes_deployment" "jupyter"',
                     'kubernetes_service" "jupyter"', 'kubernetes_config_map" "hub"'):
            self.assertIn(f'resource "{kind} {{', pod)
            self.assertNotIn(f'resource "{kind} {{', main)
        # History of the single Pod: plain -> [0] -> module.pod["_single"], all kept.
        moves = re.findall(r'^moved \{\n  from = (\S+)\n  to   = (\S+)\n\}', main, re.M)
        self.assertEqual(len(moves), 8)
        self.assertIn(('kubernetes_deployment.jupyter[0]', 'module.pod["_single"].kubernetes_deployment.jupyter'), moves)
        for text in (main, pod):
            self.assertEqual(text.count('{'), text.count('}'))
            self.assertEqual(text.count('['), text.count(']'))

    def test_runner_names_objects_per_pod(self):
        workload = pods_request()['workload']
        self.assertEqual([name for name, _ in runner.workload_pods(workload)], ['user01-a', 'user01-b'])
        self.assertEqual(runner.service_name('user01-a'), 'jupyter-user01-a')
        self.assertEqual(runner.service_name(''), 'jupyter')
        self.assertEqual(runner.backend_name('sbx03', 'jupyter'), 'bes-sbx-sbx03-jupyter')
        self.assertEqual(runner.backend_name('sbx03', 'jupyter', 'user01-a'), 'bes-sbx-sbx03-user01-a-jupyter')
        self.assertLessEqual(len(runner.backend_name('a' * 20, 'c' * 32, 'p' * 20)), 63)


@mock.patch.dict(os.environ, VM_ENV)
class GpuVmTests(unittest.TestCase):
    def test_vm_document(self):
        request = vm_request()
        self.assertEqual(errors(request), [])
        p.validate_semantics(request)
        self.assertEqual(p.enabled_stages(request)[-1], '60-gpu-vm')
        self.assertNotIn('50-workload', p.enabled_stages(request))
        variables = p.stage_variables(request)['60-gpu-vm']
        self.assertEqual(variables['instance_name'], 'vm-sbx-sbx03-gpu')
        self.assertEqual(variables['gpu'], {'type': 'nvidia-tesla-t4', 'count': 1})
        names, required = declared_variables('60-gpu-vm')
        self.assertLessEqual(set(variables), names)
        self.assertLessEqual(required, set(variables))
        self.assertEqual(p.deployment_name(request, '60-gpu-vm'), p.deployment_name(request, '50-workload')[:-8] + 'gpu-vm')
        summary = p.request_summary(request)
        self.assertEqual(summary['urls'], [])
        self.assertEqual(summary['vm'], {'name': 'vm-sbx-sbx03-gpu', 'zone': 'asia-northeast3-b'})

    def test_vm_needs_platform_configuration(self):
        with mock.patch.dict(os.environ, {'GPU_VM_SUBNETWORK': ''}):
            with self.assertRaisesRegex(ValueError, 'GPU_VM_SUBNETWORK'):
                p.validate_semantics(vm_request())

    def test_vm_shape_and_gpu_type(self):
        request = vm_request()
        request['workload']['gpu']['type'] = 'nvidia-l4'
        with self.assertRaisesRegex(ValueError, 'gpu.type'):
            p.validate_semantics(request)
        request = vm_request()
        del request['workload']['vm']
        with self.assertRaisesRegex(ValueError, 'workload.vm is required'):
            p.validate_semantics(request)
        request = make_request()
        request['workload']['vm'] = {'machine_type': 'n1-standard-8', 'boot_image': 'x-image'}
        with self.assertRaisesRegex(ValueError, 'requires compute=vm'):
            p.validate_semantics(request)

    def test_compute_cannot_change(self):
        with self.assertRaisesRegex(ValueError, 'compute cannot change'):
            p.validate_against_applied(dict(vm_request(), action='UPDATE'), make_request())

    def test_create_of_an_existing_task_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'already exists .*action=UPDATE'):
            p.validate_against_applied(dict(make_request(), action='CREATE'), dict(make_request(), document_version=2))

    def test_vm_build_uses_the_vm_stage(self):
        request = vm_request()
        with mock.patch.object(p.cloudbuild_v1, 'Build', side_effect=lambda spec: spec), \
                mock.patch.object(p.cloudbuild_v1, 'CloudBuildClient') as client, \
                mock.patch.object(p.cloudbuild_v1, 'CreateBuildRequest', side_effect=lambda **kw: kw):
            p.start_build(request, 'gs://r/x', 'gs://b/prefix')
        script = client.return_value.create_build.call_args.kwargs['request']['build']['steps'][0]['args'][1]
        self.assertIn('gpu-vm.zip', script)
        self.assertNotIn('workload.zip', script)

    def test_runner_skips_the_alb_for_a_vm(self):
        request = vm_request()
        with mock.patch.object(runner, 'load_request_and_credentials', return_value=(Path('/tmp/x.json'), request)), \
                mock.patch.object(runner, 'record_applied_request') as record, \
                mock.patch.object(runner, 'verify_workload_identity') as verify, \
                mock.patch.object(runner.sys, 'argv', ['x', 'gs://b/approved-request.json']):
            runner.main()
        record.assert_called_once()
        verify.assert_not_called()


@mock.patch.dict(os.environ, ENV)
class DirectUpdateTests(unittest.TestCase):
    def test_only_running_and_schedule_are_runtime_changes(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002', document_version=2)
        update['workload']['running'] = False
        update['workload']['schedule'] = {'stop': '22:00'}
        self.assertTrue(p.only_runtime_changes(update, applied))
        update['workload']['cpu'] = 16
        self.assertFalse(p.only_runtime_changes(update, applied))
        applied, update = pods_request(), pods_request()
        update['workload']['pods'][0]['running'] = False
        self.assertTrue(p.only_runtime_changes(update, applied))
        update['workload']['pods'][0]['packages'] = {'pip': ['numpy']}
        self.assertFalse(p.only_runtime_changes(update, applied))

    def test_document_version_must_increase(self):
        applied = dict(make_request(), document_version=5)
        stale = dict(make_request(), action='UPDATE', document_version=5)
        with self.assertRaisesRegex(ValueError, 'document_version must be greater than 5'):
            p.validate_against_applied(stale, applied)
        p.validate_against_applied(dict(stale, document_version=6), applied)
        p.validate_against_applied(dict(make_request(), action='UPDATE'), applied)

    def test_apply_running_scales_each_pod(self):
        request = pods_request()
        with mock.patch.object(p, 'cluster_host', return_value='https://gke'), \
                mock.patch.object(p, 'scale_deployment') as scale:
            applied = p.apply_running(mock.Mock(), request)
        self.assertEqual([call.args[2:] for call in scale.call_args_list], [
            ('sbx-general-sbx03', 'jupyter-user01-a', 1), ('sbx-general-sbx03', 'jupyter-user01-b', 0)])
        self.assertEqual(applied[0], {'deployment': 'jupyter-user01-a', 'replicas': 1})
        with mock.patch.object(p, 'cluster_host', return_value='https://gke'), \
                mock.patch.object(p, 'scale_deployment') as scale:
            p.apply_running(mock.Mock(), make_request())
        self.assertEqual(scale.call_args.args[2:], ('sbx-general-sbx03', 'jupyter', 1))

    def test_apply_running_starts_or_stops_a_vm(self):
        request = vm_request()
        request['workload']['running'] = False
        with mock.patch.object(p, 'set_vm_running') as vm:
            p.apply_running(mock.Mock(), request)
        self.assertEqual(vm.call_args.args[1:], ('asia-northeast3-b', 'vm-sbx-sbx03-gpu', False))

    def test_scale_patches_the_deployment_scale(self):
        session = mock.Mock()
        session.patch.return_value.status_code = 200
        p.scale_deployment(session, 'https://gke', 'ns', 'jupyter', 0)
        url = session.patch.call_args.args[0]
        self.assertEqual(url, 'https://gke/apis/apps/v1/namespaces/ns/deployments/jupyter/scale')
        self.assertEqual(json.loads(session.patch.call_args.kwargs['data']), {'spec': {'replicas': 0}})
        session.patch.return_value.status_code = 403
        with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
            p.scale_deployment(session, 'https://gke', 'ns', 'jupyter', 0)

    def test_direct_operations_need_the_dns_endpoint(self):
        with mock.patch.dict(os.environ, {'GKE_ENDPOINT_MODE': 'internal'}):
            with self.assertRaisesRegex(RuntimeError, 'GKE_ENDPOINT_MODE=dns'):
                p.cluster_host(mock.Mock())

    def provision(self, payload, applied, **patches):
        client = p.app.test_client()
        with mock.patch.object(p, 'download_approved_request', return_value=(payload, b'{}')), \
                mock.patch.object(p, 'load_applied_request', return_value=applied), \
                mock.patch.object(p, 'direct_result', return_value=None), \
                mock.patch.object(p, 'assemble_bundles', return_value=('gs://b/prefix', {'bundles': {}})) as bundles, \
                mock.patch.object(p, 'preflight', return_value=[]), \
                mock.patch.object(p, 'task_busy', return_value=False), \
                mock.patch.object(p, 'dispatch_deploy', return_value={
                    'status': 'ACCEPTED', 'operation': 'operations/1', 'duplicate': False}), \
                mock.patch.multiple(p, **patches):
            response = client.post('/provision', json={'request_id': payload['request_id']})
        return response, bundles

    def test_stop_is_applied_without_a_build(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002')
        update['workload']['running'] = False
        result = {'request_id': 'REQ-LOCAL-TEST-002', 'status': 'SUCCEEDED', 'mode': 'direct'}
        response, bundles = self.provision(update, applied, apply_runtime_update=mock.Mock(return_value=result))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['mode'], 'direct')
        bundles.assert_not_called()

    def test_a_failed_direct_update_falls_back_to_the_build(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002')
        update['workload']['running'] = False
        response, bundles = self.provision(update, applied, apply_runtime_update=mock.Mock(side_effect=RuntimeError('403')))
        self.assertEqual(response.status_code, 202)
        bundles.assert_called_once()

    def test_a_size_change_still_builds(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002')
        update['workload']['cpu'] = 16
        direct = mock.Mock()
        response, bundles = self.provision(update, applied, apply_runtime_update=direct)
        self.assertEqual(response.status_code, 202)
        direct.assert_not_called()
        bundles.assert_called_once()


@mock.patch.dict(os.environ, ENV)
class ScaleTests(unittest.TestCase):
    def documents(self):
        first, second, third = make_request(), make_request(), make_request()
        second['task']['name'], third['task']['name'] = 'sbx04', 'sbx05'
        second['workload']['area'] = 'sa'
        third['workload']['schedule'] = {'exempt_until': '2999-01-01'}
        third['document_version'] = 3
        return [first, second, third]

    def run_scale(self, payload, documents):
        saved = []
        by_name = {document['task']['name']: document for document in documents}
        with mock.patch.object(p, 'list_applied_requests', return_value=documents), \
                mock.patch.object(p, 'load_applied_request', side_effect=by_name.get), \
                mock.patch.object(p, 'google_session'), \
                mock.patch.object(p, 'apply_running') as apply, \
                mock.patch.object(p, 'save_applied_request', side_effect=saved.append), \
                mock.patch.object(p, 'record_direct_result'):
            return p.run_scale(payload, b'{}'), apply, saved

    def payload(self, **fields):
        return {'schema_version': '2.1', 'request_id': 'REQ-SCALE-TEST-001', 'approval': APPROVAL,
                'action': 'SCALE', 'workload': {'running': False}, **fields}

    def test_schema(self):
        self.assertEqual(errors(self.payload(tasks=['sbx03'])), [])
        self.assertEqual(errors(self.payload(selector={'all': True})), [])
        self.assertTrue(errors(self.payload(tasks=[])))
        self.assertTrue(errors({key: value for key, value in self.payload(tasks=['sbx03']).items() if key != 'workload'}))

    def test_named_tasks(self):
        result, apply, saved = self.run_scale(self.payload(tasks=['sbx03', 'sbx05', 'nope1']), self.documents())
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual({item['task']: item['result'] for item in result['tasks']},
                         {'sbx03': 'OK', 'sbx05': 'OK', 'nope1': 'FAILED'})
        self.assertEqual(apply.call_count, 2)
        self.assertTrue(all(document['workload']['running'] is False for document in saved))
        # The task document moves on, so a stale copy held by the portal is refused.
        self.assertEqual([document.get('document_version') for document in saved], [None, 4])

    def test_stop_all_skips_exempt_tasks(self):
        result, apply, _ = self.run_scale(self.payload(selector={'all': True}), self.documents())
        self.assertEqual(result['status'], 'SUCCEEDED')
        self.assertEqual({item['task']: item['result'] for item in result['tasks']},
                         {'sbx03': 'OK', 'sbx04': 'OK', 'sbx05': 'SKIPPED_EXEMPT'})
        result, _, _ = self.run_scale(self.payload(selector={'all': True, 'exclude_exempt': False}), self.documents())
        self.assertEqual(result['counts'], {'ok': 3, 'failed': 0, 'other': 0})

    def test_area_selector_and_unchanged(self):
        documents = self.documents()
        documents[1]['workload']['running'] = False
        result, apply, _ = self.run_scale(self.payload(selector={'area': 'sa'}), documents)
        self.assertEqual(result['tasks'], [{'task': 'sbx04', 'result': 'UNCHANGED'}])
        apply.assert_not_called()

    def test_one_failure_does_not_stop_the_rest(self):
        documents = self.documents()[:2]
        with mock.patch.object(p, 'list_applied_requests', return_value=documents), \
                mock.patch.object(p, 'google_session'), \
                mock.patch.object(p, 'apply_running', side_effect=[RuntimeError('HTTP 403'), [{}]]), \
                mock.patch.object(p, 'save_applied_request'), mock.patch.object(p, 'record_direct_result'), \
                mock.patch.object(p.app.logger, 'exception'):
            result = p.run_scale(self.payload(selector={'all': True}), b'{}')
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(result['counts'], {'ok': 1, 'failed': 1, 'other': 0})

    def test_tasks_and_selector_are_exclusive(self):
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.run_scale(self.payload(tasks=['sbx03'], selector={'all': True}), self.documents())
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.run_scale(self.payload(), self.documents())

    def test_start_does_not_skip_exempt_tasks(self):
        documents = self.documents()
        for document in documents:
            document['workload']['running'] = False
        payload = self.payload(selector={'all': True})
        payload['workload']['running'] = True
        result, _, _ = self.run_scale(payload, documents)
        self.assertEqual(result['counts']['ok'], 3)


@mock.patch.dict(os.environ, IMAGE_ENV)
class ImageBuildTests(unittest.TestCase):
    def payload(self, **image):
        return {'schema_version': '2.1', 'request_id': 'REQ-IMG-TEST-001', 'approval': APPROVAL, 'action': 'BUILD_IMAGE',
                'image': {'name': 'jupyter-ml', 'tag': 'v1', 'base': f'{REGISTRY}/golden@{DIGEST}',
                          'pip': ['tensorflow==2.16.1'], 'apt': ['openjdk-17-jre-headless'], **image}}

    def test_schema(self):
        self.assertEqual(errors(self.payload()), [])
        self.assertTrue(errors(self.payload(base=f'{REGISTRY}/golden:latest')))
        self.assertTrue(errors(self.payload(apt=['curl; id'])))
        self.assertTrue(errors(self.payload(pip=['x && y'])))

    def test_target_and_files(self):
        payload = self.payload(index_url='https://pypi.internal/simple')
        self.assertEqual(p.image_build_target(payload), f'{REGISTRY}/sbx-user-jupyter-ml:v1')
        files = p.image_build_files(payload)
        self.assertEqual(files['requirements.txt'], 'tensorflow==2.16.1\n')
        self.assertEqual(files['apt.txt'], 'openjdk-17-jre-headless\n')
        self.assertIn('FROM ${BASE}', files['Dockerfile'])
        self.assertIn('ARG PIP_INDEX_URL', files['Dockerfile'])
        self.assertTrue(files['Dockerfile'].rstrip().endswith('USER ${BASE_USER}'))
        self.assertNotIn('ARG PIP_INDEX_URL', p.image_build_files(self.payload())['Dockerfile'])
        self.assertNotIn('packages.cloud.google.com', files['Dockerfile'])

    def test_google_cloud_cli_adds_googles_apt_repository(self):
        payload = self.payload(apt=['google-cloud-cli', 'google-cloud-cli-gke-gcloud-auth-plugin', 'kubectl'])
        self.assertEqual(errors(payload), [])
        dockerfile = p.image_build_files(payload)['Dockerfile']
        lines = dockerfile.splitlines()
        repo = next(i for i, line in enumerate(lines) if 'packages.cloud.google.com/apt cloud-sdk main' in line)
        install = next(i for i, line in enumerate(lines) if 'xargs -a /tmp/sandbox-build/apt.txt' in line)
        self.assertLess(repo, install)
        self.assertIn('signed-by=/usr/share/keyrings/cloud.google.gpg', dockerfile)
        # 2026-12-02: base already had the repo -> gpg asked to overwrite via /dev/tty (exit 2)
        self.assertIn('gpg --batch --yes --dearmor', dockerfile)
        self.assertIn('if grep -rqs packages.cloud.google.com /etc/apt/sources.list', dockerfile)

    def test_sudoers_step(self):
        # VM startup script gave every member `sudo R` at boot (migration F1).
        line = 'ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R'
        payload = self.payload(sudoers=[line, '%jupyterhub ALL=(ALL) NOPASSWD: /usr/bin/apt-get'])
        self.assertEqual(errors(payload), [])
        files = p.image_build_files(payload)
        self.assertEqual(files['sudoers'].splitlines()[0], line)
        dockerfile = files['Dockerfile']
        self.assertIn('install -m 0440 -o root -g root /tmp/sandbox-build/sudoers /etc/sudoers.d/sandbox', dockerfile)
        self.assertIn('visudo -c', dockerfile)
        self.assertLess(dockerfile.index('sudoers.d/sandbox'), dockerfile.index('USER ${BASE_USER}'))
        self.assertNotIn('sudoers.d', p.image_build_files(self.payload())['Dockerfile'])
        for bad in ('Defaults env_keep += "PYTHONPATH"', '#includedir /tmp', 'ALL ALL=(ALL) NOPASSWD: /bin/sh -c "id"',
                    'User_Alias ADMINS = kim', 'ALL ALL=(ALL) ALL\n#includedir /tmp'):
            self.assertTrue(errors(self.payload(sudoers=[bad])), bad)
        only = self.payload(sudoers=[line])
        del only['image']['pip'], only['image']['apt']
        self.assertEqual(errors(only), [])

    def test_vm_presets(self):
        payload = self.payload(presets=['gcc11', 'gcloud-sdk', 'python-build'])
        self.assertEqual(errors(payload), [])
        files = p.image_build_files(payload)
        dockerfile = files['Dockerfile']
        for name in ('gcloud-sdk', 'gcc11', 'python-build'):
            self.assertEqual(files[f'preset-{name}.sh'], (REQUEST_DIR / f'image-presets/{name}.sh').read_text())
        # Keys are repaired before apt runs; compilers come after the distribution packages.
        order = [dockerfile.index(text) for text in ('preset-gcloud-sdk.sh\n', 'apt.txt apt-get install',
                                                      'RUN bash /tmp/sandbox-build/preset-gcc11.sh',
                                                      'RUN bash /tmp/sandbox-build/preset-python-build.sh',
                                                      'requirements.txt ]; then python3')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('preset-', p.image_build_files(self.payload())['Dockerfile'])
        self.assertTrue(errors(self.payload(presets=['rm-rf'])))
        enum = json.loads((REQUEST_DIR / 'image-build.schema.json').read_text())['properties']['image']['properties']['presets']['items']['enum']
        self.assertEqual(sorted(enum), sorted(p.IMAGE_PRESETS))
        only = self.payload(presets=['gcc11'])
        del only['image']['pip'], only['image']['apt']
        self.assertEqual(errors(only), [])
        for path in (REQUEST_DIR / 'image-presets').glob('*.sh'):
            subprocess.run(['bash', '-n', str(path)], check=True)
        self.assertIn('COPY image-presets', (REQUEST_DIR / 'Dockerfile').read_text())

    def test_gcloud_preset_survives_a_base_without_gcloud(self):
        # T30: dpkg-query exits 1 when no google-cloud-* package is installed; under
        # set -euo pipefail that ended the build. The lookup must yield "" instead.
        text = (REQUEST_DIR / 'image-presets/gcloud-sdk.sh').read_text()
        lookup = re.search(r'^installed=.*?\)"$', text, re.M | re.S).group(0)
        script = ('set -euo pipefail\ndpkg-query() { echo "no packages found" >&2; return 1; }\n'
                  + lookup + '\necho "reached[$installed]"\n')
        result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'reached[]'))

    def test_build_never_puts_package_text_in_the_script(self):
        payload = self.payload()
        with mock.patch.object(p.cloudbuild_v1, 'Build', side_effect=lambda spec: spec), \
                mock.patch.object(p.cloudbuild_v1, 'CloudBuildClient') as client, \
                mock.patch.object(p.cloudbuild_v1, 'CreateBuildRequest', side_effect=lambda **kw: kw):
            p.start_image_build(payload)
        build = client.return_value.create_build.call_args.kwargs['request']['build']
        script = build['steps'][0]['args'][1]
        self.assertNotIn('tensorflow', script)
        self.assertNotIn('openjdk', script)
        self.assertEqual(build['images'], [f'{REGISTRY}/sbx-user-jupyter-ml:v1'])
        self.assertEqual(build['options']['pool']['name'], ENV['WORKER_POOL'])
        self.assertIn('image-build', build['tags'])
        # Every $ reaches Cloud Build escaped, or it is read as a substitution.
        self.assertNotRegex(script.replace('$$', ''), r'\$')
        self.assertIn('$${BASE_IMAGE}', script)

    def test_rejections(self):
        with self.assertRaisesRegex(ValueError, 'registry is not allowed'):
            p.start_image_build(self.payload(base=f'docker.io/library/python@{DIGEST}'))
        payload = self.payload()
        del payload['image']['pip'], payload['image']['apt']
        with self.assertRaisesRegex(ValueError, 'image.pip, image.apt, image.sudoers or image.presets'):
            p.start_image_build(payload)
        with mock.patch.dict(os.environ, {'IMAGE_BUILD_REPO': ''}):
            with self.assertRaisesRegex(ValueError, 'IMAGE_BUILD_REPO'):
                p.image_build_target(self.payload())

    def test_built_image_reports_the_digest(self):
        target = f'{REGISTRY}/sbx-user-jupyter-ml:v1'
        build = types.SimpleNamespace(results=types.SimpleNamespace(
            images=[types.SimpleNamespace(name=target, digest=DIGEST)]))
        self.assertEqual(p.built_image(build, target), {
            'name': target, 'digest': DIGEST, 'uri': f'{REGISTRY}/sbx-user-jupyter-ml@{DIGEST}'})

    def test_provision_accepts_an_image_build(self):
        payload = self.payload()
        client = p.app.test_client()
        with mock.patch.object(p, 'download_approved_request', return_value=(payload, b'{}')), \
                mock.patch.object(p, 'direct_result', return_value=None), \
                mock.patch.object(p, 'dispatch_image_build', return_value=('operations/9', False)):
            response = client.post('/provision', json={'request_id': payload['request_id']})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json()['image'], f'{REGISTRY}/sbx-user-jupyter-ml:v1')


@mock.patch.dict(os.environ, ENV)
class TaskViewTests(unittest.TestCase):
    def test_task_list_and_document(self):
        documents = [make_request(), pods_request()]
        documents[1]['task']['name'] = 'sbx09'
        client = p.app.test_client()
        with mock.patch.object(p, 'list_applied_requests', return_value=documents):
            body = client.get('/tasks').get_json()
        self.assertEqual([item['task'] for item in body['tasks']], ['sbx03', 'sbx09'])
        self.assertEqual([pod['name'] for pod in body['tasks'][1]['pods']], ['user01-a', 'user01-b'])
        with mock.patch.object(p, 'load_applied_request', return_value=documents[0]):
            body = client.get('/tasks/sbx03').get_json()
        self.assertEqual(body['document']['task']['name'], 'sbx03')
        with mock.patch.object(p, 'load_applied_request', return_value=None):
            self.assertEqual(client.get('/tasks/sbx03').status_code, 404)
        self.assertEqual(client.get('/tasks/Bad_Name').status_code, 400)

    def test_resources_add_up_pod_requests(self):
        pods = {'items': [{
            'metadata': {'name': 'jupyter-abc', 'labels': {}},
            'status': {'phase': 'Running', 'startTime': '2026-11-30T00:00:00Z'},
            'spec': {'nodeName': 'node-1', 'containers': [
                {'resources': {'requests': {'cpu': '4', 'memory': '32Gi'}}},
                {'resources': {'requests': {'cpu': '500m', 'memory': '512Mi'}}}]},
        }]}
        session = mock.Mock()
        session.get.return_value.json.return_value = pods
        with mock.patch.object(p, 'google_session', return_value=session), \
                mock.patch.object(p, 'cluster_host', return_value='https://gke'):
            body = p.task_resources(make_request())
        self.assertEqual(body['pods'][0]['cpu'], 4.5)
        self.assertEqual(body['pods'][0]['memory_gib'], 32.5)
        self.assertEqual(body['requested'], {'cpu': 4.5, 'memory_gib': 32.5})

    def test_exemption(self):
        from datetime import date
        document = make_request()
        self.assertFalse(p.schedule_exempt(document))
        document['workload']['schedule'] = {'exempt_until': '2026-12-15'}
        self.assertTrue(p.schedule_exempt(document, date(2026, 12, 15)))
        self.assertFalse(p.schedule_exempt(document, date(2026, 12, 16)))


if __name__ == '__main__':
    unittest.main()


class ImageRepositoryTests(unittest.TestCase):
    OTHER = 'asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy'

    def test_only_allowed_repositories(self):
        with mock.patch.dict(os.environ, IMAGE_ENV):
            self.assertEqual(p.allowed_image_repository(self.OTHER + '/'), self.OTHER)
            for bad in ('asia-northeast3-docker.pkg.dev/other-project1/repo', 'gcr.io/x/y', '../etc'):
                with self.assertRaises(ValueError):
                    p.allowed_image_repository(bad)

    def test_repository_listing_keeps_docker_and_falls_back(self):
        listing = mock.Mock(status_code=200, json=lambda: {'repositories': [
            {'name': 'projects/gcp-prod-edp-edge-509423/locations/asia-northeast3/repositories/cloud-run-source-deploy',
             'format': 'DOCKER', 'mode': 'STANDARD_REPOSITORY'},
            {'name': 'projects/gcp-prod-edp-edge-509423/locations/asia-northeast3/repositories/ar-sbxtest01-pypi',
             'format': 'PYTHON'}]})
        session = mock.Mock(get=mock.Mock(return_value=listing))
        with mock.patch.dict(os.environ, IMAGE_ENV), mock.patch.object(p, 'google_session', return_value=session):
            repositories, errors = p.list_image_repositories()
        self.assertEqual([item['repository'] for item in repositories], [REGISTRY, self.OTHER])
        self.assertTrue(repositories[0]['build'])
        self.assertEqual(errors, [])
        session.get.return_value = mock.Mock(status_code=403)
        with mock.patch.dict(os.environ, IMAGE_ENV), mock.patch.object(p, 'google_session', return_value=session):
            repositories, errors = p.list_image_repositories()
        self.assertEqual([item['repository'] for item in repositories], [REGISTRY])
        self.assertEqual(errors, ['gcp-prod-edp-edge-509423: HTTP 403'])

    def test_unreadable_repository_says_which_role(self):
        session = mock.Mock(get=mock.Mock(return_value=mock.Mock(status_code=403)))
        with mock.patch.dict(os.environ, IMAGE_ENV), mock.patch.object(p, 'google_session', return_value=session):
            with self.assertRaisesRegex(ValueError, 'artifactregistry.reader'):
                p.list_built_images(self.OTHER)
