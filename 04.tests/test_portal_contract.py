"""What a portal has to send and gets back: short requests (no source, no gke)
and the reference client in 06.portal/portal-guide."""
import copy
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from request_fixtures import ENV, make_request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('provisioner_contract', ROOT / '03.sandbox_deploy/03.1.request/main.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
sys.path.insert(0, str(ROOT / '06.portal/portal-guide'))
import portal_client  # noqa: E402

RELEASE = {'release_id': 'git-abc', 'archive_uri': 'gs://gcp-sbx-gke01-sbxtest01-bundles/platform-releases/git-abc/sandbox-source.zip',
           'generation': 4, 'sha256': 'e' * 64, 'commit_sha': 'x'}
CONTRACT_ENV = {**ENV, 'PLATFORM_RELEASE_ID': 'git-abc', 'GKE_CLUSTER_NAME': 'gke-sbx-main-an3',
                'SBX_GKE_PROJECT': 'gcp-sbx-gke01', 'GCP_REGION': 'asia-northeast3'}


def short_request():
    request = make_request()
    del request['source'], request['gke']
    return request


@mock.patch.dict(os.environ, CONTRACT_ENV)
class ShortRequestTests(unittest.TestCase):
    def setUp(self):
        p._release_sources.clear()

    def download(self, payload):
        blob = mock.Mock(generation=7)
        blob.download_as_bytes.return_value = json.dumps(payload).encode()
        release_blob = mock.Mock()
        release_blob.download_as_bytes.return_value = json.dumps(RELEASE).encode()
        bucket = mock.Mock()
        bucket.get_blob.side_effect = lambda name: release_blob if name.endswith('release.json') else blob
        bucket.blob.return_value = blob
        client = mock.Mock()
        client.bucket.return_value = bucket
        with mock.patch.object(p.storage, 'Client', return_value=client):
            uri = f"gs://{ENV['REQUEST_BUCKET']}/approved/{payload['request_id']}/request.json"
            return p.download_approved_request(uri)

    def test_source_and_gke_are_filled_by_the_platform(self):
        payload, raw = self.download(short_request())
        self.assertEqual(payload['source'], {key: RELEASE[key] for key in ('release_id', 'archive_uri', 'generation', 'sha256')})
        self.assertEqual(payload['gke'], {'project_id': 'gcp-sbx-gke01', 'cluster_name': 'gke-sbx-main-an3',
                                          'location': 'asia-northeast3'})
        # The stored document is the completed one.
        self.assertEqual(json.loads(raw)['source']['release_id'], 'git-abc')

    def test_a_given_source_is_kept(self):
        request = make_request()
        payload, raw = self.download(request)
        self.assertEqual(payload['source'], request['source'])
        self.assertEqual(json.loads(raw), request)

    def test_without_a_known_release_the_source_is_required(self):
        with mock.patch.dict(os.environ, {'PLATFORM_RELEASE_ID': ''}):
            with self.assertRaisesRegex(ValueError, 'PLATFORM_RELEASE_ID'):
                self.download(short_request())

    def test_a_newer_release_alone_does_not_rebuild(self):
        applied = make_request()
        update = copy.deepcopy(applied)
        update['source'] = {key: RELEASE[key] for key in ('release_id', 'archive_uri', 'generation', 'sha256')}
        update['workload']['running'] = False
        self.assertTrue(p.only_runtime_changes(update, applied))
        saved = []
        with mock.patch.object(p, 'google_session'), mock.patch.object(p, 'apply_running', return_value=[]), \
                mock.patch.object(p, 'save_applied_request', side_effect=saved.append), \
                mock.patch.object(p, 'record_direct_result'):
            p.apply_runtime_update(update, b'{}', applied['source'])
        self.assertEqual(saved[0]['source'], applied['source'])
        self.assertFalse(saved[0]['workload']['running'])

    def test_release_build_hands_the_release_to_the_provisioner(self):
        text = (ROOT / '03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml').read_text()
        self.assertIn('PLATFORM_RELEASE_ID: "%s"', text)
        self.assertIn('--env-vars-file=/workspace/provisioner-env.yaml', text)


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class FakeAuth:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []
        self.http = mock.Mock()
        self.http.request.side_effect = self.request
        self.storage = mock.Mock()
        self.storage.post.return_value = FakeResponse(200, {})

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, json.loads(kwargs['data']) if kwargs.get('data') else None))
        return FakeResponse(*self.answers.pop(0))

    def bearer(self):
        return 'token'


class ReferenceClientTests(unittest.TestCase):
    def client(self, *answers):
        auth = FakeAuth(answers)
        return portal_client.SandboxClient('https://run.example.app/', 'requests-bucket', auth=auth, poll_seconds=0), auth

    def test_submit_uploads_without_overwrite_then_provisions(self):
        client, auth = self.client((202, {'request_id': 'REQ-TASK01-1', 'status': 'ACCEPTED'}))
        payload = dict(short_request(), request_id='REQ-TASK01-000001')
        result = client.submit(payload)
        self.assertEqual(result['http_status'], 202)
        params = auth.storage.post.call_args.kwargs['params']
        self.assertEqual(params['name'], 'approved/REQ-TASK01-000001/request.json')
        self.assertEqual(params['ifGenerationMatch'], '0')
        self.assertEqual(auth.calls, [('POST', 'https://run.example.app/provision', {'request_id': 'REQ-TASK01-000001'})])

    def test_errors_are_raised_with_the_reason(self):
        client, _ = self.client((400, {'error': 'workload.area must be one of [general]'}))
        with self.assertRaises(portal_client.SandboxError) as caught:
            client.submit(dict(short_request(), request_id='REQ-TASK01-000002'))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn('workload.area', str(caught.exception))
        client, auth = self.client()
        auth.storage.post.return_value = FakeResponse(412, {})
        with self.assertRaisesRegex(portal_client.SandboxError, 'already used'):
            client.submit(dict(short_request(), request_id='REQ-TASK01-000003'))
        with self.assertRaisesRegex(portal_client.SandboxError, 'request_id must match'):
            client.submit(dict(short_request(), request_id='bad'))

    def test_wait_polls_until_a_final_status(self):
        client, auth = self.client((200, {'status': 'QUEUED'}), (200, {'status': 'RUNNING'}),
                                   (200, {'status': 'SUCCEEDED', 'urls': ['https://x/']}))
        self.assertEqual(client.wait('REQ-TASK01-000004')['status'], 'SUCCEEDED')
        self.assertEqual(len(auth.calls), 3)
        client, _ = self.client((404, {'status': 'NOT_FOUND'}))
        self.assertEqual(client.request_status('REQ-NOPE-000001')['status'], 'NOT_FOUND')

    def test_as_update_moves_the_version_and_drops_old_envelope(self):
        document = dict(make_request(), document_version=4, requested_by='old@sonmap.net')
        update = portal_client.SandboxClient.as_update(document, 'user01@sonmap.net')
        self.assertEqual((update['action'], update['document_version'], update['requested_by']), ('UPDATE', 5, 'user01@sonmap.net'))
        self.assertNotEqual(update['request_id'], document['request_id'])
        self.assertRegex(update['request_id'], r'^REQ-[A-Z0-9-]{6,64}$')
        with mock.patch.dict(os.environ, CONTRACT_ENV):
            self.assertEqual([e.message for e in p.VALIDATOR.iter_errors(update)], [])
            p.validate_against_applied(update, document)

    def test_scale_request(self):
        request = portal_client.SandboxClient.scale_request(False, 'admin@sonmap.net', tasks=['task11', 'task01'])
        self.assertEqual(request['tasks'], ['task01', 'task11'])
        self.assertEqual([e.message for e in p.VALIDATORS['SCALE'].iter_errors(request)], [])
        request = portal_client.SandboxClient.scale_request(False, 'admin@sonmap.net', selector={'all': True})
        self.assertEqual([e.message for e in p.VALIDATORS['SCALE'].iter_errors(request)], [])
        with self.assertRaises(ValueError):
            portal_client.SandboxClient.scale_request(False, 'a@sonmap.net')

    def test_lookups(self):
        client, auth = self.client((200, {'tasks': [{'task': 'task01'}]}), (200, {'document': {}}),
                                   (500, {'error': 'internal lookup error'}))
        self.assertEqual(client.list_tasks(), [{'task': 'task01'}])
        client.get_task('task01')
        with self.assertRaisesRegex(portal_client.SandboxError, 'internal lookup error'):
            client.task_resources('task01')
        self.assertEqual([call[1] for call in auth.calls], [
            'https://run.example.app/tasks', 'https://run.example.app/tasks/task01',
            'https://run.example.app/tasks/task01/resources'])



class HealthTests(unittest.TestCase):
    def test_health_path_does_not_end_in_z(self):
        # Cloud Run answers some paths ending in "z" itself (Google 404).
        client = p.app.test_client()
        self.assertEqual(client.get('/health').get_json(), {'status': 'ok'})
        text = (ROOT / '04.tests/e2e-test/README.md').read_text(encoding='utf-8')
        self.assertNotIn('provisioner-get.sh /healthz', text)


class GuideExampleTests(unittest.TestCase):
    def test_json_examples_in_the_guide_follow_the_schema(self):
        import re as _re
        text = (ROOT / '06.portal/portal-guide/README.md').read_text(encoding='utf-8')
        blocks = [json.loads(block) for block in _re.findall(r"```json\n(.*?)```", text, _re.S)]
        checked = 0
        for block in blocks:
            if 'schema_version' not in block:
                continue
            text_block = json.dumps(block, ensure_ascii=False).replace('<결제 계정 ID>', 'ABCDEF-123456-ABCDEF').replace('<폴더 ID>', '123456789') \
                .replace('<저장소>/<이미지>@sha256:<digest>', ENV['IMAGE_REGISTRY_PREFIXES'] + 'x/jupyter@sha256:' + 'a' * 64)
            block = json.loads(text_block)
            self.assertEqual([e.message for e in p.VALIDATORS[block['action']].iter_errors(block)], [], block['action'])
            checked += 1
        self.assertEqual(checked, 3)


if __name__ == '__main__':
    unittest.main()
