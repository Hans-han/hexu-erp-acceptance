"""Exercise the bot boundary without contacting Feishu or reading live ERP data."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import feishu_bot as bot
from feishu_cards import render


def urls(card):
    return [column["elements"][0]["behaviors"][0]["default_url"]
            for column in card["body"]["elements"][1]["columns"]]


ROOT = "https://erp.example.org/auth/feishu/start?view="


@patch.dict(os.environ, {"ERP_FEISHU_AGENT_SCOPES": '{"ou_test":["ads"]}',
                         "ERP_FEISHU_WEB_URL": "https://erp.example.org/",
                         "ERP_FEISHU_CARDS": "1"}, clear=True)
class Cards(unittest.TestCase):
    def test_private_only_and_retry(self):
        event = dict(type=bot.EVENT, message_type="text", sender_type="user", chat_type="p2p",
                     sender_id="ou_test", message_id="om_first", create_time="1800000000000",
                     content="昨天的广告消耗")
        query = Mock(return_value=dict(answer="模拟日报", tools=["get_ad_report"],
                                       detail=dict(date="2026-12-11", balance_date="2026-12-10",
                                                   client="不应出现在按钮地址")))
        with tempfile.TemporaryDirectory() as root, patch.object(subprocess, "run") as run:
            db = bot.open_receipts(Path(root) / "bot.db")
            try:
                def send(**kw):
                    return bot.handle(dict(event, **kw), {"ou_test"}, db, query, bot.reply_lark, 1800000000)
                self.assertEqual(send(chat_type="group"), "ignored")
                self.assertEqual(send(sender_id="ou_other"), "ignored")
                query.assert_not_called()
                run.assert_not_called()
                run.side_effect = [subprocess.TimeoutExpired("lark-cli", 12),
                                   subprocess.CompletedProcess([], 0, '{"ok":true}')]
                self.assertEqual(send(), "sent")
                self.assertEqual(send(), "duplicate")
            finally:
                db.close()
            query.assert_called_once_with("ads", "昨天的广告消耗")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0], run.call_args_list[1])
            args = run.call_args.args[0]
            self.assertEqual(args[:11], ["lark-cli", "im", "+messages-reply", "--as", "bot",
                                        "--message-id", "om_first", "--msg-type", "interactive", "--content", "-"])
            self.assertNotIn("模拟日报", str(args))
            self.assertNotIn("ERP_FEISHU_AGENT_SCOPES", run.call_args.kwargs["env"])
            card = json.loads(run.call_args.kwargs["input"])
            self.assertEqual(urls(card), [ROOT+"ads&date=2026-12-11&balance_date=2026-12-10", ROOT+"mobile"])
            self.assertFalse(card["config"]["enable_forward"])
            self.assertNotIn("不应出现在按钮地址", str(card))

    def test_scopes_and_menu(self):
        query = Mock()
        reply = bot.agent_reply("ou_test", "帮助", query)
        self.assertEqual(urls(reply), [ROOT+"mobile"])
        self.assertNotIn("分销", str(reply))
        self.assertIn("未开通", bot.agent_reply("ou_test", "订单 1", query))
        self.assertIn("未开通", bot.agent_reply("ou_other", "帮助", query))
        query.assert_not_called()
        query.return_value = {"date":"2026-12-12", "balance_date":"2026-12-12", "rows":[]}
        self.assertEqual(urls(bot.agent_reply("ou_test", "余额预警", query))[0],
                         ROOT+"ads&date=2026-12-12&balance_date=2026-12-12")

    def test_untrusted_values_are_only_plain_text(self):
        os.environ["ERP_FEISHU_AGENT_SCOPES"] = '{"ou_test":["distribution"]}'
        sku = '[查看](https://other.example/)'
        query = Mock(return_value={"rows":[{"order_no":"TEST","sku":sku,"qty":1,"status":"发货"}]})
        card = bot.agent_reply("ou_test", "订单 TEST", query)
        self.assertEqual(urls(card), [ROOT+"orders", ROOT+"mobile"])
        body = card["body"]["elements"][0]["text"]
        self.assertEqual(body["tag"], "plain_text")
        self.assertIn(sku, body["content"])
        self.assertEqual(urls(render("x", "//evil")), [ROOT+"mobile"])
        self.assertEqual(urls(render("x", "ads", dict(date="2026-02-30", balance_date="x&view=admin")))[0],
                         ROOT+"ads")

    def test_disabled_or_bad_origin_falls_back_to_text(self):
        with patch.dict(os.environ, ERP_FEISHU_CARDS="0"):
            self.assertEqual(render("ok", "ads"), "ok")
        for origin in ("", "http://localhost", "https://u:p@example.org", "https://erp.example.org/?x"):
            with patch.dict(os.environ, ERP_FEISHU_WEB_URL=origin):
                self.assertEqual(render("ok", "ads"), "ok")
