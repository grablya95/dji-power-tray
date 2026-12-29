from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import queue
import re
import threading
import time
import tkinter as tk
import traceback
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

import paho.mqtt.client as mqtt
import pystray
import requests
from PIL import Image, ImageDraw, ImageFont, ImageTk

from dji_cloud_auth import DjiAccountClient, DjiAuthError, DjiAuthResult, DjiTwoFactorRequired


APP_NAME = "DJI Power Tray"
API_HOSTS = ("home-api-vg.djigate.com", "home-api.djigate.com")
MQTT_TOPIC = "forward/dy/thing/product/{serial}/property"
OFFLINE_AFTER_SECONDS = 180
LOW_BATTERY_THRESHOLD = 5
LOW_BATTERY_RESET_THRESHOLD = 8
POWER_STATION_CAPACITY_WH = 2048
CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "DjiPowerTray"
CONFIG_FILE = CONFIG_DIR / "settings.json"
LOG_FILE = CONFIG_DIR / "app.log"


def _log_error(context: str, exc_info: tuple[Any, Any, Any] | None = None) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as log_file:
            log_file.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {context}\n")
            if exc_info:
                log_file.writelines(traceback.format_exception(*exc_info))
    except OSError:
        pass


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_protect(value: str) -> str:
    """Encrypt a secret for this Windows user with DPAPI."""
    crypt32 = ctypes.WinDLL("Crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
    blob_ptr = ctypes.POINTER(DataBlob)
    crypt32.CryptProtectData.argtypes = [
        blob_ptr,
        wintypes.LPCWSTR,
        blob_ptr,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        blob_ptr,
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    raw = value.encode("utf-8")
    source_buffer = ctypes.create_string_buffer(raw)
    source = DataBlob(len(raw), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(source), APP_NAME, None, None, None, 0x1, ctypes.byref(result)
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        encrypted = ctypes.string_at(result.pbData, result.cbData)
        return base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32.LocalFree(ctypes.cast(result.pbData, ctypes.c_void_p))


def _dpapi_unprotect(value: str) -> str:
    crypt32 = ctypes.WinDLL("Crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
    blob_ptr = ctypes.POINTER(DataBlob)
    description = wintypes.LPWSTR()
    crypt32.CryptUnprotectData.argtypes = [
        blob_ptr,
        ctypes.POINTER(wintypes.LPWSTR),
        blob_ptr,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        blob_ptr,
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    raw = base64.b64decode(value)
    source_buffer = ctypes.create_string_buffer(raw)
    source = DataBlob(len(raw), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(source), ctypes.byref(description), None, None, None, 0x1, ctypes.byref(result)
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(ctypes.cast(result.pbData, ctypes.c_void_p))
        if description.value is not None:
            kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))


class SettingsStore:
    def load(self) -> dict[str, str]:
        if not CONFIG_FILE.exists():
            return {}
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            token = _dpapi_unprotect(raw.get("token_dpapi", "")) if raw.get("token_dpapi") else ""
            return {
                "token": token,
                "serial": str(raw.get("serial", "")),
                "locale": str(raw.get("locale", "en_US")),
                "api_host": str(raw.get("api_host", API_HOSTS[0])),
            }
        except Exception:
            return {}

    def save(self, settings: dict[str, str]) -> None:
        if settings.get("api_host") not in API_HOSTS:
            raise ValueError("Выберите один из доступных серверов DJI.")
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "token_dpapi": _dpapi_protect(settings["token"]),
            "serial": settings["serial"],
            "locale": settings.get("locale", "en_US"),
            "api_host": settings["api_host"],
        }
        temporary = CONFIG_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, CONFIG_FILE)


class DjiAccountLoginDialog:
    """Local-only DJI account sign-in flow; credentials are never persisted."""

    def __init__(self, parent: tk.Toplevel, on_success: Any, on_close: Any) -> None:
        self.parent = parent
        self.on_success = on_success
        self.on_close = on_close
        self.client = DjiAccountClient()
        self.closed = False
        self.busy = False
        self.pending_ticket = ""
        self.captcha_challenge = ""
        self.captcha_photo: ImageTk.PhotoImage | None = None

        self.window = tk.Toplevel(parent)
        self.window.title("Вход в DJI-аккаунт")
        self.window.resizable(False, False)
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        frame = ttk.Frame(self.window, padding=18)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        ttk.Label(
            frame,
            text="Авторизация выполняется напрямую на сервере DJI. Пароль не сохраняется.",
            wraplength=430,
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))

        ttk.Label(frame, text="Email DJI:").grid(row=1, column=0, sticky="w", pady=5)
        self.email_var = tk.StringVar()
        self.email_entry = ttk.Entry(frame, textvariable=self.email_var, width=42)
        self.email_entry.grid(row=1, column=1, columnspan=2, sticky="ew", pady=5)

        ttk.Label(frame, text="Пароль:").grid(row=2, column=0, sticky="w", pady=5)
        self.password_var = tk.StringVar()
        self.password_entry = ttk.Entry(frame, textvariable=self.password_var, show="•", width=42)
        self.password_entry.grid(row=2, column=1, columnspan=2, sticky="ew", pady=5)

        ttk.Label(frame, text="Капча:").grid(row=3, column=0, sticky="nw", pady=5)
        self.captcha_label = ttk.Label(frame, text="Загружаю капчу…", anchor="center", width=34)
        self.captcha_label.grid(row=3, column=1, sticky="w", pady=5)
        self.refresh_button = ttk.Button(frame, text="Обновить", command=self.refresh_captcha)
        self.refresh_button.grid(row=3, column=2, sticky="e", padx=(8, 0), pady=5)

        ttk.Label(frame, text="Символы с картинки:").grid(row=4, column=0, sticky="w", pady=5)
        self.captcha_var = tk.StringVar()
        self.captcha_entry = ttk.Entry(frame, textvariable=self.captcha_var, width=42)
        self.captcha_entry.grid(row=4, column=1, columnspan=2, sticky="ew", pady=5)

        self.code_frame = ttk.Frame(frame)
        self.code_frame.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.code_frame.columnconfigure(1, weight=1)
        ttk.Label(self.code_frame, text="Код DJI:").grid(row=0, column=0, sticky="w", pady=5)
        self.code_var = tk.StringVar()
        self.code_entry = ttk.Entry(self.code_frame, textvariable=self.code_var, width=28)
        self.code_entry.grid(row=0, column=1, sticky="ew", pady=5)
        self.code_frame.grid_remove()

        self.status_var = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.status_var, wraplength=430).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(8, 10)
        )

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky="e")
        self.cancel_button = ttk.Button(buttons, text="Отмена", command=self.close)
        self.cancel_button.pack(side="right", padx=(8, 0))
        self.login_button = ttk.Button(buttons, text="Войти", command=self.start_login)
        self.login_button.pack(side="right")
        self.code_button = ttk.Button(buttons, text="Подтвердить код", command=self.start_two_factor)
        self.code_button.pack(side="right")
        self.code_button.pack_forget()

        self.window.update_idletasks()
        self.window.lift()
        self.window.focus_force()
        self.window.grab_set()
        self.email_entry.focus_set()
        self.refresh_captcha()

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.refresh_button, self.login_button, self.code_button):
            button.configure(state=state)

    def _run_async(self, operation: Any, completion: Any) -> None:
        if self.busy or self.closed:
            return
        self._set_busy(True)

        def worker() -> None:
            value: Any = None
            error = ""
            try:
                value = operation()
            except DjiTwoFactorRequired as exc:
                value = exc
            except DjiAuthError as exc:
                error = str(exc)
            except Exception:
                error = "Не удалось завершить вход DJI. Проверьте соединение и попробуйте ещё раз."
            if self.closed:
                self.client.close()
                return
            try:
                self.window.after(0, lambda: completion(value, error))
            except (tk.TclError, RuntimeError):
                self.client.close()

        threading.Thread(target=worker, daemon=True).start()

    def refresh_captcha(self) -> None:
        self.status_var.set("Загружаю капчу DJI…")

        def loaded(value: Any, error: str) -> None:
            self._set_busy(False)
            if error:
                self.status_var.set(error)
                self.captcha_label.configure(text="Капча не загружена", image="")
                return
            challenge, image_bytes = value
            try:
                image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
                image.thumbnail((300, 90))
                self.captcha_photo = ImageTk.PhotoImage(image)
            except Exception:
                self.status_var.set("Не удалось показать изображение капчи DJI.")
                return
            self.captcha_challenge = challenge
            self.captcha_var.set("")
            self.captcha_label.configure(image=self.captcha_photo, text="")
            self.status_var.set("Введите символы с картинки с учётом регистра.")

        self._run_async(self.client.get_captcha, loaded)

    def start_login(self) -> None:
        email = self.email_var.get().strip()
        password = self.password_var.get()
        captcha = self.captcha_var.get().strip()
        if not email or not password or not captcha or not self.captcha_challenge:
            self.status_var.set("Заполните email, пароль и капчу.")
            return
        self.status_var.set("Проверяю данные у DJI…")

        def completed(value: Any, error: str) -> None:
            self._set_busy(False)
            if isinstance(value, DjiTwoFactorRequired):
                self.pending_ticket = value.captcha_ticket
                self.code_frame.grid()
                self.login_button.pack_forget()
                self.code_button.pack(side="right")
                self.status_var.set("DJI запросил дополнительный код. Получите его способом, который предлагает DJI, и введите здесь.")
                self.code_entry.focus_set()
                return
            if error:
                self.status_var.set(error)
                return
            self._finish(value)

        self._run_async(
            lambda: self.client.login_with_captcha(email, password, self.captcha_challenge, captcha),
            completed,
        )

    def start_two_factor(self) -> None:
        code = self.code_var.get().strip()
        if not self.pending_ticket or not code:
            self.status_var.set("Введите код подтверждения DJI.")
            return
        email = self.email_var.get().strip()
        password = self.password_var.get()
        ticket = self.pending_ticket
        self.status_var.set("Проверяю код у DJI…")

        def completed(value: Any, error: str) -> None:
            self._set_busy(False)
            if isinstance(value, DjiTwoFactorRequired):
                self.status_var.set("Код не завершил проверку. Запросите новый код или войдите снова.")
                return
            if error:
                self.status_var.set(error)
                return
            self._finish(value)

        self._run_async(lambda: self.client.login_with_two_factor(email, password, ticket, code), completed)

    def _finish(self, result: DjiAuthResult) -> None:
        try:
            self.on_success(result)
        finally:
            self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.window.grab_release()
            self.window.destroy()
        except tk.TclError:
            pass
        if not self.busy:
            self.client.close()
        self.on_close()


class TrayApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.store = SettingsStore()
        self.settings = self.store.load()
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.reconnect_event = threading.Event()
        self.snapshot: dict[str, Any] = {
            "pct": None,
            "input_w": None,
            "output_w": None,
            "last_seen": None,
            "error": None,
        }
        self.low_battery_alerted = False
        self.status_window: tk.Toplevel | None = None
        self._reported_tooltip = "DJI Power: настройте подключение"

        menu = pystray.Menu(
            pystray.MenuItem(lambda item: self._menu_state(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Открыть статус", self.show_status, default=True),
            pystray.MenuItem("Настроить DJI Cloud", self.open_settings),
            pystray.MenuItem("Переподключить", self.reconnect),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", self.quit),
        )
        self.icon = pystray.Icon(
            "dji_power_tray",
            self._make_icon(None, "unknown"),
            self._reported_tooltip,
            menu,
        )
        threading.Thread(target=self.icon.run, name="DJI tray icon", daemon=True).start()
        threading.Thread(target=self._connection_loop, name="DJI cloud", daemon=True).start()
        self.root.after(1000, self._refresh_display)
        if not self.settings.get("token") or not self.settings.get("serial"):
            self.root.after(900, self._open_settings_window)

    def _menu_state(self) -> str:
        with self.lock:
            snap = dict(self.snapshot)
        pct = snap.get("pct")
        state = self._state_text(snap)
        return f"DJI Power 2000 — {pct}% • {state}" if pct is not None else f"DJI Power 2000 — {state}"

    @staticmethod
    def _state_text(snapshot: dict[str, Any]) -> str:
        if snapshot.get("last_seen") is None:
            return snapshot.get("error") or "Ожидание данных"
        if time.time() - snapshot["last_seen"] > OFFLINE_AFTER_SECONDS:
            return "Нет свежих данных"
        input_w = snapshot.get("input_w") or 0
        output_w = snapshot.get("output_w") or 0
        if input_w > 0:
            return "Зарядка"
        if output_w > 0:
            return "Разрядка"
        return "Ожидание"

    @staticmethod
    def _estimate_runtime(snapshot: dict[str, Any]) -> str:
        pct = snapshot.get("pct")
        if pct is None:
            return "—"
        try:
            output_w = max(0.0, float(snapshot.get("output_w") or 0))
            input_w = max(0.0, float(snapshot.get("input_w") or 0))
        except (TypeError, ValueError):
            return "—"
        net_discharge_w = output_w - input_w
        if net_discharge_w <= 0:
            if input_w > output_w:
                return "заряжается"
            return "нет нагрузки" if output_w == 0 else "нет чистого расхода"
        if pct <= 0:
            return "менее 1 мин"
        minutes = max(1, round(POWER_STATION_CAPACITY_WH * (pct / 100) / net_discharge_w * 60))
        hours, remaining_minutes = divmod(minutes, 60)
        if hours and remaining_minutes:
            return f"≈ {hours} ч {remaining_minutes} мин"
        if hours:
            return f"≈ {hours} ч"
        return f"≈ {remaining_minutes} мин"

    def _make_icon(self, pct: int | None, state: str) -> Image.Image:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        color = {
            "charge": (54, 190, 110, 255),
            "discharge": (245, 160, 56, 255),
            "idle": (145, 160, 177, 255),
            "unknown": (220, 75, 75, 255),
        }.get(state, (145, 160, 177, 255))
        draw.rounded_rectangle((2, 5, 52, 59), radius=9, fill=(24, 29, 37, 255), outline=color, width=5)
        draw.rounded_rectangle((52, 21, 63, 43), radius=4, fill=color)
        if pct is not None:
            pct = max(0, min(100, int(pct)))
            inner_left, inner_top, inner_right, inner_bottom = 7, 10, 47, 54
            fill_height = round((inner_bottom - inner_top) * pct / 100)
            if fill_height:
                draw.rectangle(
                    (inner_left, inner_bottom - fill_height, inner_right, inner_bottom),
                    fill=(color[0], color[1], color[2], 210),
                )
            text = str(pct)
            size = 36 if pct < 100 else 21
            try:
                font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arialbd.ttf"
                font = ImageFont.truetype(str(font_path), size)
            except OSError:
                font = ImageFont.load_default()
            draw.text((27, 32), text, font=font, anchor="mm", fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(12, 15, 20, 255))
        else:
            draw.ellipse((19, 22, 39, 42), fill=color)
        return image

    def _refresh_display(self, schedule_next: bool = True) -> None:
        if self.stop_event.is_set():
            return
        with self.lock:
            snap = dict(self.snapshot)
        pct = snap.get("pct")
        state_text = self._state_text(snap)
        last_seen = snap.get("last_seen")
        if last_seen is None or time.time() - last_seen > OFFLINE_AFTER_SECONDS:
            state_color = "unknown"
        elif (snap.get("input_w") or 0) > 0:
            state_color = "charge"
        elif (snap.get("output_w") or 0) > 0:
            state_color = "discharge"
        else:
            state_color = "idle"

        if pct is None:
            tooltip = f"DJI Power 2000 — {state_text}"
        else:
            power = f"Вход {snap.get('input_w') or 0} W • выход {snap.get('output_w') or 0} W"
            freshness = "нет свежих данных" if last_seen is None or time.time() - last_seen > OFFLINE_AFTER_SECONDS else f"обновлено {int(time.time() - last_seen)} с назад"
            runtime = self._estimate_runtime(snap)
            estimate = f" • {runtime}" if runtime.startswith("≈") or runtime == "менее 1 мин" else ""
            tooltip = f"DJI Power 2000: {pct}% • {state_text}{estimate} • {power} • {freshness}"
        self._reported_tooltip = tooltip[:127]
        self.icon.icon = self._make_icon(pct, state_color)
        self.icon.title = self._reported_tooltip
        self.icon.update_menu()
        if self.status_window is not None and self.status_window.winfo_exists():
            self._update_status_window(snap, state_text)
        if schedule_next:
            self.root.after(5000, self._refresh_display)

    def _update_status_window(self, snap: dict[str, Any], state_text: str) -> None:
        assert self.status_window is not None
        pct = snap.get("pct")
        self.status_pct_label.configure(text=f"{pct}%" if pct is not None else "—")
        self.status_state_label.configure(text=state_text)
        runtime = self._estimate_runtime(snap)
        runtime_text = f"Примерно до разряда при текущей нагрузке: {runtime}" if runtime.startswith("≈") or runtime == "менее 1 мин" else f"Оценка времени работы: {runtime}"
        self.status_runtime_label.configure(text=runtime_text)
        self.status_power_label.configure(
            text=f"Вход: {snap.get('input_w') if snap.get('input_w') is not None else '—'} W     Выход: {snap.get('output_w') if snap.get('output_w') is not None else '—'} W"
        )
        last_seen = snap.get("last_seen")
        self.status_time_label.configure(
            text=f"Последнее обновление: {time.strftime('%H:%M:%S', time.localtime(last_seen)) if last_seen else 'нет данных'}"
        )
        self.status_error_label.configure(text=snap.get("error") or "")

    def _publish(self, *, pct: int | None = None, input_w: int | None = None, output_w: int | None = None, error: str | None = None, seen: bool = False) -> None:
        def apply() -> None:
            notify_pct: int | None = None
            with self.lock:
                if seen:
                    self.snapshot.update({"pct": pct, "input_w": input_w, "output_w": output_w, "last_seen": time.time(), "error": None})
                    if pct is not None and pct <= LOW_BATTERY_THRESHOLD and not self.low_battery_alerted:
                        notify_pct = pct
                    elif pct is not None and pct > LOW_BATTERY_RESET_THRESHOLD:
                        self.low_battery_alerted = False
                elif error is not None:
                    self.snapshot["error"] = error
            if notify_pct is not None:
                if self._notify_low_battery(notify_pct):
                    with self.lock:
                        self.low_battery_alerted = True
            self._refresh_display(schedule_next=False)

        try:
            self.root.after(0, apply)
        except tk.TclError:
            pass

    def _notify_low_battery(self, pct: int) -> bool:
        if not getattr(self.icon, "HAS_NOTIFICATION", False):
            return True
        try:
            self.icon.notify(
                f"У станции осталось {pct}% заряда.",
                title="DJI Power 2000 — низкий заряд",
            )
            return True
        except Exception as exc:
            _log_error(f"Low-battery notification failed ({type(exc).__name__})")
            return False

    def _connection_loop(self) -> None:
        while not self.stop_event.is_set():
            self.reconnect_event.clear()
            with self.lock:
                settings = dict(self.settings)
            token = settings.get("token", "")
            serial = settings.get("serial", "")
            if not token or not serial:
                self._publish(error="Сначала настройте DJI Cloud")
                self.reconnect_event.wait(10)
                continue
            try:
                self._run_cloud_session(settings)
            except requests.HTTPError as exc:
                code = getattr(exc.response, "status_code", None)
                message = "DJI отклонил токен. Проверьте его и регион сервера." if code in (401, 403) else "Не удалось получить данные DJI Cloud."
                _log_error(f"Cloud HTTP error ({code})")
                self._publish(error=message)
            except Exception as exc:
                _log_error(f"Cloud connection error: {type(exc).__name__}: {exc}")
                self._publish(error="Нет подключения к DJI Cloud. Повтор через минуту.")
            if not self.stop_event.is_set():
                self.reconnect_event.wait(60)

    def _run_cloud_session(self, settings: dict[str, str]) -> None:
        api_host = settings.get("api_host", API_HOSTS[0])
        if api_host not in API_HOSTS:
            raise ValueError("Недопустимый сервер DJI")
        headers = {
            "x-member-token": settings["token"],
            "X-DJI-locale": settings.get("locale", "en_US"),
            "Accept": "application/json",
        }
        response = requests.get(
            f"https://{api_host}/app/api/v1/users/auth/token",
            params={"reason": "mqtt"},
            headers=headers,
            timeout=25,
        )
        response.raise_for_status()
        root = response.json()
        result = root.get("result") or {}
        code = result.get("code")
        if code not in (None, 0, "0"):
            if str(code) in ("121010", "100401", "401", "403"):
                raise requests.HTTPError("Authentication failed", response=response)
            raise RuntimeError("DJI Cloud returned an error")
        data = root.get("data") if isinstance(root.get("data"), dict) else root
        host = str(data.get("mqtt_domain", "")).strip().lower()
        port = int(data.get("mqtt_port", 0))
        client_id = str(data.get("client_id", ""))
        username = str(data.get("user_uuid", ""))
        password = str(data.get("user_token", ""))
        if not host.endswith(".djigate.com") or port != 8883 or not all((client_id, username, password)):
            raise RuntimeError("DJI Cloud returned unsupported MQTT settings")

        connected = threading.Event()
        failed_reason: list[str] = []
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(username, password)
        client.tls_set_context()

        topic = MQTT_TOPIC.format(serial=settings["serial"])

        def on_connect(client_obj: mqtt.Client, _userdata: Any, _flags: Any, reason_code: Any, _properties: Any) -> None:
            if getattr(reason_code, "is_failure", False):
                failed_reason.append("rejected")
                connected.set()
                return
            client_obj.subscribe(topic, qos=0)
            connected.set()

        def on_message(_client: mqtt.Client, _userdata: Any, message: Any) -> None:
            try:
                payload = json.loads(message.payload.decode("utf-8"))
                if not isinstance(payload, dict) or payload.get("method") != "device_osd":
                    return
                data_block = payload.get("data") or {}
                station = data_block.get("host") or {}
                battery = station.get("battery") or {}
                power = station.get("power_info") or {}
                raw_pct = float(battery["charge_pct"])
                pct = round(raw_pct / 100 if raw_pct > 100 else raw_pct)
                input_w = round(float(power.get("input") or 0))
                output_w = round(float(power.get("output") or 0))
                self._publish(pct=max(0, min(100, pct)), input_w=input_w, output_w=output_w, seen=True)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                return

        def on_disconnect(_client: mqtt.Client, _userdata: Any, _flags: Any, reason_code: Any, _properties: Any) -> None:
            if not connected.is_set():
                return
            if getattr(reason_code, "is_failure", False):
                failed_reason.append("disconnected")

        client.on_connect = on_connect
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        client.connect(host, port, keepalive=60)
        client.loop_start()
        try:
            if not connected.wait(30):
                raise TimeoutError("DJI MQTT connection timed out")
            if failed_reason:
                raise RuntimeError("DJI MQTT rejected connection")
            self._publish(error="Ожидаю телеметрию от станции")
            expiry_seconds = int(data.get("expire", 14400))
            refresh_after = max(60, expiry_seconds - 900)
            deadline = time.monotonic() + refresh_after
            while not self.stop_event.is_set():
                if self.reconnect_event.wait(1):
                    return
                if failed_reason:
                    raise RuntimeError("DJI MQTT disconnected")
                if time.monotonic() >= deadline:
                    return
        finally:
            client.disconnect()
            client.loop_stop()

    def open_settings(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self.root.after(0, self._open_settings_window)

    def _open_settings_window(self) -> None:
        window = tk.Toplevel(self.root)
        window.title("Настройка DJI Power 2000")
        window.resizable(False, False)

        frame = ttk.Frame(window, padding=18)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="Подключение через DJI Cloud", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))

        def paste_clipboard(entry: ttk.Entry, replace_all: bool = False) -> str:
            try:
                value = window.clipboard_get().strip()
            except tk.TclError:
                messagebox.showwarning("DJI Power Tray", "Буфер обмена пуст или содержит неподдерживаемый текст.", parent=window)
                return "break"
            if replace_all:
                start, end = 0, tk.END
            elif entry.selection_present():
                start = entry.index(tk.SEL_FIRST)
                end = entry.index(tk.SEL_LAST)
            else:
                start = end = entry.index(tk.INSERT)
            entry.delete(start, end)
            entry.insert(start, value)
            entry.icursor(start + len(value))
            entry.focus_set()
            return "break"

        def copy_selection(entry: ttk.Entry, cut: bool = False) -> str:
            if entry.selection_present():
                start = entry.index(tk.SEL_FIRST)
                end = entry.index(tk.SEL_LAST)
                window.clipboard_clear()
                window.clipboard_append(entry.get()[start:end])
                if cut:
                    entry.delete(start, end)
            return "break"

        def select_all(entry: ttk.Entry) -> str:
            entry.selection_range(0, tk.END)
            entry.icursor(tk.END)
            return "break"

        def bind_text_shortcuts(entry: ttk.Entry) -> None:
            entry.bind("<Control-v>", lambda event: paste_clipboard(entry))
            entry.bind("<Control-V>", lambda event: paste_clipboard(entry))
            entry.bind("<Control-c>", lambda event: copy_selection(entry))
            entry.bind("<Control-C>", lambda event: copy_selection(entry))
            entry.bind("<Control-x>", lambda event: copy_selection(entry, cut=True))
            entry.bind("<Control-X>", lambda event: copy_selection(entry, cut=True))
            entry.bind("<Control-a>", lambda event: select_all(entry))
            entry.bind("<Control-A>", lambda event: select_all(entry))

        ttk.Label(frame, text="Токен аккаунта DJI (US_…):").grid(row=1, column=0, sticky="w", pady=5)
        token_var = tk.StringVar()
        token_entry = ttk.Entry(frame, textvariable=token_var, width=48, show="•")
        token_entry.grid(row=1, column=1, sticky="ew", pady=5)
        bind_text_shortcuts(token_entry)
        ttk.Button(frame, text="Вставить", command=lambda: paste_clipboard(token_entry, replace_all=True)).grid(row=1, column=2, padx=(8, 0), pady=5)
        verified_account_token = {"value": ""}
        account_status_var = tk.StringVar()
        if self.settings.get("token"):
            account_status_var.set("Сохранённый токен останется, если поле оставить пустым.")
        else:
            account_status_var.set("Можно войти в DJI-аккаунт или ввести токен вручную.")

        def open_account_login() -> None:
            window.grab_release()

            def account_login_succeeded(result: DjiAuthResult) -> None:
                token_var.set(result.token)
                verified_account_token["value"] = result.token
                api_var.set(result.api_host)
                if result.serial:
                    serial_var.set(result.serial)
                    account_status_var.set("Аккаунт подтверждён; станция найдена. Нажмите «Сохранить и подключить».")
                elif result.devices:
                    available = "; ".join(f"{name}: {serial}" for serial, name in result.devices[:6])
                    account_status_var.set(f"Аккаунт подтверждён. Выберите серийный номер Power 2000 из списка DJI Home: {available}")
                else:
                    account_status_var.set("Аккаунт подтверждён. Укажите серийный номер Power 2000 из DJI Home.")

            def restore_settings_grab() -> None:
                try:
                    if window.winfo_exists():
                        window.grab_set()
                        window.lift()
                except tk.TclError:
                    pass

            DjiAccountLoginDialog(window, account_login_succeeded, restore_settings_grab)

        ttk.Button(frame, text="Войти в DJI…", command=open_account_login).grid(row=2, column=0, sticky="w", pady=(0, 8))
        ttk.Label(frame, textvariable=account_status_var, wraplength=440).grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(frame, text="Серийный номер станции:").grid(row=3, column=0, sticky="w", pady=5)
        serial_var = tk.StringVar(value=self.settings.get("serial", ""))
        serial_entry = ttk.Entry(frame, textvariable=serial_var, width=48)
        serial_entry.grid(row=3, column=1, sticky="ew", pady=5)
        bind_text_shortcuts(serial_entry)
        ttk.Button(frame, text="Вставить", command=lambda: paste_clipboard(serial_entry, replace_all=True)).grid(row=3, column=2, padx=(8, 0), pady=5)
        ttk.Label(frame, text="Нажмите «Вставить» или сначала щёлкните по полю и нажмите Ctrl+V. Серийный номер — DJI Home → Power 2000 → сведения об устройстве.", wraplength=440).grid(row=4, column=1, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(frame, text="Сервер:").grid(row=5, column=0, sticky="w", pady=5)
        api_var = tk.StringVar(value=self.settings.get("api_host", API_HOSTS[0]) if self.settings.get("api_host") in API_HOSTS else API_HOSTS[0])
        ttk.Combobox(frame, textvariable=api_var, values=API_HOSTS, state="readonly", width=45).grid(row=5, column=1, sticky="ew", pady=5)

        ttk.Label(frame, text="Locale:").grid(row=6, column=0, sticky="w", pady=5)
        locale_var = tk.StringVar(value=self.settings.get("locale", "en_US"))
        ttk.Entry(frame, textvariable=locale_var, width=48).grid(row=6, column=1, sticky="ew", pady=5)
        ttk.Label(frame, text="Токен хранится локально в Windows DPAPI и отправляется только на выбранный домен DJI.", wraplength=440).grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 12))

        buttons = ttk.Frame(frame)
        buttons.grid(row=8, column=0, columnspan=3, sticky="e")
        ttk.Button(buttons, text="Отмена", command=window.destroy).pack(side="right", padx=(8, 0))

        def save_settings() -> None:
            entered_token = token_var.get().strip()
            token = entered_token or self.settings.get("token", "")
            serial = serial_var.get().strip()
            if not token.startswith("US_") and entered_token != verified_account_token["value"]:
                messagebox.showerror("DJI Power Tray", "Укажите токен DJI, начинающийся с US_.", parent=window)
                return
            if not re.fullmatch(r"[A-Za-z0-9_-]{6,32}", serial):
                messagebox.showerror("DJI Power Tray", "Проверьте серийный номер станции.", parent=window)
                return
            if api_var.get() not in API_HOSTS:
                messagebox.showerror("DJI Power Tray", "Выберите сервер DJI из списка.", parent=window)
                return
            new_settings = {
                "token": token,
                "serial": serial,
                "locale": locale_var.get().strip() or "en_US",
                "api_host": api_var.get(),
            }
            try:
                self.store.save(new_settings)
            except Exception as exc:
                messagebox.showerror("DJI Power Tray", f"Не удалось сохранить настройки: {exc}", parent=window)
                return
            with self.lock:
                self.settings = new_settings
                self.snapshot["error"] = "Подключение к DJI Cloud…"
            window.destroy()
            self.reconnect_event.set()
            self.root.after(0, lambda: self._refresh_display(schedule_next=False))

        ttk.Button(buttons, text="Сохранить и подключить", command=save_settings).pack(side="right")
        window.update_idletasks()
        window.lift()
        window.focus_force()
        window.grab_set()
        (serial_entry if self.settings.get("token") else token_entry).focus_set()

    def show_status(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self.root.after(0, self._show_status_window)

    def _show_status_window(self) -> None:
        if self.status_window is not None and self.status_window.winfo_exists():
            self.status_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.status_window = window
        window.title("DJI Power 2000")
        window.resizable(False, False)
        frame = ttk.Frame(window, padding=18)
        frame.grid(sticky="nsew")
        self.status_pct_label = ttk.Label(frame, text="—", font=("Segoe UI", 42, "bold"))
        self.status_pct_label.grid(row=0, column=0, sticky="w")
        self.status_state_label = ttk.Label(frame, text="Ожидание данных", font=("Segoe UI", 14, "bold"))
        self.status_state_label.grid(row=1, column=0, sticky="w", pady=(0, 7))
        self.status_runtime_label = ttk.Label(frame, text="Примерно осталось при текущей нагрузке: —", font=("Segoe UI", 12, "bold"))
        self.status_runtime_label.grid(row=2, column=0, sticky="w", pady=3)
        self.status_power_label = ttk.Label(frame, text="Вход: — W     Выход: — W")
        self.status_power_label.grid(row=3, column=0, sticky="w", pady=3)
        self.status_time_label = ttk.Label(frame, text="Последнее обновление: нет данных")
        self.status_time_label.grid(row=4, column=0, sticky="w", pady=3)
        self.status_error_label = ttk.Label(frame, text="", wraplength=350, foreground="#a33")
        self.status_error_label.grid(row=5, column=0, sticky="w", pady=(3, 8))
        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, sticky="e", pady=(8, 0))
        ttk.Button(buttons, text="Настройки", command=lambda: self.root.after(0, self._open_settings_window)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Закрыть", command=window.destroy).pack(side="left")
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        with self.lock:
            snap = dict(self.snapshot)
        self._update_status_window(snap, self._state_text(snap))

    def reconnect(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self.reconnect_event.set()

    def quit(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self.root.after(0, self._quit)

    def _quit(self) -> None:
        self.stop_event.set()
        self.reconnect_event.set()
        self.icon.stop()
        self.root.quit()


def main() -> None:
    root = tk.Tk()
    root.withdraw()

    def report_callback_exception(exc_type: type[BaseException], exc_value: BaseException, exc_tb: Any) -> None:
        _log_error("Tk callback error", (exc_type, exc_value, exc_tb))
        try:
            messagebox.showerror(
                "DJI Power Tray",
                f"Не удалось открыть окно или выполнить действие.\n{type(exc_value).__name__}: {exc_value}\n\nПодробности сохранены в {LOG_FILE}",
            )
        except tk.TclError:
            pass

    root.report_callback_exception = report_callback_exception
    try:
        TrayApp(root)
        root.mainloop()
    except Exception as exc:
        _log_error("Startup error", (type(exc), exc, exc.__traceback__))
        messagebox.showerror(
            "DJI Power Tray",
            f"Приложение не смогло запуститься.\n{type(exc).__name__}: {exc}\n\nПодробности сохранены в {LOG_FILE}",
        )


if __name__ == "__main__":
    main()

