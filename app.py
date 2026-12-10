import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from http.cookies import SimpleCookie
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.environ.get(
    "DATABASE_PATH", os.path.join(BASE_DIR, "attendance.db")
)
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
SESSION_LIFETIME = 8 * 60 * 60
LOGIN_ATTEMPTS = {}
LOGIN_ATTEMPTS_LOCK = threading.Lock()


def authentication_enabled():
    return os.environ.get("APP_ENV") == "production"


def session_secret():
    return os.environ.get("SESSION_SECRET") or _development_session_secret()


_LOCAL_SESSION_SECRET = secrets.token_urlsafe(32)


def _development_session_secret():
    return _LOCAL_SESSION_SECRET


def validate_production_config():
    if not authentication_enabled():
        return
    if len(os.environ.get("APP_PASSWORD", "")) < 12:
        raise RuntimeError("APP_PASSWORD must contain at least 12 characters")
    if len(os.environ.get("SESSION_SECRET", "")) < 32:
        raise RuntimeError("SESSION_SECRET must contain at least 32 characters")


def create_session_token():
    expires_at = int(time.time()) + SESSION_LIFETIME
    payload = "{}.{}".format(expires_at, secrets.token_urlsafe(32))
    signature = hmac.new(
        session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return "{}.{}".format(payload, signature)


def valid_session_token(token):
    try:
        payload, signature = token.rsplit(".", 1)
        expires_at_text, nonce = payload.split(".", 1)
        if not nonce or int(expires_at_text) < int(time.time()):
            return False
    except (AttributeError, ValueError):
        return False
    expected = hmac.new(
        session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def login_is_limited(client_ip):
    cutoff = time.time() - 15 * 60
    with LOGIN_ATTEMPTS_LOCK:
        attempts = [stamp for stamp in LOGIN_ATTEMPTS.get(client_ip, []) if stamp >= cutoff]
        LOGIN_ATTEMPTS[client_ip] = attempts
        return len(attempts) >= 5


def record_login_failure(client_ip):
    with LOGIN_ATTEMPTS_LOCK:
        LOGIN_ATTEMPTS.setdefault(client_ip, []).append(time.time())


def connect_database():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    with connect_database() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_no TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                hourly_rate REAL NOT NULL CHECK (hourly_rate >= 0),
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL REFERENCES employees(id),
                work_date TEXT NOT NULL,
                regular_hours REAL NOT NULL CHECK (regular_hours >= 0),
                overtime_hours REAL NOT NULL CHECK (overtime_hours >= 0),
                allowance REAL NOT NULL DEFAULT 0 CHECK (allowance >= 0),
                deduction REAL NOT NULL DEFAULT 0 CHECK (deduction >= 0),
                notes TEXT NOT NULL DEFAULT '',
                UNIQUE (employee_id, work_date)
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            INSERT OR IGNORE INTO settings (key, value)
            VALUES ('overtime_multiplier', '1.33');
            """
        )


def json_number(value, field, minimum=0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("{} 必須是數字".format(field))
    if not math.isfinite(number) or number < minimum:
        raise ValueError("{} 不可小於 {}".format(field, minimum))
    return number


def validate_month(month):
    if not MONTH_PATTERN.match(month or ""):
        raise ValueError("月份格式須為 YYYY-MM")
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError:
        raise ValueError("請輸入有效月份")
    return month


def read_json(handler):
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if length < 1 or length > 1024 * 1024:
            raise ValueError("請提供有效的 JSON 資料")
        payload = json.loads(handler.rfile.read(length).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("JSON 格式錯誤")
    if not isinstance(payload, dict):
        raise ValueError("資料格式錯誤")
    return payload


class RequestHandler(BaseHTTPRequestHandler):
    def send_security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; form-action 'self'; "
            "frame-ancestors 'none'",
        )

    def send_json(self, status, data, headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_security_headers()
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, message):
        self.send_json(status, {"error": message})

    def is_authenticated(self):
        if not authentication_enabled():
            return True
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        morsel = cookie.get("attendance_session")
        return bool(morsel and valid_session_token(morsel.value))

    def check_same_origin(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return urlparse(origin).netloc == self.headers.get("Host")

    def send_login_redirect(self):
        self.send_response(302)
        self.send_header("Location", "/login")
        self.send_header("Content-Length", "0")
        self.send_security_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/auth":
                enabled = authentication_enabled()
                self.send_json(
                    200,
                    {
                        "auth_enabled": enabled,
                        "authenticated": self.is_authenticated(),
                    },
                )
            elif parsed.path in ("/login", "/login.html", "/login.js", "/styles.css"):
                self.serve_static(parsed.path)
            elif not self.is_authenticated():
                if parsed.path in ("/", "/index.html"):
                    self.send_login_redirect()
                else:
                    self.send_error_json(401, "請先登入")
            elif parsed.path == "/api/employees":
                with connect_database() as connection:
                    rows = connection.execute(
                        "SELECT id, employee_no, name, hourly_rate, active "
                        "FROM employees ORDER BY employee_no"
                    ).fetchall()
                self.send_json(200, [dict(row) for row in rows])
            elif parsed.path == "/api/attendance":
                month = validate_month(parse_qs(parsed.query).get("month", [""])[0])
                with connect_database() as connection:
                    rows = connection.execute(
                        """
                        SELECT a.id, a.employee_id, e.employee_no, e.name,
                               a.work_date, a.regular_hours, a.overtime_hours,
                               a.allowance, a.deduction, a.notes
                        FROM attendance a
                        JOIN employees e ON e.id = a.employee_id
                        WHERE substr(a.work_date, 1, 7) = ?
                        ORDER BY a.work_date DESC, e.employee_no
                        """,
                        (month,),
                    ).fetchall()
                self.send_json(200, [dict(row) for row in rows])
            elif parsed.path == "/api/payroll":
                month = validate_month(parse_qs(parsed.query).get("month", [""])[0])
                with connect_database() as connection:
                    multiplier = float(
                        connection.execute(
                            "SELECT value FROM settings WHERE key = 'overtime_multiplier'"
                        ).fetchone()["value"]
                    )
                    rows = connection.execute(
                        """
                        SELECT e.id AS employee_id, e.employee_no, e.name,
                               e.hourly_rate, e.active,
                               COALESCE(SUM(a.regular_hours), 0) AS regular_hours,
                               COALESCE(SUM(a.overtime_hours), 0) AS overtime_hours,
                               COALESCE(SUM(a.allowance), 0) AS allowance,
                               COALESCE(SUM(a.deduction), 0) AS deduction,
                               COUNT(a.id) AS work_days
                        FROM employees e
                        LEFT JOIN attendance a
                          ON a.employee_id = e.id
                         AND substr(a.work_date, 1, 7) = ?
                        GROUP BY e.id
                        ORDER BY e.employee_no
                        """,
                        (month,),
                    ).fetchall()
                payroll = []
                for row in rows:
                    item = dict(row)
                    item["base_pay"] = round(
                        item["regular_hours"] * item["hourly_rate"], 2
                    )
                    item["overtime_pay"] = round(
                        item["overtime_hours"] * item["hourly_rate"] * multiplier, 2
                    )
                    item["total_pay"] = round(
                        item["base_pay"]
                        + item["overtime_pay"]
                        + item["allowance"]
                        - item["deduction"],
                        2,
                    )
                    payroll.append(item)
                self.send_json(
                    200,
                    {"month": month, "overtime_multiplier": multiplier, "rows": payroll},
                )
            elif parsed.path == "/api/settings":
                with connect_database() as connection:
                    row = connection.execute(
                        "SELECT value FROM settings WHERE key = 'overtime_multiplier'"
                    ).fetchone()
                self.send_json(200, {"overtime_multiplier": float(row["value"])})
            elif parsed.path == "/" or parsed.path in ("/index.html", "/app.js"):
                self.serve_static(parsed.path)
            else:
                self.send_error_json(404, "找不到這個頁面")
        except ValueError as error:
            self.send_error_json(400, str(error))

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            if not self.check_same_origin():
                self.send_error_json(403, "不允許跨來源請求")
                return
            if parsed.path == "/api/login":
                payload = read_json(self)
                if not authentication_enabled():
                    self.send_json(200, {"authenticated": True})
                    return
                client_ip = self.client_address[0]
                if login_is_limited(client_ip):
                    self.send_error_json(429, "登入嘗試過多，請 15 分鐘後再試")
                    return
                submitted = str(payload.get("password", "")).encode("utf-8")
                configured = os.environ.get("APP_PASSWORD", "").encode("utf-8")
                submitted_hash = hashlib.sha256(submitted).digest()
                configured_hash = hashlib.sha256(configured).digest()
                if not hmac.compare_digest(submitted_hash, configured_hash):
                    record_login_failure(client_ip)
                    self.send_error_json(401, "密碼錯誤")
                    return
                with LOGIN_ATTEMPTS_LOCK:
                    LOGIN_ATTEMPTS.pop(client_ip, None)
                cookie = "attendance_session={}; Path=/; HttpOnly; SameSite=Strict; Max-Age={}".format(
                    create_session_token(), SESSION_LIFETIME
                )
                if authentication_enabled():
                    cookie += "; Secure"
                self.send_json(
                    200,
                    {"authenticated": True},
                    {"Set-Cookie": cookie},
                )
                return
            if parsed.path == "/api/logout":
                self.send_json(
                    200,
                    {"authenticated": False},
                    {
                        "Set-Cookie": (
                            "attendance_session=; Path=/; HttpOnly; SameSite=Strict; "
                            "Max-Age=0; Secure"
                        )
                    },
                )
                return
            if not self.is_authenticated():
                self.send_error_json(401, "請先登入")
                return
            payload = read_json(self)
            if parsed.path == "/api/employees":
                employee_no, name, hourly_rate, active = self.validate_employee(payload)
                with connect_database() as connection:
                    cursor = connection.execute(
                        "INSERT INTO employees (employee_no, name, hourly_rate, active) "
                        "VALUES (?, ?, ?, ?)",
                        (employee_no, name, hourly_rate, active),
                    )
                self.send_json(201, {"id": cursor.lastrowid})
            elif parsed.path == "/api/attendance":
                record = self.validate_attendance(payload)
                with connect_database() as connection:
                    cursor = connection.execute(
                        """
                        INSERT INTO attendance
                            (employee_id, work_date, regular_hours, overtime_hours,
                             allowance, deduction, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        record,
                    )
                self.send_json(201, {"id": cursor.lastrowid})
            elif parsed.path == "/api/settings":
                multiplier = json_number(
                    payload.get("overtime_multiplier"), "加班倍率", 0
                )
                if multiplier > 10:
                    raise ValueError("加班倍率不可大於 10")
                with connect_database() as connection:
                    connection.execute(
                        "UPDATE settings SET value = ? WHERE key = 'overtime_multiplier'",
                        (str(multiplier),),
                    )
                self.send_json(200, {"overtime_multiplier": multiplier})
            else:
                self.send_error_json(404, "找不到這個頁面")
        except ValueError as error:
            self.send_error_json(400, str(error))
        except sqlite3.IntegrityError as error:
            self.send_error_json(409, self.integrity_message(error))

    def do_PUT(self):
        parsed = urlparse(self.path)
        try:
            if not self.check_same_origin():
                self.send_error_json(403, "不允許跨來源請求")
                return
            if not self.is_authenticated():
                self.send_error_json(401, "請先登入")
                return
            payload = read_json(self)
            employee_match = re.match(r"^/api/employees/(\d+)$", parsed.path)
            attendance_match = re.match(r"^/api/attendance/(\d+)$", parsed.path)
            with connect_database() as connection:
                if employee_match:
                    employee_no, name, hourly_rate, active = self.validate_employee(payload)
                    cursor = connection.execute(
                        "UPDATE employees SET employee_no = ?, name = ?, "
                        "hourly_rate = ?, active = ? WHERE id = ?",
                        (employee_no, name, hourly_rate, active, int(employee_match.group(1))),
                    )
                elif attendance_match:
                    record = self.validate_attendance(payload)
                    cursor = connection.execute(
                        """
                        UPDATE attendance
                        SET employee_id = ?, work_date = ?, regular_hours = ?,
                            overtime_hours = ?, allowance = ?, deduction = ?, notes = ?
                        WHERE id = ?
                        """,
                        record + (int(attendance_match.group(1)),),
                    )
                else:
                    self.send_error_json(404, "找不到這個頁面")
                    return
                if cursor.rowcount == 0:
                    self.send_error_json(404, "找不到要更新的資料")
                    return
            self.send_json(200, {"updated": True})
        except ValueError as error:
            self.send_error_json(400, str(error))
        except sqlite3.IntegrityError as error:
            self.send_error_json(409, self.integrity_message(error))

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if not self.check_same_origin():
            self.send_error_json(403, "不允許跨來源請求")
            return
        if not self.is_authenticated():
            self.send_error_json(401, "請先登入")
            return
        attendance_match = re.match(r"^/api/attendance/(\d+)$", parsed.path)
        if not attendance_match:
            self.send_error_json(404, "找不到這個頁面")
            return
        with connect_database() as connection:
            cursor = connection.execute(
                "DELETE FROM attendance WHERE id = ?",
                (int(attendance_match.group(1)),),
            )
        if cursor.rowcount == 0:
            self.send_error_json(404, "找不到要刪除的資料")
        else:
            self.send_json(200, {"deleted": True})

    def validate_employee(self, payload):
        employee_no = str(payload.get("employee_no", "")).strip()
        name = str(payload.get("name", "")).strip()
        if not employee_no or not name:
            raise ValueError("員工編號與姓名為必填")
        if len(employee_no) > 40 or len(name) > 100:
            raise ValueError("員工編號或姓名過長")
        active = payload.get("active", True)
        if not isinstance(active, bool):
            raise ValueError("在職狀態格式錯誤")
        return (
            employee_no,
            name,
            json_number(payload.get("hourly_rate"), "時薪"),
            1 if active else 0,
        )

    def validate_attendance(self, payload):
        try:
            work_date = datetime.strptime(payload.get("work_date", ""), "%Y-%m-%d")
        except (TypeError, ValueError):
            raise ValueError("請輸入有效的出勤日期")
        employee_id = payload.get("employee_id")
        if not isinstance(employee_id, int) or isinstance(employee_id, bool) or employee_id < 1:
            raise ValueError("請選擇有效員工")
        regular_hours = json_number(payload.get("regular_hours"), "正常工時")
        overtime_hours = json_number(payload.get("overtime_hours", 0), "加班時數")
        if regular_hours + overtime_hours > 24:
            raise ValueError("每日正常工時與加班時數合計不可超過 24 小時")
        allowance = json_number(payload.get("allowance", 0), "津貼")
        deduction = json_number(payload.get("deduction", 0), "扣款")
        notes = str(payload.get("notes", "")).strip()
        if len(notes) > 500:
            raise ValueError("備註不可超過 500 字")
        return (
            employee_id,
            work_date.strftime("%Y-%m-%d"),
            regular_hours,
            overtime_hours,
            allowance,
            deduction,
            notes,
        )

    def integrity_message(self, error):
        message = str(error)
        if "employees.employee_no" in message:
            return "員工編號已存在"
        if "attendance.employee_id, attendance.work_date" in message:
            return "該員工當日已有出勤紀錄，請編輯既有紀錄"
        if "FOREIGN KEY" in message:
            return "找不到指定員工"
        return "資料不符合限制，請檢查輸入內容"

    def serve_static(self, path):
        filename = "index.html" if path == "/" else path.lstrip("/")
        if filename == "login":
            filename = "login.html"
        allowed = {"index.html", "login.html", "login.js", "app.js", "styles.css"}
        if filename not in allowed:
            self.send_error_json(404, "找不到這個頁面")
            return
        full_path = os.path.join(BASE_DIR, filename)
        try:
            with open(full_path, "rb") as file_handle:
                body = file_handle.read()
        except OSError:
            self.send_error_json(404, "找不到頁面檔案")
            return
        content_type = "text/html; charset=utf-8"
        if filename.endswith(".js"):
            content_type = "application/javascript; charset=utf-8"
        elif filename.endswith(".css"):
            content_type = "text/css; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename in ("index.html", "login.html", "app.js", "login.js"):
            self.send_header("Cache-Control", "no-store")
        self.send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string, *args):
        print("{} - {}".format(self.address_string(), format_string % args))


def main():
    validate_production_config()
    database_directory = os.path.dirname(DATABASE_PATH)
    if database_directory:
        os.makedirs(database_directory, exist_ok=True)
    initialize_database()
    host = os.environ.get("HOST", "127.0.0.1")
    if authentication_enabled() and "HOST" not in os.environ:
        host = "0.0.0.0"
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), RequestHandler)
    print("出勤與薪資系統已啟動：{}:{}".format(host, port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n系統已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
