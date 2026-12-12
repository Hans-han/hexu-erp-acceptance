"""Compare indexed baseline and current stock checks on identical isolated ERP data.

Run from a checkout containing 7cd295b:
    python3 -B qa/bench_reservation.py > /tmp/hx-reservation.json
Only trade.py changes between variants. Timings exclude fixture setup and migration.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import time
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import trade

BASE = '7cd295bf74ba89b2af9dcd902016e81ee2d96c12'
N = 50_000
WARMUP = 5
ROUNDS = 15
REPEATS = 3
STOCK = ('S', '测试仓', '本公司')
DAY = '2026-11-28'


def baseline():
    source = subprocess.check_output(['git', 'show', BASE + ':trade.py'], cwd=ROOT)
    module = types.ModuleType('baseline_trade')
    exec(compile(source, BASE + ':trade.py', 'exec'), module.__dict__)
    return module


def order(index):
    return dict(source_id=f'L{index}', order_no=f'O{index}', group_code='G', sku=STOCK[0],
                ordered_on=DAY, qty=1, retail_cents=300, status='待发货')


def seed(old, db):
    old.init(db)
    with db:
        old.create_group(db, dict(code='G', name='测试团', client='甲', brand='乙', starts_on=DAY, ends_on=DAY,
            items=[dict(sku=STOCK[0], name='茶', warehouse=STOCK[1], kind='自有',
                        cost_cents=100, supply_cents=200, retail_cents=300)]))
        old.sync_stock(db, dict(sku=STOCK[0], warehouse=STOCK[1], owner=STOCK[2], quantity=N+1000,
                               occurred_on=DAY, ref='COUNT'))
        old.enter_order(db, order(1))
        # Copy the first real order to avoid timing the quadratic baseline during setup.
        columns = ','.join(r[1] for r in db.execute('PRAGMA table_info(tr_orders)')
                           if r[1] not in ('id','source_id','order_no'))
        db.execute(f"""WITH RECURSIVE seq(i) AS
            (SELECT 2 UNION ALL SELECT i+1 FROM seq WHERE i<?)
            INSERT INTO tr_orders(source_id, order_no, {columns})
            SELECT 'L'||i, 'O'||i, {columns} FROM seq CROSS JOIN tr_orders WHERE id=1""", (N,))
        db.execute("""INSERT INTO tr_promo_orders(order_id,ordered_at,rule_id,state,role)
            SELECT o.id,p.ordered_at,p.rule_id,p.state,p.role FROM tr_orders o
            JOIN tr_promo_orders p ON p.order_id=1 WHERE o.id>1""")


def plan(module, db):
    trace = []
    db.set_trace_callback(trace.append)
    try:
        module.stock_level(db, *STOCK)
    finally:
        db.set_trace_callback(None)
    return [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + trace[0])]


def measure(variants, operation):
    samples = {name: [] for name in variants}
    for i in range(WARMUP + ROUNDS):
        results = []
        # Alternate which implementation runs first. Use identical inputs per pair.
        for name in list(variants)[::1 if i % 2 else -1]:
            module, db = variants[name]
            start = time.perf_counter_ns()
            batch = [operation(module, db, N+1+i*REPEATS+j) for j in range(REPEATS)]
            took = (time.perf_counter_ns()-start)/REPEATS/1000
            results.append(batch)
            if i >= WARMUP:
                samples[name].append(took)
        if results[0] != results[1]:
            raise AssertionError('Baseline and candidate results differ')
    medians = {name: statistics.median(values) for name, values in samples.items()}
    return dict(samples_us=samples, median_us=medians,
                speedup=round(medians['baseline']/medians['candidate'], 2))


def insert(module, db, index):
    with db:
        return module.enter_order(db, order(index))


def main():
    old = baseline()
    with closing(sqlite3.connect(':memory:')) as first, closing(sqlite3.connect(':memory:')) as second:
        for db in (first, second):
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
        seed(old, first)
        first.backup(second)
        trade.init(second)
        second.commit()
        variants = {'baseline': (old, first), 'candidate': (trade, second)}
        plans = {name: plan(*pair) for name, pair in variants.items()}
        if not any('tr_orders_reserved' in row for row in plans['baseline']):
            raise AssertionError('Expected indexed baseline')
        before = old.stock_level(first, *STOCK)
        if before != trade.stock_level(second, *STOCK) or before['reserved'] != N:
            raise AssertionError('Reservation backfill mismatch')
        lookup = measure(variants, lambda module, db, _: module.stock_level(db, *STOCK))
        booking = measure(variants, insert)
        after = old.stock_level(first, *STOCK)
        if after != trade.stock_level(second, *STOCK) or after['reserved'] != N+(WARMUP+ROUNDS)*REPEATS:
            raise AssertionError('Incorrect reservation after inserts')
        print(json.dumps(dict(baseline_commit=BASE,
            candidate_trade_sha256=hashlib.sha256((ROOT/'trade.py').read_bytes()).hexdigest(),
            python=sys.version.split()[0], sqlite=sqlite3.sqlite_version, storage=':memory:',
            pending_order_lines=N, warmup_rounds=WARMUP, measured_rounds=ROUNDS, calls_per_round=REPEATS,
            results_equal=True, initial_stock=before, final_stock=after, plans=plans,
            stock_level=lookup, enter_order_with_commit=booking), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
