"""Configuration, Windows integration and sync operations for the tray app."""

import base64
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import winreg
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, time as local_time, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import gspread
import requests
import win32api
import win32crypt
import win32event
from win32com.client import Dispatch
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.service_account import Credentials
from gspread.exceptions import APIError, SpreadsheetNotFound, WorksheetNotFound

from src import sync
from src.config import AppConfig

APP_NAME = "TickTick Sheets Sync"
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "TickTickSheetsSync"
SETTINGS_FILE = DATA_DIR / "settings.json"
STATE_FILE = DATA_DIR / "state.json"
LOG_FILE = DATA_DIR / "sync.log"
TASK_NAME = r"\SyncTeachingTasks"
STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE = "TickTickSheetsSync"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
TOKEN_URI = "https://oauth2.googleapis.com/token"


class SetupError(ValueError):
    """A configuration issue that the user can correct."""


@dataclass
class Outcome:
    status: str
    message: str
    counts: tuple[int, int, int] = (0, 0, 0)
    audit: str = ""
    retry_later: bool = False
    written: bool = False
    recovery: bool = False
    confirmation: str | None = None


def read_json(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def spreadsheet_id(value):
    value = value.strip()
    if value.startswith("https://docs.google.com/"):
        match = re.match(r"https://docs\.google\.com/spreadsheets/d/([\w-]+)(?:[/?#]|$)", value)
        value = match[1] if match else ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        raise SetupError("Вставьте ссылку на Google Таблицу или её ID.")
    return value


def ticktick_projects(path):
    path = Path(path)
    if not path.is_file():
        raise SetupError("База TickTick не найдена. Выберите TickTick.db.")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        return db.execute(
            "SELECT id, name FROM ProjectModel WHERE name <> '' ORDER BY name COLLATE NOCASE, id"
        ).fetchall()


def validate_source(cfg):
    projects = dict(ticktick_projects(cfg.ticktick_db_path))
    if cfg.project_id not in projects:
        raise SetupError("Список занятий не найден в базе TickTick. Проверьте настройки.")
    return projects[cfg.project_id]


def validate_key(raw):
    try:
        info = json.loads(raw)
        if info.get("type") != "service_account" or info.get("token_uri") != TOKEN_URI:
            raise ValueError
        return Credentials.from_service_account_info(info, scopes=[SHEETS_SCOPE])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SetupError("Выберите действительный JSON-ключ сервисного аккаунта Google.") from exc


def protect_key(raw):
    validate_key(raw)
    encrypted = win32crypt.CryptProtectData(raw, APP_NAME, None, None, None, 1)
    return base64.b64encode(encrypted).decode("ascii")


def load_key(settings):
    encrypted = settings.get("key")
    if not encrypted:
        raise SetupError("Подключите сервисный аккаунт в настройках.")
    try:
        _, raw = win32crypt.CryptUnprotectData(base64.b64decode(encrypted), None, None, None, 1)
        return validate_key(raw)
    except (ValueError, win32api.error) as exc:
        raise SetupError("Импортируйте ключ заново под текущей учётной записью Windows.") from exc


def proxy_url(mode, value):
    if mode != "manual":
        return ""
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise SetupError("Укажите прокси в формате http://адрес:порт.") from exc
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or not port
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment):
        raise SetupError("Укажите прокси в формате http://адрес:порт без логина и пароля.")
    return value


def configure_proxy(session, settings):
    mode = settings.get("proxy_mode", "system")
    session.trust_env = mode == "system"
    if mode == "manual":
        address = proxy_url(mode, settings.get("proxy_url", ""))
        session.proxies.update(http=address, https=address)


class TokenRequest(Request):
    def __call__(self, *args, **kwargs):
        kwargs["timeout"] = (8, 15)
        return super().__call__(*args, **kwargs)


@contextmanager
def open_spreadsheet(settings):
    credentials = load_key(settings)
    cfg = AppConfig(**settings["config"], log_path=str(LOG_FILE))
    with requests.Session() as token_session:
        configure_proxy(token_session, settings)
        auth_request = TokenRequest(session=token_session)
        with AuthorizedSession(credentials, auth_request=auth_request, refresh_timeout=15) as session:
            configure_proxy(session, settings)
            gc = gspread.authorize(credentials, session=session)
            gc.set_timeout((8, 30))
            yield gc.open_by_key(cfg.spreadsheet_id), cfg


def error_chain(error):
    while error:
        yield error
        error = error.__cause__ or error.__context__


def classify(error):
    causes = tuple(error_chain(error))
    if any(isinstance(exc, requests.exceptions.ProxyError) for exc in causes):
        return "Прокси недоступен. Проверьте настройки прокси.", True
    for exc in causes:
        if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError, TransportError)):
            return "Нет связи с Google. Приложение повторит попытку.", True
        if isinstance(exc, (APIError, requests.HTTPError)):
            status = getattr(exc.response, "status_code", None)
            if status in {408, 429, 500, 502, 503, 504}:
                return f"Google временно недоступен (HTTP {status}).", True
            if status in {401, 403, 404}:
                return "Проверьте доступ сервисного аккаунта к таблице и включение Sheets API.", False
        if isinstance(exc, RefreshError):
            if exc.retryable:
                return "Google временно не выдал токен сервисного аккаунта.", True
            return "Google отклонил ключ. Проверьте сервисный аккаунт и импортируйте действующий ключ.", False
        if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower():
            return "База TickTick занята. Приложение повторит попытку.", True
    if isinstance(error, (SpreadsheetNotFound, PermissionError)):
        return "Таблица недоступна. Проверьте ссылку и права сервисного аккаунта.", False
    if isinstance(error, WorksheetNotFound):
        return "В таблице отсутствует нужный лист. Проверьте выбранную таблицу.", False
    if isinstance(error, (SetupError, ValueError)):
        return str(error), False
    return f"Ошибка {type(error).__name__}. Подробности в журнале.", False


def counts_for(result):
    return result.added_count, len(result.updated), len(result.cancelled)


def plan_signature(plan):
    def lesson(task):
        return task["id"], str(task["datetime"]), task["student"], task["duration"]

    changes = [sorted(map(lesson, plan.new_tasks)),
               sorted(lesson(entry["task"]) for entry in plan.updated),
               sorted((entry["id"], entry["student"], entry["date"]) for entry in plan.cancelled)]
    return hashlib.sha256(json.dumps(changes, ensure_ascii=False).encode()).hexdigest()


def run_sync(settings, *, preview=False, recovery=False, confirmation=None, wait=time.sleep):
    """Retry a full reconciliation on network errors using a fresh read of both sources."""
    phase = "подготовка"
    started_writing = False
    for attempt in range(3):
        try:
            phase = "чтение"
            with open_spreadsheet(settings) as (sheet, cfg):
                validate_source(cfg)
                students, durations = sync.get_known_students(sheet, cfg, strict=True)
                tasks = sync.get_ticktick_tasks(students, durations, config=cfg)
                if preview or (confirmation is not None and not started_writing):
                    plan = sync.sync_google_sheets(tasks, sheet, config=cfg, preview=True)
                    counts = counts_for(plan)
                    signature = plan_signature(plan)
                    if preview or signature != confirmation:
                        return Outcome("preview", "Предварительная сверка. Таблица доступна для чтения.",
                                       counts, confirmation=signature)
                phase = "запись"
                started_writing = True
                result = sync.sync_google_sheets(tasks, sheet, config=cfg, finish_recovery=recovery)
                counts = counts_for(result)
                phase = "проверка"
                for audit_attempt in range(3):
                    try:
                        errors = sync.get_current_stats(sheet, config=cfg)["errors"]
                        audit = "Проверка формул пройдена." if not errors else "; ".join(errors[:3])
                        break
                    except Exception as exc:
                        message, transient = classify(exc)
                        if not transient or audit_attempt == 2:
                            audit = "Проверка формул не завершилась. " + message
                            errors = [audit]
                            break
                        wait(2 ** audit_attempt)
                return Outcome("warning" if errors else "success", "Сверка записей завершена.",
                               counts, audit, written=True)
        except Exception as exc:
            message, transient = classify(exc)
            sync.LOGGER.warning("Этап «%s», попытка %s: %s (%s)", phase, attempt + 1, message,
                                type(exc).__name__, exc_info=isinstance(exc, ImportError))
            if not transient or attempt == 2:
                if phase == "запись" or recovery:
                    message += " Запись могла примениться частично. Следующий запуск заново сверит таблицу."
                return Outcome("retry" if transient else "error", message, retry_later=transient,
                               recovery=phase == "запись" or recovery)
            recovery = recovery or phase == "запись"
            wait(2 ** attempt)
    raise RuntimeError("Sync retry loop did not return")


def due_slot(now):
    today = datetime.combine(now.date(), local_time(22))
    return (today.date() if now >= today else today.date() - timedelta(days=1)).isoformat()


def startup_command(enabled, command):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, STARTUP_VALUE, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, STARTUP_VALUE)
            except FileNotFoundError:
                pass


def legacy_task():
    """Only recognize the earlier task when it actually launches this project."""
    service = Dispatch("Schedule.Service")
    service.Connect()
    for task in service.GetFolder("\\").GetTasks(1):
        if task.Path.lower() != TASK_NAME.lower():
            continue
        xml = task.Xml.lower().replace("/", "\\")
        if "ticktick-sheets-sync" not in xml or "run_sync.bat" not in xml:
            raise SetupError("Имя SyncTeachingTasks занято другим заданием Windows.")
        return task
    return None


@contextmanager
def mutex(name):
    handle = win32event.CreateMutex(None, False, "Local\\TickTickSheetsSync." + name)
    acquired = win32event.WaitForSingleObject(handle, 0) in (0, 128)
    try:
        yield acquired
    finally:
        if acquired:
            win32event.ReleaseMutex(handle)
        handle.Close()
