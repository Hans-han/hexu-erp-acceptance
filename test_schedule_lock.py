"""Closed periods and complete schedule audit trails on new and upgraded databases."""
import json
import sqlite3
import unittest

import audit_log
import server
import test_group_editor


class ScheduleLockTests(unittest.TestCase):
    def setUp(self):
        fixture = test_group_editor.GroupEditorSuite()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.editor = fixture.login("group-editor")
        self.admin = fixture.login("test-owner")
        self.db = server.connect()
        self.addCleanup(self.db.close)

    def create(self, code, start, end, expected=200):
        status, body = self.editor.call("/api/trade/groups", dict(
            code=code, name="档期测试", client="客户", brand="品牌", starts_on=start, ends_on=end))
        self.assertEqual(status, expected, body)

    def close_january(self):
        status, body = self.admin.call("/api/finance-control", dict(
            action="close", through="2026-01-31", reason="一月已复核"))
        self.assertEqual(status, 200, body)

    def read(self, code):
        return tuple(self.db.execute("""SELECT g.starts_on,g.ends_on,w.starts_at,w.ends_at
            FROM tr_groups g JOIN tr_windows w ON w.group_code=g.code WHERE g.code=?""",
            (code,)).fetchone())

    def test_old_new_crossing_and_time_only_windows_are_locked(self):
        self.create("old", "2026-01-01", "2026-01-05")
        self.create("cross", "2026-01-31", "2026-02-05")
        self.create("open", "2026-02-01", "2026-02-05")
        self.close_january()
        server.initialize()
        for code, when in (
            ("old", dict(starts_on="2026-02-01", ends_on="2026-02-05")),
            ("cross", dict(starts_on="2026-02-01", ends_on="2026-02-05")),
            ("old", dict(starts_at="2026-01-01T12:30", ends_at="2026-01-05T16:00")),
            ("open", dict(starts_at="2026-01-31T15:59:59Z", ends_on="2026-02-05")),
        ):
            with self.subTest(group=code, fields=when):
                old = self.read(code)
                status, body = self.editor.call("/api/trade/window", dict(group_code=code, **when))
                self.assertEqual(status, 409, body)
                self.assertIn("会计期间已关闭", body["error"])
                self.assertEqual(self.read(code), old)
        self.assertEqual(self.db.execute("""SELECT count(*) FROM erp_trace
            WHERE action='/api/trade/window' AND result='conflict' AND name='group-editor'""").fetchone()[0], 4)
        self.assertFalse(self.db.execute("SELECT 1 FROM erp_trace WHERE action='UPDATE tr_windows'").fetchone())
        self.create("late", "2026-01-31", "2026-02-01", 409)
        self.assertFalse(self.db.execute("SELECT 1 FROM tr_groups WHERE code='late'").fetchone())
        # Exactly midnight in Beijing on February 1 remains open.
        status, body = self.editor.call("/api/trade/window", dict(
            group_code="open", starts_at="2026-01-31T16:00:00Z", ends_on="2026-02-07"))
        self.assertEqual(status, 200, body)
        self.assertEqual(self.read("open")[2:], ("2026-02-01T00:00:00", "2026-02-07T23:59:59"))

    def test_database_guards_both_projections_without_http(self):
        self.create("old", "2026-01-20", "2026-01-28")
        self.create("open", "2026-02-05", "2026-02-08")
        self.close_january()
        for statement in (
            "UPDATE tr_groups SET starts_on='2026-02-01', ends_on='2026-02-02' WHERE code='old'",
            "UPDATE tr_windows SET ends_at='2026-02-03T12:00:00' WHERE group_code='old'",
            "UPDATE tr_groups SET starts_on='2026-01-31' WHERE code='open'",
            "UPDATE tr_windows SET starts_at='2026-01-31T23:59:59' WHERE group_code='open'",
            "DELETE FROM tr_windows WHERE group_code='old'",
        ):
            with self.subTest(sql=statement), self.assertRaisesRegex(sqlite3.IntegrityError, "已关闭"), self.db:
                self.db.execute(statement)

    def test_existing_trigger_is_upgraded_and_change_links_to_authenticated_request(self):
        self.create("move", "2026-02-01", "2026-02-05")
        with self.db:
            for table in ("tr_groups", "tr_windows"):
                self.db.execute(f"DROP TRIGGER log_{table}_UPDATE")
                self.db.execute(f"CREATE TRIGGER log_{table}_UPDATE AFTER UPDATE ON {table} BEGIN SELECT 1; END")
        server.initialize()
        version = self.db.execute("PRAGMA schema_version").fetchone()[0]
        audit_log.init(self.db)
        self.assertEqual(self.db.execute("PRAGMA schema_version").fetchone()[0], version)
        for day, clock in (("03", "08:15"), ("03", "09:30")):
            old = self.read("move")
            status, body = self.editor.call("/api/trade/window", dict(
                group_code="move", starts_at=f"2026-02-{day}T{clock}", ends_on="2026-02-07",
                _actor="伪造账号", reason_code="CLIENT_REQUEST"))
            self.assertEqual(status, 200, body)
            current = self.read("move")
            entry = self.db.execute("""SELECT t.*, e.details AS request FROM erp_trace t
                  JOIN erp_trace e ON e.request_id=t.request_id AND e.action='/api/trade/window'
                  WHERE t.action='UPDATE tr_windows' AND e.result='ok' ORDER BY t.id DESC LIMIT 1""").fetchone()
            self.assertEqual(entry["name"], "group-editor")
            self.assertTrue(entry["created_at"])
            self.assertEqual(json.loads(entry["request"])["input"]["reason_code"], "CLIENT_REQUEST")
            values = json.loads(entry["details"])
            for label, dates in (("before", old), ("after", current)):
                self.assertEqual(values[label], dict(group_code="move", starts_at=dates[2], ends_at=dates[3]))
        edits = self.db.execute("SELECT details FROM erp_trace WHERE action='UPDATE tr_groups'").fetchall()
        self.assertEqual(len(edits), 1)
        self.assertEqual(json.loads(edits[0][0])["before"]["starts_on"], "2026-02-01")
        self.assertEqual(json.loads(edits[0][0])["after"]["starts_on"], "2026-02-03")
