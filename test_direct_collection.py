"""Scheduled read jobs use HTTPS by default and never retry failures via CLI."""
from contextlib import redirect_stdout
from datetime import timedelta
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import inventory_catalog as inv
import jackyun_api
import jackyun_report
import jky_financial as fin
import sales_reader
from test_inventory_catalog import seed, item, response


class DirectCollection(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.app={'app_key':'test','app_secret':'test'}
        (self.root/'app.json').write_text(json.dumps(self.app))
        for ctx in [patch.dict(os.environ,CREDENTIALS_DIRECTORY=str(self.root)),
                    patch('subprocess.run',side_effect=AssertionError('no subprocess permitted')),
                    redirect_stdout(StringIO())]:
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
        self.args=SimpleNamespace(cli=None,until=(inv.now()+timedelta(days=1)).strftime(inv.TIME_FORMAT))

    def test_inventory(self):
        self.args.catalog=self.root/'catalog'
        jackyun_report.publish(self.args.catalog,seed(2))
        with patch.object(jackyun_api,'call',return_value=response([item(0,5)])) as api:
            inv.run(self.args)
            self.assertEqual(api.call_args.args[0],jackyun_api.STOCK)
            self.assertEqual(jackyun_report.load_report(self.args.catalog)['rows'][0]['useQuantity'],5)

    def test_sales_failure_stops_without_republishing(self):
        self.args.output=self.root/'sales'
        self.args.hours=24
        with patch.object(jackyun_api,'call',side_effect=OSError) as api:
            with self.assertRaises(OSError):
                sales_reader.run(self.args)
            self.assertEqual(api.call_args.args[0],jackyun_api.SALES)
            self.assertIn('fields',api.call_args.args[1])
            self.assertFalse(self.args.output.exists())

    def test_finance_error_preserved_and_queries_scoped(self):
        self.args.config=self.root/'scope'
        self.args.config.write_text(json.dumps(dict(companyId='7',sales='1',payable='1')))
        self.args.current_month=True
        self.args.output=self.root/'finance'
        def fetch(method,params,app,timeout):
            self.assertEqual(app,self.app)
            self.assertEqual(params.get('companyId',params.get('companyIds')),'7')
            if method.endswith('.unitbalance.get'):
                raise jackyun_api.UpstreamNullError
            return dict(code=200,result=dict(data=dict(rows=[],total=0)))
        with patch.object(jackyun_api,'call',side_effect=fetch) as api:
            fin.run(self.args)
            self.assertEqual(api.call_count,4)
            for k in fin.DIMENSIONS:
                r=fin.read(self.args.output,{'kind':k})
                self.assertIsNone(r.get('total'))
                self.assertEqual(r['sync_error'],'upstream_null')
