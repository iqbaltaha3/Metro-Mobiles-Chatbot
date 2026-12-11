"""Owner authorization, catalog publication and shared agent setting regressions."""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import config
from admin_backend import auth
from admin_backend.app import app
from business_settings import defaults, get_settings
from catalog_store import catalog_paths, invalidate

HEADER = 'company,model name,ram,storage,price,accessories if included\n'
SOURCE = HEADER + 'SAMSUNG MOBILE,F70e,4,128,14850,\n'


class AdminTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.master = root / 'catalog.csv'; self.master.write_text(SOURCE)
        settings = patch.multiple(config, DATA_STORE='local', OUTPUT_FILE=root / 'catalog',
            CHAT_CATALOG_FILE=self.master, COMPANY_OUTPUT_DIR=root / 'companies', NEW_CUSTOMERS_DIR=root / 'customers')
        settings.start(); self.addCleanup(settings.stop)
        credentials = {'ADMIN_USERNAME': 'owner', 'ADMIN_PASSWORD_HASH': auth.password_hash('private-test-password')}
        env = patch.object(auth, 'setting', side_effect=lambda name: credentials.get(name, ''))
        env.start(); self.addCleanup(env.stop)
        invalidate(); self.addCleanup(invalidate)
        self.client = TestClient(app)

    def login(self):
        response = self.client.post('/api/admin/login', json={'username': 'owner', 'password': 'private-test-password'})
        self.assertEqual(response.status_code, 200, response.text)
        self.csrf = {'X-Admin-CSRF': response.json()['csrf']}
        return response

    def preview(self, source=SOURCE):
        response = self.client.post('/api/admin/catalog/preview', headers=self.csrf, json={'kind': 'csv', 'content': source})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def publish(self, draft):
        return self.client.post('/api/admin/catalog/publish', headers=self.csrf, json={'draft_id': draft['draft_id']})

    def test_separate_frontend_and_protected_data(self):
        self.assertEqual(self.client.get('/showmemore').status_code, 200)
        self.assertEqual(self.client.get('/assets/app.js').status_code, 200)
        for path in ['/catalog', '/settings', '/visits', '/visits/export', '/activity', '/versions']:
            self.assertEqual(self.client.get('/api/admin' + path).status_code, 401)
        self.assertEqual(self.client.get('/api/chat').status_code, 404)
        self.assertEqual(self.client.get('/.env').status_code, 404)
        self.assertIn("frame-ancestors 'none'", self.client.get('/showmemore').headers['content-security-policy'])

    def test_auth_csrf_origin_expiry_and_logout(self):
        failed = self.client.post('/api/admin/login', json={'username': 'owner', 'password': 'wrong'})
        self.assertEqual(failed.status_code, 401)
        response = self.login()
        self.assertIn('httponly', response.headers['set-cookie'].lower())
        self.assertNotIn('password', response.text.lower())
        self.assertEqual(self.client.post('/api/admin/logout').status_code, 403)
        bad = self.client.post('/api/admin/logout', headers=dict(self.csrf, Origin='https://untrusted.invalid'))
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(self.client.post('/api/admin/logout', headers=self.csrf).status_code, 200)
        self.assertEqual(self.client.get('/api/admin/session').status_code, 401)

    def test_rate_limit(self):
        for _ in range(8):
            self.assertEqual(self.client.post('/api/admin/login', json={'username': 'owner', 'password': 'wrong'}).status_code, 401)
        self.assertEqual(self.client.post('/api/admin/login', json={'username': 'owner', 'password': 'wrong'}).status_code, 429)

    def test_upload_only_changes_active_catalog_after_publish(self):
        self.login()
        draft = self.preview(HEADER + 'Moto,G35,8,128,18800,Charger\n')
        self.assertEqual(draft['removed'], 1)
        self.assertIn('SAMSUNG', catalog_paths()[0].read_text())
        result = self.publish(draft)
        self.assertEqual(result.status_code, 200, result.text)
        master, companies = catalog_paths()
        self.assertIn('Moto', master.read_text())
        self.assertEqual([p.name for p in companies.glob('*.csv')], ['moto.csv'])
        self.assertNotIn('samsung_mobile.csv', [p.name for p in companies.glob('*.csv')])
        self.assertEqual(self.publish(draft).status_code, 409)
        self.assertEqual(self.master.read_text(), SOURCE)

    def test_settings_preview_publish_shared_agent_and_rollback(self):
        self.login()
        first = self.publish(self.preview()).json()['version']
        settings = defaults(); settings.update(discount_bands=[[20000, 10]], visit_delay_minutes=60)
        draft = self.client.post('/api/admin/settings/preview', headers=self.csrf, json=settings).json()
        self.assertEqual(draft['rows'][0][-2], '13365.00')
        self.assertEqual(get_settings()['visit_delay_minutes'], 90)
        second = self.publish(draft)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(get_settings()['visit_delay_minutes'], 60)
        from agent_tools import get_catalog_context
        context = get_catalog_context('full')
        self.assertIn('13365.00', str(context))
        self.assertNotIn('14850', str(context))
        restored = self.client.post('/api/admin/versions/' + first + '/activate', headers=self.csrf)
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(get_settings()['visit_delay_minutes'], 90)
        self.assertEqual(len(self.client.get('/api/admin/versions').json()), 2)

    def test_invalid_input_and_stale_draft_cannot_publish(self):
        self.login()
        invalid = self.client.post('/api/admin/catalog/preview', headers=self.csrf, json={'kind': 'csv', 'content': 'unexpected,columns\nwrong,rows'})
        self.assertEqual(invalid.status_code, 422)
        settings = defaults(); settings['discount_bands'] = [[20000, 3], [10000, 2]]
        self.assertEqual(self.client.post('/api/admin/settings/preview', headers=self.csrf, json=settings).status_code, 422)
        old = self.preview(); new = self.preview(HEADER + 'Moto,G35,8,128,18800,\n')
        self.assertEqual(self.publish(new).status_code, 200)
        self.assertEqual(self.publish(old).status_code, 409)

    def test_private_customer_export_and_status(self):
        config.NEW_CUSTOMERS_DIR.mkdir()
        identifier = 'a' * 32
        path = config.NEW_CUSTOMERS_DIR / 'customer.json'
        path.write_text(json.dumps({'customer_id': identifier, 'name': '=HYPERLINK("bad")', 'address': 'PRIVATE ADDRESS', 'status': 'visit_scheduled', 'timestamp': '2026-12-11T10:00:00+00:00'}))
        self.login()
        self.assertIn('PRIVATE ADDRESS', self.client.get('/api/admin/visits').text)
        export = self.client.get('/api/admin/visits/export')
        rows = list(csv.reader(io.StringIO(export.text.lstrip('\ufeff'))))
        self.assertTrue(rows[1][1].startswith("'="))
        updated = self.client.post('/api/admin/visits/' + identifier, headers=self.csrf, json={'status': 'visited'})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(json.loads(path.read_text())['status'], 'visited')


if __name__ == '__main__':
    unittest.main()
