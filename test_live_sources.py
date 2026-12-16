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
    def test_dashboard_distinguishes_warehouse_counts_and_rejects_unknown(self):
        rows = seed(80)["rows"]
        rows[1]["warehouseName"] = "正式仓"
        self.assertEqual(live_sources.stock_counts(rows), dict(
            positive_rows=8, negative_rows=68, zero_rows=4, test_positive_rows=7))
        for bad in (None, True, 1.234, "0", 2**53):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                live_sources.stock_counts([dict(rows[0],useQuantity=bad)])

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
            self.assertEqual(current[0]["positive_rows"],2)
            self.assertNotIn("positive_rows",live_sources.status(dict(who,name="other"),False,now=now)[0])
            self.assertEqual([r["count"] for r in current],[2,1])
            self.assertEqual([r["state"] for r in current],["未提供锁定量复核记录","已同步"])
            self.assertEqual([r["state"] for r in live_sources.status(who,False,now=now+timedelta(days=1))],
                             ["增量延迟 · 未提供锁定量复核记录","更新延迟"])
            ads.write_bytes(b"bad")
            self.assertFalse(live_sources.status(who,False,now=now)[1]["ok"])

    def test_hot_check_coverage_is_separate_from_incremental_freshness(self):
        now=datetime(2024,1,4,13,tzinfo=timezone(timedelta(hours=8)))
        env=dict(ERP_JKY_INVENTORY_FILE='/unused',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='')
        with patch.dict(os.environ,env),patch('jackyun_report.load_report') as report:
            for state,count,label in [('partial',1,'锁定量部分复核 1/2'),('failed',0,'锁定量复核失败'),('complete',2,'已同步')]:
                check=dict(state=state,total_barcodes=2,checked_barcodes=count,checked_rows=count,
                    attempted_at="2024-01-04 12:58:00",last_success_at=None,reason="",cursor=0,
                    verified_ids=['PRIVATE'],last_verified_at={'PRIVATE':'PRIVATE'})
                report.return_value=dict(seed(2), hot_check=check)
                source,=live_sources.status(dict(role='admin'),False,now=now)
                self.assertEqual((source['state'],source['ok'],source['count']),(label,state=='complete',2))
                self.assertEqual(source['hot_check']['checked_rows'],count)
                self.assertNotIn('PRIVATE',str(source))
                self.assertNotIn('cursor',str(source))

    def test_pending_finance_never_shows_finished_or_counts_incomplete_rows(self):
        env=dict(ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            partial=dict(available_kinds=[],failed_kinds=['payable','customer_balance'],
                         pending_kinds=['payable'],state='error')
            read.return_value=partial
            source,=live_sources.status(dict(role='finance'),False)
            self.assertEqual((source['state'], source['ok'], source['count']),('客户余额失败 · 应付单待续采',False,None))
            read.return_value=dict(partial,available_kinds=['payable'],state='ready',observed_at='2026-12-01 10:00:00')
            source,=live_sources.status(dict(role='finance'),False)
            self.assertIn('应付单待续采 · 保留上次快照',source['state'])
            self.assertFalse(source['ok'])
            self.assertEqual(source['as_of'],'2026-12-01 10:00:00')

    def test_plan_delay_and_expiry_do_not_show_as_healthy(self):
        env=dict(ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        now=datetime(2026,12,3,13,tzinfo=timezone(timedelta(hours=8)))
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            for field,label in [('overdue','未按计划更新'),('expired','定时采集已到期')]:
                read.return_value=dict(state='ready',available_kinds=['customer_balance'],
                    observed_by_kind={'customer_balance':'2026-12-03 10:00:00'},pull_plan={field:True})
                item,=live_sources.status(dict(role='finance'),False,now=now)
                self.assertFalse(item['ok'])
                self.assertEqual(item['state'],label)

    def test_completed_resume_cannot_hide_an_older_finance_window(self):
        env=dict(ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        now=datetime(2026,12,3,13,tzinfo=timezone(timedelta(hours=8)))
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            read.return_value=dict(state='ready',available_kinds=['customer_balance','sales'],
                observed_by_kind=dict(customer_balance='2026-12-03 12:00:00',sales='2026-12-01 12:00:00'),
                observed_at='2026-12-03 12:00:00',batch_attempted_at='2026-12-03 12:00:05')
            item,=live_sources.status(dict(role='finance'),False,now=now)
            self.assertEqual((item['state'],item['as_of']),('更新延迟','2026-12-01 12:00:00'))
            self.assertEqual(item['attempted_at'],'2026-12-03 12:00:05')
            read.assert_called_once()

    def test_finance_health_is_limited_to_authorized_roles(self):
        env=dict(ERP_AGENT_FILE='', ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            read.side_effect=[dict(state='unconfigured',available_kinds=['payable']),
                              dict(state='ready',available_kinds=['payable'],observed_at='2026-01-01 10:00:00')]
            self.assertEqual(live_sources.status(dict(role='viewer'),False),[])
            read.assert_not_called()
            health=live_sources.status(dict(role='finance'),False)
            self.assertEqual([(r['channel'],r['count'],r['state']) for r in health],[('supplier',1,'已同步')])

    def test_partial_finance_counts_readable_kinds_and_dates_current_success(self):
        env=dict(ERP_AGENT_FILE='',ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        meta=dict(available_kinds=['customer_balance','payable'],failed_kinds=['customer_balance','supplier_balance'],
                  attempted_at='2026-01-01 10:10:00')
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            read.side_effect=[dict(meta,state='stale',observed_at='2025-12-30 10:00:00'),
                              dict(meta,state='ready',observed_at='2026-01-01 10:00:00',total=0)]
            item,=live_sources.status(dict(role='admin'),False)
            self.assertFalse(item['ok'])
            self.assertEqual(item['count'],2)
            self.assertEqual(item['state'],'部分成功 · 客户余额、供应商余额失败')
            self.assertEqual(item['as_of'],'2026-01-01 10:00:00')
            self.assertEqual(item['attempted_at'],meta['attempted_at'])
            read.assert_called_with('/unused',{'kind':'payable'})

    def test_finance_failure_does_not_turn_previous_success_green(self):
        env=dict(ERP_AGENT_FILE='',ERP_JKY_INVENTORY_FILE='',ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE='/unused')
        with patch.dict(os.environ,env),patch('jky_financial.read') as read:
            first=dict(available_kinds=[],failed_kinds=['customer_balance'],state='unconfigured')
            read.return_value=first
            item,=live_sources.status(dict(role='finance'),False)
            self.assertEqual((item['state'],item['count'],item['ok']),('读取失败',None,False))
            read.return_value=dict(first,available_kinds=['customer_balance'],state='ready',observed_at='2026-01-01 10:00:00')
            item,=live_sources.status(dict(role='finance'),False)
            self.assertEqual((item['state'],item['count'],item['ok']),('同步失败 · 保留上次快照',1,False))
            read.return_value=dict(read.return_value,failed_kinds=[],total=0)
            item,=live_sources.status(dict(role='finance'),False)
            self.assertEqual((item['state'],item['count'],item['ok']),('已同步',1,True))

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
