import base64
import hashlib
import hmac
from datetime import datetime, timedelta
import os
import sqlite3
import unittest
from unittest.mock import patch
import jobs
import notifications as n

MOMENT = datetime(2026,12,10,9,0,tzinfo=n.ZONE)
ENABLED = {'ERP_FEISHU_ENABLED':'1','ERP_FEISHU_WEBHOOK':'https://open.feishu.cn/open-apis/bot/v2/hook/test-0123456789abcd',
           'ERP_FEISHU_SECRET':'test-only-signing-material','ERP_DEMO':'0'}
HEADERS=['客户','当日消耗（元）','报表查询月已完成日累计（元）','近七日日均消耗（元）','可用余额（元）','钱包最早快照日','状态']


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE erp_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        self.db.execute("INSERT INTO erp_settings VALUES ('mode','production')")
        jobs.init(self.db)
        n.init(self.db)
        self.db.commit()
        p=patch.dict(os.environ,ENABLED);p.start();self.addCleanup(p.stop)
        p=patch.object(n,'now',return_value=MOMENT);self.clock=p.start();self.addCleanup(p.stop)
        p=patch.object(n,'send',return_value='已送达');self.sender=p.start();self.addCleanup(p.stop)
        self.rows=[['一城',13.50,121.78,10.22,100,'2026-12-10','余额预警']]

    def tearDown(self):
        self.db.close()

    def report(self, key='ads:2026-12-10',end='2026-12-09',kind='ads'):
        rec=self.db.execute("""INSERT INTO job_reports(kind,start_day,end_day,key,state,stamp,payload)
            VALUES(?,?,?,?,'完成',?,?)""",(kind,end,end,key,MOMENT.isoformat(),jobs.xlsx(HEADERS,self.rows)))
        self.db.commit()
        return rec.lastrowid

    def revise(self,rid,amount):
        source=self.db.execute('SELECT * FROM job_reports WHERE id=?',(rid,)).fetchone()
        ver=self.db.execute('SELECT COALESCE(MAX(revision),1)+1 FROM job_reports WHERE origin_id=?',(rid,)).fetchone()[0]
        changed=[r.copy() for r in self.rows]
        changed[0][1]=amount
        blob=jobs.xlsx(HEADERS,changed)
        rec=self.db.execute("""INSERT INTO job_reports(kind,start_day,end_day,issue_day,origin_id,revision,
            content_hash,state,stamp,payload) VALUES('ads',?,?,?,?,?,?,'完成',?,?)""",
            (source['start_day'],source['end_day'],source['key'][4:],rid,ver,jobs.content_hash(blob),MOMENT.isoformat(),blob))
        self.db.execute('UPDATE job_reports SET content_hash=? WHERE id=?',(jobs.content_hash(source['payload']),rid))
        self.db.commit()
        return rec.lastrowid

    def test_revisions_before_first_delivery_and_newer_ambiguity(self):
        n.dispatch(self.db)
        rid=self.report()
        second=self.revise(rid,20)
        self.sender.side_effect=TimeoutError
        n.dispatch(self.db)
        self.assertIn('修订版 V2',self.sender.call_args.args[1]['content']['text'])
        third=self.revise(rid,25)
        self.clock.return_value=MOMENT+timedelta(days=3)
        n.dispatch(self.db)
        self.sender.assert_called_once()
        n.retry(self.db,second,received=True)
        self.sender.side_effect=None
        n.dispatch(self.db)
        self.assertIn('25.00',self.sender.call_args.args[1]['content']['text'])
        self.assertIn('#'+str(third),self.sender.call_args.args[1]['content']['text'])
        n.dispatch(self.db)
        self.assertEqual(self.sender.call_count,2)

    def test_multi_day_corrections_share_reconciliation_and_unseen_dates_stay_local(self):
        n.dispatch(self.db)
        unseen=self.report('ads:2026-12-09','2026-12-08')
        one=self.report()
        n.dispatch(self.db)
        self.clock.return_value=MOMENT+timedelta(days=1)
        two=self.report('ads:2026-12-11','2026-12-09')  # T–2, same cutoff as the prior issue.
        n.dispatch(self.db)
        self.clock.return_value=MOMENT+timedelta(days=3)
        self.revise(unseen,160)
        one_v2=self.revise(one,111)
        two_v2=self.revise(two,222)
        self.sender.side_effect=TimeoutError
        n.dispatch(self.db)
        text=self.sender.call_args.args[1]['content']['text']
        self.assertIn('2 份报表',text)
        self.assertIn('111.00',text)
        self.assertIn('222.00',text)
        self.assertNotIn('160.00',text)
        n.dispatch(self.db)
        self.assertEqual(self.sender.call_count,3)
        self.clock.return_value+=timedelta(minutes=4)
        n.retry(self.db,two_v2,received=True)
        self.assertEqual({r[0] for r in self.db.execute('SELECT status FROM notify_delivery WHERE report_id IN (?,?)',
                                                       (one_v2,two_v2))},{'已送达'})
        n.dispatch(self.db)
        self.assertEqual(self.sender.call_count,3)

    def test_changed_then_reverted_before_notification_does_not_emit_a_correction(self):
        n.dispatch(self.db)
        rid=self.report()
        n.dispatch(self.db)
        self.revise(rid,99.00)
        reverted=self.revise(rid,self.rows[0][1])
        n.dispatch(self.db)
        self.sender.assert_called_once()
        self.assertEqual(n.status(self.db)['recent'][0]['report_id'],reverted)
        self.assertEqual(n.status(self.db)['recent'][0]['status'],'内容一致')

    def test_existing_manual_and_historical_reports_never_broadcast(self):
        self.report()
        n.dispatch(self.db)  # establish the activation watermark
        self.report(None)
        self.report('ads:2026-12-09','2026-12-08')
        self.report('orders:2026-12-10',kind='orders')
        n.dispatch(self.db)
        self.sender.assert_not_called()
        self.assertEqual(n.status(self.db)['state'],'已启用')

    def test_signed_current_committed_report_once_and_snapshot_values(self):
        n.dispatch(self.db)
        rid=self.report()
        def observe(path,payload):
            self.assertFalse(self.db.in_transaction)
            self.assertEqual(n.status(self.db)['recent'][0]['status'],'待确认')
            self.assertEqual(payload['msg_type'],'text')
            text=payload['content']['text']
            for value in ('13.50','121.78','10.22','100.00','2026-12-10','余额预警','#'+str(rid)):
                self.assertIn(value,text)
            key=('%s\n%s'%(payload['timestamp'],ENABLED['ERP_FEISHU_SECRET'])).encode()
            self.assertEqual(base64.b64decode(payload['sign']),hmac.new(key,b'',hashlib.sha256).digest())
            return '已送达'
        self.sender.side_effect=observe
        n.dispatch(self.db);n.dispatch(self.db)
        self.sender.assert_called_once()
        self.assertEqual(n.status(self.db)['recent'][0]['status'],'已送达')

    def test_no_retry_after_ambiguous_timeout_until_operator_reconciles(self):
        n.dispatch(self.db);rid=self.report()
        self.sender.side_effect=TimeoutError
        n.dispatch(self.db);n.dispatch(self.db)
        self.sender.assert_called_once()
        self.assertEqual(n.status(self.db)['recent'][0]['status'],'待确认')
        with self.assertRaises(ValueError):
            n.retry(self.db,rid)
        self.clock.return_value=MOMENT+timedelta(minutes=4)
        n.retry(self.db,rid);self.sender.side_effect=None;n.dispatch(self.db)
        self.assertEqual(n.status(self.db)['recent'][0]['attempts'],2)

    def test_demo_and_unofficial_endpoint_are_blocked(self):
        n.dispatch(self.db);self.report()
        for bad in ('https://open.feishu.cn.example.org/open-apis/bot/v2/hook/12345678912345678',
                    ENABLED['ERP_FEISHU_WEBHOOK']+'?redirect=1','http://open.feishu.cn/open-apis/bot/v2/hook/1234567891234567'):
            with patch.dict(os.environ,ERP_FEISHU_WEBHOOK=bad):
                n.dispatch(self.db)
                self.assertEqual(n.status(self.db)['state'],'配置待完善')
        with patch.dict(os.environ,ERP_DEMO='1'):
            n.dispatch(self.db)
            self.assertEqual(n.status(self.db)['state'],'未启用')
        self.db.execute("UPDATE erp_settings SET value='demo'");self.db.commit()
        n.dispatch(self.db)
        self.sender.assert_not_called()

    def test_summary_bounded_missing_data_and_alert_ordering(self):
        many=[['正常'+str(i),None,None,None,None,None,'正常'] for i in range(60)]
        many.append(['<at>\n问题',None,None,None,None,None,'余额待补'])
        text=n.render(jobs.xlsx(HEADERS,many),42,'2027-01-01','2026-12-31')
        self.assertLess(len(text.encode()),14000)
        self.assertLess(text.index('问题'),text.index('正常0'))
        self.assertNotIn('<at>',text)
        self.assertIn('待补',text)
        self.assertIn('尚无完整投放日',text)
