"""Cross-request conflict tests using ERP sessions and a disposable database."""
import os
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing
import server
from test_server import Browser


class FileGuard(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,ERP_DB=tmp.name+'/guard.db',ERP_DEMO='1')
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.ui=Browser()
        self.assertEqual(self.ui.call('/api/login',dict(demo=True),host='localhost')[0],200)
        self.post('ads/accounts',dict(account_id='G',client='甲',wallet_id='GW',start_date='2025-01-01'))

    def post(self,path,data,status=200):
        code,result=self.ui.call('/api/'+path,data)
        self.assertEqual(code,status,result)
        return result

    def upload(self,lines):
        return dict(kind='spend',text='account_id,date,spend,eligible\n'+lines)

    def test_different_row_last_conflict_rolls_back_and_aba(self):
        data=dict(account_id='G',date='2025-01-02',spend=100,eligible=100)
        self.post('ads/spend',data)
        batch=self.upload('G,2025-01-01,45,45\nG,2025-01-02,110,110\n')
        view=self.post('jobs/import',dict(batch,preview=True))
        self.assertEqual(view['conflicts'],1)
        self.post('ads/spend',dict(data,expected_version=1,spend=200))
        self.post('ads/spend',dict(data,expected_version=2))
        self.post('jobs/import',dict(batch,preview_token=view['preview_token']),409)
        self.post('jobs/import',batch,409)
        with closing(server.connect()) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT date,spend FROM ad_spend WHERE account_id='G'")],
                             [('2025-01-02',100)])
        fresh=self.post('jobs/import',dict(batch,preview=True))
        result=self.post('jobs/import',dict(batch,preview_token=fresh['preview_token']))
        self.assertEqual(result['summary']['updated'],1)
        self.assertEqual(result['summary']['inserted'],1)

    def test_duplicate_key_and_changed_file(self):
        batch=self.upload('G,2025-01-01,10,10\n')
        view=self.post('jobs/import',dict(batch,preview=True))
        changed=self.upload('G,2025-01-01,11,11\n')
        self.post('jobs/import',dict(changed,preview_token=view['preview_token']),409)
        self.post('jobs/import',self.upload('G,2025-01-01,10,10\nG,2025-01-01,11,11\n'),409)
        self.assertEqual(self.post('jobs/import',batch)['summary']['inserted'],1)
        self.assertTrue(self.post('jobs/import',dict(batch,filename='renamed.csv'))['duplicate'])

    def test_background_drop_cannot_silently_replace_manual_amount(self):
        from pathlib import Path
        self.post('jobs/import',self.upload('G,2025-01-01,100,100\n'))
        with tempfile.TemporaryDirectory() as tmp, closing(server.connect()) as db:
            folder=Path(tmp)/'spend'
            folder.mkdir()
            (folder/'new.csv').write_text('account_id,date,spend,eligible\nG,2025-01-01,300,300\n')
            server.jobs.scan_feed(db,tmp,split=True)
            self.assertEqual(db.execute("SELECT spend FROM ad_spend WHERE account_id='G'").fetchone()[0],100)
            self.assertEqual(db.execute("SELECT result FROM erp_trace WHERE action='worker/import'").fetchone()[0],'conflict')
