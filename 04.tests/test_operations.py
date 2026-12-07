"""Automation improvements ③–⑩: queue and task lease, preflight, ARCHIVE / DELETE,
RETRY, UPGRADE, ALB check, drift report, completion notice, moved blocks, and the
release checks (① ②). Google APIs are replaced by in-memory fakes."""
import copy
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from request_fixtures import ENV, make_request

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / '03.sandbox_deploy'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


p = load('provisioner_ops', DEPLOY / '03.1.request/main.py')
lifecycle = load('task_lifecycle', DEPLOY / '03.3.gke/task_lifecycle.py')
drift = load('drift_check', DEPLOY / '03.3.gke/drift_check.py')
BUCKET = ENV['BUNDLE_BUCKET']
LATEST = {'release_id': 'git-new', 'archive_uri': f'gs://{BUCKET}/platform-releases/git-new/sandbox-source.zip',
          'generation': 9, 'sha256': 'c' * 64}


# ------------------------------------------------------------------ in-memory GCS with generations
class Store:
    def __init__(self):
        self.objects, self.counter = {}, 100


class Blob:
    def __init__(self, store, name):
        self.store, self.name, self.generation, self.updated = store, name, None, 1
        if name in store.objects:
            self.generation = store.objects[name][1]

    def upload_from_string(self, data, content_type=None, if_generation_match=None):
        current = self.store.objects.get(self.name)
        if if_generation_match is not None:
            if (if_generation_match == 0 and current is not None) or \
                    (if_generation_match != 0 and (current is None or current[1] != if_generation_match)):
                raise p.PreconditionFailed(self.name)
        self.store.counter += 1
        data = data.encode() if isinstance(data, str) else data
        self.store.objects[self.name] = (data, self.store.counter)
        self.generation = self.store.counter

    def download_as_bytes(self):
        if self.name not in self.store.objects:
            raise p.NotFound(self.name)
        return self.store.objects[self.name][0]

    def reload(self):
        if self.name not in self.store.objects:
            raise p.NotFound(self.name)
        self.generation = self.store.objects[self.name][1]

    def exists(self):
        return self.name in self.store.objects

    def delete(self, if_generation_match=None):
        current = self.store.objects.get(self.name)
        if current is None:
            raise p.NotFound(self.name)
        if if_generation_match is not None and current[1] != if_generation_match:
            raise p.PreconditionFailed(self.name)
        del self.store.objects[self.name]


class Bucket:
    def __init__(self, store, name=BUCKET):
        self.store, self.name = store, name

    def blob(self, name, generation=None):
        return Blob(self.store, name)

    def get_blob(self, name):
        return Blob(self.store, name) if name in self.store.objects else None

    def list_blobs(self, prefix='', max_results=None):
        names = sorted(name for name in self.store.objects if name.startswith(prefix))
        return [Blob(self.store, name) for name in names[:max_results]]


def put(store, name, value):
    Blob(store, name).upload_from_string(json.dumps(value).encode())


def read(store, name):
    return json.loads(store.objects[name][0])


class Build:
    def __init__(self, build_id, status='WORKING', tags=()):
        self.id, self.status, self.tags = build_id, status, list(tags)


class Started:
    def __init__(self, build_id):
        self.operation = mock.Mock()
        self.operation.name = f'operations/{build_id}'
        self.metadata = mock.Mock()
        self.metadata.build.id = build_id


class GcsTestCase(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        client = mock.Mock()
        client.bucket.side_effect = lambda name: Bucket(self.store, name)
        patches = [mock.patch.dict(os.environ, {**ENV, 'MAX_PARALLEL_DEPLOYMENTS': '1'}),
                   mock.patch.object(p.storage, 'Client', return_value=client)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)


def task_doc(task='task01', **changes):
    # The fixture's task (sbx03) renamed everywhere: group, project, namespace, paths.
    document = json.loads(json.dumps(make_request()).replace('sbx03', task))
    document['schema_version'] = '2.1'
    document['request_id'] = f'REQ-{task.upper()}-CREATE-001'
    document['document_version'] = 1
    document['source'] = dict(LATEST, release_id='git-old')
    document['gke'] = {'project_id': 'gcp-sbx-gke01', 'cluster_name': 'gke-sbx-main-an3', 'location': 'asia-northeast3'}
    document.update(changes)
    return document


# ------------------------------------------------------------------ ③ queue and task lease
class QueueTests(GcsTestCase):
    def dispatch(self, task, request_id, active=(), **changes):
        payload = dict(task_doc(task), request_id=request_id, **changes)
        prefix = f'requests/{request_id}/git-old'
        put(self.store, f'{prefix}/approved-request.json', payload)
        with mock.patch.object(p, 'active_deploy_builds', return_value=list(active)), \
                mock.patch.object(p, 'start_any_build', side_effect=lambda *args: Started(f'b-{request_id}')):
            return p.dispatch_deploy(payload, '', f'gs://{BUCKET}/{prefix}')

    def test_a_free_task_starts_and_holds_its_lease(self):
        result = self.dispatch('task01', 'REQ-T01-000001')
        self.assertEqual(result['status'], 'ACCEPTED')
        self.assertEqual(read(self.store, 'locks/task-task01.json')['build_id'], 'b-REQ-T01-000001')
        self.assertEqual(read(self.store, 'requests/REQ-T01-000001/git-old/dispatch.json')['status'], 'DISPATCHED')

    def test_parallel_limit_queues_then_drain_starts_in_order(self):
        busy = [Build('other')]
        first = self.dispatch('task01', 'REQ-T01-000001', active=busy)
        second = self.dispatch('task02', 'REQ-T02-000001', active=busy)
        self.assertEqual((first['status'], first['queue_position']), ('WAITING', 1))
        self.assertEqual((second['status'], second['queue_position']), ('WAITING', 2))
        self.assertIn('MAX_PARALLEL_DEPLOYMENTS=1', first['reason'])
        self.assertEqual(read(self.store, 'requests/REQ-T01-000001/git-old/dispatch.json')['status'], 'WAITING')
        # Capacity frees up: only the oldest starts (limit 1), the next waits.
        with mock.patch.object(p, 'active_deploy_builds', side_effect=[[], [Build('b-REQ-T01-000001')]]), \
                mock.patch.object(p, 'start_any_build', side_effect=lambda *args: Started('b-REQ-T01-000001')):
            started = p.drain_queue()
        self.assertEqual([item['request_id'] for item in started], ['REQ-T01-000001'])
        self.assertEqual(read(self.store, 'requests/REQ-T01-000001/git-old/dispatch.json')['status'], 'DISPATCHED')
        self.assertEqual([blob.name.split('-', 1)[1] for blob in p.queue_blobs()], ['REQ-T02-000001.json'])

    def test_one_task_never_deploys_twice_at_once(self):
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0'}):
            self.dispatch('task01', 'REQ-T01-000001')
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                second = self.dispatch('task01', 'REQ-T01-000002')
                other = self.dispatch('task02', 'REQ-T02-000001')
            self.assertEqual(second['status'], 'WAITING')
            self.assertIn('deployment in progress', second['reason'])
            # The queue keeps order: task02 waits behind task01's request.
            self.assertEqual(other['status'], 'WAITING')
            # The first build ends: the lease is taken over by the waiting request.
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'SUCCESS')), \
                    mock.patch.object(p, 'start_any_build', side_effect=lambda payload, *args: Started(f"b-{payload['request_id']}")):
                started = p.drain_queue()
            self.assertEqual([item['request_id'] for item in started], ['REQ-T01-000002', 'REQ-T02-000001'])
            self.assertEqual(read(self.store, 'locks/task-task01.json')['request_id'], 'REQ-T01-000002')

    def test_repeated_dispatch_is_a_duplicate(self):
        self.dispatch('task01', 'REQ-T01-000001', active=[Build('x')])
        again = self.dispatch('task01', 'REQ-T01-000001', active=[Build('x')])
        self.assertEqual((again['status'], again['duplicate']), ('WAITING', True))
        self.assertEqual(len(p.queue_blobs()), 1)

    def test_status_of_a_waiting_request(self):
        self.dispatch('task01', 'REQ-T01-000001', active=[Build('x')])
        body, code = p.request_status('REQ-T01-000001')
        self.assertEqual((code, body['status'], body['queue_position'], body['task']), (200, 'WAITING', 1, 'task01'))

    def test_a_queued_request_that_cannot_start_is_failed(self):
        self.dispatch('task01', 'REQ-T01-000001', active=[Build('x')])
        with mock.patch.object(p, 'active_deploy_builds', return_value=[]), \
                mock.patch.object(p, 'start_any_build', side_effect=RuntimeError('quota')):
            p.drain_queue()
        body, _ = p.request_status('REQ-T01-000001')
        self.assertEqual((body['status'], body['error']['step']), ('FAILED', 'dispatch'))
        self.assertNotIn('locks/task-task01.json', self.store.objects)

    def test_queued_updates_of_a_task_become_one(self):
        # task01 is deploying; three quick changes arrive, then one of task02.
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0'}):
            self.dispatch('task01', 'REQ-T01-000001')
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                first = self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=2)
                place = p.queue_blobs()[0].name.split('-', 1)[0]
                second = self.dispatch('task01', 'REQ-T01-000003', action='UPDATE', document_version=3)
                third = self.dispatch('task01', 'REQ-T01-000004', action='UPDATE', document_version=4)
            self.assertEqual(first['status'], 'WAITING')
            self.assertEqual(second['supersedes'], ['REQ-T01-000002'])
            self.assertEqual(third['supersedes'], ['REQ-T01-000003'])
            # The newest change keeps the queue place of the first one.
            self.assertEqual([blob.name for blob in p.queue_blobs()], [f'{place}-REQ-T01-000004.json'])
            self.assertEqual(third['queue_position'], 1)
            body, _ = p.request_status('REQ-T01-000002')
            self.assertEqual((body['status'], body['superseded_by']), ('SUPERSEDED', 'REQ-T01-000003'))
            body, _ = p.request_status('REQ-T01-000004')
            self.assertEqual((body['status'], body['supersedes']), ('WAITING', ['REQ-T01-000003']))
            again = self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=2)
            self.assertEqual((again['status'], again['duplicate']), ('SUPERSEDED', True))
            # The first build ends: only the newest change runs.
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'SUCCESS')), \
                    mock.patch.object(p, 'start_any_build', side_effect=lambda payload, *args: Started(f"b-{payload['request_id']}")):
                started = p.drain_queue()
            self.assertEqual([item['request_id'] for item in started], ['REQ-T01-000004'])

    def test_same_version_is_replaced_stale_and_other_actions_are_not(self):
        # Portal changes start from the applied document: two quick ones are both v2.
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0'}):
            self.dispatch('task01', 'REQ-T01-000001')
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=2)
                same = self.dispatch('task01', 'REQ-T01-000003', action='UPDATE', document_version=2)
                stale = self.dispatch('task01', 'REQ-T01-000004', action='UPDATE', document_version=1)
                archive = self.dispatch('task01', 'REQ-T01-000005', action='ARCHIVE', document_version=9)
            self.assertEqual(same['supersedes'], ['REQ-T01-000002'])
            self.assertNotIn('supersedes', stale)
            self.assertNotIn('supersedes', archive)
            self.assertEqual([blob.name.split('-', 1)[1] for blob in p.queue_blobs()],
                             ['REQ-T01-000003.json', 'REQ-T01-000004.json', 'REQ-T01-000005.json'])

    def test_a_queued_start_is_applied_directly_once_the_task_is_free(self):
        # T30: "시작" pressed while a size change of the same task deploys. It waits,
        # and when that deployment ends it scales at once instead of running a build.
        stopped = task_doc('task01', action='UPDATE', document_version=3)
        stopped['workload']['running'] = False
        put(self.store, 'tasks/task01/applied-request.json', stopped)
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0'}):
            self.dispatch('task01', 'REQ-T01-000001')
            start = copy.deepcopy(stopped)
            start['workload']['running'] = True
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                waiting = self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=4,
                                        workload=start['workload'])
            self.assertEqual(waiting['status'], 'WAITING')
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'SUCCESS')), \
                    mock.patch.object(p, 'google_session'), \
                    mock.patch.object(p, 'apply_running', return_value=[{'deployment': 'jupyter', 'replicas': 1}]) as scaled, \
                    mock.patch.object(p, 'start_any_build') as build:
                started = p.drain_queue()
            build.assert_not_called()
            scaled.assert_called_once()
            self.assertEqual(started, [{'request_id': 'REQ-T01-000002', 'task': 'task01', 'mode': 'direct'}])
            self.assertTrue(read(self.store, 'tasks/task01/applied-request.json')['workload']['running'])
            body, code = p.request_status('REQ-T01-000002')
            self.assertEqual((code, body['status'], body['mode']), (200, 'SUCCEEDED', 'direct'))
            self.assertNotIn('locks/task-task01.json', self.store.objects)
            self.assertEqual(p.queue_blobs(), [])

    def test_a_queued_size_change_still_builds(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc('task01', action='UPDATE', document_version=3))
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0'}):
            self.dispatch('task01', 'REQ-T01-000001')
            bigger = task_doc('task01')['workload']
            bigger['memory_gib'] = bigger.get('memory_gib', 8) * 2
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=4, workload=bigger)
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'SUCCESS')), \
                    mock.patch.object(p, 'apply_running') as scaled, \
                    mock.patch.object(p, 'start_any_build', side_effect=lambda payload, *args: Started(f"b-{payload['request_id']}")):
                started = p.drain_queue()
            scaled.assert_not_called()
            self.assertEqual([item.get('operation', '').split('/')[-1] for item in started], ['b-REQ-T01-000002'])

    def test_coalescing_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {'MAX_PARALLEL_DEPLOYMENTS': '0', 'COALESCE_QUEUED_UPDATES': 'false'}):
            self.dispatch('task01', 'REQ-T01-000001')
            with mock.patch.object(p, 'find_build', return_value=Build('b-REQ-T01-000001', 'WORKING')):
                self.dispatch('task01', 'REQ-T01-000002', action='UPDATE', document_version=2)
                second = self.dispatch('task01', 'REQ-T01-000003', action='UPDATE', document_version=3)
            self.assertNotIn('supersedes', second)
            self.assertEqual(len(p.queue_blobs()), 2)

    def test_deploy_builds_are_tagged_for_the_limit(self):
        self.assertEqual(p.deploy_tags('task01', 'REQ-ABC-000001'), ['task-task01', 'sandbox-deploy', 'req-abc-000001'])


# ------------------------------------------------------------------ ⑥ preflight
class Response:
    def __init__(self, status_code=200, body=None):
        self.status_code, self.body = status_code, body or {}

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class FakeSession:
    def __init__(self, routes):
        self.routes = routes

    def reply(self, url):
        for key, response in self.routes.items():
            if key in url:
                return response
        return Response(404)

    def get(self, url, **kwargs):
        return self.reply(url)

    def head(self, url, **kwargs):
        return self.reply(url)

    def post(self, url, **kwargs):
        return self.reply(url + (('#' + kwargs['json'].get('group', '')) if kwargs.get('json') else ''))


@mock.patch.dict(os.environ, {**ENV, 'GKE_NODE_SERVICE_ACCOUNT': 'node@developer.gserviceaccount.com'})
class PreflightTests(unittest.TestCase):
    def run_preflight(self, payload, routes, applied=None):
        with mock.patch.object(p, 'google_session', return_value=FakeSession(routes)):
            return p.preflight(payload, applied)

    def test_definite_problems_reject_the_request(self):
        payload = make_request(migrated=True)
        payload['workload']['storage']['existing_disk'] = 'disk-20261201-123837'
        routes = {'/disks/disk-20261201-123837': Response(200, {'status': 'READY', 'users': ['zones/a/instances/vm-old']}),
                  '/manifests/': Response(404)}
        with self.assertRaisesRegex(ValueError, 'attached to vm-old.*|.*was not found'):
            self.run_preflight(payload, routes)

    def test_an_existing_project_id_blocks_create_project(self):
        payload = make_request()
        payload['project']['create_project'] = True
        routes = {'cloudresourcemanager.googleapis.com/v3/projects/': Response(200, {}),
                  '/manifests/': Response(200)}
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.run_preflight(payload, routes)

    def test_permission_gaps_are_warnings(self):
        payload = make_request()
        routes = {'cloudresourcemanager.googleapis.com/v3/projects/': Response(403),
                  'groups:lookup': Response(403), '/manifests/': Response(403)}
        warnings = self.run_preflight(payload, routes)
        self.assertTrue(any('artifactregistry.reader' in item for item in warnings), warnings)

    def test_node_pull_permission_is_checked(self):
        payload = make_request()
        routes = {'groups:lookup': Response(404), '/manifests/': Response(200),
                  ':getIamPolicy': Response(200, {'bindings': [{'role': 'roles/artifactregistry.reader',
                                                                'members': ['serviceAccount:someone@x']}]})}
        warnings = self.run_preflight(payload, routes)
        self.assertTrue(any('GKE nodes' in item for item in warnings), warnings)
        routes[':getIamPolicy'] = Response(200, {'bindings': [{'role': 'roles/artifactregistry.reader',
                                                               'members': ['serviceAccount:node@developer.gserviceaccount.com']}]})
        self.assertFalse(any('GKE nodes' in item for item in self.run_preflight(payload, routes)))

    def test_update_checks_only_what_it_adds(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update['action'] = 'UPDATE'
        session = mock.Mock(wraps=FakeSession({}))
        with mock.patch.object(p, 'google_session', return_value=session):
            self.assertEqual(p.preflight(update, applied), [])
        session.head.assert_not_called()
        session.get.assert_not_called()

    def test_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {'PREFLIGHT_CHECKS': 'false'}), \
                mock.patch.object(p, 'google_session') as session:
            self.assertEqual(p.preflight(make_request(), None), [])
        session.assert_not_called()


# ------------------------------------------------------------------ ④ ⑤ ⑦ operations
SCHEMA = Draft202012Validator(json.loads((DEPLOY / '03.1.request/task-operation.schema.json').read_text()),
                              format_checker=FormatChecker())


class OperationSchemaTests(unittest.TestCase):
    def test_examples_are_valid(self):
        for name in ('v21-archive-task01', 'v21-delete-task01', 'v21-retry', 'v21-upgrade-all', 'v21-upgrade-tasks'):
            document = json.loads((DEPLOY / f'03.1.request/examples/{name}.json').read_text())
            self.assertEqual([error.message for error in SCHEMA.iter_errors(document)], [], name)
            self.assertIs(p.VALIDATORS[document['action']], p.TASK_OPERATION_VALIDATOR)

    def test_required_fields_per_action(self):
        base = json.loads((DEPLOY / '03.1.request/examples/v21-archive-task01.json').read_text())
        for action, missing in (('ARCHIVE', 'task'), ('RETRY', 'retry_of')):
            document = dict(base, action=action)
            document.pop(missing, None)
            document.pop('task', None) if action == 'ARCHIVE' else None
            self.assertTrue(list(SCHEMA.iter_errors(document)), action)
        upgrade = dict(base, action='UPGRADE')
        upgrade.pop('task')
        self.assertTrue(list(SCHEMA.iter_errors(upgrade)))
        self.assertFalse(list(SCHEMA.iter_errors(dict(upgrade, tasks=['task01']))))

    def test_task_document_still_accepts_2_1_without_lifecycle(self):
        schema = json.loads((DEPLOY / '03.1.request/sandbox-request.schema.json').read_text())
        self.assertNotIn('lifecycle', schema['required'])
        self.assertEqual(schema['properties']['lifecycle']['properties']['status']['enum'], ['ACTIVE', 'ARCHIVED', 'DELETED'])


class LifecycleTests(GcsTestCase):
    def operation(self, action='ARCHIVE'):
        return json.loads((DEPLOY / f'03.1.request/examples/v21-{action.lower()}-task01.json').read_text())

    def test_archive_is_queued_with_the_task_document(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc())
        payload = self.operation()
        with mock.patch.object(p, 'dispatch_deploy', return_value={'status': 'ACCEPTED', 'operation': 'o'}) as dispatch:
            result = p.run_lifecycle(payload, json.dumps(payload).encode())
        self.assertEqual((result['status'], result['task'], result['action']), ('ACCEPTED', 'task01', 'ARCHIVE'))
        prefix = dispatch.call_args.args[2]
        self.assertEqual(prefix, f'gs://{BUCKET}/requests/REQ-ARCHIVE-TASK01-001/lifecycle')
        self.assertIn('requests/REQ-ARCHIVE-TASK01-001/lifecycle/task-document.json', self.store.objects)

    def test_a_repeated_archive_call_is_a_duplicate(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc(lifecycle={'status': 'ARCHIVED'}))
        put(self.store, 'requests/REQ-ARCHIVE-TASK01-001/lifecycle/dispatch.json',
            {'status': 'DISPATCHED', 'operation': 'operations/1'})
        result = p.run_lifecycle(self.operation(), b'{}')
        self.assertEqual((result['status'], result['duplicate']), ('ACCEPTED', True))

    def test_states_that_cannot_be_archived(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc(lifecycle={'status': 'ARCHIVED'}))
        with self.assertRaisesRegex(ValueError, 'already ARCHIVED'):
            p.run_lifecycle(self.operation(), b'{}')
        # DELETE of an archived task is allowed; nothing of a deleted one is.
        with mock.patch.object(p, 'dispatch_deploy', return_value={'status': 'ACCEPTED'}):
            p.run_lifecycle(self.operation('DELETE'), b'{}')
        put(self.store, 'tasks/task01/applied-request.json', task_doc(lifecycle={'status': 'DELETED'}))
        with self.assertRaisesRegex(ValueError, 'already DELETED'):
            p.run_lifecycle(self.operation('DELETE'), b'{}')

    def test_lifecycle_build_runs_the_runner_script(self):
        document = task_doc()
        prefix = 'requests/REQ-ARCHIVE-TASK01-001/lifecycle'
        put(self.store, f'{prefix}/task-document.json', document)
        with mock.patch.object(p, 'cloudbuild_client'), mock.patch.object(p, 'cloudbuild_v1') as api, \
                mock.patch.dict(os.environ, {'PLATFORM_RELEASE_ID': 'git-new'}):
            p.start_lifecycle_build(self.operation(), f'gs://{BUCKET}/{prefix}')
        build = api.Build.call_args.args[0]
        step = build['steps'][0]
        self.assertEqual(step['args'][:2], ['/opt/sandbox/task_lifecycle.py', 'archive'])
        self.assertTrue(step['name'].endswith('sbxtest01-automation-runner:git-new'))
        self.assertIn('sandbox-deploy', build['tags'])
        self.assertTrue(any(item.startswith('LAST_DEPLOYMENT=projects/gcp-sbx-gke01/locations/asia-northeast3/deployments/sbxtest01-task01-')
                            and item.endswith('-workload') for item in step['env']))

    def test_archived_tasks_are_skipped_by_scale_and_restored_by_a_build(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc(lifecycle={'status': 'ARCHIVED'}))
        scale = {'request_id': 'REQ-SCALE-000001', 'selector': {'all': True}, 'workload': {'running': True}}
        with mock.patch.object(p, 'record_direct_result'):
            result = p.run_scale(scale, b'{}')
        self.assertEqual(result['tasks'], [{'task': 'task01', 'result': 'SKIPPED_ARCHIVED'}])
        applied = task_doc(lifecycle={'status': 'ARCHIVED'})
        update = dict(copy.deepcopy(applied), action='UPDATE', request_id='REQ-RESTORE-000001', document_version=2)
        update.pop('lifecycle')
        update['workload']['running'] = True
        with mock.patch.object(p, 'preflight', return_value=[]), \
                mock.patch.object(p, 'apply_runtime_update') as direct, \
                mock.patch.object(p, 'assemble_bundles', return_value=('gs://b/p', {'bundles': {}})), \
                mock.patch.object(p, 'dispatch_deploy', return_value={'status': 'ACCEPTED'}):
            result = p.deploy_document(update, b'{}', '', applied)
        direct.assert_not_called()
        self.assertEqual(result['status'], 'ACCEPTED')

    def test_a_deleted_task_cannot_be_updated(self):
        applied = task_doc(lifecycle={'status': 'DELETED'})
        update = dict(copy.deepcopy(applied), action='UPDATE', document_version=2)
        with self.assertRaisesRegex(ValueError, 'was deleted'):
            p.deploy_document(update, b'{}', '', applied)


class RetryUpgradeTests(GcsTestCase):
    approval = {'status': 'APPROVED', 'approval_id': 'retry', 'approved_at': '2026-12-01T00:00:00Z'}

    def test_retry_runs_the_failed_document_again(self):
        original = task_doc(action='CREATE')
        put(self.store, 'requests/REQ-TASK01-CREATE-001/git-old/approved-request.json', original)
        put(self.store, 'requests/REQ-TASK01-CREATE-001/git-old/dispatch.json', {'status': 'DISPATCHED', 'build_id': 'b1'})
        retry = {'request_id': 'REQ-RETRY-000001', 'action': 'RETRY', 'retry_of': 'REQ-TASK01-CREATE-001',
                 'approval': self.approval}
        with mock.patch.object(p, 'request_status', return_value=({'status': 'FAILED'}, 200)), \
                mock.patch.object(p, 'deploy_document', return_value={'status': 'ACCEPTED'}) as deploy:
            result = p.run_retry(retry)
        document = deploy.call_args.args[0]
        self.assertEqual((document['request_id'], document['action'], document['approval']['approval_id']),
                         ('REQ-RETRY-000001', 'CREATE', 'retry'))
        self.assertEqual((result['retry_of'], result['status']), ('REQ-TASK01-CREATE-001', 'ACCEPTED'))
        with mock.patch.object(p, 'request_status', return_value=({'status': 'RUNNING'}, 200)), \
                self.assertRaisesRegex(ValueError, 'only a FAILED request'):
            p.run_retry(retry)

    def test_upgrade_makes_one_update_per_task(self):
        put(self.store, 'tasks/task01/applied-request.json', task_doc('task01'))
        put(self.store, 'tasks/task02/applied-request.json', task_doc('task02', source=LATEST))
        put(self.store, 'tasks/task03/applied-request.json', task_doc('task03', lifecycle={'status': 'ARCHIVED'}))
        upgrade = {'request_id': 'REQ-UPGRADE-000001', 'action': 'UPGRADE', 'selector': {'all': True},
                   'approval': self.approval}
        with mock.patch.object(p, 'platform_release_source', return_value=dict(LATEST)), \
                mock.patch.object(p, 'assemble_bundles', return_value=('gs://b/p', {'bundles': {}})) as bundles, \
                mock.patch.object(p, 'dispatch_deploy', return_value={'status': 'WAITING'}), \
                mock.patch.object(p, 'record_direct_result') as record:
            result = p.run_upgrade(upgrade, b'{}')
        child = bundles.call_args.args[0]
        self.assertEqual((child['request_id'], child['action'], child['source'], child['document_version']),
                         ('REQ-UPGRADE-000001-U001', 'UPDATE', LATEST, 2))
        self.assertEqual({item['task']: item['result'] for item in result['tasks']},
                         {'task01': 'WAITING', 'task02': 'UNCHANGED', 'task03': 'SKIPPED_ARCHIVED'})
        self.assertEqual(record.call_args.args[1], 'upgrade')


# ------------------------------------------------------------------ ⑧ ALB check
@mock.patch.dict(os.environ, ENV)
class AlbCheckTests(unittest.TestCase):
    def test_routes_backends_and_orphans(self):
        running, stopped = task_doc('task01'), task_doc('task02')
        stopped['workload']['running'] = False
        archived = task_doc('task03', lifecycle={'status': 'ARCHIVED'})
        prefix = 'projects/gcp-sbx-gke01/regions/asia-northeast3/backendServices/'
        url_map = {
            'defaultService': prefix + 'bes-default',
            'hostRules': [{'hosts': ['sbx.sonmap.net'], 'pathMatcher': 'h-sbx'}],
            'pathMatchers': [{'name': 'h-sbx', 'defaultService': prefix + 'bes-default', 'pathRules': [
                {'paths': ['/general/task01', '/general/task01/*'], 'service': prefix + 'bes-sbx-task01-jupyter'},
                {'paths': ['/general/old', '/general/old/*'], 'service': prefix + 'bes-sbx-old-jupyter'}]}]}
        backend = {'backends': [{'group': 'zones/a/networkEndpointGroups/neg1'}]}
        session = FakeSession({
            '/urlMaps/': Response(200, url_map),
            'bes-sbx-task01-jupyter/getHealth': Response(200, {'healthStatus': [{'healthState': 'HEALTHY'}]}),
            'backendServices/bes-sbx-task01-jupyter': Response(200, backend),
            'backendServices/bes-sbx-task02-jupyter': Response(200, backend),
        })
        with mock.patch.object(p, 'google_session', return_value=session), \
                mock.patch.object(p, 'list_applied_requests', return_value=[running, stopped, archived]):
            report = p.alb_check()
        results = {item['task']: (item['route'], item['result']) for item in report['items']}
        self.assertEqual(results, {'task01': ('OK', 'OK'), 'task02': ('MISSING', 'MISSING'),
                                   'task03': ('ARCHIVED_OK', 'OK')})
        self.assertEqual([item['backend'] for item in report['orphans']], ['bes-sbx-old-jupyter'])
        self.assertEqual((report['status'], report['problems']), ('PROBLEMS', 2))

    def test_backend_names_match_the_runner(self):
        runner = load('runner_alb', DEPLOY / '03.3.gke/reconcile_postdeploy.py')
        for args in (('task01', 'jupyter'), ('task31', 'lab', 'user01-a'), ('t' * 20, 'c' * 40, 'p' * 20)):
            self.assertEqual(p.backend_name(*args), runner.backend_name(*args))


# ------------------------------------------------------------------ ④ runner: routes out of the URL map
class RemoveRoutesTests(unittest.TestCase):
    def test_path_rules_and_host_matchers_of_the_task_go(self):
        prefix = 'projects/p/regions/r/backendServices/'
        config = {'defaultService': prefix + 'bes-default',
                  'hostRules': [{'hosts': ['sbx.sonmap.net'], 'pathMatcher': 'h-sbx'},
                                {'hosts': ['task01.sonmap.net'], 'pathMatcher': 't-task01'}],
                  'pathMatchers': [
                      {'name': 'h-sbx', 'defaultService': prefix + 'bes-default', 'pathRules': [
                          {'paths': ['/general/task01/*'], 'service': prefix + 'bes-sbx-task01-jupyter'},
                          {'paths': ['/general/task02/*'], 'service': prefix + 'bes-sbx-task02-jupyter'}]},
                      {'name': 't-task01', 'defaultService': prefix + 'bes-sbx-task01-lab'}]}
        self.assertTrue(lifecycle.remove_routes(config, ['bes-sbx-task01-jupyter', 'bes-sbx-task01-lab']))
        self.assertEqual([rule['paths'] for rule in config['pathMatchers'][0]['pathRules']], [['/general/task02/*']])
        self.assertEqual([rule['pathMatcher'] for rule in config['hostRules']], ['h-sbx'])
        self.assertFalse(lifecycle.remove_routes(config, ['bes-sbx-task01-jupyter']))

    def test_snapshot_names_are_valid(self):
        name = lifecycle.snapshot_name('task01', 'user01_A', '20261202-1010')
        self.assertRegex(name, r'^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$')


# ------------------------------------------------------------------ ⑨ drift
class DriftTests(unittest.TestCase):
    def test_update_shows_which_values_change(self):
        before = {'metadata': [{'annotations': {'sandbox/request-id': 'REQ-A'}}],
                  'spec': [{'replicas': '1', 'template': [{'spec': [{'init_container': [
                      {'resources': [{'limits': {'cpu': '4', 'memory': '32Gi'}}]}]}]}]}]}
        after = json.loads(json.dumps(before))
        after['spec'][0]['template'][0]['spec'][0]['init_container'][0]['resources'][0]['limits']['cpu'] = '4000m'
        after['metadata'][0]['annotations']['sandbox/request-id'] = 'REQ-B'
        plan = {'resource_changes': [{'address': 'module.pod["_single"].kubernetes_deployment.jupyter',
                                      'change': {'actions': ['update'], 'before': before, 'after': after,
                                                 'after_unknown': {}, 'after_sensitive': {}}}]}
        diffs = drift.plan_changes(plan)[0]['diffs']
        self.assertEqual([(item['path'], item['before'], item['after']) for item in diffs], [
            ('metadata[0].annotations.sandbox/request-id', 'REQ-A', 'REQ-B'),
            ('spec[0].template[0].spec[0].init_container[0].resources[0].limits.cpu', '4', '4000m')])
        secret = drift.attribute_diffs({'data': {'client_secret': 'a'}}, {'data': {'client_secret': 'b'}})
        self.assertEqual(secret, [{'path': 'data.client_secret', 'before': '(hidden)', 'after': '(hidden)'}])

    def test_only_real_changes_count(self):
        plan = {'resource_changes': [
            {'address': 'a', 'change': {'actions': ['no-op']}},
            {'address': 'b', 'change': {'actions': ['read']}},
            {'address': 'module.pod["_single"].kubernetes_deployment.jupyter', 'previous_address': 'kubernetes_deployment.jupyter[0]',
             'change': {'actions': ['no-op']}},
            {'address': 'c', 'change': {'actions': ['update']}},
            {'address': 'd', 'change': {'actions': ['delete', 'create']}}]}
        self.assertEqual([(item['address'], item['actions']) for item in drift.plan_changes(plan)],
                         [('c', ['update']), ('d', ['delete', 'create'])])


class DriftStartTests(GcsTestCase):
    def test_drift_build_gets_a_manifest_of_last_stages(self):
        documents = [task_doc('task01'), task_doc('task02', lifecycle={'status': 'ARCHIVED'})]
        bundles = {'bundles': {'50-workload': {'uri': f'gs://{BUCKET}/drift/x/task01/workload.zip'}}}
        with mock.patch.object(p, 'list_applied_requests', return_value=documents), \
                mock.patch.object(p, 'active_deploy_builds', return_value=[]), \
                mock.patch.object(p, 'assemble_bundles', return_value=('gs://x', bundles)) as assemble, \
                mock.patch.object(p, 'cloudbuild_client'), mock.patch.object(p, 'cloudbuild_v1') as api:
            result = p.start_drift_check()
        self.assertEqual(result['items'], 1)
        self.assertEqual(assemble.call_args.kwargs['stages'], ['50-workload'])
        self.assertTrue(assemble.call_args.kwargs['prefix'].startswith('drift/drift-'))
        manifest = read(self.store, f"drift/{result['drift_id']}/manifest.json")
        self.assertEqual([(item['task'], item['stage']) for item in manifest['items']], [('task01', 'workload')])
        step = api.Build.call_args.args[0]['steps'][0]
        self.assertEqual(step['args'][0], '/opt/sandbox/drift_check.py')
        with mock.patch.object(p, 'active_deploy_builds', return_value=[Build('busy')]), \
                self.assertRaisesRegex(ValueError, 'run the drift check later'):
            p.start_drift_check()

    def test_drift_report_lookup(self):
        self.assertIsNone(p.drift_report())
        put(self.store, 'drift/latest.json', {'status': 'IN_SYNC'})
        self.assertEqual(p.drift_report()['status'], 'IN_SYNC')


class TickTests(GcsTestCase):
    def test_tick_announces_finished_builds_once(self):
        builds = [Build('b1', 'SUCCESS', ['task-task01', 'sandbox-deploy', 'req-t01-000001']), Build('b2', 'WORKING')]
        with mock.patch.dict(os.environ, {'NOTIFY_TOPIC': 'events'}), \
                mock.patch.object(p, 'deploy_builds', return_value=builds), \
                mock.patch.object(p, '_request_status', return_value=({'request_id': 'REQ-T01-000001', 'status': 'SUCCEEDED'},
                                                                      200, 'requests/REQ-T01-000001/git-old')), \
                mock.patch.object(p, 'publish_event') as publish:
            first, second = p.tick(), p.tick()
        self.assertEqual((first['notified'], second['notified']), (1, 0))
        publish.assert_called_once()


@mock.patch.dict(os.environ, ENV)
class StageStateTests(unittest.TestCase):
    def test_a_failed_init_shows_the_revision_reason_and_other_stages_stay(self):
        payload = task_doc('task02')
        base = 'https://config.googleapis.com/v1/projects/gcp-sbx-gke01/locations/asia-northeast3/deployments/'
        revision = 'projects/gcp-sbx-gke01/locations/asia-northeast3/deployments/x-group/revisions/r-1'
        detail = ("The apply build failed while running: tf-init. Error while installing hashicorp/google v7.46.2: "
                  "doesn't match any of the checksums previously recorded in the dependency lock file")
        routes = {'-group': Response(200, {'state': 'FAILED', 'latestRevision': revision}),
                  'revisions/r-1': Response(200, {'state': 'FAILED', 'stateDetail': detail}),
                  '-project-iam': Response(500), '-project': Response(200, {'state': 'ACTIVE'})}

        class Session(FakeSession):
            def get(self, url, **kwargs):
                if 'revisions/' in url:
                    return routes['revisions/r-1']
                for suffix in ('-project-iam', '-group', '-project'):
                    if url.startswith(base) and url.endswith(suffix):
                        return routes[suffix]
                return Response(404)

        with mock.patch.object(p, 'google_session', return_value=Session({})):
            states = {item['stage']: item for item in p.stage_states(payload)}
        self.assertEqual(states['group']['state'], 'FAILED')
        self.assertIn('checksums previously recorded', states['group']['error'])
        self.assertEqual(states['project']['state'], 'ACTIVE')
        self.assertEqual(states['project-iam']['state'], 'UNKNOWN')
        self.assertEqual(states['workload']['state'], 'NOT_CREATED')


# ------------------------------------------------------------------ ⑩ completion notice
class NotifyTests(GcsTestCase):
    def test_announced_once_and_only_when_finished(self):
        session = mock.Mock()
        session.post.return_value = Response(200)
        with mock.patch.dict(os.environ, {'NOTIFY_TOPIC': 'sbx-request-events'}), \
                mock.patch.object(p, 'google_session', return_value=session):
            p.notify_once('requests/R/x', {'request_id': 'REQ-X-000001', 'status': 'RUNNING'})
            p.notify_once('requests/R/x', {'request_id': 'REQ-X-000001', 'status': 'SUCCEEDED', 'task': 'task01'})
            p.notify_once('requests/R/x', {'request_id': 'REQ-X-000001', 'status': 'SUCCEEDED', 'task': 'task01'})
        self.assertEqual(session.post.call_count, 1)
        url = session.post.call_args.args[0]
        self.assertEqual(url, 'https://pubsub.googleapis.com/v1/projects/gcp-sbx-gke01/topics/sbx-request-events:publish')
        message = session.post.call_args.kwargs['json']['messages'][0]
        self.assertEqual(message['attributes']['status'], 'SUCCEEDED')

    def test_no_topic_no_notice(self):
        with mock.patch.dict(os.environ, {'NOTIFY_TOPIC': ''}), mock.patch.object(p, 'google_session') as session:
            p.notify_once('requests/R/x', {'status': 'FAILED'})
        session.assert_not_called()
        self.assertEqual(self.store.objects, {})


@mock.patch.dict(os.environ, {**ENV, 'PLATFORM_IMAGE_NAMES': 'run-sbxtest01-provisioner'})
class ImageListTests(unittest.TestCase):
    def test_platform_images_are_hidden_and_pod_images_show_their_tasks(self):
        document = task_doc('task01')
        used = document['workload']['containers'][0]['image']
        digest = used.rsplit('@', 1)[1]
        registry = 'asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform'
        images = [
            {'uri': f'{registry}/sbxtest01-automation-runner@sha256:' + '1' * 64, 'name': 'sbxtest01-automation-runner', 'tags': ['git-a'], 'updated': '3'},
            {'uri': f'{registry}/run-sbxtest01-provisioner@sha256:' + '2' * 64, 'name': 'run-sbxtest01-provisioner', 'tags': ['git-a'], 'updated': '3'},
            {'uri': f'{registry}/sbx-user-ml@sha256:' + '3' * 64, 'name': 'sbx-user-ml', 'tags': ['v1'], 'updated': '2'},
            {'uri': f'{registry}/jupyter@{digest}', 'name': 'jupyter', 'tags': ['v1'], 'updated': '1'},
        ]
        usage = p.image_usage([document])
        listed = p.classify_images(images, usage, include_platform=False)
        self.assertEqual([(item['name'], item['used_by']) for item in listed], [('jupyter', ['task01']), ('sbx-user-ml', [])])
        everything = p.classify_images(images, usage, include_platform=True)
        self.assertEqual({item['name']: item['kind'] for item in everything}['sbxtest01-automation-runner'], 'platform')
        self.assertEqual(len(everything), 4)


# ------------------------------------------------------------------ ⑪ moved blocks written per request
@mock.patch.dict(os.environ, ENV)
class WorkloadMoveTests(unittest.TestCase):
    def test_single_pod_hub_config_moves_from_port_to_container(self):
        request = make_request()
        port = request['workload']['containers'][0]['hub_port']
        moves = p.workload_moves(request)
        self.assertIn(f'from = kubernetes_config_map.hub_config["{port}"]', moves)
        self.assertIn('module.pod["_single"].kubernetes_config_map.hub["jupyter"]', moves)

    def test_every_pod_of_pods_mode_moves_into_its_module(self):
        request = make_request()
        container = request['workload']['containers'][0]
        for field in ('cpu', 'memory_gib', 'storage', 'containers'):
            del request['workload'][field]
        request['workload']['pods'] = [
            {'name': 'a', 'cpu': 2, 'memory_gib': 8, 'storage': {'size_gb': 50, 'zone': 'asia-northeast3-a',
                                                                  'existing_disk': 'disk-a'},
             'containers': [container], 'packages': {'pip': ['xgboost']}},
            {'name': 'b', 'cpu': 2, 'memory_gib': 8, 'storage': {'size_gb': 50, 'zone': 'asia-northeast3-a'},
             'containers': [container]}]
        moves = p.workload_moves(request)
        for line in ('from = kubernetes_persistent_volume.pod["a"]\n  to   = module.pod["a"].kubernetes_persistent_volume.data[0]',
                     'from = kubernetes_config_map.pod_pip["a"]\n  to   = module.pod["a"].kubernetes_config_map.pip[0]',
                     'from = kubernetes_deployment.pod["b"]\n  to   = module.pod["b"].kubernetes_deployment.jupyter',
                     'from = kubernetes_config_map.pod_hub_config["a/jupyter"]'):
            self.assertIn(line, moves)
        self.assertNotIn('kubernetes_persistent_volume.pod["b"]', moves)
        self.assertNotIn('pod_pip["b"]', moves)

    def test_pod_template_does_not_change_with_the_request_id(self):
        root = (DEPLOY / '03.2.terraform/deployments/50-workload/main.tf').read_text()
        script = root[root.index('pip_script = <<-EOT'):root.index('  EOT', root.index('pip_script = <<-EOT'))]
        self.assertNotIn('request_id', script)
        pod = (DEPLOY / '03.2.terraform/deployments/50-workload/modules/jupyter-pod/main.tf').read_text()
        template = pod[pod.index('    template {'):pod.index('# ------------------------------------------------------------------ service')]
        self.assertNotIn('request_id', template)

    def test_autopilot_defaults_are_not_drift(self):
        pod = (DEPLOY / '03.2.terraform/deployments/50-workload/modules/jupyter-pod/main.tf').read_text()
        start = pod.index('resource "kubernetes_deployment" "jupyter"')
        block = pod[start:pod.index('resource "kubernetes_service" "jupyter"')]
        for path in ('spec[0].template[0].spec[0].security_context', 'spec[0].template[0].spec[0].toleration',
                     'spec[0].template[0].spec[0].init_container[0].security_context',
                     'spec[0].template[0].spec[0].container[0].security_context',
                     'spec[0].template[0].spec[0].container[8].security_context'):
            self.assertIn(path + ',', block)
        self.assertEqual(block.count('{'), block.count('}'))

    def test_module_keeps_the_object_names(self):
        pod = (DEPLOY / '03.2.terraform/deployments/50-workload/modules/jupyter-pod/main.tf').read_text()
        for expected in ('name      = "jupyter${local.suffix}"', 'name      = local.claim',
                         'name      = "hub-config${local.suffix}-${each.key}"', 'name      = "pip-requirements${local.suffix}"',
                         'name   = "pv-${var.namespace}-data${local.suffix}"'):
            self.assertIn(expected, pod)


# ------------------------------------------------------------------ ① ② release checks
class ReleaseCheckTests(unittest.TestCase):
    release = yaml.safe_load((DEPLOY / '03.3.gke/cloudbuild/platform-release.yaml').read_text())

    def step(self, step_id):
        return next(step for step in self.release['steps'] if step['id'] == step_id)

    def test_checks_run_before_anything_is_built(self):
        ids = [step['id'] for step in self.release['steps']]
        self.assertLess(ids.index('terraform-lock-validate'), ids.index('build-automation-runner'))
        self.assertLess(ids.index('terraform-test'), ids.index('build-automation-runner'))
        self.assertEqual(self.release['substitutions']['_TF_VERSION'], '1.5.7')
        env = (DEPLOY / '03.1.request/provisioner-env.yaml').read_text()
        self.assertIn('TF_VERSION_CONSTRAINT: "1.5.7"', env)

    def test_lock_step_writes_a_lock_file_per_stage(self):
        script = self.step('terraform-lock-validate')['args'][-1].replace('$$', '$').replace('${_TF_FMT_ENFORCE}', 'false') \
            .replace('${_TF_LOCK_HASHES}', 'true')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            (bin_dir / 'terraform').write_text(
                '#!/bin/sh\necho "$PWD $*" >> "$CALLS"\n'
                'case "$1" in providers) printf \'provider "x" {\\n  version = "1"\\n}\\n\' > .terraform.lock.hcl ;; esac\n')
            (bin_dir / 'terraform').chmod(0o755)
            deployments = root / '03.sandbox_deploy/03.2.terraform/deployments'
            for stage in ('05-group', '50-workload'):
                (deployments / stage).mkdir(parents=True)
            calls = root / 'calls'
            result = subprocess.run(['sh', '-ceu', script], cwd=tmp, capture_output=True, text=True,
                                    env={**os.environ, 'PATH': f"{bin_dir}:{os.environ['PATH']}", 'CALLS': str(calls)})
            self.assertEqual(result.returncode, 0, result.stderr)
            for stage in ('05-group', '50-workload'):
                self.assertTrue((deployments / stage / '.terraform.lock.hcl').exists())
            log = calls.read_text()
            self.assertIn('providers lock -platform=linux_amd64', log)
            self.assertEqual(log.count('validate -no-color'), 2)

    def test_lock_checksums_can_be_left_out(self):
        script = self.step('terraform-lock-validate')['args'][-1].replace('$$', '$').replace('${_TF_FMT_ENFORCE}', 'false')
        fake = ('#!/bin/sh\ncase "$1" in providers) printf \'provider "registry.terraform.io/hashicorp/google" {\\n'
                '  version     = "7.46.2"\\n  constraints = "~> 7.0"\\n  hashes = [\\n    "h1:abc=",\\n'
                '    "zh:def",\\n  ]\\n}\\n\' > .terraform.lock.hcl ;; esac\n')
        for keep, expected in (('true', True), ('false', False)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'bin').mkdir()
                (root / 'bin/terraform').write_text(fake)
                (root / 'bin/terraform').chmod(0o755)
                stage = root / '03.sandbox_deploy/03.2.terraform/deployments/05-group'
                stage.mkdir(parents=True)
                result = subprocess.run(['sh', '-ceu', script.replace('${_TF_LOCK_HASHES}', keep)], cwd=tmp,
                                        capture_output=True, text=True,
                                        env={**os.environ, 'PATH': f"{root / 'bin'}:{os.environ['PATH']}"})
                self.assertEqual(result.returncode, 0, result.stderr)
                lock = (stage / '.terraform.lock.hcl').read_text()
                self.assertIn('version     = "7.46.2"', lock)
                self.assertEqual('hashes' in lock, expected, lock)
                self.assertEqual(lock.count('{'), lock.count('}'))
        self.assertEqual(self.release['substitutions']['_TF_LOCK_HASHES'], 'true')

    def test_lock_files_are_published_and_tests_are_not(self):
        script = (DEPLOY / '03.3.gke/cloudbuild/publish-sandbox-source.sh').read_text()
        excluded = script[script.index('excluded_names = {'):script.index('}', script.index('excluded_names = {'))]
        self.assertNotIn('.terraform.lock.hcl', excluded)
        self.assertIn('excluded_dirs = {".terraform", "__pycache__", "tests"}', script)
        self.assertIn('REQUIRE_TERRAFORM_LOCK=true', self.step('publish-sandbox-source')['args'][-1])

    def test_terraform_tests_cover_every_request_shape(self):
        text = (DEPLOY / '03.2.terraform/deployments/50-workload/tests/workload.tftest.hcl').read_text()
        for run in ('format_a_one_pod_one_container', 'format_b_one_pod_two_containers', 'format_c_pods',
                    'migrated_existing_disk'):
            self.assertIn(f'run "{run}"', text)
        self.assertEqual(text.count('{'), text.count('}'))
        self.assertIn('mock_provider "kubernetes" {}', text)


if __name__ == '__main__':
    unittest.main()
