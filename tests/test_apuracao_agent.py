import gc
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import portal_server as portal


class QuietHandler(portal.PortalHandler):
    def log_message(self, _format, *_args):
        pass


class AgentTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='portal-agent-test-', ignore_cleanup_errors=True)
        root = Path(self.folder.name)
        self.saved_paths = (portal.DB_PATH, portal.MEDIA_DIR, portal.APURACAO_DIR)
        self.saved_job = dict(portal._apuracao_job)
        portal.DB_PATH = root / 'portal.db'
        portal.MEDIA_DIR = root / 'media'
        portal.APURACAO_DIR = root / 'apuracao'
        portal.APURACAO_DIR.mkdir()
        db = portal.connection()
        db.execute('DELETE FROM sessions')
        db.execute('DELETE FROM user_screens')
        db.execute('DELETE FROM users')
        for user_id, name, role in (
            ('admin', 'Administrador', 'admin'),
            ('manager', 'Gerente', 'user'),
            ('member', 'Pessoa da Apuração', 'user'),
            ('inactive', 'Pessoa Inativa', 'user'),
            ('outsider', 'Pessoa Sem Acesso', 'user'),
        ):
            db.execute(
                'INSERT INTO users(id, username, display_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                (user_id, user_id, name, portal.hash_password('synthetic-only-test'), role, portal.now_iso()),
            )
            db.execute(
                'INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)',
                (f'token-{user_id}', user_id, portal.now_iso()),
            )
        db.execute(
            'INSERT INTO users(id, username, display_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            ('seed-blocker', 'KAYNAN', 'KAYNAN', portal.hash_password('synthetic-only-test'), 'user', portal.now_iso()),
        )
        db.execute("UPDATE users SET management = 1 WHERE id = 'manager'")
        db.execute("UPDATE users SET active = 0 WHERE id IN ('inactive', 'seed-blocker')")
        db.execute("INSERT INTO user_screens(user_id, screen_id) VALUES ('member', 'apuracaoScreen')")
        db.execute("INSERT INTO user_screens(user_id, screen_id) VALUES ('inactive', 'apuracaoScreen')")
        db.commit()
        db.close()
        self.db = portal.connection()

    def tearDown(self):
        self.db.close()
        with portal._apuracao_job_lock:
            portal._apuracao_job.clear()
            portal._apuracao_job.update(self.saved_job)
        portal.DB_PATH, portal.MEDIA_DIR, portal.APURACAO_DIR = self.saved_paths
        gc.collect()
        self.folder.cleanup()

    def enable(self, mode='all_apuracao', ids=()):
        self.db.execute(
            "UPDATE agent_settings SET enabled = 1, recipient_mode = ?, recipient_ids_json = ? WHERE agent_key = 'apuracao_auto'",
            (mode, json.dumps(list(ids))),
        )
        self.db.commit()

    def add_run(self, run_id='run-1', mode='auto', status='done', file_state='valid'):
        if file_state == 'valid':
            path = portal.APURACAO_DIR / f'{run_id}.xlsx'
            path.write_bytes(b'synthetic-xlsx')
        elif file_state == 'outside':
            path = Path(self.folder.name) / 'outside.xlsx'
            path.write_bytes(b'synthetic-xlsx')
        else:
            path = portal.APURACAO_DIR / f'{run_id}-missing.xlsx'
        self.db.execute(
            """INSERT INTO apuracao_runs(
                id, competencia, competencia_label, mode, status, started_at, finished_at,
                total_empresas, pagas, file_path, created_by
            ) VALUES (?, 'Novembro/2026', 'Novembro/2026', ?, ?, ?, ?, 10, 7, ?, 'Teste')""",
            (run_id, mode, status, portal.now_iso(), portal.now_iso() if status != 'running' else None, str(path)),
        )
        self.db.commit()
        return run_id

    def notification_count(self):
        return self.db.execute('SELECT COUNT(*) FROM agent_notifications').fetchone()[0]


class AgentDeliveryTests(AgentTestCase):
    def test_seed_is_disabled_and_existing_configuration_survives_reconnection(self):
        config = portal.apuracao_agent_config(self.db)
        self.assertFalse(config['enabled'])
        self.assertEqual(config['recipientMode'], 'all_apuracao')
        self.enable('custom', ['member'])
        other = portal.connection()
        try:
            saved = portal.apuracao_agent_config(other)
            self.assertTrue(saved['enabled'])
            self.assertEqual(saved['recipientIds'], ['member'])
        finally:
            other.close()

    def test_recipients_are_active_and_currently_authorized(self):
        self.assertEqual(
            {person['id'] for person in portal.apuracao_agent_people(self.db)},
            {'admin', 'manager', 'member'},
        )
        self.enable('custom', ['member', 'inactive', 'outsider', 'missing'])
        self.assertEqual(
            [person['id'] for person in portal.apuracao_agent_recipients(self.db)],
            ['member'],
        )

    def test_disabled_agent_does_not_deliver(self):
        self.add_run()
        self.assertEqual(portal.apuracao_agent_deliver(self.db, 'run-1')['reason'], 'disabled')
        self.assertEqual(self.notification_count(), 0)

    def test_only_auto_done_runs_are_delivered(self):
        self.enable()
        for index, (mode, status) in enumerate((('manual', 'done'), ('auto', 'running'), ('auto', 'error'))):
            run_id = self.add_run(f'run-{index}', mode=mode, status=status)
            self.assertEqual(portal.apuracao_agent_deliver(self.db, run_id)['reason'], 'run_unavailable')
        self.assertEqual(self.notification_count(), 0)

    def test_missing_or_outside_file_is_not_delivered(self):
        self.enable()
        self.add_run('missing', file_state='missing')
        self.add_run('outside', file_state='outside')
        self.assertEqual(portal.apuracao_agent_deliver(self.db, 'missing')['reason'], 'file_unavailable')
        self.assertEqual(portal.apuracao_agent_deliver(self.db, 'outside')['reason'], 'file_unavailable')
        self.assertEqual(self.notification_count(), 0)

    def test_delivery_is_internal_idempotent_and_preserves_read_state(self):
        self.enable()
        self.add_run()
        first = portal.apuracao_agent_deliver(self.db, 'run-1')
        self.assertEqual(first, {'delivered': 3, 'reason': 'done'})
        rows = self.db.execute('SELECT user_id FROM agent_notifications ORDER BY user_id').fetchall()
        self.assertEqual([row['user_id'] for row in rows], ['admin', 'manager', 'member'])
        stored = self.db.execute('SELECT payload_json FROM agent_notifications LIMIT 1').fetchone()
        self.assertEqual(json.loads(stored['payload_json']), {'runId': 'run-1', 'competencia': 'Novembro/2026'})
        self.assertNotIn('file_path', stored['payload_json'])
        admin_notice = self.db.execute("SELECT id FROM agent_notifications WHERE user_id = 'admin'").fetchone()
        self.assertEqual(portal.apuracao_agent_mark_read(self.db, 'admin', [admin_notice['id']]), 1)
        seen_at = self.db.execute('SELECT seen_at FROM agent_notifications WHERE id = ?', (admin_notice['id'],)).fetchone()[0]
        self.assertEqual(portal.apuracao_agent_deliver(self.db, 'run-1')['delivered'], 0)
        self.assertEqual(self.notification_count(), 3)
        self.assertEqual(self.db.execute('SELECT seen_at FROM agent_notifications WHERE id = ?', (admin_notice['id'],)).fetchone()[0], seen_at)
        audit = self.db.execute("SELECT status, message FROM automation_runs WHERE routine = 'apuracao_agent'").fetchone()
        self.assertEqual(audit['status'], 'done')

    def test_custom_delivery_revalidates_permissions(self):
        self.enable('custom', ['member'])
        self.add_run()
        self.db.execute("DELETE FROM user_screens WHERE user_id = 'member'")
        self.db.commit()
        self.assertEqual(portal.apuracao_agent_deliver(self.db, 'run-1')['reason'], 'no_recipients')
        self.assertEqual(self.notification_count(), 0)

    def test_notifications_are_isolated_and_pruned_runs_are_unavailable(self):
        self.enable()
        self.add_run()
        portal.apuracao_agent_deliver(self.db, 'run-1')
        admin_items = portal.apuracao_agent_notifications(self.db, 'admin')
        member_items = portal.apuracao_agent_notifications(self.db, 'member')
        self.assertEqual(len(admin_items), 1)
        self.assertEqual(len(member_items), 1)
        self.assertTrue(admin_items[0]['available'])
        self.assertEqual(portal.apuracao_agent_mark_read(self.db, 'member', [admin_items[0]['id']]), 0)
        self.db.execute("DELETE FROM apuracao_runs WHERE id = 'run-1'")
        self.db.commit()
        stale = portal.apuracao_agent_notifications(self.db, 'admin')[0]
        self.assertFalse(stale['available'])
        self.assertEqual(stale['competencia'], 'Novembro/2026')
        self.assertEqual(stale['runId'], 'run-1')

    def test_admin_test_goes_only_to_the_requested_account(self):
        portal.apuracao_agent_send_test(self.db, 'admin')
        rows = self.db.execute('SELECT user_id FROM agent_notifications').fetchall()
        self.assertEqual([row['user_id'] for row in rows], ['admin'])
        item = portal.apuracao_agent_notifications(self.db, 'admin')[0]
        self.assertTrue(item['test'])
        self.assertEqual(item['runId'], '')
        self.assertFalse(item['available'])
        self.assertEqual(portal.apuracao_agent_notifications(self.db, 'member'), [])

    def test_delivery_batch_rolls_back_if_one_insert_fails(self):
        self.enable()
        self.add_run()
        self.db.execute(
            """CREATE TRIGGER reject_member BEFORE INSERT ON agent_notifications
               WHEN NEW.user_id = 'member' BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"""
        )
        self.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            portal.apuracao_agent_deliver(self.db, 'run-1')
        self.assertEqual(self.notification_count(), 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM automation_runs WHERE routine = 'apuracao_agent'").fetchone()[0], 0)

    def test_worker_keeps_completed_run_when_delivery_fails(self):
        self.enable()
        self.add_run('worker-run', status='running', file_state='missing')
        row = {
            'documento': '12345678000195', 'vencimento': '10/11/2026', 'valor': 100.0,
            'dataCredito': '', 'grupo': 'GRUPO TESTE', 'tipoPagamento': 'MENSALIDADE',
            'cliente': 'Empresa Teste', 'vidas': '1', 'competencia': 'Novembro/2026',
        }

        def fake_sheet(run_id):
            path = portal.APURACAO_DIR / f'{run_id}.xlsx'
            path.write_bytes(b'synthetic-xlsx')
            return path

        with patch.object(portal.s4e, 'ensure_session', return_value=object()), \
                patch.object(portal.s4e, 'fetch_faturamento_rows', side_effect=lambda *_args, **_kwargs: [row]), \
                patch.object(portal.s4e, 'attach_faturamento_nf_links'), \
                patch.object(portal, 'apuracao_gerar_planilha', side_effect=fake_sheet), \
                patch.object(portal, 'apuracao_agent_deliver', side_effect=RuntimeError('synthetic delivery failure')), \
                patch('builtins.print'):
            portal._apuracao_worker('worker-run', 'Novembro/2026', 'Teste')
        run = self.db.execute("SELECT status, error, file_path FROM apuracao_runs WHERE id = 'worker-run'").fetchone()
        self.assertEqual(run['status'], 'done')
        self.assertIsNone(run['error'])
        self.assertTrue(run['file_path'])
        job = portal.apuracao_job_status()
        self.assertFalse(job['running'])
        self.assertEqual(job['phase'], 'fim')
        audit = self.db.execute("SELECT status FROM automation_runs WHERE routine = 'apuracao_agent'").fetchone()
        self.assertEqual(audit['status'], 'error')


class AgentEndpointTests(AgentTestCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    def request(self, path, token=None, payload=None, method=None):
        headers = {}
        data = None
        if token:
            headers['Authorization'] = f'Bearer {token}'
        if payload is not None:
            data = json.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, body, headers = error.code, error.read(), error.headers
            error.close()
            return status, body, headers

    def json_request(self, path, token=None, payload=None, method=None):
        status, body, _headers = self.request(path, token, payload, method)
        return status, json.loads(body.decode('utf-8'))

    def test_configuration_is_admin_only_and_validates_selection(self):
        self.assertEqual(self.json_request('/api/apuracao/agent/config')[0], 401)
        self.assertEqual(self.json_request('/api/apuracao/agent/config', 'token-member')[0], 403)
        status, data = self.json_request('/api/apuracao/agent/config', 'token-admin')
        self.assertEqual(status, 200)
        self.assertFalse(data['config']['enabled'])
        self.assertEqual(data['schedule']['hours'], [8, 12, 16])
        self.assertEqual(self.json_request('/api/apuracao/agent/config', 'token-member', {}, 'POST')[0], 403)
        self.assertEqual(self.json_request('/api/apuracao/agent/config', 'token-admin', {'enabled': True, 'recipientMode': 'invalid'}, 'POST')[0], 400)
        self.assertEqual(self.json_request('/api/apuracao/agent/config', 'token-admin', {'enabled': True, 'recipientMode': 'custom', 'recipientIds': []}, 'POST')[0], 400)
        status, data = self.json_request('/api/apuracao/agent/config', 'token-admin', {
            'enabled': True, 'recipientMode': 'custom', 'recipientIds': ['member', 'outsider', 'inactive'],
        }, 'POST')
        self.assertEqual(status, 200)
        self.assertEqual(data['ignored'], 2)
        self.assertEqual([person['id'] for person in data['recipients']], ['member'])

    def test_test_endpoint_and_notifications_respect_user_isolation(self):
        self.assertEqual(self.json_request('/api/apuracao/agent/test', 'token-member', {}, 'POST')[0], 403)
        status, data = self.json_request('/api/apuracao/agent/test', 'token-admin', {}, 'POST')
        self.assertEqual(status, 200)
        self.assertEqual(data['delivered'], 1)
        status, admin_items = self.json_request('/api/apuracao/agent/notifications', 'token-admin')
        self.assertEqual(status, 200)
        self.assertEqual(admin_items['unread'], 1)
        self.assertTrue(admin_items['notifications'][0]['test'])
        status, member_items = self.json_request('/api/apuracao/agent/notifications', 'token-member')
        self.assertEqual(status, 200)
        self.assertEqual(member_items['notifications'], [])
        self.assertEqual(self.json_request('/api/apuracao/agent/notifications', 'token-outsider')[0], 403)
        notice_id = admin_items['notifications'][0]['id']
        status, blocked = self.json_request('/api/apuracao/agent/notifications/read', 'token-member', {'ids': [notice_id]}, 'POST')
        self.assertEqual(status, 200)
        self.assertEqual(blocked['updated'], 0)
        status, read = self.json_request('/api/apuracao/agent/notifications/read', 'token-admin', {'ids': [notice_id]}, 'POST')
        self.assertEqual(status, 200)
        self.assertEqual(read['updated'], 1)
        self.assertEqual(read['unread'], 0)

    def test_download_from_result_still_requires_apuracao_permission(self):
        self.enable()
        self.add_run('download-run')
        portal.apuracao_agent_deliver(self.db, 'download-run')
        self.assertEqual(self.request('/api/apuracao/planilha?run=download-run', 'token-outsider')[0], 403)
        status, body, headers = self.request('/api/apuracao/planilha?run=download-run', 'token-member')
        self.assertEqual(status, 200)
        self.assertEqual(body, b'synthetic-xlsx')
        self.assertIn('attachment', headers['Content-Disposition'])


if __name__ == '__main__':
    unittest.main()
