import sqlite3
import unittest

import ads
import party_registry
import portal
import products
import supplier
import trade


class PartyRegistryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("CREATE TABLE erp_users(id INTEGER PRIMARY KEY,role TEXT)")
        for module in (trade, ads, products, supplier):
            module.init(self.db)
        self.group("G1","同名","同名")
        self.db.execute("INSERT INTO ad_clients(client) VALUES ('同名')")
        self.db.execute("INSERT INTO sp_balances VALUES ('旧品牌','2026-01-01',1,0,'手工')")
        portal.init(self.db)
        self.initial = portal.clients(self.db)
        party_registry.init(self.db)

    def group(self, code, client, brand):
        self.db.execute("INSERT INTO tr_groups VALUES(?,?,?,?,'2026-01-01','2026-02-01','',1,1)",
                        (code,code,client,brand))

    def rows(self, **query):
        return party_registry.list_parties(self.db,query)["rows"]

    def test_migration_reuses_customer_ids_and_keeps_namespaces(self):
        self.assertEqual(self.initial,portal.clients(self.db))
        self.assertEqual([r["kind"] for r in self.rows(q="同名")],["brand","customer"])
        self.assertEqual(self.rows(kind="customer")[0]["id"],self.initial[0]["id"])
        self.assertEqual(len(self.rows(kind="brand",q="旧品牌")),1)
        self.group("G2","同名","同名")
        ids = list(self.db.execute("SELECT client_id,brand_id FROM party_group_ids"))
        self.assertEqual(ids[0],ids[1])
        before = self.rows()
        portal.init(self.db)
        party_registry.init(self.db)
        self.assertEqual(before,self.rows())

    def test_new_and_changed_rows_preserve_old_id(self):
        self.db.execute("INSERT INTO product_library VALUES('S1','样品','品牌A','2026-01-02')")
        old = self.rows(q="品牌A")[0]
        self.db.execute("UPDATE product_library SET brand='品牌B'")
        self.assertEqual(self.rows(kind="brand",id=old["id"]),[old])
        self.assertEqual(len(self.rows(q="品牌B")),1)
        self.db.execute("INSERT INTO sp_balances VALUES ('品牌B','2026-01-02',1,0,'手工')")
        self.db.execute("INSERT INTO tr_vouchers VALUES('v','ar','新客户','2026-01-02',100,'fp')")
        self.assertEqual(len(self.rows(q="品牌B")),1)
        self.assertEqual([r["kind"] for r in self.rows(q="新客户")],["customer"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE party_brands SET brand='X'")
        for table in ("party_brands","portal_clients"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute("DELETE FROM "+table)

    def test_transaction_rollback_and_pagination(self):
        self.db.commit()
        self.group("G3","回滚客户","回滚品牌")
        self.assertEqual(len(self.rows(q="回滚")),2)
        self.db.rollback()
        self.assertEqual(self.rows(q="回滚"),[])
        result = party_registry.list_parties(self.db,{"limit":"1"})
        self.assertEqual(result["next_offset"],1)
        self.assertEqual(result["rows"]+self.rows(offset="1"),self.rows())
        for query in ({"kind":"x"},{"id":"1"},{"limit":"201"},{"offset":-1},{"other":True}):
            with self.assertRaises(ValueError):
                self.rows(**query)


class PartyEndpointTests(unittest.TestCase):
    def test_authenticated_directory_not_available_via_customer_login(self):
        import os
        import secrets
        import tempfile
        from unittest.mock import patch
        import server
        from test_server import Browser

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "ERP_DEMO":"1", "ERP_DB":os.path.join(tmp,"directory.db"),
        }):
            server.initialize()
            admin = Browser()
            self.assertEqual(admin.call("/api/login", {"demo":True}, host="localhost")[0],200)
            first = admin.call("/api/parties?kind=customer&limit=1")[1]["rows"][0]
            lookup = "/api/parties?kind=customer&id="+str(first["id"])
            self.assertEqual(admin.call(lookup)[1]["rows"],[first])
            self.assertEqual(admin.call("/api/parties?id=1")[0],400)
            credentials = dict(username="customer_login",password=secrets.token_urlsafe(18))
            self.assertEqual(admin.call("/api/staff/credentials",dict(
                credentials,operation="create",kind="customer",client=first["id"]))[0],200)
            customer = Browser()
            self.assertEqual(customer.call("/api/login",credentials)[1]["role"],"customer")
            self.assertEqual(customer.call(lookup)[0],403)
