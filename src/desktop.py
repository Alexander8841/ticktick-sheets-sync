"""Windows tray application for TickTick lesson sync."""

import argparse
import logging
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from contextlib import nullcontext
from dataclasses import fields
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pystray
from PIL import Image, ImageDraw, ImageTk

from src import desktop_runtime as runtime, sync
from src.config import AppConfig, load_config

DEFAULT_DB = Path(os.environ["APPDATA"]) / "Tick_Tick" / "TickTick.db"
PROXY_MODES = {"Системный": "system", "Без прокси": "direct", "Указать вручную": "manual"}


def icon_image(color):
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((3, 3, 61, 61), radius=15, fill=color)
    draw.line([(16, 33), (28, 44), (48, 21)], width=6, fill="white", joint="curve")
    return image


def count_line(counts):
    return "Добавления: {} · Переносы: {} · Отмены: {}".format(*counts)


def paste_on_ctrl_v(event):
    # Windows reports the physical V key as VK_V even on a Cyrillic layout.
    if event.keycode == 0x56:
        event.widget.event_generate("<<Paste>>")
        return "break"


class Desktop:
    def __init__(self, root, *, start_in_tray=False, smoke=False):
        self.root = root
        self.smoke = smoke
        self.root.title("TickTick → Google Таблицы")
        self.root.geometry("780x690")
        self.root.minsize(720, 690)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.events = queue.Queue()
        self.busy = False
        self.preview = None
        self.key = None
        self.projects = {}
        self.settings = runtime.read_json(runtime.SETTINGS_FILE) if not smoke else {}
        self.state = runtime.read_json(runtime.STATE_FILE) if not smoke else {}
        self.draft = {}
        self.build_window()
        self.populate(self.settings)
        self.refresh_status()
        self.tray = pystray.Icon(
            "TickTickSheetsSync", icon_image("#0f766e"), "TickTick → Google Таблицы",
            menu=pystray.Menu(
                pystray.MenuItem("Открыть приложение", self.tray_action(self.show), default=True),
                pystray.MenuItem("Синхронизировать сейчас", self.tray_action(self.sync_now)),
                pystray.MenuItem("Открыть таблицу", self.tray_action(self.open_sheet)),
                pystray.MenuItem("Открыть журнал", self.tray_action(self.open_log)),
                pystray.MenuItem("Выход", self.tray_action(self.quit)),
            ),
        )
        self.tray.run_detached()
        if start_in_tray and self.settings.get("automatic"):
            self.hide()
        self.root.after(150, self.poll)
        if smoke:
            self.root.after(1250, self.quit)

    def configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), foreground="#142e3a")
        style.configure("Window.TFrame", background="#f2f6f8")
        style.configure("Card.TFrame", background="#ffffff", borderwidth=1,
                        relief="solid", bordercolor="#dce6eb")
        style.configure("CardBody.TFrame", background="#ffffff")
        style.configure("Card.TLabel", background="#ffffff")
        style.configure("Section.TLabel", background="#ffffff", font=("Segoe UI", 12, "bold"))
        style.configure("Detail.TLabel", background="#ffffff", foreground="#405868")
        style.configure("Hero.TFrame", background="#102b37")
        style.configure("HeroTitle.TLabel", background="#102b37", foreground="#f2fbfb",
                        font=("Segoe UI", 22, "bold"))
        style.configure("HeroDetail.TLabel", background="#102b37", foreground="#b7cfd8")
        style.configure("HeroLogo.TLabel", background="#102b37")
        style.configure("TEntry", padding=(9, 6), fieldbackground="#f7fafb",
                        bordercolor="#c5d5dd", lightcolor="#f7fafb", darkcolor="#f7fafb")
        style.map("TEntry", bordercolor=[("focus", "#067567")])
        style.configure("TCombobox", padding=(9, 6), bordercolor="#c5d5dd")
        style.map("TCombobox", fieldbackground=[("readonly", "#f7fafb")],
                  selectbackground=[("readonly", "#f7fafb")],
                  selectforeground=[("readonly", "#142e3a")])
        style.configure("TButton", padding=(11, 6), background="#ffffff", bordercolor="#cad9df",
                        lightcolor="#ffffff", darkcolor="#ffffff", focuscolor="#16786d")
        style.map("TButton", background=[("pressed", "#dcefed"), ("active", "#edf6f6")])
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), background="#086c60",
                        foreground="#ffffff", bordercolor="#086c60",
                        lightcolor="#086c60", darkcolor="#086c60", focuscolor="#ffffff")
        style.map("Primary.TButton", background=[("pressed", "#084f46"), ("active", "#0b7a6c")])
        for name, foreground, background in (
            ("Idle", "#405868", "#edf3f6"),
            ("Running", "#124f78", "#e7f2fa"),
            ("Success", "#086659", "#e3f4ef"),
            ("Warning", "#864710", "#fff1dc"),
            ("Error", "#9d2c30", "#fce9e9"),
        ):
            style.configure(f"{name}.Badge.TLabel", background=background, foreground=foreground,
                            font=("Segoe UI", 9, "bold"), padding=(9, 4))

    def build_window(self):
        self.configure_style()
        self.root.configure(background="#f2f6f8")
        outer = ttk.Frame(self.root, style="Window.TFrame", padding=(24, 16))
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer, style="Hero.TFrame", padding=(20, 12))
        header.pack(fill="x")
        logo = icon_image("#0f8777").resize((46, 46), Image.Resampling.LANCZOS)
        self.window_icon = ImageTk.PhotoImage(logo, master=self.root)
        self.root.iconphoto(True, self.window_icon)
        ttk.Label(header, image=self.window_icon, style="HeroLogo.TLabel").grid(
            row=0, column=0, rowspan=2, padx=(0, 13)
        )
        ttk.Label(header, text="Синхронизация занятий", style="HeroTitle.TLabel").grid(
            row=0, column=1, sticky="w"
        )
        ttk.Label(header, text="TickTick → Google Таблицы", style="HeroDetail.TLabel").grid(
            row=1, column=1, sticky="w", pady=(1, 0)
        )

        status_card = ttk.Frame(outer, style="Card.TFrame", padding=(16, 11))
        status_card.pack(fill="x", pady=(10, 0))
        status_card.columnconfigure(0, weight=1)
        ttk.Label(status_card, text="Статус синхронизации", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.status_badge = ttk.Label(status_card, style="Idle.Badge.TLabel")
        self.status_badge.grid(row=0, column=1, sticky="e")
        self.status = tk.StringVar()
        status_details = ttk.Label(status_card, textvariable=self.status, style="Detail.TLabel",
                                   wraplength=625, justify="left")
        status_details.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        status_card.bind("<Configure>", lambda event: status_details.configure(wraplength=max(200, event.width - 35)))

        card = ttk.Frame(outer, style="Card.TFrame", padding=(16, 12))
        card.pack(fill="x", pady=(10, 0))
        form_header = ttk.Frame(card, style="CardBody.TFrame")
        form_header.pack(fill="x", pady=(0, 7))
        ttk.Label(form_header, text="Настройки синхронизации", style="Section.TLabel").pack(side="left")
        ttk.Button(form_header, text="Как подключить Google", command=self.google_help).pack(side="right")
        ttk.Button(form_header, text="Импорт config.yaml", command=self.import_config).pack(side="right", padx=8)

        form = ttk.Frame(card, style="CardBody.TFrame")
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.db_path = tk.StringVar()
        self.project = tk.StringVar()
        self.year = tk.StringVar()
        self.table = tk.StringVar()
        self.proxy = tk.StringVar()
        self.proxy_value = tk.StringVar()
        self.key_label = tk.StringVar()
        for row, name, value in (
            (0, "База TickTick", self.db_path), (2, "Начало учебного года", self.year),
            (3, "Таблица Google", self.table), (6, "Адрес прокси", self.proxy_value),
        ):
            ttk.Label(form, text=name, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 14))
            entry = ttk.Entry(form, textvariable=value)
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            entry.bind("<Control-KeyPress>", paste_on_ctrl_v)
            if value is self.table:
                ttk.Button(form, text="Вставить ссылку", command=self.paste_table_link).grid(
                    row=row, column=2, sticky="ew", padx=(8, 0)
                )
        ttk.Button(form, text="Выбрать…", command=self.choose_db).grid(row=0, column=2, sticky="ew", padx=(8, 0))
        ttk.Label(form, text="Список занятий", style="Card.TLabel").grid(row=1, column=0, sticky="w")
        self.project_menu = ttk.Combobox(form, textvariable=self.project, state="readonly")
        self.project_menu.grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Button(form, text="Обновить", command=self.refresh_projects).grid(row=1, column=2, sticky="ew", padx=(8, 0))
        ttk.Label(form, text="Сервисный аккаунт", style="Card.TLabel").grid(row=4, column=0, sticky="w")
        ttk.Label(form, textvariable=self.key_label, style="Detail.TLabel", wraplength=320).grid(
            row=4, column=1, sticky="w", pady=3
        )
        ttk.Button(form, text="Выбрать ключ…", command=self.choose_key).grid(row=4, column=2, sticky="ew", padx=(8, 0))
        ttk.Label(form, text="Подключение", style="Card.TLabel").grid(row=5, column=0, sticky="w")
        ttk.Combobox(form, textvariable=self.proxy, values=list(PROXY_MODES), state="readonly").grid(
            row=5, column=1, sticky="ew", pady=3
        )

        actions = ttk.Frame(outer, style="Window.TFrame")
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="Сохранить настройки", command=self.save).pack(side="left")
        ttk.Button(actions, text="Синхронизировать сейчас", style="Primary.TButton",
                   command=self.sync_now).pack(side="right")
        ttk.Button(actions, text="Предварительная сверка", command=self.preview_sync).pack(side="right", padx=8)

        footer = ttk.Frame(outer, style="Window.TFrame")
        footer.pack(fill="x", pady=(8, 0))
        self.automatic = ttk.Button(footer, command=self.toggle_automatic)
        self.automatic.pack(side="left")
        ttk.Button(footer, text="Открыть журнал", command=self.open_log).pack(side="right")
        ttk.Button(footer, text="Открыть таблицу", command=self.open_sheet).pack(side="right", padx=8)

    def populate(self, settings):
        self.draft = settings.get("config", {}).copy()
        self.key = settings.get("key")
        self.db_path.set(self.draft.get("ticktick_db_path", str(DEFAULT_DB)))
        self.year.set(self.draft.get("academic_year_start", "2026-09-01"))
        self.table.set(self.draft.get("spreadsheet_id", ""))
        self.proxy.set(next(label for label, mode in PROXY_MODES.items()
                            if mode == settings.get("proxy_mode", "system")))
        self.proxy_value.set(settings.get("proxy_url", ""))
        self.key_label.set(settings.get("key_email", "Выберите JSON-ключ"))
        self.refresh_projects(project_id=self.draft.get("project_id"), show_error=False)

    def refresh_projects(self, project_id=None, show_error=True):
        project_id = project_id or self.projects.get(self.project.get())
        self.projects = {}
        self.project.set("")
        self.project_menu["values"] = ()
        try:
            rows = runtime.ticktick_projects(self.db_path.get())
            for identity, name in rows:
                label = name if name not in self.projects else f"{name} ({identity})"
                self.projects[label] = identity
            self.project_menu["values"] = tuple(self.projects)
            self.project.set(next((name for name, value in self.projects.items() if value == project_id), ""))
        except (ValueError, OSError, sqlite3.Error) as exc:
            if show_error:
                messagebox.showerror("TickTick", str(exc), parent=self.root)

    def paste_table_link(self):
        try:
            link = self.root.clipboard_get().strip()
        except tk.TclError:
            link = ""
        if link:
            self.table.set(link)
        else:
            messagebox.showinfo("Таблица Google", "Скопируйте ссылку на таблицу.", parent=self.root)

    def choose_db(self):
        selected = filedialog.askopenfilename(filetypes=[("База TickTick", "*.db"), ("Все файлы", "*.*")])
        if selected:
            self.db_path.set(selected)
            self.refresh_projects()

    def import_config(self):
        repository_config = Path.cwd() / "config"
        if not repository_config.is_dir():
            repository_config = Path.home() / "MyFiles" / "DS_Projects" / "ticktick-sheets-sync" / "config"
        selected = filedialog.askopenfilename(
            initialdir=repository_config if repository_config.is_dir() else Path.home(),
            filetypes=[("Настройки TickTick", "*.yaml *.yml")],
        )
        if not selected:
            return
        try:
            cfg = load_config(selected)
            portable = {field.name: getattr(cfg, field.name) for field in fields(AppConfig)
                        if field.name not in {"raw_config", "config_file_path", "credentials_path", "log_path"}}
            self.populate({**self.settings, "config": portable})
        except Exception as exc:
            messagebox.showerror("Импорт настроек", str(exc), parent=self.root)

    def choose_key(self):
        selected = filedialog.askopenfilename(title="Выберите JSON-ключ сервисного аккаунта",
                                              filetypes=[("JSON-ключ", "*.json")])
        if not selected:
            return
        try:
            raw = Path(selected).read_bytes()
            credentials = runtime.validate_key(raw)
            self.key = runtime.protect_key(raw)
            self.key_label.set(credentials.service_account_email)
        except Exception as exc:
            messagebox.showerror("Сервисный аккаунт", str(exc), parent=self.root)

    def google_help(self):
        if messagebox.askokcancel(
            "Подключение Google",
            "1. В Google Cloud включите Google Sheets API и создайте сервисный аккаунт.\n"
            "2. В разделе «Ключи» этого аккаунта создайте ключ JSON.\n"
            "3. В Google Таблицах добавьте email аккаунта как редактора тестовой копии.\n"
            "4. Укажите ссылку на копию, выберите ключ и выполните предварительную сверку.\n\n"
            "Открыть инструкцию Google Cloud?", parent=self.root,
        ):
            webbrowser.open("https://docs.cloud.google.com/iam/docs/keys-create-delete")

    def save(self, *, notify=True):
        if self.busy:
            return False
        try:
            project = self.projects.get(self.project.get())
            if not project or project not in dict(runtime.ticktick_projects(self.db_path.get())):
                raise runtime.SetupError("Выберите список занятий в TickTick.")
            year = date.fromisoformat(self.year.get().strip()).isoformat()
            table = runtime.spreadsheet_id(self.table.get())
            mode = PROXY_MODES[self.proxy.get()]
            address = runtime.proxy_url(mode, self.proxy_value.get().strip())
            config = dict(self.draft, ticktick_db_path=self.db_path.get(), project_id=project,
                          academic_year_start=year, spreadsheet_id=table)
            changed = config != self.settings.get("config") or self.key != self.settings.get("key")
            if changed and self.settings.get("automatic"):
                raise runtime.SetupError("Сначала отключите фоновый запуск, чтобы сменить источник, таблицу или ключ.")
            settings = dict(self.settings, config=config, key=self.key, key_email=self.key_label.get(),
                            proxy_mode=mode, proxy_url=address)
            if settings != self.settings:
                runtime.write_json(runtime.SETTINGS_FILE, settings)
                self.preview = None
                if changed:
                    self.state = {}
                    runtime.write_json(runtime.STATE_FILE, self.state)
                self.settings = settings
            if notify:
                self.refresh_status("Настройки сохранены. Выполните предварительную сверку.")
            return True
        except (OSError, ValueError, sqlite3.Error) as exc:
            messagebox.showerror("Настройки", str(exc), parent=self.root)
            return False

    def tray_action(self, action):
        return lambda *_: self.events.put(action)

    def hide(self):
        self.root.withdraw()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def quit(self):
        if self.busy:
            self.show()
            self.refresh_status("Идёт синхронизация. Закройте приложение после её завершения.")
            return
        try:
            self.tray.stop()
        finally:
            self.root.destroy()

    def open_log(self):
        runtime.LOG_FILE.touch(exist_ok=True)
        os.startfile(runtime.LOG_FILE)

    def open_sheet(self):
        try:
            identity = runtime.spreadsheet_id(self.table.get())
            webbrowser.open(f"https://docs.google.com/spreadsheets/d/{identity}/edit")
        except runtime.SetupError as exc:
            self.show()
            messagebox.showerror("Google Таблицы", str(exc), parent=self.root)

    def refresh_status(self, notice=None):
        stamp = self.state.get("last_success")
        previous = f"Последний успех: {stamp}" if stamp else "Синхронизация ещё не выполнялась."
        summary = self.state.get("summary", "")
        self.status.set("\n".join(filter(None, (notice, previous, summary if not notice else "",
                                                self.state.get("audit") if not notice else ""))))
        enabled = self.settings.get("automatic")
        self.automatic.configure(text="Отключить запуск в 22:00" if enabled else "Включить запуск в 22:00")
        code = self.state.get("status")
        badge, tone = {
            "success": ("Готово", "Success"),
            "warning": ("Требует проверки", "Warning"),
            "retry": ("Ожидает повтора", "Warning"),
            "error": ("Ошибка", "Error"),
        }.get(code, ("Ожидание запуска", "Idle"))
        if self.busy:
            badge, tone = "Выполняется", "Running"
        self.status_badge.configure(text=badge, style=f"{tone}.Badge.TLabel")
        if hasattr(self, "tray"):
            self.tray.icon = icon_image({"error": "#b91c1c", "warning": "#a16207", "retry": "#a16207"}
                                        .get(code, "#0f766e"))
            self.tray.title = ("TickTick · " + (stamp or "откройте настройки"))[:63]

    def preview_sync(self):
        self.show()
        if self.save(notify=False):
            self.start("preview")

    def sync_now(self):
        self.show()
        if not self.save(notify=False):
            return
        if self.preview is None:
            self.start("preview")
            return
        if messagebox.askyesno("Синхронизация", count_line(self.preview.counts) + "\n\nПрименить изменения?",
                               parent=self.root):
            self.start("manual", self.preview.confirmation)

    def toggle_automatic(self):
        if self.busy:
            return
        enabling = not self.settings.get("automatic")
        if enabling and not self.save(notify=False):
            return
        if enabling and not self.state.get("last_success"):
            messagebox.showinfo("Расписание", "Сначала выполните ручную синхронизацию после предварительной сверки.",
                                parent=self.root)
            return
        prompt = ("Включить запуск в 22:00 и отключить предыдущее задание SyncTeachingTasks?"
                  if enabling else "Остановить фоновый запуск? Прежнее задание останется отключённым.")
        if not messagebox.askyesno("Расписание", prompt, parent=self.root):
            return
        previous_task = None
        if not getattr(sys, "frozen", False):
            messagebox.showinfo("Расписание", "Для автозапуска установите собранное приложение.", parent=self.root)
            return
        command = [sys.executable]
        command = subprocess.list2cmdline([*command, "--tray"])
        try:
            with sync.run_lock() as acquired:
                if not acquired:
                    raise runtime.SetupError("Синхронизация уже идёт. Повторите после её завершения.")
                if enabling:
                    task = runtime.legacy_task()
                    if task is not None and task.Enabled:
                        task.Enabled = False
                        previous_task = task
                    if task is not None and task.GetInstances(0).Count:
                        raise runtime.SetupError("Прежнее задание ещё работает. Повторите после завершения.")
                runtime.startup_command(enabling, command)
                settings = dict(self.settings, automatic=enabling)
                runtime.write_json(runtime.SETTINGS_FILE, settings)
                self.settings = settings
        except Exception as exc:
            try:
                runtime.startup_command(not enabling, command)
                if previous_task is not None:
                    previous_task.Enabled = True
            except Exception:
                sync.LOGGER.exception("Не удалось восстановить прежнее расписание.")
            messagebox.showerror("Расписание", str(exc), parent=self.root)
        self.refresh_status()

    def start(self, mode, confirmation=None):
        if self.busy:
            return
        self.busy = True
        settings = self.settings
        recovery = self.state.get("recovery", False) or self.state.get("in_progress", False)
        if mode != "preview":
            self.state["in_progress"] = True
            try:
                runtime.write_json(runtime.STATE_FILE, self.state)
            except OSError:
                self.busy = False
                raise
        slot = runtime.due_slot(datetime.now())
        self.refresh_status("Идёт предварительная сверка…" if mode == "preview" else "Идёт синхронизация…")

        def worker():
            try:
                with sync.run_lock() as acquired:
                    if acquired:
                        outcome = runtime.run_sync(settings, preview=mode == "preview", recovery=recovery,
                                                   confirmation=confirmation)
                    else:
                        outcome = runtime.Outcome("retry", "Синхронизация уже запущена.", retry_later=True,
                                                  recovery=recovery)
            except Exception:
                sync.LOGGER.exception("Сбой фоновой синхронизации.")
                outcome = runtime.Outcome("error", "Не удалось выполнить синхронизацию. Откройте журнал.",
                                          recovery=mode != "preview" or recovery)
            self.events.put(lambda: self.finish(mode, outcome, slot))

        threading.Thread(target=worker, daemon=True).start()

    def finish(self, mode, outcome, slot):
        self.busy = False
        sync.LOGGER.info("%s: %s %s", mode, outcome.message, outcome.counts)
        if mode != "preview":
            self.state["in_progress"] = False
        if outcome.status == "preview":
            self.preview = outcome
            if mode != "preview":
                runtime.write_json(runtime.STATE_FILE, self.state)
            self.refresh_status(outcome.message + "\n" + count_line(outcome.counts)
                                + "\nДля записи нажмите «Синхронизировать сейчас».")
            return
        self.preview = None
        now = datetime.now()
        self.state.update(status=outcome.status, summary=outcome.message,
                          audit=outcome.audit if outcome.written else self.state.get("audit", ""))
        if mode != "preview":
            self.state["recovery"] = outcome.recovery
            if outcome.written:
                stamp = now.strftime("%d.%m.%Y %H:%M")
                self.state["last_write"] = stamp
                if outcome.status == "success":
                    self.state["last_success"] = stamp
                self.state["summary"] += " " + count_line(outcome.counts)
            if outcome.retry_later:
                retries = self.state.get("retry_count", 0) + 1 if self.state.get("retry_slot") == slot else 1
                self.state.update(retry_count=retries, retry_slot=slot,
                                  retry_at=(now + timedelta(minutes=15)).isoformat())
                if retries >= 3:
                    self.state.update(slot=slot, retry_at="")
                    self.state["summary"] += " Автоматические повторы на сегодня исчерпаны."
            elif mode == "automatic" or outcome.written:
                self.state.update(slot=slot, retry_at="", retry_count=0)
        runtime.write_json(runtime.STATE_FILE, self.state)
        self.refresh_status()
        if mode == "automatic" and outcome.status in {"error", "warning", "retry"}:
            try:
                self.tray.notify(outcome.message, "TickTick → Google Таблицы")
            except Exception:
                sync.LOGGER.debug("Уведомление Windows недоступно.", exc_info=True)

    def poll(self):
        try:
            while not self.events.empty():
                self.events.get_nowait()()
            if self.busy or not self.settings.get("automatic"):
                return
            now = datetime.now()
            slot = runtime.due_slot(now)
            retry_at = self.state.get("retry_at")
            waiting = retry_at and self.state.get("retry_slot") == slot and now < datetime.fromisoformat(retry_at)
            if self.state.get("slot", "") < slot and not waiting:
                self.start("automatic")
        except Exception:
            sync.LOGGER.exception("Сбой обработчика приложения.")
            self.refresh_status("Ошибка приложения. Откройте журнал.")
        finally:
            try:
                self.root.after(1000, self.poll)
            except tk.TclError:
                pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tray", action="store_true")
    parser.add_argument("--ui-smoke", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check-connection", action="store_true", help="Run a read-only connection check")
    args = parser.parse_args()
    if args.check_connection:
        sync.setup_logging(runtime.LOG_FILE)
        with sync.run_lock() as acquired:
            if not acquired:
                sys.exit(2)
            outcome = runtime.run_sync(runtime.read_json(runtime.SETTINGS_FILE), preview=True)
            sync.LOGGER.info("Проверка подключения: %s %s", outcome.message, outcome.counts)
            sys.exit(0 if outcome.status == "preview" else 1)
    with runtime.mutex("Smoke" if args.ui_smoke else "Desktop") as acquired:
        if not acquired:
            if not args.tray:
                root = tk.Tk()
                root.withdraw()
                messagebox.showinfo(runtime.APP_NAME, "Приложение уже запущено. Откройте его значок в трее.")
                root.destroy()
            return
        with tempfile.TemporaryDirectory() if args.ui_smoke else nullcontext() as smoke_dir:
            sync.setup_logging(Path(smoke_dir) / "smoke.log" if args.ui_smoke else runtime.LOG_FILE)
            root = tk.Tk()
            try:
                Desktop(root, start_in_tray=args.tray, smoke=args.ui_smoke)
                root.mainloop()
            except Exception:
                sync.LOGGER.exception("Не удалось запустить приложение.")
                if args.ui_smoke:
                    raise
                messagebox.showerror(runtime.APP_NAME, f"Не удалось запустить приложение. Журнал:\n{runtime.LOG_FILE}")
            finally:
                logging.shutdown()


if __name__ == "__main__":
    main()
