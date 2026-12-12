"""Synthetic two-stage payable API. No live tenant calls."""
import sqlite3
import unittest

import supplier
import supplier_sync as sync


class DetailPages(unittest.TestCase):
    def setUp(self):
        doc = 'https://open.jackyun.com/test-only'
        response = dict(code='ok', success=1, total='data.total', records='data.rows')
        self.detail = dict(method='fin.payable.detail', official_doc=doc,
            request=dict(page='index', size='limit', first_page=0, fixed={'org': 'X'},
                         bind={'docId': 'key.id', 'version': 'revision'}),
            response=response, match=dict(brand='vendor', bill='number', revision='version', currency='currency'))
        self.source = dict(mode='documents', method='fin.payable.query', official_doc=doc,
            kind='财务应付', statuses={'approved': '有效'}, currency={'fixed': 'CNY'}, unit='yuan',
            brands={'1': '甲'}, scope={'side': ['AP']}, request=dict(start='from', end='to', page='page', size='size'),
            response=response, fields=dict(brand='vendor', bill='number', revision='revision', bill_on='date',
                effective_on='date', status='status', amount='net', line_count='count'),
            line=dict(line_id='id', line_amount='net', order_source='source'), detail=self.detail)
        self.calls = []
        self.change = lambda reply: None

    def read(self, method, params):
        if method == self.source['method']:
            index = params['page']
            head = dict(key={'id': index}, vendor='1', number=f'AP{index}', revision=3, date='2026-04-01',
                        side='AP', status='approved', net='11.25', count=2)
            return dict(ok=1, data=dict(total=2, rows=[head]))
        self.assertEqual(method, self.detail['method'])
        self.calls.append(params)
        i = params['index']
        row = dict(id=str(i), net=['12.50', '-1.25'][i], vendor=1, number=f"AP{params['docId']}",
                   version=3, currency='CNY', source='ord-1')
        reply = dict(ok=1, data=dict(total=2, rows=[row]))
        if params['docId'] == 2 and i == 1:
            self.change(reply)
        return reply

    def collect(self):
        return sync.collect(dict(tenant='T', sources=[self.source]), '2026-04-01 00:00:00',
                            '2026-04-01 23:59:59', 1, self.read)

    def test_two_headers_two_pages_each_dry_run_replay_and_conflict(self):
        batch = self.collect()
        self.assertEqual(self.calls, [dict(org='X', docId=i, version=3, index=j, limit=1)
                                      for i in (1, 2) for j in (0, 1)])
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        supplier.init(db)
        self.assertEqual(sync.import_window(db, batch, False)['new_versions'], 2)
        self.assertEqual(db.execute('SELECT count(*) FROM sp_docs').fetchone()[0], 0)
        self.assertEqual(sync.import_window(db, batch, True)['new_versions'], 2)
        self.assertEqual(sync.import_window(db, self.collect(), True)['duplicates'], 2)
        self.assertEqual(db.execute('SELECT count(*),sum(amount) FROM sp_lines').fetchone(), (4, 2250))
        batch[0][-1]['revision'] = 4
        batch[1][-1]['lines'][0]['order_source'] = 'changed'
        with self.assertRaisesRegex(ValueError, '冲突'):
            sync.import_window(db, batch, True)
        self.assertEqual(db.execute('SELECT count(*) FROM sp_docs').fetchone()[0], 2)

    def test_incomplete_or_mixed_final_page_aborts_whole_window(self):
        for change in [lambda r: r.update(ok=0), lambda r: r['data'].update(total=3),
                       lambda r: r['data'].update(rows=[]),
                       lambda r: r['data']['rows'].append(r['data']['rows'][0])]:
            self.change = change
            with self.assertRaises(ValueError):
                self.collect()
        for key, value in [('vendor', 2), ('number', 'AP1'), ('version', 4), ('id', '0'),
                           ('currency', 'USD'), ('net', '1.25')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.change = lambda r: r['data']['rows'][0].update({key: value})
                self.collect()

    def test_mixed_modes_unsafe_methods_and_collisions_are_refused(self):
        self.source['fields']['lines'] = 'items'
        with self.assertRaises(ValueError):
            self.collect()
        del self.source['fields']['lines']
        self.detail['request']['fixed'] = {'docId': 9}
        with self.assertRaises(ValueError):
            self.collect()
        self.detail['request']['fixed'] = {}
        self.detail['method'] = 'fin.payable.delete.get'
        with self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(self.calls, [])
