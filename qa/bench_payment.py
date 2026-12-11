"""Time the public payment operation on the same synthetic ledger across two checkouts."""
import argparse
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    sys.path.insert(0, str(args.checkout.resolve()))
    from test_trade import DistributionTest

    fixture = DistributionTest()
    fixture.setUp()
    try:
        fixture.post("/orders", fixture.order)
        db = fixture.db
        columns = ",".join(row[1] for row in db.execute("PRAGMA table_info(tr_orders)")
                           if row[1] not in ("id", "source_id", "order_no"))
        with db:
            db.execute(f"""WITH RECURSIVE n(i) AS
                (SELECT 2 UNION ALL SELECT i+1 FROM n WHERE i<10000)
                INSERT INTO tr_orders(source_id,order_no,{columns})
                SELECT 's'||i,'o'||i,{columns} FROM n CROSS JOIN tr_orders WHERE id=1""")
            db.execute("""INSERT INTO tr_refunds(source_id,order_id,occurred_on,qty,ar_amount,
                          ap_amount,restock,note) SELECT 'r'||id,id,ordered_on,0,1,1,0,'' FROM tr_orders""")
            db.execute("INSERT INTO tr_vouchers VALUES('seed','ar','客户甲','2026-12-01',10000,'seed')")
            db.execute("INSERT INTO tr_payments SELECT 'seed',id,1 FROM tr_orders")
            db.execute("INSERT OR IGNORE INTO tr_recognition SELECT id,'ar',ordered_on FROM tr_orders")
        samples = []
        for run in range(3):
            voucher = dict(ref=f"bench-{run}", side="ar", paid_on="2026-12-02",
                           allocations=[dict(order_id=k, amount=1) for k in range(1, 101)])
            start = time.perf_counter()
            receipt = fixture.post("/payments", voucher)
            samples.append(1000 * (time.perf_counter() - start))
            if receipt["amount"] != 100:
                raise AssertionError("wrong allocated total")
        print(json.dumps(dict(sqlite=sqlite3.sqlite_version, storage="memory", voucher_lines=100,
                              orders=10000, initial_refunds=10000, initial_payments=10000,
                              milliseconds=samples, median_ms=statistics.median(samples))))
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
