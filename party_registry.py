"""Immutable, typed party identifiers shared by legacy name-keyed business records."""
import trade


# SQL identifiers and predicates are fixed application schema, never request data.
# portal.init owns the initial import and INSERT triggers for groups and ad clients.
SOURCES = (
    ("portal_clients", "client", "tr_groups", "client", None, True),
    ("portal_clients", "client", "ad_clients", "client", None, True),
    ("portal_clients", "client", "customer_deposits", "client", None, False),
    ("portal_clients", "client", "tr_vouchers", "party", "ar", False),
    ("party_brands", "brand", "tr_vouchers", "party", "ap", False),
    ("party_brands", "brand", "tr_groups", "brand", None, False),
    ("party_brands", "brand", "sp_docs", "brand", None, False),
    ("party_brands", "brand", "sp_balances", "brand", None, False),
    ("party_brands", "brand", "product_library", "brand", None, False),
    ("party_brands", "brand", "product_edits", "old_brand", None, False),
    ("party_brands", "brand", "product_edits", "new_brand", None, False),
)


def init(db):
    """Run after portal.init. Install each trigger and its backfill atomically."""
    db.execute("SAVEPOINT register_parties")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS party_brands(
            id INTEGER PRIMARY KEY, brand TEXT NOT NULL UNIQUE)""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS party_fixed_brand BEFORE UPDATE ON party_brands
            BEGIN SELECT RAISE(ABORT,'品牌标识不可转让'); END""")
        for registry in ("portal_clients", "party_brands"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS party_keep_{registry} BEFORE DELETE ON {registry}
                BEGIN SELECT RAISE(ABORT,'往来单位编号不可删除或重新分配'); END""")
        existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        for registry, key, source, column, side, portal_owned in SOURCES:
            name = f"party_{source}_{column}_{key}"
            watched = column + (",side" if side else "")
            condition = f" AND NEW.side='{side}'" if side else ""
            for suffix, action in (("edit", f"UPDATE OF {watched}"), ("add", "INSERT")):
                trigger = name + "_" + suffix
                if trigger in existing or (portal_owned and suffix == "add"):
                    continue
                db.execute(f"""CREATE TRIGGER {trigger} AFTER {action} ON {source}
                    WHEN trim(NEW.{column})<>''{condition} BEGIN
                      INSERT INTO {registry}({key}) VALUES(NEW.{column}) ON CONFLICT({key}) DO NOTHING;
                    END""")
                if suffix == "add":
                    where = f" AND side='{side}'" if side else ""
                    db.execute(f"""INSERT OR IGNORE INTO {registry}({key})
                        SELECT DISTINCT {column} FROM {source}
                        WHERE trim({column})<>''{where} ORDER BY {column}""")
        db.execute("""CREATE VIEW IF NOT EXISTS party_directory AS
            SELECT 'customer' kind,id,client name FROM portal_clients
            UNION ALL SELECT 'brand',id,brand FROM party_brands""")
        db.execute("""CREATE VIEW IF NOT EXISTS party_group_ids AS
            SELECT g.code AS group_code,c.id AS client_id,b.id AS brand_id FROM tr_groups g
            JOIN portal_clients c ON c.client=g.client JOIN party_brands b ON b.brand=g.brand""")
    except Exception:
        db.execute("ROLLBACK TO register_parties")
        raise
    finally:
        db.execute("RELEASE register_parties")


def list_parties(db, query):
    """Internal directory. IDs are local to their type and database."""
    if set(query) - {"kind","q","id","offset","limit"}:
        raise ValueError("往来单位查询参数无效")
    kind = query.get("kind", "")
    if kind not in ("", "customer", "brand") or ("id" in query and not kind):
        raise ValueError("请指定往来单位类别 customer 或 brand")
    offset = trade.integer(query.get("offset", 0), "偏移量")
    limit = trade.integer(query.get("limit", 50), "每页条数", 1, 200)
    where, params = [], []
    if kind:
        where.append("kind=?")
        params.append(kind)
    if "id" in query:
        where.append("id=?")
        params.append(trade.integer(query["id"], "往来单位编号", 1, 2**63-1))
    if query.get("q"):
        where.append("instr(name,?)>0")
        params.append(trade.text_field(query, "q", "客户或品牌名", 160))
    predicate = " WHERE " + " AND ".join(where) if where else ""
    rows = [dict(row) for row in db.execute(
        "SELECT kind,id,name FROM party_directory" + predicate + " ORDER BY kind,id LIMIT ? OFFSET ?",
        (*params, limit+1, offset))]
    return {"rows": rows[:limit], "next_offset": offset+limit if len(rows)>limit else None}
