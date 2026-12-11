"""Create verified online backups and restore into a fresh database path."""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path


# Stable business fields from the original pilot schema. Later optional sources,
# revision tables, and columns added by migrations can be absent in older backups.
CORE_COLUMNS = {
    "erp_settings": "key value",
    "erp_users": "id name password_hash role",
    "erp_sessions": "token_hash user_id csrf expires",
    "erp_audit": "id user_id action created_at",
    "tr_groups": "code name client brand starts_on ends_on mechanism ar_node ap_node",
    "tr_stock": "sku warehouse owner kind on_hand updated_on",
    "tr_items": "group_code sku name retail_cents supply_cents cost_cents warehouse owner",
    "tr_orders": ("id source_id order_no line_no group_code sku warehouse owner ordered_on qty "
                  "retail_cents supply_cents cost_cents status rank initial_rank"),
    "tr_stock_moves": "id ref sku warehouse owner occurred_on delta ending reason",
    "tr_refunds": "id source_id order_id occurred_on qty retail_amount ar_amount ap_amount restock note",
    "tr_vouchers": "ref side party paid_on amount fingerprint",
    "tr_payments": "voucher order_id amount",
    "ad_clients": "client low_balance low_days",
    "ad_accounts": "account_id client wallet_id product start_date",
    "ad_spend": "account_id date spend eligible",
    "ad_wallets": "wallet_id date balance",
    "ad_policies": "policy_id client product name start_date end_date mode tiers",
    "ad_confirmations": "policy_id month amount",
    "ad_advances": "ref client date due amount owner",
    "ad_repayments": "ref advance_ref date amount",
    "customer_deposits": "ref client received_on amount account_id",
    "deposit_uses": "ref deposit_ref applied_on target_type target amount posting_ref",
    "sp_docs": "id brand kind bill revision bill_on effective_on status amount unpaid origin digest",
    "sp_lines": "doc_id line_id order_source order_no order_line sku amount",
    "sp_balances": "brand as_of revision amount origin",
    "product_library": "sku name brand updated",
    "product_sources": "id sku kind title content url mime blob created",
    "product_drafts": "id sku version snapshot created",
    "job_imports": "id kind digest source stamp count",
    "job_reports": "id kind start_day end_day key state reason stamp attempts count payload",
}

# These ledgers were added after the pilot. Published views identify backups
# that already use the deposit adjustment schema even when its table is lost.
LATER_COLUMNS = {
    "deposit_adjustments": "ref deposit_ref use_ref day amount reason actor posting_ref",
    "erp_disabled_users": "user_id",
    "product_edits": "sku revision old_name new_name old_brand new_brand actor changed_at",
}


def readonly(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def verify(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("数据库完整性检查失败")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("数据库包含无效的外键记录")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    required_tables = dict(CORE_COLUMNS)
    required_tables.update({name: fields for name, fields in LATER_COLUMNS.items() if name in tables})
    if conn.execute("""SELECT 1 FROM sqlite_master WHERE type='view'
                       AND name IN ('deposit_events','effective_repayments') LIMIT 1""").fetchone():
        required_tables["deposit_adjustments"] = LATER_COLUMNS["deposit_adjustments"]
    missing = required_tables.keys() - tables
    if missing:
        raise ValueError("备份缺少 ERP 核心表：" + "、".join(sorted(missing)))
    for table, required in required_tables.items():
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        missing = set(required.split()) - columns
        if missing:
            raise ValueError(f"备份缺少 {table} 字段：" + "、".join(sorted(missing)))
    mode = conn.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
    if mode is None or mode[0] not in {"demo", "production"}:
        raise ValueError("备份缺少有效的运行模式")


def backup(db_path, stream):
    with tempfile.TemporaryDirectory(dir=db_path.parent, prefix=".snapshot-") as tmp:
        snapshot = Path(tmp) / "backup.sqlite3"
        with closing(readonly(db_path)) as source, closing(sqlite3.connect(snapshot)) as dest:
            source.backup(dest, pages=256)
            # A self-contained file makes streamed backups portable across WAL configurations.
            dest.execute("PRAGMA journal_mode=DELETE")
            verify(dest)
        with snapshot.open("rb") as input_file:
            shutil.copyfileobj(input_file, stream, 1024 * 1024)


def restore(stream, new_path):
    if new_path.exists() or any(Path(str(new_path) + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        raise ValueError("目标已有数据库文件，请选择全新的文件名")
    with tempfile.TemporaryDirectory(dir=new_path.parent, prefix=".restore-") as tmp:
        snapshot = Path(tmp) / "checked.sqlite3"
        with snapshot.open("xb") as output_file:
            shutil.copyfileobj(stream, output_file, 1024 * 1024)
            output_file.flush()
            os.fsync(output_file.fileno())
        snapshot.chmod(0o600)
        with closing(sqlite3.connect(snapshot)) as restored:
            verify(restored)
            # Sessions revoked after a snapshot must never become valid again.
            restored.execute("PRAGMA journal_mode=DELETE")
            with restored:
                restored.execute("DELETE FROM erp_sessions")
            # Publish a clean standalone database with persistent WAL mode already enabled.
            if restored.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ValueError("无法为还原库启用 WAL")
        # Publish only after verification, without replacing any concurrent restore.
        os.link(snapshot, new_path)
        dfd = os.open(str(new_path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    b = sub.add_parser("backup", help="将一致性快照写入标准输出")
    b.add_argument("--db", type=Path, default=os.environ.get("ERP_DB"))
    sub.add_parser("restore", help="从标准输入还原至全新数据库").add_argument("new_db", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "backup":
            if args.db is None:
                parser.error("请指定 --db 或 ERP_DB")
            if sys.stdout.isatty():
                parser.error("请将标准输出重定向至备份文件")
            backup(args.db, sys.stdout.buffer)
        else:
            if sys.stdin.isatty():
                parser.error("请将备份文件重定向至标准输入")
            restore(sys.stdin.buffer, args.new_db)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
