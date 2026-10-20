import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from google.auth.exceptions import RefreshError, TransportError
from src import sync


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'authorized_user.json'
        self.info = {'client_id': 'test', 'client_secret': 'test', 'refresh_token': 'test'}
        self.path.write_text(json.dumps(self.info), encoding='utf-8')
        self.creds = Mock(valid=False, refresh_token='new-refresh')
        self.creds.to_json.return_value = json.dumps({'refresh_token': 'new-refresh'})
        self.loader = patch.object(sync.Credentials, 'from_authorized_user_info', return_value=self.creds).start()
        self.authorize = patch.object(sync.gspread, 'authorize').start()
        self.flow_factory = patch('google_auth_oauthlib.flow.InstalledAppFlow.from_client_config').start()
        self.addCleanup(patch.stopall)

    def test_refreshes_invalid_credentials_even_without_expired_flag(self):
        self.creds.expired = False
        sync.get_google_sheets_client(str(self.path))
        self.creds.refresh.assert_called_once()
        self.assertEqual(json.loads(self.path.read_text())['refresh_token'], 'new-refresh')
        self.flow_factory.assert_not_called()

    def test_valid_token_needs_no_refresh(self):
        self.creds.valid = True
        sync.get_google_sheets_client(str(self.path))
        self.creds.refresh.assert_not_called()

    def test_revoked_token_requires_explicit_reconnect(self):
        before = self.path.read_bytes()
        self.creds.refresh.side_effect = RefreshError('invalid_grant', {'error': 'invalid_grant'})
        with self.assertRaisesRegex(sync.ReauthorizationRequired, '--reauthorize'):
            sync.get_google_sheets_client(str(self.path))
        self.assertEqual(self.path.read_bytes(), before)
        self.authorize.assert_not_called()
        self.flow_factory.assert_not_called()

    def test_network_failure_preserves_token_without_reconnecting(self):
        before = self.path.read_bytes()
        self.creds.refresh.side_effect = TransportError('proxy unreachable')
        with self.assertRaises(TransportError):
            sync.get_google_sheets_client(str(self.path))
        self.assertEqual(self.path.read_bytes(), before)
        self.flow_factory.assert_not_called()

    def test_other_refresh_errors_are_not_misclassified(self):
        self.creds.refresh.side_effect = RefreshError('temporarily_unavailable')
        with self.assertRaises(RefreshError):
            sync.get_google_sheets_client(str(self.path))

    def test_explicit_missing_file_does_not_fall_back(self):
        with self.assertRaises(FileNotFoundError):
            sync.get_google_sheets_client(str(self.path.parent / 'missing.json'))
        self.loader.assert_not_called()

    def test_reconnect_reuses_client_and_saves_only_after_success(self):
        flow = self.flow_factory.return_value
        flow.run_local_server.return_value = self.creds
        sync.get_google_sheets_client(str(self.path), reauthorize=True)
        cfg = self.flow_factory.call_args.args[0]
        self.assertEqual(cfg['installed']['client_id'], 'test')
        self.assertEqual(flow.run_local_server.call_args.kwargs['timeout_seconds'], 180)
        self.assertEqual(json.loads(self.path.read_text())['refresh_token'], 'new-refresh')

    def test_failed_consent_preserves_token(self):
        before = self.path.read_bytes()
        self.flow_factory.return_value.run_local_server.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            sync.get_google_sheets_client(str(self.path), reauthorize=True)
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_refresh_token_preserves_old_file(self):
        before = self.path.read_bytes()
        self.creds.refresh_token = None
        self.flow_factory.return_value.run_local_server.return_value = self.creds
        with self.assertRaises(sync.ReauthorizationRequired):
            sync.get_google_sheets_client(str(self.path), reauthorize=True)
        self.assertEqual(self.path.read_bytes(), before)

    def test_service_account_uses_its_own_authentication(self):
        self.path.write_text('{"type": "service_account"}')
        with patch('google.oauth2.service_account.Credentials.from_service_account_info', return_value=self.creds) as loader:
            sync.get_google_sheets_client(str(self.path))
            loader.assert_called_once()
            self.loader.assert_not_called()
            self.creds.refresh.assert_called_once()

    def test_cli_reconnect_does_not_touch_spreadsheet(self):
        with patch.object(sync.sys, 'argv', ['sync.py', '--reauthorize']), patch.object(sync, 'load_config') as config, patch.object(sync, 'setup_logging', return_value=(None, None)), patch.object(sync, 'get_google_sheets_client') as client, patch.object(sync, 'get_ticktick_tasks') as tasks:
            sync.main()
            client.assert_called_once_with(config.return_value.credentials_path, reauthorize=True)
            client.return_value.open_by_key.assert_not_called()
            tasks.assert_not_called()

    def test_cli_revoked_token_exits_with_actionable_code(self):
        with patch.object(sync.sys, 'argv', ['sync.py', '--no-pause']), patch.object(sync, 'load_config'), patch.object(sync, 'setup_logging', return_value=(None, None)), patch.object(sync, 'get_google_sheets_client', side_effect=sync.ReauthorizationRequired('Reconnect')), patch.object(sync, 'get_ticktick_tasks') as tasks:
            with self.assertRaises(SystemExit) as result:
                sync.main()
            self.assertEqual(result.exception.code, 2)
            tasks.assert_not_called()


if __name__ == '__main__':
    unittest.main()
