import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from urllib.error import HTTPError

import ads
import jobs
import ocean_center as center
import trade
import wallet_sync


class Response(io.BytesIO):
    def getcode(self):
        return 200


class OceanCenterTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        for module in (trade,ads,jobs):
            module.init(self.db)
        self.ad=json.loads(Path(__file__).with_name("advertiser.example.json").read_text())
        self.agent=dict(channel="spend",agent_id="99",account_ids=["10000002"],unit="fen",eligible_field="cash_cost")
        self.qc=dict(self.ad,channel="qianchuan_spend")
        self.balance=dict(self.ad,channel="account_balance")
        self.wallet=dict(channel="wallet",account_id="99",account_type="AGENT",wallets={"81":"W"},
                         mapping=dict(records="list",wallet_id="id",available_balance="funds.available",unit="yuan"))
        self.day="2026-02-01"
        self.token="synthetic-test+only"
        with self.db:
            for item in self.ad["accounts"]:
                ads.account(self.db,dict(account_id=item["id"],client="客户",product=item["product"],
                                         wallet_id=item["wallet"],start_date=self.day))
            ads.account(self.db,dict(account_id="3",client="客户",wallet_id="W",start_date=self.day))

    def request(self, cfg, action="sync"):
        return center.run(self.db,cfg,self.token,action,self.day)

    def response(self, req, timeout):
        u=urlsplit(req.full_url)
        self.assertEqual((req.get_method(),u.scheme,u.hostname),("GET","https","api.oceanengine.com"))
        q=parse_qs(u.query)
        if u.path=="/open_api/oauth2/advertiser/get/":
            self.assertEqual(q,{"access_token":[self.token]})
            data={"list":[{"account_id":99,"is_valid":True},{"advertiser_id":99},{"advertiser_id":123,"is_valid":False}]}
        else:
            self.assertEqual(req.get_header("Access-token"), self.token)
            if u.path.endswith("/agent/adv/bidding/list/query/"):
                data={"data":[dict(agent_id=99,advertiser_id=10000002,stat_cost=2000,cash_cost=1400)]}
            elif u.path.endswith("/qianchuan/report/advertiser/get/"):
                data={"list":[dict(advertiser_id=10000001,stat_cost="123.45")]}
            elif u.path.endswith("/shared_wallet/wallet_balance/get/"):
                data={"list":[dict(id=81,funds=dict(available="222.22"))]}
            else:
                self.assertIn(u.path,("/open_api/v1.0/qianchuan/account/balance/get/","/open_api/2/advertiser/fund/get/"))
                data=dict(advertiser_id=q["advertiser_id"][0],balance="300.00")
        return Response(json.dumps({"code":0,"data":data}).encode())

    def test_auth_only_discloses_valid_distinct_count(self):
        with patch("urllib.request.OpenerDirector.open",side_effect=self.response) as send:
            self.assertEqual(self.request(self.agent,"test"),{"authorized_accounts":1})
            self.assertEqual(send.call_count,1)
        self.assertIsNone(wallet_sync.NoRedirect().redirect_request(None,None,302,"",{},"https://example.invalid"))
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_spend").fetchone()[0],0)

    def test_preview_rolls_back_then_all_channels_publish(self):
        configs=(self.agent,self.qc,self.balance,self.wallet)
        with patch("urllib.request.OpenerDirector.open",side_effect=self.response):
            for action in ("preview","sync"):
                for cfg,count in zip(configs,(1,1,2,1)):
                    receipt=self.request(cfg,action)
                    self.assertEqual(receipt["rows"],count)
                    self.assertTrue(all(type(n) is int for n in receipt.values()))
                    self.assertFalse(self.db.in_transaction)
                if action=="preview":
                    for table in ("ad_wallets","ad_spend","job_imports","ad_record_versions"):
                        self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)
            self.assertEqual(self.request(self.agent)["duplicate"],1)
        self.assertEqual(tuple(self.db.execute("SELECT sum(spend),sum(eligible) FROM ad_spend").fetchone()),(14345,13745))
        self.assertEqual(tuple(self.db.execute("SELECT count(*),sum(balance) FROM ad_wallets").fetchone()),(3,82222))

    def test_provider_errors_never_echo_token_or_payload(self):
        for bad in (HTTPError("https://example.invalid?access_token="+self.token,302,self.token,{},None),
                    ValueError(self.token),Response(json.dumps({"code":1,"message":self.token}).encode()),
                    Response(b'{"code":0,"data":{"list":[]}}')):
            with patch("urllib.request.OpenerDirector.open",side_effect=[bad]),self.assertRaises(center.CenterError) as err:
                self.request(self.wallet,"test")
            self.assertNotIn(self.token,str(err.exception))
        for cfg in (self.agent,self.balance,self.wallet,self.qc):
            with patch("urllib.request.OpenerDirector.open",side_effect=ValueError(self.token)),self.assertRaises(center.CenterError) as err:
                self.request(cfg)
            self.assertNotIn(self.token,str(err.exception))

    def test_invalid_scope_secret_and_dates_rejected_before_requests(self):
        cases=[dict(self.agent,url="https://example.invalid"),dict(self.agent,unit="dollars"),
               dict(self.agent,account_ids=["1","1"]),dict(self.wallet,wallets={"81":"../etc"}),
               dict(self.wallet,mapping=dict(self.wallet["mapping"],url="https://example.invalid")),
               dict(self.qc,qianchuan_spend=dict(self.qc["qianchuan_spend"],filtering={"token":"x"})),
               dict(self.balance,accounts=[dict(self.ad["accounts"][0],product="/files")]),
               dict(self.agent,token=self.token),dict(self.agent,channel="unknown")]
        with patch("urllib.request.OpenerDirector.open") as send:
            for cfg in cases:
                with self.assertRaises(center.CenterError):
                    self.request(cfg,"test")
            for token,action,day in (("","test",self.day),("tok","sync","2199-01-01"),("tok","delete",self.day)):
                with self.assertRaises(center.CenterError):
                    center.run(self.db,self.agent,token,action,day)
            send.assert_not_called()

    def test_scope_failure_rolls_back_first_balance(self):
        self.balance["accounts"][1]["wallet"]="错误归属"
        with patch("urllib.request.OpenerDirector.open",side_effect=self.response), self.assertRaises(center.CenterError) as err:
            self.request(self.balance)
        self.assertNotIn("错误归属",str(err.exception))
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_wallets").fetchone()[0],0)
