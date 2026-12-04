import copy
import importlib.util
import io
import json
import os
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from request_fixtures import ENV, make_request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('provisioner', ROOT / '03.sandbox_deploy/03.1.request/main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
TF = ROOT / '03.sandbox_deploy/03.2.terraform/deployments'


def schema_errors(payload):
    return [e.message for e in p.VALIDATOR.iter_errors(payload)]


@mock.patch.dict(os.environ, ENV)
class RequestRuleTests(unittest.TestCase):
    def test_new_and_migrated_samples_are_valid(self):
        for request in (make_request(), make_request(migrated=True), make_request(migrated=True, containers=3)):
            self.assertEqual(schema_errors(request), [])
            p.validate_semantics(request)

    def test_three_areas_share_one_host(self):
        for task, area in [('task01', 'general'), ('task11', 'sa'), ('task21', 'com')]:
            request = make_request()
            request['task']['name'] = task
            request['identity']['group_email'] = f'pgrp-gcp-dev-{task}@sonmap.net'
            project = f'gcp-sbx-edp-{task}'
            request['project']['project_id'] = project
            request['identity']['jupyter_gsa']['email'] = f'sa-sbx-{task}-notebook-1-user@{project}.iam.gserviceaccount.com'
            request['workload'].update(area=area, namespace=f'sbx-{area}-{task}')
            request['workload']['containers'][0]['base_path'] = f'/{area}/{task}/'
            self.assertEqual(schema_errors(request), [])
            p.validate_semantics(request)
        request = make_request()
        request['workload'].update(area='common', namespace='sbx-common-sbx03')
        with self.assertRaisesRegex(ValueError, 'workload.area'):
            p.validate_semantics(request)

    def test_stages_follow_what_the_request_manages(self):
        self.assertEqual(p.enabled_stages(make_request()),
                         ['05-group', '10-project', '30-project-iam', '40-data', '50-workload'])
        # A migrated task already has its group, project and data.
        self.assertEqual(p.enabled_stages(make_request(migrated=True)), ['50-workload'])

    def test_image_must_be_digest_pinned(self):
        request = make_request(migrated=True)
        request['workload']['containers'][0]['image'] = request['workload']['containers'][0]['image'].split('@')[0] + ':latest'
        self.assertTrue(schema_errors(request))

    def test_environment_policy(self):
        cases = {
            'workload.area': lambda r: r['workload'].update(area='mvno', namespace='sbx-mvno-rsch'),
            'image registry': lambda r: r['workload']['containers'][0].update(image='asia-northeast3-docker.pkg.dev/gcp-sbx-gke01/x/y@sha256:' + 'ab' * 32),
            'workload.namespace': lambda r: r['workload'].update(namespace='other'),
            'image registry': lambda r: r['workload']['containers'][0].update(image='docker.io/x/y@' + 'sha256:' + 'ab' * 32),
            'approved Jupyter domain': lambda r: r['workload']['containers'][0].update(host='sbx.example.com'),
            'memory_gib per cpu': lambda r: r['workload'].update(cpu=4, memory_gib=64),
            'zone of gke.location': lambda r: r['workload']['storage'].update(zone='us-central1-a'),
            'existing_disk': lambda r: r['workload']['storage'].pop('existing_disk'),
            'task project': lambda r: r['identity']['jupyter_gsa'].update(email='sa-other-user@gcp-sbx-edp-other.iam.gserviceaccount.com'),
            'group_email must be': lambda r: r['identity'].update(group_email='pgrp-gcp-dev-other@sonmap.net'),
        }
        for message, mutate in cases.items():
            request = make_request(migrated=True)
            mutate(request)
            with self.assertRaisesRegex(ValueError, message):
                p.validate_semantics(request)

    def test_containers_in_one_pod_need_distinct_ports_and_routes(self):
        request = make_request(migrated=True, containers=2)
        request['workload']['containers'][1]['hub_port'] = 8081
        with self.assertRaisesRegex(ValueError, 'hub_port must be unique'):
            p.validate_semantics(request)
        request = make_request(migrated=True, containers=2)
        request['workload']['containers'][1]['base_path'] = request['workload']['containers'][0]['base_path']
        with self.assertRaisesRegex(ValueError, 'host \\+ base_path'):
            p.validate_semantics(request)

    def test_update_is_checked_against_applied_state(self):
        applied = make_request(migrated=True)
        with self.assertRaisesRegex(ValueError, 'action=CREATE first'):
            p.validate_against_applied(dict(applied, action='UPDATE'), None)

        # stop, resize up and image swap are ordinary updates
        update = copy.deepcopy(applied)
        update['action'] = 'UPDATE'
        update['workload'].update(running=False, cpu=16, memory_gib=128)
        update['workload']['storage']['size_gb'] = 200
        p.validate_against_applied(update, applied)

        for path, value in [(('workload', 'namespace'), 'sbx-general-other'),
                            (('workload', 'storage', 'existing_disk'), 'disk-other'),
                            (('workload', 'storage', 'zone'), 'asia-northeast3-b'),
                            (('project', 'project_id'), 'gcp-sbx-edp-other')]:
            changed = copy.deepcopy(update)
            target = changed
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.assertRaisesRegex(ValueError, 'cannot change'):
                p.validate_against_applied(changed, applied)

        shrink = copy.deepcopy(update)
        shrink['workload']['storage']['size_gb'] = 50
        with self.assertRaisesRegex(ValueError, 'cannot shrink'):
            p.validate_against_applied(shrink, applied)


@mock.patch.dict(os.environ, ENV)
class BundleAndBuildTests(unittest.TestCase):
    def assemble(self, request):
        written = {}
        bucket = mock.Mock()
        bucket.name = ENV['BUNDLE_BUCKET']
        bucket.blob.side_effect = lambda name: name

        def download(source, destination):
            shutil.copytree(TF, destination / 'deployments')
            return destination
        with mock.patch.object(p.storage, 'Client') as client, \
                mock.patch.object(p, 'download_source_archive', side_effect=download) as fetched, \
                mock.patch.object(p, 'upload_immutable', side_effect=lambda name, data, ctype: written.setdefault(name, data)):
            client.return_value.bucket.return_value = bucket
            prefix, manifest = p.assemble_bundles(request, b'{}')
        return written, manifest, fetched

    def test_new_task_bundles_five_stages(self):
        written, manifest, _ = self.assemble(make_request())
        self.assertEqual(set(manifest['bundles']), {'05-group', '10-project', '30-project-iam', '40-data', '50-workload'})
        workload_zip = next(v for k, v in written.items() if k.endswith('/workload.zip'))
        with zipfile.ZipFile(io.BytesIO(workload_zip)) as archive:
            names = archive.namelist()
            self.assertIn('templates/jupyterhub_config.py.tftpl', names)
            variables = json.loads(archive.read('terraform.auto.tfvars.json'))
            self.assertEqual(variables['namespace'], 'sbx-general-sbx03')
        data_zip = next(v for k, v in written.items() if k.endswith('/data.zip'))
        with zipfile.ZipFile(io.BytesIO(data_zip)) as archive:
            variables = json.loads(archive.read('terraform.auto.tfvars.json'))
            self.assertTrue(variables['create_jupyter_gsa'])
            self.assertEqual(variables['jupyter_gsa_email'],
                             'sa-sbx-sbx03-notebook-1-user@gcp-sbx-edp-sbx03.iam.gserviceaccount.com')
            # The Workload Identity binding moved to 50-workload, next to the KSA.
            self.assertNotIn('workloadIdentityUser', archive.read('main.tf').decode())

    def test_migrated_task_bundles_only_the_workload(self):
        written, manifest, _ = self.assemble(make_request(migrated=True))
        self.assertEqual(set(manifest['bundles']), {'50-workload'})
        self.assertTrue(any(k.endswith('/approved-request.json') for k in written))

    def build_spec(self, request):
        with mock.patch.object(p.cloudbuild_v1, 'CloudBuildClient'), \
                mock.patch.object(p.cloudbuild_v1, 'Build', side_effect=lambda spec: spec), \
                mock.patch.object(p.cloudbuild_v1, 'CreateBuildRequest', side_effect=lambda **kw: kw) as create:
            p.start_build(request, 'gs://r/approved/x/request.json', 'gs://b/requests/x/git-test123')
        return create.call_args.kwargs['build']

    def test_every_stage_is_an_infrastructure_manager_deployment(self):
        spec = self.build_spec(make_request())
        self.assertEqual([step['id'] for step in spec['steps']], ['deploy'])   # one step = one image pull
        script = spec['steps'][0]['args'][-1]
        self.assertEqual(script.count('gcloud infra-manager deployments apply'), 5)
        for suffix in ['group', 'project', 'project-iam', 'data', 'workload']:
            self.assertIn(f'/deployments/sbxtest01-sbx03-', script)
            self.assertIn(f'-{suffix}\" ', script)
        self.assertIn('--worker-pool=', script)
        self.assertIn('--tf-version-constraint=', script)
        # Order: workload last.
        self.assertGreater(script.index('-workload'), script.index('-data'))

    def test_migrated_task_has_one_deployment(self):
        script = self.build_spec(make_request(migrated=True))['steps'][0]['args'][-1]
        self.assertEqual(script.count('gcloud infra-manager deployments apply'), 1)
        self.assertIn('-workload', script)

    def test_one_step_applies_then_attaches_to_the_alb(self):
        # 2026-12-03: two steps pulled two images (cloud-sdk, runner) on a fresh worker each time.
        step = self.build_spec(make_request())['steps'][0]
        self.assertTrue(step['name'].endswith('sbxtest01-automation-runner:git-test123'))
        self.assertEqual(step['entrypoint'], 'bash')
        script = step['args'][-1]
        self.assertTrue(script.startswith('set -euo pipefail'))               # a failed apply stops before the ALB part
        last = 'python3 /opt/sandbox/reconcile_postdeploy.py gs://b/requests/x/git-test123/approved-request.json'
        self.assertTrue(script.rstrip().endswith(last))
        self.assertGreater(script.index(last), script.rindex('gcloud infra-manager deployments apply'))
        self.assertIn('KUBECONFIG=/workspace/kubeconfig', step['env'])
        self.assertNotIn('ROUTES_UNCHANGED=true', step['env'])

    def test_two_steps_remain_available(self):
        with mock.patch.dict(os.environ, {'DEPLOY_SINGLE_STEP': 'false'}):
            spec = self.build_spec(make_request())
        self.assertEqual([step['id'] for step in spec['steps']], ['terraform', 'alb'])
        self.assertEqual(spec['steps'][1]['args'], ['/opt/sandbox/reconcile_postdeploy.py',
                                                    'gs://b/requests/x/git-test123/approved-request.json'])
        self.assertEqual(spec['steps'][1]['entrypoint'], 'python3')
        self.assertTrue(spec['steps'][1]['name'].endswith('sbxtest01-automation-runner:git-test123'))


    def test_task_repository_runs_after_the_alb_and_never_fails_the_build(self):
        request = make_request()
        self.assertNotIn('repo_provisioner', self.build_spec(request)['steps'][0]['args'][-1])
        request['repository'] = {'create': True}
        with mock.patch.dict(os.environ, {'GIT_PROVIDER': 'github', 'GIT_OWNER': 'sonmap',
                                          'GIT_TEMPLATE_REPO': 'sonmap/sbx-template'}):
            step = self.build_spec(request)['steps'][0]
            script = step['args'][-1]
            line = 'python3 /opt/sandbox/repo_provisioner.py gs://b/requests/x/git-test123/approved-request.json'
            self.assertGreater(script.index(line), script.index('reconcile_postdeploy.py'))
            self.assertIn(line + ' || echo', script)
            for item in ('GIT_PROVIDER=github', 'GIT_REPO_NAME=sbx-general-sbx03', 'GIT_SECRET_NAME=sbx-git-sbx03',
                         'GIT_TOKEN_SECRET=sbx-github-token', 'GIT_SSH_PORT=443', 'MEMBER_EMAIL_DOMAINS=sonmap.net'):
                self.assertIn(item, step['env'])
            self.assertFalse(any('token' in item.lower() and 'secret' not in item.lower() for item in step['env']))
            with mock.patch.dict(os.environ, {'DEPLOY_SINGLE_STEP': 'false'}):
                steps = self.build_spec(request)['steps']
            self.assertEqual([item['id'] for item in steps], ['terraform', 'alb', 'repository'])
            self.assertTrue(steps[2]['allow_failure'])

@mock.patch.dict(os.environ, ENV)
class SkipUnchangedStageTests(unittest.TestCase):
    """UPDATE applies only the stages whose bundle changes (2026-12-02: an image
    change ran all five Infrastructure Manager deployments, 10-15 minutes)."""

    def assemble(self, request, applied):
        bucket = mock.Mock()
        bucket.name = ENV['BUNDLE_BUCKET']
        bucket.blob.side_effect = lambda name: name
        calls = []

        def download(source, destination):
            calls.append(source['release_id'])
            shutil.copytree(TF, destination / 'deployments')
            return destination
        with mock.patch.object(p.storage, 'Client') as client, \
                mock.patch.object(p, 'download_source_archive', side_effect=download), \
                mock.patch.object(p, 'upload_immutable'):
            client.return_value.bucket.return_value = bucket
            _, manifest = p.assemble_bundles(request, b'{}', applied=applied)
        return manifest, calls

    @staticmethod
    def update_of(applied, **changes):
        request = copy.deepcopy(applied)
        request.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002')
        for path, value in changes.items():
            target = request
            keys = path.split('.')
            for key in keys[:-1]:
                target = target[int(key)] if key.isdigit() else target[key]
            target[keys[-1]] = value
        return request

    def test_image_change_applies_only_the_workload(self):
        applied = make_request()
        request = self.update_of(applied, **{'workload.containers.0.image': applied['workload']['containers'][0]['image'][:-4] + 'ffff'})
        manifest, calls = self.assemble(request, applied)
        self.assertEqual(list(manifest['bundles']), ['50-workload'])
        self.assertEqual(manifest['skipped_stages'], ['05-group', '10-project', '30-project-iam', '40-data'])
        self.assertEqual(calls, ['git-test123'])   # same release: one download

    def test_member_change_also_applies_the_group(self):
        applied = make_request()
        request = self.update_of(applied, **{'identity.members': ['tester01@sonmap.net']})
        manifest, _ = self.assemble(request, applied)
        self.assertEqual(sorted(manifest['bundles']), ['05-group', '50-workload'])

    def test_new_release_with_the_same_stage_code_still_skips(self):
        applied = make_request()
        request = self.update_of(applied, **{'workload.cpu': 4, 'source.release_id': 'git-new456'})
        manifest, calls = self.assemble(request, applied)
        self.assertEqual(list(manifest['bundles']), ['50-workload'])
        self.assertEqual(sorted(calls), ['git-new456', 'git-test123'])

    def test_comparison_error_means_a_full_apply(self):
        applied = make_request()
        request = self.update_of(applied, **{'workload.cpu': 4})
        with mock.patch.object(p, 'unchanged_stages', side_effect=RuntimeError('boom')):
            manifest, _ = self.assemble(request, applied)
        self.assertEqual(len(manifest['bundles']), 5)
        self.assertEqual(manifest['skipped_stages'], [])

    def test_build_applies_only_the_bundled_stages(self):
        request = self.update_of(make_request(), **{'workload.cpu': 4})
        with mock.patch.object(p, 'bundle_manifest', return_value={'bundles': {'50-workload': {}}}), \
                mock.patch.object(p.cloudbuild_v1, 'CloudBuildClient'), \
                mock.patch.object(p.cloudbuild_v1, 'Build', side_effect=lambda spec: spec), \
                mock.patch.object(p.cloudbuild_v1, 'CreateBuildRequest', side_effect=lambda **kw: kw) as create:
            p.start_build(request, 'gs://r/x', 'gs://b/requests/x/git-test123')
        script = create.call_args.kwargs['build']['steps'][0]['args'][-1]
        self.assertEqual(script.count('gcloud infra-manager deployments apply'), 1)
        self.assertIn('-workload', script)
        self.assertNotIn('sleep 60', script)   # the group wait only follows 05-group

    def test_when_skipping_is_allowed(self):
        applied = dict(make_request(), action='UPDATE')
        update = dict(applied, request_id='REQ-LOCAL-TEST-002')
        with mock.patch.object(p, 'task_busy', return_value=False), \
                mock.patch.object(p, 'task_queued', return_value=False), \
                mock.patch.object(p, 'last_deploy_succeeded', return_value=True):
            self.assertTrue(p.skip_unchanged_allowed(update, applied))
            self.assertFalse(p.skip_unchanged_allowed(dict(update, action='CREATE'), applied))
            self.assertFalse(p.skip_unchanged_allowed(update, None))
            self.assertFalse(p.skip_unchanged_allowed(dict(update, options={'full_apply': True}), applied))
            self.assertFalse(p.skip_unchanged_allowed(update, dict(applied, lifecycle={'status': 'ARCHIVED'})))
            with mock.patch.dict(os.environ, {'SKIP_UNCHANGED_STAGES': 'false'}):
                self.assertFalse(p.skip_unchanged_allowed(update, applied))
        with mock.patch.object(p, 'task_busy', return_value=False), \
                mock.patch.object(p, 'task_queued', return_value=False), \
                mock.patch.object(p, 'last_deploy_succeeded', return_value=False):
            self.assertFalse(p.skip_unchanged_allowed(update, applied))   # last deployment failed
        with mock.patch.object(p, 'task_busy', return_value=True):
            self.assertFalse(p.skip_unchanged_allowed(update, applied))
        with mock.patch.object(p, 'task_busy', return_value=False), \
                mock.patch.object(p, 'task_queued', return_value=False), \
                mock.patch.object(p, 'last_deploy_succeeded', side_effect=RuntimeError('api')):
            self.assertFalse(p.skip_unchanged_allowed(update, applied))

    def test_routes_unchanged_is_passed_to_the_build(self):
        applied = make_request()
        same, _ = self.assemble(self.update_of(applied, **{'workload.cpu': 4}), applied)
        self.assertTrue(same['routes_unchanged'])
        moved = self.update_of(applied)
        moved['workload']['containers'][0]['hub_port'] = 8010
        other, _ = self.assemble(moved, applied)
        self.assertFalse(other['routes_unchanged'])
        request = self.update_of(applied, **{'workload.cpu': 4})
        for manifest, expected in (({'bundles': {'50-workload': {}}, 'routes_unchanged': True}, True),
                                   ({'bundles': {'50-workload': {}}}, False)):
            with mock.patch.object(p, 'bundle_manifest', return_value=manifest), \
                    mock.patch.object(p.cloudbuild_v1, 'CloudBuildClient'), \
                    mock.patch.object(p.cloudbuild_v1, 'Build', side_effect=lambda spec: spec), \
                    mock.patch.object(p.cloudbuild_v1, 'CreateBuildRequest', side_effect=lambda **kw: kw) as create:
                p.start_build(request, 'gs://r/x', 'gs://b/requests/x/git-test123')
            self.assertEqual('ROUTES_UNCHANGED=true' in create.call_args.kwargs['build']['steps'][0]['env'], expected)

    def test_gpu_change_applies_only_the_workload(self):
        applied = make_request()
        attach = self.update_of(applied, **{'workload.gpu': {'type': 'nvidia-l4', 'count': 1}})
        manifest, _ = self.assemble(attach, applied)
        self.assertEqual(list(manifest['bundles']), ['50-workload'])
        self.assertEqual(p.stage_variables(attach)['50-workload']['gpu'], {'type': 'nvidia-l4', 'count': 1})
        self.assertIsNone(p.stage_variables(applied)['50-workload']['gpu'])
        self.assertEqual(p.stage_variables(applied)['50-workload']['compute_class'], 'Balanced')

    def test_full_apply_option_is_valid_in_the_schema(self):
        request = dict(make_request(), action='UPDATE', options={'full_apply': True})
        self.assertEqual(schema_errors(request), [])
        self.assertTrue(schema_errors(dict(request, options={'full_apply': 'yes'})))


@mock.patch.dict(os.environ, ENV)
class PodGpuTests(unittest.TestCase):
    """workload.gpu of a GKE task: models of the region, counts, the disk's zone."""

    @staticmethod
    def with_gpu(model, count=1, zone='asia-northeast3-a'):
        request = make_request()
        request['workload']['gpu'] = {'type': model, 'count': count}
        request['workload']['storage']['zone'] = zone
        return request

    def test_l4_in_its_zone_is_accepted(self):
        request = self.with_gpu('nvidia-l4', 2)
        self.assertEqual(schema_errors(request), [])
        p.validate_semantics(request)

    def test_count_must_be_one_the_model_supports(self):
        with self.assertRaisesRegex(ValueError, r'count for nvidia-l4 must be one of \[1, 2, 4, 8\]'):
            p.validate_semantics(self.with_gpu('nvidia-l4', 3))
        p.validate_semantics(self.with_gpu('nvidia-tesla-a100', 16, 'asia-northeast3-b'))
        self.assertEqual(schema_errors(self.with_gpu('nvidia-tesla-a100', 16, 'asia-northeast3-b')), [])

    def test_disk_zone_must_offer_the_model(self):
        with self.assertRaisesRegex(ValueError, 'nvidia-tesla-a100 is offered in .*asia-northeast3-b.* only'):
            p.validate_semantics(self.with_gpu('nvidia-tesla-a100', 1, 'asia-northeast3-a'))
        with self.assertRaisesRegex(ValueError, 'nvidia-tesla-t4 is offered in'):
            p.validate_semantics(self.with_gpu('nvidia-tesla-t4', 1, 'asia-northeast3-a'))

    def test_only_enabled_models(self):
        with self.assertRaisesRegex(ValueError, 'workload.gpu.type must be one of'):
            p.validate_semantics(self.with_gpu('nvidia-h100-80gb', 1, 'asia-northeast3-c'))   # in the catalog, not enabled
        with self.assertRaisesRegex(ValueError, 'workload.gpu.type must be one of'):
            p.validate_semantics(self.with_gpu('nvidia-rtx-pro-6000'))                        # not offered in Seoul
        with mock.patch.dict(os.environ, {'GKE_GPU_TYPES': ''}):
            with self.assertRaisesRegex(ValueError, 'workload.gpu.type must be one of'):
                p.validate_semantics(self.with_gpu('nvidia-l4'))

    def test_attach_replace_and_remove_are_plain_updates(self):
        applied = self.with_gpu('nvidia-l4', 1, 'asia-northeast3-b')
        for gpu in ({'type': 'nvidia-tesla-a100', 'count': 1}, {'type': 'nvidia-l4', 'count': 2}, None):
            update = copy.deepcopy(applied)
            update.update(action='UPDATE', request_id='REQ-LOCAL-TEST-002')
            update['workload'].pop('gpu')
            if gpu:
                update['workload']['gpu'] = gpu
            p.validate_semantics(update)
            p.validate_against_applied(update, applied)
            self.assertFalse(p.only_runtime_changes(update, applied))   # a build (Pod restart), never a direct apply

    def test_summary_carries_disk_zone_and_gpu(self):
        summary = p.task_summary(self.with_gpu('nvidia-l4', 1, 'asia-northeast3-b'))
        self.assertEqual(summary['zones'], ['asia-northeast3-b'])
        self.assertEqual(summary['pods'][0]['zone'], 'asia-northeast3-b')
        self.assertEqual(summary['gpu'], {'type': 'nvidia-l4', 'count': 1})
        self.assertIsNone(p.task_summary(make_request())['gpu'])

    def test_gpu_list_for_the_portal(self):
        body = p.app.test_client().get('/gpus').get_json()
        self.assertEqual(body['region'], 'asia-northeast3')
        by_type = {item['type']: item for item in body['gpus']}
        self.assertEqual(sorted(by_type), ['nvidia-h100-80gb', 'nvidia-l4', 'nvidia-tesla-a100', 'nvidia-tesla-t4'])
        self.assertTrue(by_type['nvidia-l4']['enabled'])
        self.assertFalse(by_type['nvidia-h100-80gb']['enabled'])
        for item in body['gpus']:
            self.assertTrue(all(zone.startswith('asia-northeast3-') for zone in item['zones']))
            self.assertGreater(item['hourly_usd_per_gpu'], 0)
        self.assertIn('price_basis', body)


class ProviderSourceTests(unittest.TestCase):
    def test_workload_stage_uses_public_registry(self):
        # Default: every stage reads registry.terraform.io, where the release locked the versions.
        with mock.patch.dict(os.environ, {"PROVIDER_SOURCE": ""}):
            os.environ.pop("PROVIDER_SOURCE")
            # Explicit: an apply without the flag keeps a deployment's earlier SERVICE_MAINTAINED.
            self.assertEqual({p.provider_source_flag(stage) for stage in p.STAGES},
                             {"--provider-source=PROVIDER_SOURCE_UNSPECIFIED "})
        # The Google mirror is still possible, never for 50-workload (no hashicorp/kubernetes there).
        with mock.patch.dict(os.environ, {"PROVIDER_SOURCE": "service_maintained"}):
            self.assertEqual(p.provider_source_flag("50-workload"), "--provider-source=PROVIDER_SOURCE_UNSPECIFIED ")
            self.assertEqual(p.provider_source_flag("10-project"), "--provider-source=SERVICE_MAINTAINED ")
        with mock.patch.dict(os.environ, {"PROVIDER_SOURCE": "mirror"}), self.assertRaises(ValueError):
            p.provider_source_flag("10-project")


if __name__ == '__main__':
    unittest.main()
