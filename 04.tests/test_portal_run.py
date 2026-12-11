"""07.portal-run (the portal on Cloud Run): every screen test of 06.portal runs again
against it (Okta replaced by AUTH_MODE=dev, PostgreSQL by an in-memory bucket),
plus what is new: the bucket storage, sign-in modes, the path prefix, the
Cloud Scheduler entry and the platform calls without gcloud."""
import base64
import importlib
import io
import json
import os
import re
import sys
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import test_portal_app as base  # 06.portal tests (module import: its classes are not collected twice)
from request_fixtures import make_request

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / '07.portal-run'
NAMES = ('app', 'db', 'documents', 'provisioner', 'scheduler', 'api_spec', 'gcp', 'auth')


def load_run_modules():
    """Import 07.portal-run's modules beside 06.portal's ones (both use the same names)."""
    saved = {name: sys.modules.pop(name) for name in NAMES if name in sys.modules}
    sys.path.insert(0, str(RUN))
    try:
        return {name: importlib.import_module(name) for name in NAMES}
    finally:
        sys.path.remove(str(RUN))
        for name in NAMES:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


M = load_run_modules()
CONFIG = dict(json.loads((RUN / 'config.example.json').read_text(encoding='utf-8')),
              billing_account='AAAAAA-BBBBBB-CCCCCC', folder_id='123456789012',
              admin_emails=['admin@sonmap.net'])
DEV = {'AUTH_MODE': 'dev', 'K_SERVICE': ''}


def new_db():
    return M['db'].Database(M['gcp'].MemoryBucket())


class RunScreenTests(base.PortalScreenTests):
    """The 06.portal screen tests, unchanged, on the Cloud Run portal."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, DEV)
        self.env.start()
        # Tests that reach for sys.modules['app'] (DNS cache) get this portal's module.
        self.modules = mock.patch.dict(sys.modules, {'app': M['app']})
        self.modules.start()
        self.db = new_db()
        self.backend = base.FakeProvisioner([make_request()])
        self.app = M['app'].create_app(CONFIG, self.db, self.backend)
        self.client = self.app.test_client()

    def tearDown(self):
        self.modules.stop()
        self.env.stop()

    def login(self, email='admin@sonmap.net', password=None):
        response = self.client.post('/login', data={'email': email})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.csrf = session['csrf']

    def test_login_is_required_and_passwords_are_checked(self):
        # No passwords any more: sign-in is Okta (dev: e-mail only, allowed domains only).
        self.assertEqual(self.client.get('/').status_code, 302)
        response = self.client.post('/login', data={'email': 'someone@example.com'})
        self.assertIn('허용된 도메인', response.get_data(as_text=True))
        self.assertNotIn('type="password"', self.client.get('/login').get_data(as_text=True))

    def test_image_build_and_status_refresh(self):
        # 06.portal's version also opens the migration screen, which is not part of this portal.
        self.login()
        self.assertIn('sbxtest01-jupyter-test', self.client.get('/images').get_data(as_text=True))
        other = self.client.get('/images', query_string={'repository': base.OTHER_REPO}).get_data(as_text=True)
        self.assertIn('cloud-run-source-deploy/base-notebook@sha256', other)
        self.post('/images', name='jupyter-ml', tag='v1', base=base.IMAGE, pip='tensorflow==2.16.1')
        request_id = self.backend.submitted[0]['request_id']
        self.assertEqual(self.backend.submitted[0]['action'], 'BUILD_IMAGE')
        self.backend.statuses[request_id] = {'status': 'SUCCEEDED',
                                             'image': {'uri': f'{base.REGISTRY}/sbx-user-jupyter-ml@{base.DIGEST}'}}
        page = self.client.get(f'/requests/{request_id}').get_data(as_text=True)
        self.assertIn('sbx-user-jupyter-ml@sha256', page)
        self.assertEqual(self.db.request(request_id)['status'], 'SUCCEEDED')
        self.assertIn(request_id, self.client.get('/requests').get_data(as_text=True))

    def test_roles_come_from_the_config(self):
        self.login('tester01@sonmap.net')
        self.assertIn('과제원', self.client.get('/').get_data(as_text=True))
        self.assertEqual(self.client.get('/ops').status_code, 403)
        self.client.post('/logout')
        self.login()
        self.assertIn('운영자', self.client.get('/').get_data(as_text=True))

    def test_no_migration_screen(self):
        self.login()
        self.assertEqual(self.client.get('/tasks/migrate').status_code, 404)
        self.assertNotIn('과제 이전', self.client.get('/').get_data(as_text=True))


class BucketStorageTests(unittest.TestCase):
    def setUp(self):
        self.bucket = M['gcp'].MemoryBucket()
        self.db = M['db'].Database(self.bucket)

    def payload(self, request_id, task='sbx03', action='UPDATE'):
        return {'request_id': request_id, 'action': action, 'task': {'name': task}}

    def test_layout_and_list_from_metadata(self):
        self.db.add_request(self.payload('REQ-A-000001'), 'admin@sonmap.net', 'ACCEPTED', '변경: cpu · 메모리', {})
        self.db.add_request(self.payload('REQ-B-000002', 'sbx04'), 'admin@sonmap.net', 'SUCCEEDED', '종료', {})
        self.assertIn('requests/REQ-A-000001.json', self.bucket.objects)
        meta = self.bucket.objects['requests/REQ-A-000001.json'][2]
        self.assertTrue(all(value.isascii() for value in meta.values()))
        rows = self.db.requests(task='sbx03')
        self.assertEqual([(row['request_id'], row['note']) for row in rows], [('REQ-A-000001', '변경: cpu · 메모리')])
        self.assertEqual([row['request_id'] for row in self.db.open_requests()], ['REQ-A-000001'])
        self.db.update_request('REQ-A-000001', 'SUCCEEDED', {'status': 'SUCCEEDED'})
        self.assertEqual(self.db.open_requests(), [])
        self.assertEqual(self.db.request('REQ-A-000001')['result'], {'status': 'SUCCEEDED'})

    def test_a_request_is_never_overwritten(self):
        self.db.add_request(self.payload('REQ-A-000001'), 'a@sonmap.net', 'ACCEPTED', '', {})
        with self.assertRaises(M['gcp'].PreconditionFailed):
            self.db.add_request(self.payload('REQ-A-000001'), 'b@sonmap.net', 'ACCEPTED', '', {})

    def test_concurrent_change_is_retried_on_the_new_generation(self):
        self.db.save_application('task31', 'DRAFT', 'a@sonmap.net', {'x': 1}, {})
        real_write, calls = self.bucket.write, []

        def write(path, data, if_generation=None, metadata=None, content_type='application/json'):
            if path.startswith('applications/') and not calls:
                calls.append(path)   # someone else saves first
                real_write(path, json.dumps({'task': 'task31', 'status': 'PENDING', 'requested_by': 'a@sonmap.net',
                                             'info': {}, 'form': {}, 'request_id': '', 'reason': '',
                                             'created_at': 'T0', 'updated_at': 'T0'}).encode())
            return real_write(path, data, if_generation, metadata, content_type)

        with mock.patch.object(self.bucket, 'write', write):
            self.db.save_application('task31', 'REJECTED', 'a@sonmap.net', {'x': 1}, {}, reason='보완')
        row = self.db.application('task31')
        self.assertEqual((row['status'], row['reason'], row['created_at']), ('REJECTED', '보완', 'T0'))

    def test_schedule_marker_once(self):
        self.assertFalse(self.db.schedule_done('sbx03', '2026-12-12', 'stop'))
        self.db.mark_schedule('sbx03', '2026-12-12', 'stop', 'REQ-S-000001')
        self.db.mark_schedule('sbx03', '2026-12-12', 'stop', 'REQ-S-000002')
        self.assertTrue(self.db.schedule_done('sbx03', '2026-12-12', 'stop'))
        self.assertEqual(self.bucket.objects['schedule/2026-12-12/sbx03-stop'][0], b'REQ-S-000001')

    def test_task_copy(self):
        summary = base.summary_of(make_request())
        self.db.replace_tasks([summary], {'sbx03': ['user01@sonmap.net']})
        other = M['db'].Database(self.bucket)   # another Cloud Run instance
        self.assertEqual(other.tasks()[0]['members'], ['user01@sonmap.net'])

    def test_no_bucket_on_cloud_run_is_an_error(self):
        with mock.patch.dict(os.environ, {'K_SERVICE': 'run-x', 'PORTAL_BUCKET': ''}):
            with self.assertRaisesRegex(RuntimeError, 'portal_bucket'):
                M['db'].Database()


class CloudRunEntryTests(unittest.TestCase):
    def make(self, env, backend=None):
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.backend = backend or base.FakeProvisioner([make_request()])
        self.db = new_db()
        return M['app'].create_app(dict(CONFIG, scheduler_audience='https://portal.run.app/internal/schedule'),
                                   self.db, self.backend).test_client()

    def test_schedule_needs_a_google_token_of_the_scheduler_account(self):
        client = self.make({'AUTH_MODE': 'okta', 'K_SERVICE': ''})
        self.assertEqual(client.post('/internal/schedule').status_code, 403)
        with mock.patch.object(M['gcp'], 'verify_google_id_token', side_effect=M['gcp'].GcpError('bad')):
            self.assertEqual(client.post('/internal/schedule', headers={'Authorization': 'Bearer x'}).status_code, 403)
        with mock.patch.object(M['gcp'], 'verify_google_id_token', return_value={}) as verify:
            answer = client.post('/internal/schedule?dry_run=1', headers={'Authorization': 'Bearer good'})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.get_json()['dry_run'], True)
        verify.assert_called_once_with('good', 'https://portal.run.app/internal/schedule', CONFIG['scheduler_callers'])

    def test_schedule_runs_and_does_housekeeping(self):
        client = self.make(DEV)
        answer = client.post('/internal/schedule').get_json()
        self.assertIn('housekeeping', answer)
        self.assertIn(('POST', '/tick', None), self.backend.calls)

    def test_health_and_secret_key_on_cloud_run(self):
        self.assertEqual(self.make(DEV).get('/health').get_json(), {'status': 'ok'})
        with mock.patch.dict(os.environ, {'K_SERVICE': 'run-x', 'PORTAL_SECRET_KEY': '', 'AUTH_MODE': 'okta'}):
            with self.assertRaisesRegex(RuntimeError, 'PORTAL_SECRET_KEY'):
                M['app'].create_app(CONFIG, new_db(), base.FakeProvisioner([]))
        with mock.patch.dict(os.environ, {'K_SERVICE': 'run-x', 'PORTAL_SECRET_KEY': 'k', 'AUTH_MODE': 'dev'}):
            with self.assertRaisesRegex(M['auth'].AuthError, 'local run only'):
                M['app'].create_app(CONFIG, new_db(), base.FakeProvisioner([]))

    def test_path_prefix_on_the_shared_alb_host(self):
        client = self.make(dict(DEV, PORTAL_PATH_PREFIX='/portal'))
        response = client.get('/portal/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/portal/login?next=/portal/', urllib.parse.unquote(response.headers['Location']))
        client.post('/portal/login', data={'email': 'admin@sonmap.net'})
        page = client.get('/portal/').get_data(as_text=True)
        self.assertIn('href="/portal/images"', page)
        self.assertEqual(client.get('/health').status_code, 200)   # run.app address, no prefix

    def test_fixed_operator_mode(self):
        client = self.make({'AUTH_MODE': 'fixed', 'PORTAL_FIXED_USER': 'admin@sonmap.net', 'K_SERVICE': ''})
        page = client.get('/').get_data(as_text=True)
        self.assertIn('admin@sonmap.net · 운영자', page)


class OktaTests(unittest.TestCase):
    ENV = {'AUTH_MODE': 'okta', 'K_SERVICE': '', 'OKTA_ISSUER': 'https://okta.example.com/oauth2/default',
           'OKTA_CLIENT_ID': 'cid', 'OKTA_CLIENT_SECRET': 'secret', 'PORTAL_BASE_URL': 'https://sbx.sonmap.net/portal'}
    DISCOVERY = {'authorization_endpoint': 'https://okta.example.com/authorize', 'token_endpoint': 'https://okta.example.com/token'}

    def setUp(self):
        patcher = mock.patch.dict(os.environ, self.ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        M['auth']._DISCOVERY[self.ENV['OKTA_ISSUER']] = self.DISCOVERY
        self.client = M['app'].create_app(CONFIG, new_db(), base.FakeProvisioner([make_request()])).test_client()

    def id_token(self, **claims):
        body = {'iss': self.ENV['OKTA_ISSUER'], 'aud': 'cid', 'exp': time.time() + 300, 'email': 'Tester01@sonmap.net',
                **claims}
        part = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip('=')
        return f'h.{part}.s'

    def sign_in(self, **claims):
        start = self.client.get('/login?start=1&next=/requests')
        query = urllib.parse.parse_qs(urllib.parse.urlparse(start.headers['Location']).query)
        self.assertEqual(query['redirect_uri'], ['https://sbx.sonmap.net/portal/auth/callback'])
        claims.setdefault('nonce', query['nonce'][0])
        answer = io.BytesIO(json.dumps({'id_token': self.id_token(**claims)}).encode())
        with mock.patch.object(M['auth'].urllib.request, 'urlopen', return_value=answer) as urlopen:
            response = self.client.get(f"/auth/callback?code=abc&state={query['state'][0]}")
        sent = urlopen.call_args[0][0]
        self.assertEqual(sent.headers['Authorization'], 'Basic ' + base64.b64encode(b'cid:secret').decode())
        return response

    def test_code_flow_signs_in_and_returns_to_the_page(self):
        response = self.sign_in()
        self.assertEqual(response.headers['Location'], '/requests')
        page = self.client.get('/').get_data(as_text=True)
        self.assertIn('tester01@sonmap.net · 과제원', page)

    def test_bad_tokens_are_refused(self):
        for claims in ({'nonce': 'other'}, {'aud': 'someone-else'}, {'iss': 'https://evil'}, {'exp': 1},
                       {'email': 'x@example.com'}):
            with self.subTest(claims=claims):
                response = self.sign_in(**claims)
                self.assertTrue(response.headers['Location'].endswith('/login'))
                self.assertEqual(self.client.get('/').status_code, 302)

    def test_state_must_match(self):
        self.client.get('/login?start=1')
        response = self.client.get('/auth/callback?code=abc&state=forged')
        self.assertTrue(response.headers['Location'].endswith('/login'))


class PlatformCallTests(unittest.TestCase):
    def test_submit_uploads_once_then_calls(self):
        provisioner = M['provisioner'].Provisioner(dict(CONFIG, provisioner_url='https://prov.example/'))
        provisioner.requests = M['gcp'].MemoryBucket()
        payload = {'request_id': 'REQ-A-000001', 'action': 'UPDATE'}
        with mock.patch.object(provisioner, 'call', return_value=(202, {'status': 'ACCEPTED'})) as call:
            self.assertEqual(provisioner.submit(payload)[0], 202)
        call.assert_called_once_with('POST', '/provision', {'request_id': 'REQ-A-000001'})
        self.assertIn('approved/REQ-A-000001/request.json', provisioner.requests.objects)
        with self.assertRaisesRegex(M['provisioner'].ProvisionerError, 'already uploaded'):
            provisioner.submit(payload)

    def test_newest_release(self):
        provisioner = M['provisioner'].Provisioner(CONFIG)
        bundles = provisioner.bundles = mock.Mock()
        bundles.list.return_value = [
            {'name': 'platform-releases/git-old/release.json', 'updated': '2026-12-01T00:00:00Z'},
            {'name': 'platform-releases/git-new/release.json', 'updated': '2026-12-10T00:00:00Z'},
            {'name': 'platform-releases/git-new/sandbox-source.zip', 'updated': '2026-12-11T00:00:00Z'}]
        bundles.read.return_value = (json.dumps(dict(base.SOURCE, extra=1)).encode(), 1)
        self.assertEqual(provisioner.latest_release(), base.SOURCE)
        bundles.read.assert_called_once_with('platform-releases/git-new/release.json')

    def test_no_gcloud_or_kubectl_in_the_code(self):
        for path in RUN.glob('*.py'):
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('kubectl', text, path.name)
            self.assertNotRegex(text, r'"gcloud", "(storage|run)"', path.name)

    def test_dockerfile_copies_existing_files(self):
        dockerfile = (RUN / 'Dockerfile').read_text(encoding='utf-8')
        for source in re.findall(r'(?:0[37]\.[\w./-]+)', dockerfile):
            matches = list(ROOT.glob(source))
            self.assertTrue(matches, source)


class AlbRouteTests(unittest.TestCase):
    """07.portal-run/alb_route.py adds one path beside the task rules and removes only it."""

    def setUp(self):
        sys.path.insert(0, str(RUN))
        try:
            self.route = importlib.import_module('alb_route')
        finally:
            sys.path.remove(str(RUN))
        self.portal = 'projects/p/regions/r/backendServices/bes-alb-sbxtest01-portal'
        self.task = 'projects/p/regions/r/backendServices/bes-sbx-task01-jupyter'
        self.config = {'defaultService': 'projects/p/regions/r/backendServices/bes-alb-sbxtest01-shared-default',
                       'hostRules': [{'hosts': ['sbx.sonmap.net'], 'pathMatcher': 'h-sbx-sonmap-net'}],
                       'pathMatchers': [{'name': 'h-sbx-sonmap-net', 'defaultService': 'x',
                                         'pathRules': [{'paths': ['/general/task01', '/general/task01/*'],
                                                        'service': self.task}]}]}

    def test_add_then_remove(self):
        self.assertTrue(self.route.merge_route(self.config, 'sbx.sonmap.net', '/portal/', self.portal))
        rules = self.config['pathMatchers'][0]['pathRules']
        self.assertEqual(rules[-1], {'paths': ['/portal', '/portal/*'], 'service': self.portal})
        self.assertFalse(self.route.merge_route(self.config, 'sbx.sonmap.net', '/portal/', self.portal))
        self.assertTrue(self.route.remove_path(self.config, 'sbx.sonmap.net', '/portal/', self.portal))
        self.assertEqual(self.config['pathMatchers'][0]['pathRules'],
                         [{'paths': ['/general/task01', '/general/task01/*'], 'service': self.task}])

    def test_a_task_path_is_never_taken(self):
        with self.assertRaisesRegex(RuntimeError, 'already routed'):
            self.route.merge_route(self.config, 'sbx.sonmap.net', '/general/task01/', self.portal)
        self.assertFalse(self.route.remove_path(self.config, 'sbx.sonmap.net', '/general/task01/', self.portal))


if __name__ == '__main__':
    unittest.main()
