"""Refuse a misrouted data volume before any ERP process opens SQLite."""
import fcntl
import os
from pathlib import Path
import re
import sys
import sqlite3
from contextlib import closing


def guard(root, identity, initialize=False):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}:[a-f0-9]{32}", identity):
        raise ValueError("公司身份无效")
    marker = root / ".erp-company"
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        fresh = not marker.exists()
        if fresh:
            if not initialize or any(root.iterdir()):
                raise ValueError("拒绝使用未标识的数据卷。只有初始化程序可接管空卷")
            with marker.open("x", encoding="ascii") as stream:
                stream.write(identity)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(fd)
        if marker.is_symlink() or not marker.is_file() or marker.read_text(encoding="ascii") != identity:
            raise ValueError("数据卷所属公司不符，拒绝启动")
        database = root / "erp.sqlite3"
        if database.is_symlink() or (not fresh and not database.is_file()):
            raise ValueError("数据库文件缺失或为符号链接，拒绝启动")
        with closing(sqlite3.connect(database)) as db, db:
            if fresh:
                db.execute("CREATE TABLE erp_company_identity(id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)")
                db.execute("INSERT INTO erp_company_identity VALUES(1,?)", (identity,))
            try:
                row = db.execute("SELECT identity FROM erp_company_identity WHERE id=1").fetchone()
            except sqlite3.DatabaseError as exc:
                raise ValueError("数据库未标识或损坏") from exc
            if not row or row[0] != identity:
                raise ValueError("数据库所属公司不符，拒绝启动")
    finally:
        os.close(fd)


if __name__ == "__main__":
    identity, *command = sys.argv[1:]
    if os.getenv("ERP_DB") != "/data/erp.sqlite3" or os.getenv("ERP_DEMO") != "0":
        raise ValueError("数据库路径或环境不符")
    guard(Path("/data"), identity, command == ["python", "server.py", "--init"])
    os.execvp(command[0], command)
