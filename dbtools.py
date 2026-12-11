"""Create verified online backups and restore into a fresh database path."""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path


def readonly(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def verify(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("数据库完整性检查失败")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("数据库包含无效的外键记录")
    required = {"erp_settings", "erp_users", "erp_sessions"}
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required.issubset(tables):
        raise ValueError("备份缺少禾序 ERP 系统表")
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
