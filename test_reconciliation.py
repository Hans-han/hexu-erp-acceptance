import sqlite3
import unittest

import ads
import qianchuan_import as qc
import reconciliation as recon


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA foreign_keys=ON')
        ads.init(self.db)
        recon.init(self.db)
        self.day='2026-12-01'
        ads.account(self.db,dict(account_id='101',client='客户甲',wallet_id='W',start_date=self.day))
        ads.spend_row(self.db,dict(account_id='101',date=self.day,spend=180,eligible=150))
        self.source=dict(advertiser_id='101',day=self.day,cost_cents=125)

    def change(self,**fields):
        data=dict(self.source,_actor='财务甲',cost_cents=0,reason='核实差额',expected_version=0)
        data.update(fields)
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return recon.correct(self.db,data)

    def test_empty_demo_and_missing_source(self):
        self.assertEqual(recon.read(self.db)['rows'],[])
        self.assertEqual(recon.read(self.db,demo=True)['rows'][0]['cost_cents'],180)
        self.assertEqual(self.db.execute('pragma foreign_key_check').fetchall(),[])
        with self.assertRaises(ValueError):
            self.change()
        with self.assertRaises(ValueError):
            recon.read(self.db,'20261201')

    def test_history_replay_and_restore(self):
        qc.apply_daily(self.db,[self.source])
        self.assertEqual(self.change()['version'],1)
        qc.apply_daily(self.db,[self.source])
        row=recon.read(self.db)['rows'][0]
        self.assertEqual((row['cost_cents'],row['effective_cents'],row['ledger_cents'],row['difference_cents']),
                         (125,0,180,-180))
        self.assertEqual(recon.read(self.db,demo=True)['rows'][0]['history'],[])
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            self.change(cost_cents=80)
        self.change(expected_version=1,cost_cents=125,_actor='财务乙',reason='恢复原值')
        row=recon.read(self.db)['rows'][0]
        self.assertEqual(row['effective_cents'],125)
        self.assertEqual([(h['version'],h['actor'],h['before_cents'],h['after_cents'],h['reason'])
                          for h in row['history']],[(2,'财务乙',0,125,'恢复原值'),(1,'财务甲',125,0,'核实差额')])
        self.assertTrue(row['history'][0]['time'].endswith('+08:00'))
        self.assertEqual(self.db.execute('SELECT spend,eligible FROM ad_spend').fetchone(),(180,150))

    def test_day_scope_and_rollback(self):
        future=dict(self.source,day='2026-12-02')
        qc.apply_daily(self.db,[self.source,future])
        self.change()
        result=recon.read(self.db)
        self.assertEqual(result['day'],future['day'])
        self.assertIsNone(result['rows'][0]['ledger_cents'])
        self.assertEqual(result['rows'][0]['version'],0)
        self.db.execute('BEGIN IMMEDIATE')
        recon.correct(self.db,dict(future,expected_version=0,cost_cents=1,_actor='甲',reason='撤回'))
        self.db.rollback()
        self.assertEqual(recon.read(self.db)['rows'][0]['version'],0)

    def test_invalid_fields_and_closed_day(self):
        qc.apply_daily(self.db,[self.source])
        for changes in [dict(reason='  '),dict(_actor=''),dict(cost_cents=True),dict(cost_cents=-1),
                        dict(cost_cents=125),dict(expected_version=False),dict(advertiser_id='102'),
                        dict(day='2026-12-02')]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.change(**changes)
        self.db.execute('CREATE TABLE fin_control(id INTEGER PRIMARY KEY,closed_through TEXT)')
        self.db.execute("INSERT INTO fin_control VALUES (1,'2026-12-31')")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'会计期间已关闭'):
            self.change()
        self.assertEqual(recon.read(self.db)['rows'][0]['history'],[])
