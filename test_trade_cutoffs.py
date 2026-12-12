"""Business-day cutoffs and reservation rollbacks on a private in-memory ledger."""
import io
import sqlite3
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import ads
import jobs
import trade


class TradeCutoffs(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        trade.init(self.db)
        self.post('/groups', code='G', name='团', client='甲', brand='乙', starts_on='2026-11-01',
                  ends_on='2026-12-31', items=[dict(sku='A', name='茶', kind='自有', warehouse='仓',
                                                    retail_cents=9900, supply_cents=7000, cost_cents=5000)])
        self.post('/stock', sku='A', warehouse='仓', owner='本公司', ref='S', quantity=10, occurred_on='2026-11-27')

    def test_trade_only_has_no_dangling_repayment_view(self):
        self.assertIsNone(self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='view' AND name='effective_repayments'"
        ).fetchone())
        self.db.executescript("CREATE TABLE probe(id); ALTER TABLE probe RENAME TO renamed;")
        ads.init(self.db)
        self.db.execute("SELECT * FROM effective_repayments LIMIT 0")

    def post(self, path, **data):
        with self.db:
            return trade.api(self.db, 'POST', path, data, {})

    def order(self, ref='O', day='2026-11-28', qty=10, status='已发货'):
        return self.post('/orders', source_id=ref, order_no=ref, group_code='G', sku='A',
                         ordered_on=day, qty=qty, status=status)['id']

    def test_refund_cannot_use_future_receipt_or_credit_on_either_side(self):
        oid = self.order()
        for side, rate in [('ar',7000), ('ap',5000)]:
            self.post('/payments', ref=side, side=side, order_id=oid, paid_on='2026-12-01', amount=10*rate)
        self.post('/refunds', source_id='R', order_id=oid, occurred_on='2026-12-02', qty=2)
        for side, rate in [('ar',7000), ('ap',5000)]:
            reverse = dict(ref='reverse-'+side, side=side, direction='reverse', order_id=oid, amount=2*rate)
            for day in ('2026-11-29', '2026-12-01'):
                with self.assertRaisesRegex(ValueError, '未来日期'):
                    self.post('/payments', paid_on=day, **reverse)
            result = self.post('/payments', paid_on='2026-12-02', **reverse)
            self.assertEqual(result['amount'], -2*rate)
            self.assertTrue(self.post('/payments', paid_on='2026-12-02', **reverse)['duplicate'])
        raw, _ = jobs.party_statement(self.db, 'customer', '甲', '2026-11-01', '2026-11-30')
        with ZipFile(io.BytesIO(raw)) as book:
            root = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
            closing = list(root.find('{*}sheetData'))[-1]
            self.assertEqual([float(v.text) for v in closing.iter() if v.tag.endswith('}v')], [700, 0, 700])

    def test_restock_cannot_borrow_future_return_or_displace_later_acceptance(self):
        oid = self.order()
        self.post('/refunds', source_id='R', order_id=oid, occurred_on='2026-12-02', qty=9)
        with self.assertRaisesRegex(ValueError, '未来日期'):
            self.post('/refunds', source_id='M', order_id=oid, occurred_on='2026-11-29', restock=1)
        self.assertEqual(trade.stocks(self.db)[0]['available'], 0)
        self.post('/refunds', source_id='S1', order_id=oid, occurred_on='2026-11-29', qty=1)
        self.post('/refunds', source_id='S2', order_id=oid, occurred_on='2026-11-30', restock=1)
        with self.assertRaisesRegex(ValueError, '未来日期'):
            self.post('/refunds', source_id='M', order_id=oid, occurred_on='2026-11-29', restock=1)
        self.post('/refunds', source_id='M', order_id=oid, occurred_on='2026-12-02', restock=9)
        self.assertEqual(trade.stocks(self.db)[0]['available'], 10)

    def test_historical_and_intermediate_negative_stock_rejected(self):
        oid = self.order(day='2026-11-29')
        self.post('/refunds', source_id='R', order_id=oid, occurred_on='2026-12-02', qty=10, restock=10)
        for day in ('2026-11-30', '2026-11-28'):
            with self.assertRaisesRegex(ValueError, '历史库存'):
                self.order('N', day, qty=1)
        self.assertEqual(self.db.execute("SELECT SUM(delta) FROM tr_stock_moves WHERE occurred_on<='2026-11-30'").fetchone()[0], 0)
        pending = self.order('N', '2026-11-30', qty=10, status='待发货')
        with self.assertRaisesRegex(ValueError, '历史库存'):
            self.post('/status', order_id=pending, status='已发货', occurred_on='2026-11-30')
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 10)
        self.post('/status', order_id=pending, status='已发货', occurred_on='2026-12-02')
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 0)

    def test_bulk_reservation_cache_is_atomic_and_survives_reinit(self):
        self.order('P', qty=7, status='待发货')
        trade.init(self.db)
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 7)
        with self.assertRaises(ValueError), self.db:
            for key in ('P2', 'P3'):
                trade.enter_order(self.db, dict(source_id=key, order_no=key, group_code='G', sku='A',
                                              ordered_on='2026-11-28', qty=2, status='待发货'))
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 7)
        self.order('P', qty=7, status='已取消')
        self.assertEqual(trade.stocks(self.db)[0]['available'], 10)

    def test_legacy_pending_lines_are_backfilled_once(self):
        self.order('P', qty=3, status='待发货')
        self.db.executescript("""
            DROP TRIGGER tr_reserved_insert;
            DROP TRIGGER tr_reserved_update;
            DROP TRIGGER tr_reserved_delete;
            CREATE TABLE legacy_stock AS
                SELECT sku,warehouse,owner,kind,on_hand,updated_on FROM tr_stock;""")
        self.db.execute('PRAGMA foreign_keys=OFF')
        self.db.executescript("""
            DROP TABLE tr_stock;
            ALTER TABLE legacy_stock RENAME TO tr_stock;
            CREATE UNIQUE INDEX legacy_stock_key ON tr_stock(sku,warehouse,owner);""")
        self.db.execute('PRAGMA foreign_keys=ON')
        trade.init(self.db)
        trade.init(self.db)
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 3)
        self.order('P', qty=3, status='已取消')
        self.assertEqual(trade.stocks(self.db)[0]['reserved'], 0)

    def test_reverse_voucher_has_bounded_reads_for_many_lines(self):
        self.post('/stock', sku='A', warehouse='仓', owner='本公司', ref='S2', quantity=1000, occurred_on='2026-11-27')
        allocations = [dict(order_id=self.order(str(i), qty=1), amount=7000) for i in range(1000)]
        self.post('/payments', ref='P', side='ar', paid_on='2026-11-29', allocations=allocations)
        for row in allocations:
            self.post('/refunds', source_id='R'+str(row['order_id']), order_id=row['order_id'], qty=1, occurred_on='2026-12-01')
        trace = []
        self.db.set_trace_callback(trace.append)
        result = self.post('/payments', ref='REV', side='ar', direction='reverse', paid_on='2026-12-01', allocations=allocations)
        self.db.set_trace_callback(None)
        self.assertEqual(result['amount'], -7_000_000)
        reads = [q for q in trace if q.lstrip().upper().startswith(('SELECT','WITH'))]
        self.assertLessEqual(len(reads), 6)
