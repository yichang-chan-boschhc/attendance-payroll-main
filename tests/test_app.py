import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import app


class AttendanceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.database_path = os.path.join(cls.temp_dir.name, "test.db")
        cls.database_patch = patch.object(app, "DATABASE_PATH", cls.database_path)
        cls.database_patch.start()
        app.initialize_database()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.RequestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.daemon = True
        cls.thread.start()
        cls.base_url = "http://127.0.0.1:{}".format(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.database_patch.stop()
        cls.temp_dir.cleanup()

    def call_api(self, path, method="GET", payload=None, extra_headers=None):
        data = None
        headers = dict(extra_headers or {})
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            response = urlopen(request)
        except HTTPError as error:
            response = error
        return response.code, json.loads(response.read().decode("utf-8"))

    def test_home_page_and_browser_script_are_served(self):
        page = urlopen(self.base_url + "/").read().decode("utf-8")
        script = urlopen(self.base_url + "/app.js").read().decode("utf-8")
        self.assertIn("出勤與薪資管理", page)
        self.assertIn("loadPayroll", script)

    def test_payroll_recalculates_after_attendance_edit(self):
        status, employee = self.call_api(
            "/api/employees",
            "POST",
            {"employee_no": "T001", "name": "測試員工", "hourly_rate": 200},
        )
        self.assertEqual(status, 201)
        attendance = {
            "employee_id": employee["id"],
            "work_date": "2026-11-03",
            "regular_hours": 8,
            "overtime_hours": 2,
            "allowance": 100,
            "deduction": 20,
            "notes": "",
        }
        status, record = self.call_api("/api/attendance", "POST", attendance)
        self.assertEqual(status, 201)

        status, payroll = self.call_api("/api/payroll?month=2026-11")
        self.assertEqual(status, 200)
        self.assertEqual(payroll["rows"][0]["total_pay"], 2212)

        attendance["regular_hours"] = 7
        self.call_api("/api/attendance/{}".format(record["id"]), "PUT", attendance)
        status, payroll = self.call_api("/api/payroll?month=2026-11")
        self.assertEqual(status, 200)
        self.assertEqual(payroll["rows"][0]["total_pay"], 2012)

    def test_duplicate_daily_entry_returns_conflict(self):
        status, employee = self.call_api(
            "/api/employees",
            "POST",
            {"employee_no": "T002", "name": "另一位員工", "hourly_rate": 180},
        )
        self.assertEqual(status, 201)
        payload = {
            "employee_id": employee["id"],
            "work_date": "2026-11-04",
            "regular_hours": 8,
            "overtime_hours": 0,
        }
        self.assertEqual(self.call_api("/api/attendance", "POST", payload)[0], 201)
        self.assertEqual(self.call_api("/api/attendance", "POST", payload)[0], 409)

    def test_employee_update_accepts_and_persists_active_state(self):
        status, employee = self.call_api(
            "/api/employees",
            "POST",
            {"employee_no": "T003", "name": "可修改員工", "hourly_rate": 190},
        )
        self.assertEqual(status, 201)
        status, result = self.call_api(
            "/api/employees/{}".format(employee["id"]),
            "PUT",
            {
                "employee_no": "T003",
                "name": "已更新姓名",
                "hourly_rate": 200,
                "active": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["updated"])
        status, employees = self.call_api("/api/employees")
        self.assertEqual(status, 200)
        updated = [item for item in employees if item["id"] == employee["id"]][0]
        self.assertEqual(updated["name"], "已更新姓名")
        self.assertEqual(updated["hourly_rate"], 200)

    def test_production_requires_password_and_accepts_signed_session(self):
        config = {
            "APP_ENV": "production",
            "APP_PASSWORD": "test-password-123",
            "SESSION_SECRET": "test-session-secret-with-at-least-32-chars",
        }
        with patch.dict(os.environ, config):
            status, result = self.call_api("/api/employees")
            self.assertEqual(status, 401)
            self.assertEqual(result["error"], "請先登入")

            status, result = self.call_api(
                "/api/login", "POST", {"password": "wrong-password"}
            )
            self.assertEqual(status, 401)

            request = Request(
                self.base_url + "/api/login",
                data=json.dumps({"password": config["APP_PASSWORD"]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            response = urlopen(request)
            self.assertEqual(response.code, 200)
            cookie = response.headers.get("Set-Cookie").split(";", 1)[0]
            status, employees = self.call_api(
                "/api/employees", extra_headers={"Cookie": cookie}
            )
            self.assertEqual(status, 200)
            self.assertTrue(isinstance(employees, list))


if __name__ == "__main__":
    unittest.main()
