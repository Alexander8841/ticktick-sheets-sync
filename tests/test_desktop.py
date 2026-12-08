import copy
import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from src import sync
from src.config import AppConfig
from src.desktop_runtime import configure_proxy, due_slot, plan_signature, run_sync, ticktick_projects


class DesktopSyncTests(unittest.TestCase):
    def setUp(self):
        self.ref = [["Имя", "Часы", "Ставка"], ["Лиза", "1.5", 1800]]
        self.rows = [
            ["Дата", "Ученик", "Длительность (ч)", "", "", "", "", "Task ID", "Ставка"],
            ["19.10.2026 12:00", "Лиза", "1,5", "", "", "", "", "task-1", 1800],
            ["19.10.2026 13:30", "Лиза", "1,5", "", "", "", "", "manual", 1800],
            ["19.05.2026 12:00", "Лиза", "1,5", "", "", "", "", "previous-year", 1800],
        ]
        self.sheet, self.log, self.ref_sheet = Mock(), Mock(), Mock()
        self.log.get_all_values.side_effect = lambda *a, **k: copy.deepcopy(self.rows)
        self.ref_sheet.get_all_values.return_value = self.ref
        self.sheet.worksheet.side_effect = lambda name: self.ref_sheet if name == "Справочник" else self.log
        self.sheet.fetch_sheet_metadata.return_value = {"sheets": [{
            "properties": {"title": "Лог", "sheetId": 7, "gridProperties": {"rowCount": 10, "columnCount": 9}}
        }]}
        self.cfg = AppConfig("unused", "unused", "2026-09-01")
        self.task = {"id": "task-1", "student": "Лиза", "duration": 1.5,
                     "datetime": datetime(2026, 10, 19, 12)}

    def test_preview_predicts_removal_without_sheet_writes(self):
        result = sync.sync_google_sheets([], self.sheet, config=self.cfg, preview=True)
        self.assertEqual([row["id"] for row in result.cancelled], ["task-1"])
        self.sheet.batch_update.assert_not_called()
        self.log.batch_update.assert_not_called()
        self.log.batch_clear.assert_not_called()
        self.log.update_acell.assert_not_called()

    def test_preview_confirms_lesson_identity_not_only_the_count(self):
        first = sync.sync_google_sheets([], self.sheet, config=self.cfg, preview=True)
        self.rows[1][7] = "different-task"
        second = sync.sync_google_sheets([], self.sheet, config=self.cfg, preview=True)
        self.assertNotEqual(plan_signature(first), plan_signature(second))

    def test_lost_delete_response_reloads_rows_without_repeating_delete(self):
        deletes = []

        def write(body):
            for req in body["requests"]:
                if "deleteDimension" in req:
                    index = req["deleteDimension"]["range"]["startIndex"]
                    deletes.append(self.rows[index][7])
                    self.rows.pop(index)
                    raise requests.exceptions.ReadTimeout("response lost")

        self.sheet.batch_update.side_effect = write

        @contextmanager
        def open_sheet(_):
            yield self.sheet, self.cfg

        with (
            patch("src.desktop_runtime.open_spreadsheet", side_effect=open_sheet) as opener,
            patch("src.desktop_runtime.validate_source"),
            patch.object(sync, "get_ticktick_tasks", return_value=[]),
            patch.object(sync, "ensure_accounting_workbook"),
            patch.object(sync, "ensure_log_integrity", return_value=([], [])),
            patch.object(sync, "get_current_stats", return_value={"errors": []}),
        ):
            outcome = run_sync({}, wait=lambda _: None)
        self.assertTrue(outcome.written)
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(deletes, ["task-1"])
        self.assertEqual([row[7] for row in self.rows[1:]], ["manual", "previous-year"])

    def test_proxy_failure_does_not_open_an_interactive_login(self):
        with patch("src.desktop_runtime.open_spreadsheet",
                   side_effect=requests.exceptions.ProxyError("offline")) as opener:
            outcome = run_sync({}, preview=True, wait=lambda _: None)
        self.assertEqual(opener.call_count, 3)
        self.assertTrue(outcome.retry_later)
        self.assertIn("Прокси", outcome.message)

    def test_direct_and_manual_proxy_override_environment(self):
        with requests.Session() as session:
            configure_proxy(session, {"proxy_mode": "direct"})
            self.assertFalse(session.trust_env)
        with requests.Session() as session:
            configure_proxy(session, {"proxy_mode": "manual", "proxy_url": "http://127.0.0.1:10809"})
            self.assertEqual(session.proxies["https"], "http://127.0.0.1:10809")
            self.assertFalse(session.trust_env)

    def test_catch_up_after_sleep_uses_the_most_recent_daily_slot(self):
        self.assertEqual(due_slot(datetime(2026, 12, 6, 9)), "2026-12-05")
        self.assertEqual(due_slot(datetime(2026, 12, 6, 22)), "2026-12-06")

    def test_run_lock_prevents_two_writers(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"LOCALAPPDATA": directory}):
            with sync.run_lock() as first, sync.run_lock() as second:
                self.assertTrue(first)
                self.assertFalse(second)
            with sync.run_lock() as next_run:
                self.assertTrue(next_run)

    def test_project_list_reads_existing_sqlite_with_special_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "TickTick # demo.db"
            with sqlite3.connect(path) as database:
                database.execute("CREATE TABLE ProjectModel (id TEXT, name TEXT)")
                database.execute("INSERT INTO ProjectModel VALUES ('p-1', 'Занятия')")
            database.close()
            self.assertEqual(ticktick_projects(path), [("p-1", "Занятия")])


if __name__ == "__main__":
    unittest.main()
