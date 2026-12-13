"""Feishu event contract, privacy boundary and persistent delivery receipts."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from wsgiref.simple_server import WSGIRequestHandler, make_server

import feishu_bot as bot


class FeishuBot(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "receipts.db"
        self.db = bot.open_receipts(self.path)
        self.addCleanup(self.db.close)
        self.now = 1800000000
        self.users = bot.allowlist("ou_test")
        self.event = dict(type=bot.EVENT, sender_id="ou_test", sender_type="user", message_id="om_test",
                          create_time=str(self.now*1000), chat_type="p2p", message_type="text", content="订单 TEST")
        self.query = Mock(return_value={"rows":[{"order_no":"TEST","sku":"SKU","status":"已发货","qty":3,
                                                 "phone":"private"}]})
        self.reply = Mock()

    def handle(self, event):
        return bot.handle(event,self.users,self.db,self.query,self.reply,self.now)

    def test_private_filtered_lookup_and_persistent_dedupe(self):
        self.assertEqual(self.handle(self.event),"sent")
        self.query.assert_called_once_with("订单","TEST")
        mid, text, key = self.reply.call_args.args
        self.assertEqual(mid,"om_test")
        self.assertIn("3 件",text)
        self.assertNotIn("private",text)
        self.assertEqual(len(key),36)
        with contextlib.closing(bot.open_receipts(self.path)) as other:
            self.assertEqual(bot.handle(dict(self.event,event_id="other"),self.users,other,self.query,self.reply,self.now),"duplicate")
        self.assertEqual(self.reply.call_count,1)

    def test_reject_group_bot_unlisted_old_malformed(self):
        for changes in ({"sender_id":"ou_other"},{"chat_type":"group"},{"sender_type":"bot"},{"type":"other"},
                        {"create_time":str((self.now-86401)*1000)},{"create_time":"bad"},{"message_id":"bad"},
                        {"message_type":"file"},{"content":{}}):
            with self.subTest(changes=changes):
                self.assertEqual(self.handle(dict(self.event,**changes)),"ignored")
        self.assertFalse(self.reply.called)
        self.assertFalse(self.query.called)
        for value in ("","*","ou_test,*"):
            with self.assertRaises(ValueError):
                bot.allowlist(value)

    def test_unsupported_write_is_help_and_stock_is_exact(self):
        self.assertEqual(bot.answer("核销 TEST", self.query), bot.HELP)
        self.query.assert_not_called()
        self.query.return_value = {"rows":[dict(sku="SKU",warehouse="甲",owner="店",on_hand=None,reserved=0,available=None),
                                           dict(sku="OTHER")]}
        text = bot.answer("库存 SKU", self.query)
        self.assertIn("实存 待确认",text)
        self.assertNotIn("OTHER",text)

    def test_uncertain_delivery_uses_same_key_and_stops_after_restart(self):
        self.reply.side_effect = subprocess.TimeoutExpired(["lark-cli"],12)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.handle(self.event),"unconfirmed")
        self.assertEqual(self.reply.call_count,2)
        self.assertEqual(self.reply.call_args_list[0],self.reply.call_args_list[1])
        self.assertEqual(self.handle(self.event),"duplicate")

    def test_operational_errors_stay_private(self):
        self.query.side_effect = RuntimeError("private")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.handle(self.event),"sent")
        self.assertNotIn("private",self.reply.call_args.args[1])

    def test_reply_keeps_text_and_erp_secrets_out_of_process_arguments(self):
        result = subprocess.CompletedProcess([],0,stdout=json.dumps({"ok":True}))
        with patch.dict(os.environ,{"ERP_FEISHU_ERP_PASSWORD":"test-fixture"}), patch.object(subprocess,"run",return_value=result) as run:
            bot.reply_lark("om_test","私密业务回复","unique")
        args = run.call_args.args[0]
        self.assertNotIn("私密业务回复",args)
        self.assertEqual(run.call_args.kwargs["input"],"私密业务回复")
        self.assertEqual(args[args.index("--as")+1],"bot")
        self.assertNotIn("ERP_FEISHU_ERP_PASSWORD",run.call_args.kwargs["env"])

    def test_scoped_mobile_and_desktop_entry(self):
        settings={"ERP_FEISHU_AGENT_SCOPES":json.dumps({"ou_test":["ads"]}),
                  "ERP_FEISHU_REPORT_OPEN_IDS":"ou_test","ERP_FEISHU_WEB_URL":"https://erp.example.com"}
        with patch.dict(os.environ,settings):
            for i,cmd in enumerate(["订单 TEST","库存 SKU","商品 SKU","经营汇总","分销 待认领"]):
                self.handle(dict(self.event,content=cmd,message_id=f"om_scope{i}"))
                self.assertIn("未开通",self.reply.call_args.args[1])
            self.query.assert_not_called()
            self.query.return_value=dict(answer="日报",tools=["get_ad_report"],
                detail=dict(date="2026-12-11",balance_date="2026-12-11",client="private"))
            self.handle(dict(self.event,content="广告 昨天的消耗",message_id="om_ads"))
            self.query.assert_called_once_with("ads","昨天的消耗")
            reply=self.reply.call_args.args[1]
            self.assertIn("https://erp.example.com/#ads?date=2026-12-11&balance_date=2026-12-11",reply)
            self.assertNotIn("private",reply)
            self.assertNotIn("分销",bot.agent_reply("ou_test","菜单",self.query))
            self.assertIn("未开通",bot.agent_reply("ou_other","菜单",self.query))
            os.environ["ERP_FEISHU_AGENT_SCOPES"]=json.dumps({"ou_test":["distribution"]})
            self.assertIn("未开通",bot.agent_reply("ou_test","余额预警",self.query))
            self.assertIn("未开通",bot.agent_reply("ou_test","广告 返点",self.query))

    def test_exact_lookup_through_running_erp_and_viewer_only(self):
        import secrets
        import server
        password = secrets.token_urlsafe()
        env = {"ERP_DEMO":"1","ERP_DB":str(self.path.with_name("demo.sqlite3")),
               "ERP_FEISHU_ERP_USER":"bot-reader","ERP_FEISHU_ERP_PASSWORD":password}
        class Silent(WSGIRequestHandler):
            def log_message(self,*args):
                pass
        with patch.dict(os.environ,env):
            server.initialize()
            with contextlib.closing(server.connect()) as db, db:
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                           ("bot-reader",server.hash_password(password)))
                order = db.execute("SELECT order_no FROM tr_orders LIMIT 1").fetchone()[0]
                sku = db.execute("SELECT sku FROM tr_stock LIMIT 1").fetchone()[0]
                product = db.execute("SELECT sku,name FROM product_library LIMIT 1").fetchone()
            with make_server("127.0.0.1",0,server.application,handler_class=Silent) as http:
                with patch.dict(os.environ,{"ERP_URL":f"http://127.0.0.1:{http.server_port}","ERP_SECURE_COOKIE":"0"}):
                    thread = threading.Thread(target=http.serve_forever,daemon=True)
                    thread.start()
                    try:
                        for index, command in enumerate(("订单 "+order,"库存 "+sku,"商品 "+product["sku"])):
                            event = dict(self.event,message_id=f"om_live{index}",content=command)
                            self.assertEqual(bot.handle(event,self.users,self.db,bot.query_erp,self.reply,self.now),"sent")
                            self.assertIn(command,self.reply.call_args.args[1])
                        self.assertIn(product["name"],self.reply.call_args.args[1])
                        self.assertIn("修订 0",self.reply.call_args.args[1])
                        with patch.dict(os.environ,{"ERP_FEISHU_AGENT_SCOPES":json.dumps({"ou_test":["distribution","ads"]})}):
                            for i,(cmd,expected) in enumerate([("广告 昨天的消耗","广告日报"),("分销 有哪些待认领订单","待认领")]):
                                event=dict(self.event,message_id=f"om_dual{i}",content=cmd)
                                self.assertEqual(bot.handle(event,self.users,self.db,bot.query_erp,self.reply,self.now),"sent")
                                self.assertIn(expected,self.reply.call_args.args[1])
                        with contextlib.closing(server.connect()) as db, db:
                            db.execute("UPDATE erp_users SET role='admin' WHERE name='bot-reader'")
                        with self.assertRaisesRegex(ValueError,"只读"):
                            bot.query_erp("订单", order)
                    finally:
                        http.shutdown()
                        thread.join()
