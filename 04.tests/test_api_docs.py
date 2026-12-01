"""Portal page /api-docs and the OpenAPI file for portal developers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '04.tests'))
sys.path.insert(0, str(ROOT / '06.portal'))

import api_spec  # noqa: E402
from test_portal_app import CONFIG, FakeProvisioner, make_request  # noqa: E402
from app import create_app  # noqa: E402
from db import Database  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

PROVISIONER_ROUTES = (ROOT / '03.sandbox_deploy/03.1.request/main.py').read_text(encoding='utf-8')


class SpecTests(unittest.TestCase):
    def test_every_documented_path_is_a_provisioner_route(self):
        for op in api_spec.OPERATIONS:
            route = op['path'].replace('{', '<').replace('}', '>')
            self.assertIn(f'@app.{op["method"]}("{route}")', PROVISIONER_ROUTES, op['path'])

    def test_every_provisioner_route_is_documented(self):
        import re
        documented = {(op['method'], op['path'].replace('{', '<').replace('}', '>')) for op in api_spec.OPERATIONS}
        for method, route in re.findall(r'@app\.(get|post)\("([^"]+)"\)', PROVISIONER_ROUTES):
            if route != '/healthz':
                self.assertIn((method, route), documented)

    def test_openapi_document(self):
        document = api_spec.openapi('https://run.example')
        self.assertEqual(document['openapi'], '3.1.0')
        self.assertEqual(set(document['components']['schemas']), {'TaskDocument', 'BulkScale', 'ImageBuild', 'TaskOperation'})
        self.assertIn('/requests/{request_id}', document['paths'])
        json.dumps(document)

    def test_committed_guide_file_is_current(self):
        with tempfile.TemporaryDirectory() as folder:
            fresh = api_spec.write_guide_file(Path(folder) / 'openapi.json').read_text(encoding='utf-8')
        self.assertEqual(api_spec.GUIDE_FILE.read_text(encoding='utf-8'), fresh,
                         'run: python3 06.portal/api_spec.py')

    def test_field_rows_follow_refs_and_conditions(self):
        rows = {row['path']: row for row in api_spec.field_rows(api_spec.load_schema('TaskDocument'))}
        self.assertIn('workload.containers[].image', rows)
        self.assertIn('workload.schedule.stop', rows)
        self.assertTrue(rows['request_id']['required'])
        self.assertIn('billing_account 필수', rows['project']['description'])


class DataStructureTests(unittest.TestCase):
    def test_documented_tables_match_the_database(self):
        import db
        documented = {table['name']: [column[0] for column in table['columns']] for table in api_spec.DB_TABLES}
        self.assertEqual(documented, api_spec.db_columns_in_schema(db.SCHEMA))


class PageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Database(f'sqlite:///{self.folder.name}/portal.db')
        self.db.init()
        self.db.save_user('admin@sonmap.net', generate_password_hash('admin-password'), 'admin')
        self.db.save_user('dev@sonmap.net', generate_password_hash('dev-password'), 'member')
        self.backend = FakeProvisioner([make_request()])
        self.backend.calls = []
        self.backend.call = lambda method, path, body=None: (self.backend.calls.append(path) or (200, {'status': 'ok'}))
        self.app = create_app(CONFIG, self.db, self.backend)
        self.client = self.app.test_client()

    def tearDown(self):
        self.folder.cleanup()

    def login(self, email, password):
        self.client.post('/login', data={'email': email, 'password': password})
        with self.client.session_transaction() as session:
            return session['csrf']

    def test_page_needs_login_and_lists_everything(self):
        self.assertEqual(self.client.get('/api-docs').status_code, 302)
        self.login('dev@sonmap.net', 'dev-password')
        page = self.client.get('/api-docs').get_data(as_text=True)
        for text in ('POST', '/provision', '/requests/{request_id}', '/tasks/{task}/resources', '/images',
                     'workload.containers[].image', 'ifGenerationMatch=0', 'BUILD_IMAGE',
                     'schedule_runs', 'applied-request.json', 'CREATE TABLE IF NOT EXISTS requests'):
            self.assertIn(text, page)
        self.assertNotIn('GET 실행', page)  # members read, only operators run calls

    def test_openapi_download(self):
        self.login('dev@sonmap.net', 'dev-password')
        response = self.client.get('/api-docs/openapi.json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response.headers['Content-Disposition'])
        self.assertEqual(json.loads(response.data)['info']['title'], 'Sandbox Provisioner API')

    def test_operators_can_run_read_only_lookups(self):
        csrf = self.login('admin@sonmap.net', 'admin-password')
        self.assertIn('GET 실행', self.client.get('/api-docs').get_data(as_text=True))
        answer = self.client.post('/api-docs/try', data={'csrf': csrf, 'operation': 'task-resources', 'task': 'task01'})
        self.assertEqual(answer.get_json()['path'], '/tasks/task01/resources')
        self.assertEqual(self.backend.calls, ['/tasks/task01/resources'])
        refused = self.client.post('/api-docs/try', data={'csrf': csrf, 'operation': 'provision'})
        self.assertEqual(refused.status_code, 400)
        bad = self.client.post('/api-docs/try', data={'csrf': csrf, 'operation': 'task', 'task': '../x'})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(len(self.backend.calls), 1)

    def test_members_cannot_run_lookups(self):
        csrf = self.login('dev@sonmap.net', 'dev-password')
        response = self.client.post('/api-docs/try', data={'csrf': csrf, 'operation': 'health'})
        self.assertEqual(response.status_code, 403)


if __name__ == '__main__':
    unittest.main()
