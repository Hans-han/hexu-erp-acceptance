from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jackyun_report
import live_sources
import sales_reader
from test_inventory_catalog import seed
from test_order_reader import sample, reply, END
import order_snapshot

class FeedTests(unittest.TestCase):
    def test_health_reads_current_files_and_never_reveals_records(self):
        with ExitStack() as stack:
            path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stock, ads = path/'stock',path/'ads'
            stack.enter_context(patch.dict(os.environ, ERP_JKY_INVENTORY_FILE=str(stock),
                ERP_JKY_ORDERS_FILE="", ERP_AGENT_FILE=str(ads), ERP_AGENT_READER="reader",ERP_REBATE_AGENT_ID=""))
            who = dict(name="reader",role="viewer")
            now = datetime(2024,1,4,13,tzinfo=timezone(timedelta(hours=8)))
            self.assertEqual(live_sources.status(who,True),[])
            self.assertEqual(live_sources.status(dict(who,ad_scoped=True),False),[])
            self.assertFalse(any(i['ok'] for i in live_sources.status(who,False,now=now)))
            jackyun_report.publish(stock,seed(2))
            account = dict(advertiser_id="100",advertiser_name="PRIVATE",company_id="4",
                customer="PRIVATE",cost_cents=123,bid_cents=456,mismatch=False)
            ads.write_text(json.dumps(dict(version=1,days={"2024-01-03":[account]})))
            current=live_sources.status(who,False,now=now)
            self.assertNotIn("PRIVATE",str(current))
            self.assertEqual([r["count"] for r in current],[2,1])
            self.assertEqual([r["state"] for r in current],["已同步","已同步"])
            self.assertEqual([r["state"] for r in live_sources.status(who,False,now=now+timedelta(days=1))],
                             ["更新延迟","更新延迟"])
            ads.write_bytes(b"bad")
            self.assertFalse(live_sources.status(who,False,now=now)[1]["ok"])

    def test_finance_health_is_limited_to_authorized_roles(self):
        env=dict(ERP_AGENT_FILE='', ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            read.side_effect=[dict(state='unconfigured',available_kinds=['payable']),
                              dict(state='ready',available_kinds=['payable'],observed_at='2026-01-01 10:00:00')]
            self.assertEqual(live_sources.status(dict(role='viewer'),False),[])
            read.assert_not_called()
            health=live_sources.status(dict(role='finance'),False)
            self.assertEqual([(r['channel'],r['count'],r['state']) for r in health],[('supplier',1,'已同步')])

    def test_reader_verifies_snapshot_after_publish_and_reports_excluded(self):
        end = datetime.strptime(END,order_snapshot.TIME_FORMAT)
        with tempfile.TemporaryDirectory() as tmp,patch.object(order_snapshot,"_now",return_value=end):
            path = Path(tmp)/"orders.sqlite3"
            record=sample(1)
            record["goodsDetail"][0]["goodsNo"]=""
            saved=sales_reader.refresh(path,lambda req:reply([record,sample(2,goodsDetail=[])]),end)
            self.assertEqual((saved["excluded_orders"],saved["total"]),(1,1))
            self.assertNotIn(b'PRIVATE', path.read_bytes())
            with self.assertRaises(ValueError):
                sales_reader.refresh(path,lambda req:reply([sample(2,goodsDetail=[])]),end)
            self.assertEqual(order_snapshot.page(path)["rows"],saved["rows"])
