"""Read mapped dropship SKU availability from the Jackyun inventory endpoint."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import jobs
from jackyun_sync import field, id_text, read_page, whole

METHOD = "erp.stockquantity.get"


def collect(config, fetch, clock=jobs.now):
    source = id_text(config["tenant"])
    mapping, scope = config["response"], config["items"]
    if not isinstance(scope, list) or not 0 < len(scope) <= 2000:
        raise ValueError("请配置 1–2000 个已核实的代发库存映射")
    seen_source, seen_target, rows = set(), set(), []
    for item in scope:
        remote = tuple(id_text(item[k]) for k in ("warehouseCode", "skuBarcode"))
        target = tuple(id_text(item[k]) for k in ("sku", "warehouse", "owner"))
        if remote in seen_source or target in seen_target:
            raise ValueError("品牌库存映射重复，请核对仓库、货主与 SKU")
        seen_source.add(remote)
        seen_target.add(target)
        payload = fetch({"warehouseCode": remote[0], "skuBarcode": remote[1],
                         "pageIndex": 0, "pageSize": 50})
        if str(field(payload, mapping["code"])) != str(mapping["success"]):
            raise ValueError("吉客云库存读取失败")
        records = field(payload, mapping["records"])
        if not isinstance(records, list) or len(records) != 1:
            raise ValueError("该仓库条码未返回唯一库存行，请核验映射，原库存保留")
        if "total" in mapping and whole(field(payload, mapping["total"])) != 1:
            raise ValueError("库存分页总数与指定仓库条码不符")
        row = records[0]
        if tuple(id_text(field(row, mapping[k])) for k in ("warehouseCode", "skuBarcode")) != remote:
            raise ValueError("上游库存仓库或条码与请求不一致")
        quantity = whole(field(row, mapping["available"]))
        if quantity > 100000000:
            raise ValueError("品牌可供数量超出上限")
        # This is the observation time of the read, independent of stock modification time.
        observed = clock().astimezone(jobs.CST).isoformat(timespec="microseconds")
        ref = hashlib.sha256(json.dumps([source, *remote, observed]).encode()).hexdigest()[:36]
        rows.append(dict(zip(("sku", "warehouse", "owner"), target),
                         ref="jky-stock-"+ref, observed_at=observed, quantity=quantity))
    return rows


def apply_rows(db, rows, apply=False):
    db.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            jobs.partner_stock(db, row)
        if apply:
            db.commit()
        else:
            db.rollback()
    except BaseException:
        db.rollback()
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--cli", default="jky-cli")
    a = p.parse_args()
    config = json.loads(a.config.read_text(encoding="utf8"))
    rows = collect(config, lambda req: read_page(a.cli, req, METHOD))
    with contextlib.closing(sqlite3.connect(a.db.resolve().as_uri()+"?mode=rw", uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        apply_rows(db, rows, a.apply)
    print(f"{'提交' if a.apply else '预检回滚'} {len(rows)} 条品牌库存")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        sys.exit(f"库存同步失败：{exc}")
