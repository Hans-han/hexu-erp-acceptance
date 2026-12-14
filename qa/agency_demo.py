"""Run an isolated local agency demo with three illustrative incentive calculations."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ad_profit
import ads
import server


def fixture(db, day):
    if not db.execute("SELECT 1 FROM erp_settings WHERE key='mode' AND value='demo'").fetchone():
        raise ValueError('仅支持独立演示库')
    start = max(day.replace(day=1), day-13*ads.DAY)
    for client, quality, first, customer in [
            ('山野研究所', 1500, 2000, 25), ('禾木生活', 800, 400, 180), ('有间好物', 1200, 900, 40)]:
        data = dict(client=client, product='巨量千川', start=str(start), end=str(day),
                    ref_start=str(start-7*ads.DAY), ref_end=str(start-ads.DAY),
                    quality_bps=quality, first_bps=first, customer_bps=customer)
        version = ad_profit.preview(db, data)['version']
        ad_profit.save(db, dict(data, version=version, _actor='演示财务'))
    for ref, client, amount, days, owner in [
            ('DK-DEMO-002','禾木生活', 2800000, 5, '徐宁'),
            ('DK-DEMO-003','有间好物', 640000, -16, '陈悦')]:
        ads.add_advance(db, dict(ref=ref, client=client, amount=amount, date=str(day-20*ads.DAY),
                                 due=str(day+days*ads.DAY), owner=owner))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18849)
    parser.add_argument('--open', action='store_true', help='启动时打开本机浏览器')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='hexu-agency-demo-') as folder:
        for key in tuple(os.environ):
            if key.startswith('ERP_'):
                os.environ.pop(key)
        os.environ.update(ERP_DEMO='1', ERP_DB=str(Path(folder)/'demo.sqlite3'), ERP_SECURE_COOKIE='0')
        server.initialize()
        day = ads.today()-ads.DAY
        with closing(server.connect()) as db, db:
            fixture(db, day)
        with server.make_server('127.0.0.1', args.port, server.application,
                                handler_class=server.RequestHandler) as httpd:
            url = f'http://127.0.0.1:{httpd.server_port}/#agency?day={day}'
            print(f'代理经营演示  {url}\n点击「使用演示账号」。按 Ctrl+C 退出，修改随临时库一起清除。', flush=True)
            if args.open:
                import webbrowser
                webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
