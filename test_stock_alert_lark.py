"""Mock only. No CLI configuration, contacts or network access are required."""
import json
import os
import subprocess
import unittest
from unittest.mock import patch

from stock_alert_lark import MAX_PAGES, preflight, send_card


APP = 'cli_12345678abcdefab'
CHAT = 'oc_' + 'a' * 32
EVENT = 'km-stock-test-01'
CARD = {'fixture': '合成测试数据'}
WHO = dict(profile='km-stock', appId=APP, brand='feishu', identity='bot', available=True)
GROUP = dict(chat_id=CHAT, external=False, chat_status='normal')
RECEIPT = dict(chat_id=CHAT, message_id='om_example')
PREFIX = ['lark-cli', '--profile', 'km-stock']


def output(data):
    return subprocess.CompletedProcess([], 0, json.dumps(data))


def success(data, **flags):
    return output(dict({'ok': True, 'identity': 'bot', 'data': data}, **flags))


def page(*groups, token=''):
    return success(dict(chats=groups, has_more=bool(token), page_token=token))


class LarkBotTests(unittest.TestCase):
    def setUp(self):
        mock = patch('stock_alert_lark.subprocess.run')
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def test_validate_before_spawning_cli(self):
        for bad in ('', None, 'cli_123', APP + '\n', '--app-id', ' ' + APP):
            with self.assertRaises(ValueError):
                preflight(bad, CHAT)
        for bad in ('', CHAT[:-1], 'ou_' + 'a' * 32, CHAT + '\n', None, '--user-id'):
            with self.assertRaises(ValueError):
                preflight(APP, bad)
            with self.assertRaises(ValueError):
                send_card(bad, CARD, EVENT)
        for bad in ('', None, '-inject', 'a' * 51, EVENT + '\n'):
            with self.assertRaises(ValueError):
                send_card(CHAT, CARD, bad)
        for bad in (None, [], {}, {'x': float('nan')}, {'x': object()}, {'x': '货' * 11000}):
            with self.assertRaises(ValueError):
                send_card(CHAT, bad, EVENT)
        with self.assertRaises(ValueError):
            send_card(CHAT, CARD, EVENT, dry_run='false')
        self.run.assert_not_called()

    def test_preflight_follows_cursor_and_pins_bot(self):
        self.run.side_effect = [output(WHO), page(dict(GROUP, chat_id='other'), token='ab=='),
                                page(GROUP)]
        self.assertIsNone(preflight(APP, CHAT))
        listing = PREFIX + ['im', '+chat-list', '--as', 'bot', '--page-size', '100', '--format', 'json']
        self.assertEqual([call.args[0] for call in self.run.call_args_list], [
            PREFIX + ['whoami', '--as', 'bot', '--json'], listing, listing + ['--page-token', 'ab==']])

    def test_identity_failures_do_not_read_group_list(self):
        for override in (dict(profile='other'), dict(brand='lark'), dict(appId='other'),
                         dict(identity='user'), dict(available=1), dict(available=False), dict(ok=False)):
            self.run.reset_mock()
            self.run.return_value = output(dict(WHO, **override))
            with self.assertRaises(ValueError):
                preflight(APP, CHAT)
            self.assertEqual(self.run.call_count, 1)

    def test_external_inactive_missing_or_ambiguous_groups_rejected(self):
        for invalid in (page(), page(GROUP, GROUP), page(dict(GROUP, external=True)),
                        page(dict(GROUP, external=0)), page(dict(GROUP, chat_status='dissolved')),
                        page({'chat_id': CHAT}), page(None), success(dict(chats=None)),
                        success(dict(chats=[GROUP]), identity='user'), success(dict(chats=[GROUP]), ok=1)):
            self.run.side_effect = [output(WHO), invalid]
            with self.assertRaises(ValueError):
                preflight(APP, CHAT)

    def test_bounded_pagination(self):
        for pages in ([page(token='repeated')] * 2, [page(token=str(i)) for i in range(MAX_PAGES)],
                      [success(dict(chats=[], has_more=True))]):
            self.run.reset_mock()
            self.run.side_effect = [output(WHO)] + pages
            with self.assertRaises(ValueError):
                preflight(APP, CHAT)
            self.assertEqual(self.run.call_count, 1 + len(pages))

    def test_send_uses_stdin_and_scrubbed_environment(self):
        self.run.return_value = success(RECEIPT)
        env = {'PATH': '/bin', 'HOME': '/home/test', 'LANG': 'C', 'ERP_KEY': 'sensitive',
               'LARKSUITE_CLI_CONFIG_DIR': '/other', 'HTTP_PROXY': 'other'}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(send_card(CHAT, CARD, EVENT), 'om_example')
        args, kwargs = self.run.call_args
        self.assertEqual(args[0], PREFIX + ['im', '+messages-send', '--as', 'bot', '--chat-id', CHAT,
                         '--msg-type', 'interactive', '--content', '-', '--idempotency-key', EVENT, '--json'])
        self.assertEqual(json.loads(kwargs['input']), CARD)
        self.assertEqual(set(kwargs['env']), {'PATH', 'HOME', 'LANG', 'LARKSUITE_CLI_NO_UPDATE_NOTIFIER',
                                               'LARKSUITE_CLI_NO_SKILLS_NOTIFIER'})
        self.assertGreater(kwargs['timeout'], 0)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        self.assertEqual(self.run.call_count, 1)

    def test_dry_run_checks_target_payload_and_operation(self):
        body = dict(receive_id=CHAT, msg_type='interactive', uuid=EVENT,
                    content=json.dumps(CARD, ensure_ascii=False, separators=(',', ':')))
        api = dict(method='POST', url='/open-apis/im/v1/messages',
                   params={'receive_id_type': 'chat_id'}, body=body)
        data = dict(api=[api])
        self.run.return_value = success(data, dry_run=True)
        self.assertIsNone(send_card(CHAT, CARD, EVENT, dry_run=True))
        bad_calls = [dict(api, body=dict(body, **change)) for change in
                     (dict(receive_id='other'), dict(content='-'), dict(uuid='other'))]
        bad_calls.extend([dict(api, method='GET'), dict(api, url='/other'), dict(api, params={})])
        for invalid in ([success(data), success(RECEIPT), success(dict(api=[api, api]), dry_run=True)]
                        + [success(dict(api=[bad]), dry_run=True) for bad in bad_calls]):
            self.run.return_value = invalid
            with self.assertRaises(ValueError):
                send_card(CHAT, CARD, EVENT, dry_run=True)
        for call in self.run.call_args_list:
            self.assertIn('--dry-run', call.args[0])

    def test_invalid_or_uncertain_receipts_never_count_as_sent(self):
        for result in (success(RECEIPT, ok=1), success(RECEIPT, dry_run=True), success(RECEIPT, identity='user'),
                       success(dict(RECEIPT, chat_id='other')), success(dict(RECEIPT, message_id='')),
                       success(dict(RECEIPT, message_id='\n')), success({}), output(RECEIPT),
                       output({'ok': False, 'error': 'private'}), output(None),
                       subprocess.CompletedProcess([], 1, 'private'), subprocess.CompletedProcess([], 0, 'private')):
            self.run.return_value = result
            with self.assertRaises(ValueError) as exc:
                send_card(CHAT, CARD, EVENT)
            self.assertNotIn('private', str(exc.exception))

    def test_errors_redacted_no_automatic_retry(self):
        for failure in (FileNotFoundError('private'), OSError('private'), subprocess.TimeoutExpired('private', 1)):
            self.run.reset_mock()
            self.run.side_effect = failure
            with self.assertRaises(ValueError) as exc:
                send_card(CHAT, CARD, EVENT)
            self.assertNotIn('private', str(exc.exception))
            self.assertEqual(self.run.call_count, 1)


if __name__ == '__main__':
    unittest.main()
