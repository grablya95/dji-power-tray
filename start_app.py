from __future__ import annotations

import ctypes
import os
import traceback
from datetime import datetime
from pathlib import Path


def show_startup_error(exc: BaseException) -> None:
    app_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "DjiPowerTray"
    log_path = app_dir / "app.log"
    try:
        app_dir.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] Startup/import error\n")
            log_file.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except OSError:
        pass
    ctypes.windll.user32.MessageBoxW(
        None,
        f"DJI Power Tray не запустился.\n{type(exc).__name__}: {exc}\n\nПодробности: {log_path}",
        "DJI Power Tray",
        0x10,
    )


try:
    from dji_power_tray import main

    main()
except BaseException as error:
    show_startup_error(error)

