# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "Flashforge Cloud ARM64"
# description = "Cloud printer agent for Flashforge Creator 5 Pro."
# author = "Belarus_YTV"
# version = "0.5.20"
# ///


import orca
import ctypes
import json
import threading
from pathlib import Path
from collections import deque
from functools import wraps

_py_diag = deque(maxlen=400)
_py_diag_lock = threading.Lock()
_py_diag_sequence = 0

_FF_VERSION = "0.5.20"
_FF_STALE_SECONDS = 15
_ff_journal_lock = threading.Lock()
_ff_telemetry_fields = (
    "updated", "source", "status", "material_action", "has_job", "firmware",
    "progress", "layer", "layers", "filename", "duration", "estimated", "tools",
    "bed", "chamber", "speed", "active_slot", "cooling", "chamber_fan", "light",
    "camera", "authenticated", "mqtt"
)


def _ff517_safe_message(message):
    message = str(message)
    if re.search(r"password|passwd|token|cookie|secret|signature|credential|authorization\s*:", message, re.I):
        return "[REDACTED]"
    message = re.sub(r"https?://\S+", "[URL REDACTED]", message)
    return re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[EMAIL REDACTED]", message)


def _ff517_journal(kind, fields):
    import os
    from datetime import datetime, timezone

    row = {"timestamp": datetime.now(timezone.utc).isoformat(),
           "version": _FF_VERSION, "event": kind, **fields}
    try:
        with _ff_journal_lock:
            path = _ff514_root() / "journal.jsonl"
            if path.exists() and path.stat().st_size >= 8 * 1024 * 1024:
                for index in (2, 1):
                    older = path.with_suffix(f".jsonl.{index}")
                    if older.exists():
                        older.replace(path.with_suffix(f".jsonl.{index + 1}"))
                path.replace(path.with_suffix(".jsonl.1"))
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
            with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as file:
                file.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        return True
    except (OSError, RuntimeError):
        return False


_FF_CLOUD_ERRORS = {
    "Keychain": "Не удалось прочитать сохранённую сессию из Связки ключей",
    "User profile": "Сервис Flashforge не вернул профиль аккаунта",
    "Account relation": "Сервис Flashforge не вернул привязку аккаунта",
    "Device list": "Сервис Flashforge не вернул список доступных принтеров",
    "Device detail": "Сервис Flashforge не вернул состояние принтера",
    "Stopped": "Подключение остановлено",
    "HTTPS refresh failed": "Не удалось обновить состояние принтера через HTTPS",
    "Authorization expired": "Сессия Flashforge истекла. Войдите снова."
}


def _ff_cloud_error(message, rc=None):
    stage, sep, code = str(message or "").partition(": ")
    if stage.startswith("MQTT unavailable") or stage == "MQTT connection unavailable":
        return "MQTT недоступен. Используется резервное подключение HTTPS."
    if stage == "Device list empty":
        return "В аккаунте Flashforge нет привязанного принтера."
    if stage == "Device list multiple":
        return "В аккаунте несколько принтеров. Этой версии нужен один привязанный принтер."
    if stage in _FF_CLOUD_ERRORS:
        detail = f" (код {code})" if sep and re.fullmatch(r"-?\d+", code) else ""
        return _FF_CLOUD_ERRORS[stage] + detail
    if rc is not None:
        return f"Не удалось подключиться к Flashforge Cloud (код {rc})."
    return _ff517_safe_message(message) if message else ""


def _ff517_telemetry_state(snapshot, now):
    if not snapshot.get("authenticated"):
        return "disconnected"
    stamp = snapshot.get("updated")
    if type(stamp) not in (int, float) or not stamp:
        return "waiting"
    return "fresh" if 0 <= now - stamp <= _FF_STALE_SECONDS else "stale"


def _ff517_sample(page, force=False):
    try:
        snapshot = json.loads(page.lib.ff_snapshot())
    except (TypeError, ValueError):
        snapshot = {}
    state = _ff517_telemetry_state(snapshot, time.time())
    if state != page._ff517_last_state:
        _ff517_journal("telemetry_state", {"state": state, "previous": page._ff517_last_state})
        page._ff517_last_state = state
    if not force:
        data = {field: snapshot[field] for field in _ff_telemetry_fields if field in snapshot}
        _ff517_journal("telemetry", {"state": state, "data": data})
    for row in _ff514_diag(page.lib):
        identifier = row.get("id", 0)
        if identifier > page._ff517_native_id:
            _ff517_journal("native", {"category": row.get("category"), "native_id": identifier,
                                    "message": _ff517_safe_message(row.get("message", ""))})
            page._ff517_native_id = identifier


_FF_PRINT_SETTINGS = {
    "filament_type", "filament_colour", "filament_settings_id", "filament_flow_ratio",
    "filament_max_volumetric_speed", "filament_diameter", "filament_density",
    "pressure_advance", "enable_pressure_advance", "nozzle_temperature",
    "nozzle_temperature_initial_layer", "temperature_vitrification", "bed_temperature",
    "bed_temperature_initial_layer", "hot_plate_temp", "hot_plate_temp_initial_layer",
    "textured_plate_temp", "textured_plate_temp_initial_layer", "cool_plate_temp",
    "cool_plate_temp_initial_layer", "eng_plate_temp", "eng_plate_temp_initial_layer",
    "layer_height", "initial_layer_print_height", "line_width", "initial_layer_line_width",
    "initial_layer_speed", "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
    "fan_min_speed", "fan_max_speed", "close_fan_the_first_x_layers", "wall_loops",
    "sparse_infill_density", "curr_bed_type", "printer_model", "printer_settings_id",
    "print_settings_id", "nozzle_diameter", "chamber_temperature"
}


def _ff517_print_settings(folder, plate):
    profiles = {}
    for filename in ("project_settings.config", f"filament_settings_{plate}.config"):
        try:
            config = _ff515_read(folder, filename)
        except (OSError, ValueError):
            continue
        if isinstance(config, dict):
            profiles[filename] = {key: config[key] for key in sorted(config.keys() & _FF_PRINT_SETTINGS)}
    commands = {}
    comments = {}
    gcode = folder / f"plate_{plate}.gcode"
    if gcode.is_file():
        with gcode.open(encoding="utf-8", errors="replace") as source:
            for line in source:
                comment = re.match(r"^;\s*([a-z][a-z0-9_]*)\s*=\s*(.{1,4096})$", line)
                if comment and comment[1] in _FF_PRINT_SETTINGS:
                    comments[comment[1]] = comment[2].strip()
                match = re.match(r"^\s*(M10[49]|M190|M14[01]|M191|M220|M221|T[0-3])(?:\s|$)", line, re.I)
                if match:
                    command = match[1].upper()
                    args = line.split(";", 1)[0].strip().split()[1:]
                    value = " ".join(arg for arg in args if re.fullmatch(r"[STPR][-+]?\d+(?:\.\d+)?", arg, re.I))
                    values = commands.setdefault(command, [])
                    if value not in values and len(values) < 64:
                        values.append(value)
    return {"profiles": profiles, "gcode_settings": comments, "gcode_commands": commands}


def _ff517_export(identifier=None):
    import os
    import tempfile
    import zipfile
    from datetime import datetime

    root = _ff514_root()
    if identifier is None:
        files = [root / name for name in ("journal.jsonl", "journal.jsonl.1",
                                         "journal.jsonl.2", "journal.jsonl.3")]
        prefix = "flashforge-diagnostics"
    else:
        folder = _ff515_history_dir(identifier)
        allowed = {"original.3mf", "preview.png", "manifest.json", "orca_params.json",
                   "agent_request.json", "result.json", "diagnostics.json", "print_settings.json",
                   "cloud_create_job.json", "mqtt_start_job.json", "slice_info.config",
                   "model_settings.config", "project_settings.config"}
        files = [p for p in folder.iterdir() if p.name in allowed or
                 re.fullmatch(r"(?:plate_\d+\.gcode|filament_settings_\d+\.config)", p.name)]
        prefix = identifier
    directory = root / "Exports"
    directory.mkdir(mode=0o700, exist_ok=True)
    suffix = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output = directory / f"{prefix}-{suffix}.zip"
    descriptor, temporary = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(descriptor)
    try:
        # Keep journal rotation from changing the files during the export.
        from contextlib import nullcontext
        with (_ff_journal_lock if identifier is None else nullcontext()):
            files = [path for path in files if path.is_file() and not path.is_symlink()]
            if not files:
                raise ValueError("Нет данных для экспорта")
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in files:
                    archive.write(path, path.name)
        os.replace(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return str(output)


def _record(category, message):

    global _py_diag_sequence

    message = _ff517_safe_message(message)
    _ff517_journal("plugin", {"category": category, "message": message})

    with _py_diag_lock:

        _py_diag_sequence += 1

        _py_diag.append({
            "origin": "python",
            "id": _py_diag_sequence,
            "timestamp": time.time(),
            "category": category,
            "message": message
        })
    if category == "PRINT":
        try:
            import sys
            print(
                "[FF PRINT] " + str(message),
                file=sys.stderr,
                flush=True
            )
        except Exception:
            pass

import queue
import time

_FF_PROJECT_HOME = Path.home() / "Library/Application Support/OrcaSlicer/orca_plugins/FlashforgeCloud.py"
DIRECT_LIBRARY = str(_FF_PROJECT_HOME / "DirectCloud/libDirectCloud.v053.dylib")
NETWORK_LIBRARY = str(_FF_PROJECT_HOME / "DirectCloud/libFlashNetwork.dylib")

PAGE = '\n<!DOCTYPE html>\n<html lang="ru">\n<head>\n<meta charset="UTF-8">\n<style>\n* { box-sizing: border-box; }\n\nbody {\n    font-family: var(--orca-font, sans-serif);\n    color: var(--orca-fg, #eee);\n    background: var(--orca-bg, #232426);\n    padding: 14px;\n    margin: 0;\n    font-size: 13px;\n}\n\nheader {\n    display: flex;\n    align-items: center;\n    justify-content: space-between;\n    margin-bottom: 12px;\n}\n\nh1 { font-size: 21px; margin: 0 0 4px; }\nh2 { font-size: 14px; margin: 0 0 10px; }\np { margin: 5px 0; }\n\n.muted {\n    color: var(--orca-muted, #999);\n}\n\n.grid {\n    display: grid;\n    grid-template-columns:\n        minmax(0, 1.35fr)\n        minmax(0, 1fr);\n    gap: 12px;\n}\n\n.card {\n    padding: 12px;\n    border: 1px solid\n        var(--orca-border, #444);\n    border-radius: 7px;\n    margin-bottom: 8px;\n}\n\n.camera {\n    aspect-ratio: 16/9;\n    background: #171819;\n    color: #aaa;\n    border-radius: 5px;\n    display: grid;\n    place-content: center;\n    text-align: center;\n}\n\n.tools {\n    display: grid;\n    grid-template-columns:\n        repeat(2, minmax(0,1fr));\n    gap: 7px;\n}\n\n.tools .card {\n    margin: 0;\n    border-left: 4px solid #888;\n}\n\n.tool-header {\n    display: flex;\n    justify-content: space-between;\n    align-items: center;\n    gap: 6px;\n}\n\n.temp {\n    font-size: 22px;\n    font-variant-numeric: tabular-nums;\n    margin: 8px 0 0;\n}\n\n.row {\n    display: flex;\n    align-items: center;\n    justify-content: space-between;\n    gap: 8px;\n}\n\n.metrics {\n    display: grid;\n    grid-template-columns:\n        repeat(3, minmax(0,1fr));\n    gap: 8px;\n}\n\nprogress {\n    display: block;\n    width: 100%;\n    height: 8px;\n    margin: 10px 0;\n    accent-color: #078578;\n}\n\nbutton {\n    border: 1px solid\n        var(--orca-border, #444);\n    border-radius: 5px;\n    padding: 6px 10px;\n    cursor: pointer;\n}\n\nbutton:disabled {\n    opacity: .35;\n    cursor: default;\n}\n\n.actions {\n    display: flex;\n    flex-wrap: wrap;\n    gap: 6px;\n}\n\n#message {\n    font-size: 12px;\n    color: #d3a95f;\n    margin: 8px 0;\n}\n\n.active {\n    outline: 1px solid #078578;\n}\n\nfooter {\n    font-size: 11px;\n    opacity: .7;\n}\n\n@media(max-width:800px) {\n    .grid {\n        grid-template-columns: 1fr;\n    }\n    header {\n        flex-wrap: wrap;\n    }\n}\n\n#material-editor {\n    position: fixed;\n    z-index: 100;\n    width: min(440px, calc(100vw - 24px));\n    max-height: 85vh;\n    overflow: auto;\n    background: var(--orca-bg, #292a2d);\n    box-shadow: 0 12px 40px #0008;\n}\n#list-panel {\n    position: fixed;\n    z-index: 110;\n    inset: 12% 10%;\n    overflow: auto;\n    background: var(--orca-bg, #292a2d);\n    box-shadow: 0 12px 40px #0008;\n}\n#material-options {\n    display: grid;\n    grid-template-columns: repeat(5,1fr);\n    gap: 5px;\n    margin: 10px 0;\n}\n#material-options button {\n    font-size: 11px;\n    padding: 8px 3px;\n}\n#material-options button.chosen {\n    outline: 2px solid #169f94;\n}\n#palette {\n    display: grid;\n    grid-template-columns: repeat(8,1fr);\n    gap: 5px;\n    margin: 8px 0;\n}\n#palette button {\n    height: 28px;\n    border-radius: 5px;\n}\n#palette button.chosen {\n    outline: 2px solid #ddd;\n    outline-offset: 2px;\n}\n.file-row {\n    border-bottom: 1px solid #555;\n    padding: 12px 0;\n}\n.file-row img {\n    width: 96px;\n    max-height: 72px;\n    object-fit: contain;\n    border-radius: 5px;\n}\n#camera video {\n    width: 100%;\n    max-height: 100%;\n}\n\n#list-panel {\n    position: fixed;\n    inset: auto;\n    left: 50%;\n    top: 50%;\n    transform: translate(-50%, -50%);\n    width: max-content;\n    min-width: min(420px, 90vw);\n    max-width: 90vw;\n    max-height: 80vh;\n    height: auto;\n    padding: 16px;\n    overflow: auto;\n    z-index: 110;\n    box-shadow: 0 12px 40px #0008;\n}\n\n#list-content {\n    display: flex;\n    flex-direction: column;\n    gap: 7px;\n}\n\n.file-row {\n    display: flex;\n    align-items: center;\n    gap: 12px;\n    padding: 8px 0;\n    border-bottom: 1px solid #555;\n}\n\n.file-row:last-child {\n    border-bottom: 0;\n}\n\n.file-preview {\n    width: 52px;\n    height: 52px;\n    flex: 0 0 52px;\n    display: grid;\n    place-items: center;\n    background: #ffffff08;\n    border-radius: 6px;\n}\n\n.file-preview img {\n    width: 48px;\n    height: 48px;\n    object-fit: contain;\n}\n\n.file-info {\n    flex: 1;\n    min-width: 140px;\n    overflow-wrap: anywhere;\n}\n\n.file-name {\n    font-size: 13px;\n    font-weight: 600;\n}\n\n.file-meta {\n    font-size: 11px;\n    opacity: .7;\n    margin-top: 5px;\n}\n\n.file-actions {\n    display: flex;\n    gap: 6px;\n    flex-wrap: wrap;\n    justify-content: flex-end;\n}\n\n.file-actions button {\n    white-space: nowrap;\n}\n\n#list-status {\n    font-size: 12px;\n    margin-top: 8px;\n    overflow-wrap: anywhere;\n}\n\n#palette {\n    grid-template-columns: repeat(5,1fr);\n}\n\n#camera {\n    position: relative;\n    overflow: hidden;\n    display: flex;\n    flex-direction: column;\n    align-items: center;\n    justify-content: center;\n}\n\n#camera video {\n    width: 100%;\n    max-height: 100%;\n    object-fit: contain;\n}\n\n.camera-message {\n    padding: 8px;\n    font-size: 12px;\n    text-align: center;\n    overflow-wrap: anywhere;\n}\n\n#action-result {\n    display: none !important;\n}\n\n#trace-toggle {\n    opacity: .65;\n    font-size: 11px;\n}\n\n#trace-toggle:hover {\n    opacity: 1;\n}\n\nbutton {\n    box-sizing: border-box;\n    transition:\n        filter 120ms ease,\n        opacity 120ms ease,\n        background-color 140ms ease;\n}\n\nbutton:not(:disabled):hover {\n    filter: brightness(1.12);\n}\n\nbutton:not(:disabled):active {\n    transform: none !important;\n    filter: brightness(.76);\n}\n\nbutton[data-cmd="sync_materials"] {\n    position: relative;\n    width: 146px !important;\n    min-width: 146px !important;\n    max-width: 146px !important;\n    white-space: nowrap;\n    flex-shrink: 0;\n}\n\nbutton[data-sync-state="working"] {\n    color: transparent !important;\n}\n\nbutton[data-sync-state="working"]::before {\n    content: "";\n    position: absolute;\n    top: 50%;\n    left: 50%;\n    width: 12px;\n    height: 12px;\n    margin: -7px 0 0 -7px;\n    border: 1.5px solid #ffffff44;\n    border-top-color: white;\n    border-radius: 50%;\n    animation: ff-fixed-spin .7s linear infinite;\n}\n\nbutton[data-sync-state="success"] {\n    background: #238653 !important;\n}\n\nbutton[data-sync-state="error"] {\n    background: #985052 !important;\n}\n\n@keyframes ff-fixed-spin {\n    to { transform: rotate(360deg); }\n}\n\n\nbutton[data-cmd="sync_materials"] {\n    display: none !important;\n}\n\n#ff050-connection-dot {\n    display: inline-block;\n    width: 9px;\n    height: 9px;\n    min-width: 9px;\n    margin-right: 7px;\n    border-radius: 50%;\n    background: #d9b344;\n    vertical-align: 1px;\n    transition: background-color 200ms ease;\n}\n\n#ff050-connection-dot[data-state="online"] {\n    background: #35bd78;\n}\n\n#ff050-connection-dot[data-state="pending"] {\n    background: #d9b344;\n}\n\n#ff050-connection-dot[data-state="offline"] {\n    background: #dc5555;\n}\n\n[hidden] {\n    display: none !important;\n}\n\n#ff-idle-message {\n    margin: 12px 0 4px;\n    font-size: 15px;\n    font-weight: 500;\n}\n\n#ff-idle-message[data-state="ready"] {\n    color: #35bd78;\n}\n\n#ff-idle-message[data-state="offline"] {\n    color: #d3a95f;\n}\n\n#status {\n    font-size: 12px;\n}\n\n#ff-job-details {\n    padding-top: 2px;\n}\n\n#ff-controls-note {\n    font-size: 11px;\n    margin-top: 8px;\n    opacity: .65;\n}\n\nfooter {\n    opacity: .65;\n}\n\n</style>\n\n\n\n\n\n<style>\n#ff514-footer {\n    position:fixed;\n    right:12px;\n    bottom:12px;\n    display:flex;\n    align-items:center;\n    gap:10px;\n    z-index:200;\n}\n#ff514-footer #session {\n    color:#999 !important;\n    font-size:11px !important;\n    min-width:0 !important;\n    font-weight:normal !important;\n}\n#ff514-footer #trace-toggle {\n    position:static !important;\n}\nbutton[data-cmd="camera"][data-action="open"],\nbutton[data-cmd="camera"][data-action="close"] {\n    width:34px;\n    height:34px;\n    padding:0;\n    font-size:0 !important;\n}\nbutton[data-cmd="camera"][data-action="open"]::before {\n    content:"";\n    display:inline-block;\n    border-top:6px solid transparent;\n    border-bottom:6px solid transparent;\n    border-left:10px solid currentColor;\n}\nbutton[data-cmd="camera"][data-action="close"]::before {\n    content:"";\n    display:inline-block;\n    width:11px;\n    height:11px;\n    background:currentColor;\n    border-radius:2px;\n}\n#message:empty {\n    display:none !important;\n}\n</style>\n</head>\n<body>\n\n<header>\n<div>\n    <h1>Flashforge Creator 5 Pro</h1>\n    <div class="muted">\n        Cloud Direct · ARM64\n        <span id="firmware"></span>\n    </div>\n</div>\n\n<div>\n    <span id="session">Подключение...</span>\n\n    <button id="connect">\n        Подключиться\n    </button>\n\n    <button id="disconnect">\n        Отключиться\n    </button>\n\n    <button id="logout">\n        Выйти\n    </button>\n</div>\n</header>\n\n\n    <div id="message"></div>\n    <div id="action-result" role="status"></div>\n\n    <section class="card" id="material-editor" hidden>\n        <div class="row">\n            <h2 id="editor-title">Настройки головы</h2>\n            <button id="editor-close">Закрыть</button>\n        </div>\n\n        <div class="actions">\n            <label>\n                Материал\n                <select id="editor-material" hidden>\n                    <option>PLA</option><option>PETG</option><option>PLA-CF</option><option>PETG-CF</option><option>ABS</option><option>ASA</option><option>SILK</option><option>PET-CF</option><option>PAHT-CF</option><option>S-PAHT</option><option>S-Multi</option><option>PA-CF</option><option>HIPS</option><option>PVA</option><option>TPU-90A</option><option>TPU-95A</option><option>TPU-64D</option><option>BVOH</option><option>ASA-CF</option><option>ASA-GF</option><option>ABS-GF</option><option>PPA-CF</option><option>PPS-CF</option>\n                </select>\n            </label>\n\n            <label>\n                Цвет\n                <input type="hidden" id="editor-color">\n            </label>\n\n            <button id="editor-save">\n                Сохранить на принтере\n            </button>\n        </div>\n\n        \n    <div id="material-options"></div>\n    <div id="palette"></div>\n    <p id="selected-color"></p>\n    <p class="muted">\n            Физическая загрузка и выгрузка:\n            протокол проходит проверку.\n        </p>\n    </section>\n    \n\n<div class="grid">\n    <section class="card">\n        \n    <div class="row">\n        <h2>Камера принтера</h2>\n        <div class="actions">\n            <button disabled data-cmd="camera"\n                data-action="open">Запустить поток</button>\n            <button disabled data-cmd="camera"\n                data-action="close">Остановить</button>\n        </div>\n    </div>\n    \n\n        <div class="camera" id="camera">\n            Ожидание облачного подключения\n        </div>\n    </section>\n\n    <section>\n        <div class="card">\n            <div class="row">\n                <h2>Состояние принтера</h2>\n                <span id="status">—</span>\n            </div>\n\n            \n        <p id="ff-idle-message">\n            Ожидание актуальных данных\n        </p>\n\n        <div id="ff-job-details" hidden>\n\n        <p id="filename" class="muted"></p>\n        \n\n            <div class="temp" id="percent">\n                — %\n            </div>\n\n            <progress id="progress"\n                      max="100" value="0">\n            </progress>\n\n            <p id="layers">Слой: —</p>\n            <p id="duration">Прошло: —</p>\n            <p id="estimate">Осталось: —</p>\n\n            <div class="actions" id="ff-job-actions" hidden>\n                <button disabled data-cmd="job" data-action="pause">Пауза</button>\n                <button disabled data-cmd="job" data-action="continue">Продолжить</button>\n                <button disabled data-cmd="job" data-action="cancel">Отмена</button>\n            </div>\n        </div>\n        </div>\n\n        <div class="card">\n            <h2>Температура и скорость</h2>\n\n            <div class="metrics">\n                <div>\n                    <div class="muted">Стол</div>\n                    <b id="bed">—</b>\n                </div>\n\n                <div>\n                    <div class="muted">Камера</div>\n                    <b id="chamber">—</b>\n                </div>\n\n                <div>\n                    <div class="muted">Скорость</div>\n                    <b id="speed">—</b>\n                </div>\n            </div>\n        </div>\n\n        \n    <div class="row">\n        <h2>Печатающие головы</h2>\n        <button disabled data-cmd="sync_materials">\n            Получить материалы\n        </button>\n    </div>\n    \n\n        <div class="tools" id="tools"></div>\n    </section>\n</div>\n\n<section class="card">\n    <h2>Управление принтером</h2>\n\n    <div class="actions">\n        <button disabled data-cmd="light" data-action="toggle" id="light-button">Освещение</button>\n        <button disabled title="Управление ещё не подключено">Вентиляторы</button>\n        <button disabled title="Управление ещё не подключено">Перемещение XYZ</button>\n        <button disabled title="Управление ещё не подключено">Калибровки</button>\n        <button disabled data-cmd="files">Файлы</button>\n        <button disabled data-cmd="timelapses">Таймлапсы</button>\n    </div>\n</section>\n\n\n    <section class="card" id="list-panel" hidden>\n        <div class="row">\n            <h2 id="list-title"></h2>\n            <button id="list-close">Закрыть</button>\n        </div>\n        <div id="list-content"></div><div id="list-status" role="status"></div>\n    </section>\n    <footer>\n    \n    Flashforge Cloud Direct v0.5.4f ·\n    DirectCloud v0.46 · ARM64 · Cloud\n</footer>\n\n\n<button id="trace-toggle" style="\n    position:fixed;\n    bottom:12px;\n    right:12px;\nfont-size:11px;\n    opacity:.7;\n    z-index:200;\n">\n    Диагностика\n</button>\n\n<section id="camera-trace" class="card" hidden style="\n    position:fixed;\n    bottom:50px;\n    right:12px;\n    width:min(780px,90vw);\n    z-index:201;\n    background:#292a2d;\n    box-shadow:0 10px 40px #0008;\n">\n    <div class="row">\n        <h2>Flashforge Cloud — диагностика</h2>\n        <div class="actions">\n            <button id="trace-clear">\n                Новая запись\n            </button>\n            <button id="trace-freeze">\n                Остановить запись\n            </button>\n            <button id="trace-close">\n                Закрыть\n            </button>\n        </div>\n    </div>\n\n    \n    <div class="actions" style="margin:8px 0">\n        <select id="diag-filter">\n            <option value="all">Все события</option>\n            <option value="cloud">Облако и авторизация</option>\n            <option value="mqtt">MQTT и телеметрия</option>\n            <option value="commands">Команды управления</option>\n            <option value="agent">Сетевой агент Orca</option>\n            <option value="video">Камера</option>\n            <option value="errors">Ошибки</option>\n        </select>\n\n        <button id="diag-select">\n            Выделить журнал\n        </button>\n    </div>\n\n    <textarea id="trace-output" readonly style="\n        width:100%;\n        height:320px;\n        resize:vertical;\n        background:#18191a;\n        color:#ddd;\n        font:11px monospace;\n        padding:8px;\n    "></textarea>\n\n    <p class="muted">\n        Запись ведётся в памяти.\n        Адреса и токены скрыты.\n    </p>\n</section>\n\n<script>\nconst el = id => document.getElementById(id);\n\nfunction send(type) {\n    window.orca.postMessage({type: type});\n}\n\nfor(let i = 1; i <= 4; i++) {\n\n    el("tools").insertAdjacentHTML(\n        "beforeend", `\n        <div class="card" id="tool${i}">\n            <div class="tool-header">\n                <b>Голова T${i}</b>\n                <button disabled data-tool="${i}">Настройки</button>\n            </div>\n            <p id="material${i}" class="muted">\n                Материал: —\n            </p>\n            <div class="row">\n                <span class="temp" id="actual${i}">\n                    — °C\n                </span>\n                <small id="target${i}">Цель: —</small>\n            </div>\n        </div>`\n    );\n}\n\nel("connect").onclick = () => send("connect");\n\nel("disconnect").onclick =\n    () => send("disconnect");\n\nel("logout").onclick = () => {\n    if(confirm("Удалить локальную авторизацию Flashforge?"))\n        send("logout");\n};\n\nconst names = {\n    ready: "Готов",\n    printing: "Печать",\n    heating: "Нагрев",\n    pause: "Пауза",\n    pausing: "Переход в паузу",\n    completed: "Завершено",\n    error: "Ошибка",\n    busy: "Занят",\n    cancel: "Отменено",\n    calibrate_doing: "Калибровка"\n};\n\nfunction deg(x) {\n    return Number.isFinite(x)\n        ? Math.round(x) + " °C"\n        : "—";\n}\n\nfunction duration(x) {\n    if(!Number.isFinite(x) || x < 0)\n        return "—";\n\n    const minutes = Math.floor(x/60);\n\n    return Math.floor(minutes/60)\n        + " ч " + minutes%60 + " мин";\n}\n\nfunction render(d) {\n\n    const age = d.updated\n        ? Math.max(0,\n            Math.round(Date.now()/1000-d.updated))\n        : null;\n\n    const fresh = d.telemetry_state === "fresh";\n\n    el("connect").disabled =\n        !!d.running || !!d.authenticated;\n\n    el("disconnect").disabled =\n        !d.running;\n\n    el("logout").disabled =\n        !!d.logging_out;\n\n    ff510Text(el("session"), d.authenticated\n            ? (d.mqtt ? "MQTT" : "HTTPS")\n              + " · "\n              + (fresh\n                  ? age + " сек назад"\n                  : "Последние данные")\n            : d.running\n                ? "Подключение..."\n                : "Не подключено");\n\n    el("session").style.color =\n        d.authenticated && fresh\n            ? "#3cac92"\n            : "#d3a95f";\n\n    ff510Text(el("message"), d.error || "");\n\n    ff510Text(el("firmware"), d.firmware ? " · " + d.firmware : "");\n\n    ff510Text(el("status"), (names[d.status] || d.status || "—")\n        + (d.updated && (!fresh || !d.authenticated)\n            ? " · последние данные" : ""));\n\n\n    const ffConnected =\n        !!d.authenticated &&\n        !!d.running &&\n        age !== null &&\n        age <= 15;\n\n    const ffActiveJob =\n        ["printing", "pause", "pausing",\n         "canceling"].includes(d.status) ||\n        (\n            !!d.has_job &&\n            ["heating", "busy", "calibrate_doing",\n             "error"].includes(d.status)\n        );\n\n    const ffTerminalJob =\n        !!d.has_job &&\n        ["completed", "cancel"].includes(d.status);\n\n    const ffShowJob =\n        ffConnected &&\n        (ffActiveJob || ffTerminalJob);\n\n    el("ff-job-details").hidden = !ffShowJob;\n\n    const idleMessage = el("ff-idle-message");\n\n    idleMessage.hidden = ffShowJob;\n\n    if(!ffConnected) {\n\n        idleMessage.dataset.state = "offline";\n\n        idleMessage.textContent =\n            d.telemetry_state === "stale"\n                ? "Свежие данные не поступают"\n                : d.authenticated\n                ? "Аккаунт подключён. Ожидаем данные от принтера"\n                : d.running\n                ? "Подключаемся к Flashforge Cloud"\n                : "Принтер не подключён";\n\n    } else if(d.status === "ready") {\n\n        idleMessage.dataset.state = "ready";\n        idleMessage.textContent =\n            "Принтер готов к печати";\n\n    } else {\n\n        idleMessage.dataset.state = d.status || "";\n\n        idleMessage.textContent =\n            names[d.status] || d.status ||\n            "Состояние неизвестно";\n    }\n\n    el("ff-job-actions").hidden =\n        !ffConnected ||\n        !ffActiveJob ||\n        !d.has_job;\n\n\n    ff510Text(el("filename"), d.filename || "");\n\n    ff510Text(el("percent"), Number.isFinite(d.progress)\n            ? d.progress.toFixed(1) + "%"\n            : "— %");\n\n    el("progress").value =\n        Number.isFinite(d.progress)\n            ? d.progress : 0;\n\n    ff510Text(el("layers"), "Слой: " + (d.layer ?? "—")\n        + " / " + (d.layers ?? "—"));\n\n    ff510Text(el("duration"), "Прошло: " + duration(d.duration));\n\n    const remaining = d.has_job && Number.isFinite(d.estimated) &&\n        Number.isFinite(d.duration) && d.estimated > 0\n        ? Math.max(0, d.estimated - d.duration) : null;\n    ff510Text(el("estimate"), "Осталось: " + (remaining === null ? "—" : duration(remaining)));\n\n\n\n    ff510Text(el("speed"), ffConnected && ffActiveJob &&\n        Number.isFinite(d.speed)\n            ? d.speed + "%"\n            : "—");\n\n    renderCamera(d);\n\n    for(let i = 1; i <= 4; i++) {\n\n        const t = d.tools?.["T"+i] || {};\n\n\n\n\n        el("tool"+i).style.borderLeftColor =\n            /^#[0-9a-f]{6}$/i.test(t.color || "")\n                ? t.color : "#888";\n\n        el("tool"+i).classList.toggle(\n            "active",\n            d.status === "printing" &&\n            d.active_slot === i\n        );\n    }\n}\n\n\n\nlet latest = {};\n\nlet cameraWanted = false;\n\nlet cameraStartAt = 0;\nlet cameraRetryAt = 0;\n\nlet cameraFailures = 0;\nlet lastLiveAdjustment = 0;\n\n\nconst cameraRetryDelays = [\n    2000, 4000, 8000, 12000\n];\n\nlet currentVideoUrl = "";\n\nconst palette = ["#FFFFFF", "#FFF245", "#DEF578", "#21CC3D", "#167A4B", "#156682", "#24E4A0", "#7BD9F0", "#4CAAF8", "#2E54DD", "#48358C", "#A341F7", "#F435F6", "#D584DE", "#FA6173", "#F82D29", "#805003", "#F9903B", "#FCEBD7", "#D5C5A1", "#B17C38", "#8C8C89", "#BEBEBE", "#1B1B1B"];\nconst materials = ["PLA", "PETG", "PLA-CF", "PETG-CF", "ABS", "ASA", "SILK", "PET-CF", "PAHT-CF", "S-PAHT", "S-Multi", "PA-CF", "HIPS", "PVA", "TPU-90A", "TPU-95A", "TPU-64D", "BVOH", "ASA-CF", "ASA-GF", "ABS-GF", "PPA-CF", "PPS-CF"];\n\nconst verifiedMaterials = ["PLA", "PETG", "PLA-CF", "PETG-CF", "ABS", "ASA", "SILK", "PET-CF", "PAHT-CF", "S-PAHT", "S-Multi", "PA-CF", "HIPS", "PVA", "TPU-90A", "TPU-95A", "TPU-64D"];\nfunction renderMaterialEditor() {\n\n    const materialBox = el("material-options");\n    const colorBox = el("palette");\n\n    materialBox.replaceChildren();\n    colorBox.replaceChildren();\n\n    for(const material of materials) {\n\n        const b = document.createElement("button");\n\n        \n        b.textContent = material;\n        if(!verifiedMaterials.includes(material)) {\n            b.textContent += "*";\n            b.title = "Облачная команда ещё не проверена";\n        }\n        \n\n        b.classList.toggle(\n            "chosen",\n            material === el("editor-material").value\n        );\n\n        b.onclick = () => {\n            el("editor-material").value = material;\n            renderMaterialEditor();\n        };\n\n        materialBox.appendChild(b);\n    }\n\n    for(const color of palette) {\n\n        const b = document.createElement("button");\n\n        b.style.background = color;\n        \n        b.title = color;\n        if(color === "#D584DE") {\n            b.title += " — принтер возвращает белый";\n            b.disabled = true;\n            b.textContent = "!";\n            b.style.opacity = "0.6";\n        }\n        \n\n        b.classList.toggle(\n            "chosen",\n            color.toUpperCase() ===\n            el("editor-color").value.toUpperCase()\n        );\n\n        b.onclick = () => {\n            el("editor-color").value = color;\n            renderMaterialEditor();\n        };\n\n        colorBox.appendChild(b);\n    }\n\n    el("selected-color").textContent =\n        "Выбранный цвет: " +\n        el("editor-color").value;\n}\n\n\n\nfunction adjustLivePosition(player) {\n\n    if(!cameraWanted ||\n        player.paused ||\n        player.seeking ||\n        player.readyState < 3)\n        return;\n\n    if(!player.seekable.length)\n        return;\n\n    if(performance.now()-lastLiveAdjustment < 15000)\n        return;\n\n    try {\n\n        const index = player.seekable.length-1;\n\n        const begin = player.seekable.start(index);\n        \n        const seekEnd = player.seekable.end(index);\n\n        if(!player.buffered.length)\n            return;\n\n        const position = player.currentTime;\n\n        if(!Number.isFinite(position))\n            return;\n\n        let bufferedEnd = position;\n\n        for(let i=0; i<player.buffered.length; i++) {\n\n            if(\n                player.buffered.start(i) <= position + 0.1 &&\n                player.buffered.end(i) >= position\n            ) {\n\n                bufferedEnd = player.buffered.end(i);\n                break;\n            }\n        }\n\n        const end = Number.isFinite(seekEnd)\n            ? Math.min(seekEnd, bufferedEnd)\n            : bufferedEnd;\n\n        if(!Number.isFinite(end) ||\n            !Number.isFinite(begin) ||\n            end-position > 3600 ||\n            end <= position)\n            return;\n\n\n        const lag = end-player.currentTime;\n\n        if(lag > 12 && end-begin > 8) {\n\n            const target = Math.max(begin, end-6);\n\n            if(target-player.currentTime < 3)\n                return;\n\n            traceLog(\n                "[VIDEO] Live edge lag=" +\n                lag.toFixed(2) +\n                "s; seeking to 6s behind edge"\n            );\n\n            lastLiveAdjustment = performance.now();\n\n            player.currentTime = target;\n        }\n\n    } catch(e) {\n\n        traceLog(\n            "[VIDEO] Live edge adjustment failed"\n        );\n    }\n}\n\nsetInterval(() => {\n\n    const player =\n        el("camera").querySelector("video");\n\n    if(player)\n        adjustLivePosition(player);\n\n}, 5000);\n\nfunction renderCamera(d) {\n\n    const raw = d.camera_url || "";\n    const box = el("camera");\n\n    if(!cameraWanted || !d.authenticated) {\n\n        const old = box.querySelector("video");\n\n        if(old) {\n            old.pause();\n            old.removeAttribute("src");\n            old.load();\n        }\n\n        currentVideoUrl = "";\n\n        ff510Text(box, d.camera\n            ? "Камера доступна. Запустите поток."\n            : "Видеопоток недоступен");\n\n        return;\n    }\n\n\n    // An empty telemetry field is not a\n    // request to terminate the video session.\n\n    if(!raw && box.querySelector("video")) {\n\n        if(!box.dataset.emptyIgnored) {\n            traceLog(\n                "[VIDEO] Empty telemetry URL ignored; " +\n                "existing player retained"\n            );\n        }\n\n        box.dataset.emptyIgnored = "1";\n\n        return;\n    }\n\n    delete box.dataset.emptyIgnored;\n\n\n    if(cameraStartAt) {\n\n        if(performance.now() < cameraStartAt ||\n            d.action_busy) {\n\n            if(!box.querySelector("video")) {\n\n                ff510Text(box, "Подготовка видеопотока...");\n            }\n\n            return;\n        }\n\n        cameraStartAt = 0;\n\n        traceLog(\n            "[VIDEO] Initialization delay completed"\n        );\n    }\n\n    if(cameraRetryAt) {\n\n        if(performance.now() < cameraRetryAt)\n            return;\n\n        cameraRetryAt = 0;\n        currentVideoUrl = "";\n\n        traceLog(\n            "[VIDEO] Automatic player retry " +\n            cameraFailures\n        );\n    }\n\n    let url;\n\n    try {\n        url = new URL(raw);\n    } catch(e) {\n\n        currentVideoUrl = "";\n\n        ff510Text(box, "Ожидание адреса видеопотока");\n\n        return;\n    }\n\n    if(!["https:", "http:"].includes(url.protocol)) {\n\n        ff510Text(box, "Неподдерживаемый протокол видеопотока");\n\n        return;\n    }\n\n    if(raw === currentVideoUrl) return;\n\n    currentVideoUrl = raw;\n\n    const old = box.querySelector("video");\n\n    if(old) {\n        old.pause();\n        old.removeAttribute("src");\n        old.load();\n    }\n\n    box.replaceChildren();\n\n    const player = document.createElement("video");\n\n    player.controls = true;\n    player.autoplay = true;\n    player.muted = true;\n    player.playsInline = true;\n\n    const message = document.createElement("div");\n    message.className = "camera-message";\n\n    const protocol =\n        url.protocol.replace(":", "").toUpperCase();\n\n    const format = url.pathname\n        .toLowerCase().endsWith(".m3u8")\n            ? "HLS" : "Формат неизвестен";\n\n    const prefix = protocol + " · " + format;\n\n    message.textContent =\n        prefix + " · Подключение к видеопотоку";\n\n\n    function showResolution() {\n\n        if(player.videoWidth > 0 &&\n            player.videoHeight > 0) {\n\n            message.textContent =\n                prefix + " · " +\n                player.videoWidth + "×" +\n                player.videoHeight;\n\n        } else {\n\n            message.textContent =\n                prefix + " · Ожидание первого кадра";\n        }\n    }\n\n    player.addEventListener(\n        "loadedmetadata", showResolution\n    );\n\n    player.addEventListener(\n        "resize", showResolution\n    );\n\n\n    player.addEventListener("playing", () => {\n\n        if(box.querySelector("video") !== player)\n            return;\n\n        cameraRetryAt = 0;\n        cameraStartAt = 0;\n\n        message.textContent = "";\n    });\n\n    player.addEventListener("waiting", () => {\n        message.textContent =\n            prefix + " · Буферизация";\n    });\n\n\n    player.addEventListener("stalled", () => {\n\n        let ahead = 0;\n\n        try {\n\n            if(player.buffered.length) {\n\n                ahead = player.buffered.end(\n                    player.buffered.length-1\n                ) - player.currentTime;\n            }\n\n        } catch(e) {}\n\n        if(ahead > 2 && player.readyState >= 3) {\n\n            message.textContent = "";\n\n        } else {\n\n            message.textContent =\n                prefix + " · Ожидание данных";\n        }\n    });\n\n    player.addEventListener("error", () => {\n\n\n        const code = player.error?.code || 0;\n\n        if(!cameraWanted ||\n            box.querySelector("video") !== player)\n            return;\n\n        if(cameraRetryAt) return;\n\n        if(cameraFailures <\n            cameraRetryDelays.length) {\n\n            const delay =\n                cameraRetryDelays[cameraFailures];\n\n            cameraFailures++;\n\n            cameraRetryAt =\n                performance.now() + delay;\n\n            message.textContent =\n                "Переподключение через " +\n                (delay / 1000) + " сек. (" +\n                cameraFailures + "/4)";\n\n            traceLog(\n                "[VIDEO] Error " + code +\n                "; retry scheduled in " +\n                delay + " ms"\n            );\n\n            return;\n        }\n\n        traceLog(\n            "[ERROR] Camera retry limit reached"\n        );\n\n\n        const errors = {\n            1: "Воспроизведение остановлено",\n            2: "Сетевая ошибка",\n            3: "Ошибка декодирования",\n            4: "Формат или источник не поддерживается"\n        };\n\n        message.textContent =\n            prefix + " · Ошибка " + code + ": " +\n            (errors[code] || "Неизвестная ошибка");\n    });\n\n    box.append(player, message);\n\n\n    player.addEventListener("playing", () => {\n        adjustLivePosition(player);\n    });\n\n    player.src = raw;\n\n\n    player.play().catch(() => {\n\n        if(!player.error && player.paused) {\n\n            message.textContent =\n                prefix + " · Нажмите Play на плеере";\n        }\n    });\n}\n\nlet editingSlot = 0;\nlet lastResult = 0;\n\nfunction command(cmd, args={}) {\n    window.orca.postMessage({\n        type: "action",\n        request: {cmd, ...args}\n    });\n}\n\nfunction updateControls(d) {\n    latest = d;\n\n    const age = d.updated\n        ? Date.now()/1000-d.updated\n        : Infinity;\n\n    const connected =\n        !!d.authenticated &&\n        !!d.running &&\n        age >= 0 && age <= 15;\n\n    const available =\n        connected && !d.action_busy;\n\n    const control = available && !!d.mqtt;\n\n    const idle =\n        d.status === "ready" &&\n        d.material_action === 0;\n\n    document.querySelectorAll("[data-tool]")\n        .forEach(b => {\n            b.disabled = !(control && idle);\n        });\n\n    document.querySelectorAll("[data-cmd]")\n        .forEach(b => {\n\n            const cmd = b.dataset.cmd;\n            const action = b.dataset.action;\n\n            let enabled = false;\n\n            if(["files","timelapses","refresh"]\n                    .includes(cmd)) {\n                enabled = available;\n            }\n\n            if(["light","camera"].includes(cmd)) {\n                enabled = control;\n            }\n\n            if(cmd === "job" && d.has_job) {\n                enabled = control && (\n                    (action === "pause" &&\n                        d.status === "printing") ||\n                    (action === "continue" &&\n                        d.status === "pause") ||\n                    (action === "cancel" &&\n                        ["printing","pause","heating"]\n                            .includes(d.status))\n                );\n            }\n\n            b.disabled = !enabled;\n        });\n\n    el("editor-save").disabled =\n        !(control && idle);\n\n\n    if(d.action_busy) {\n        el("action-result").textContent =\n            "Выполняется запрос...";\n    }\n\n    const r = d.action_result;\n\n    if(r && r.kind !== "temperature" && r.id !== lastResult) {\n\n        \n        lastResult = r.id;\n\n        if(r.kind === "repeat_history") {\n            ff515RepeatPending = false;\n            el("list-status").textContent = r.message || (r.rc === 0 ? "Принято" : "Ошибка");\n        } else if(r.kind === "download") {\n            el("list-status").textContent =\n                r.rc === 0\n                    ? "Сохранено в Загрузки/Flashforge"\n                    : "Ошибка скачивания";\n        } else if(r.rc !== 0) {\n            el("list-status").textContent =\n                r.message || "Ошибка: " + r.rc;\n        } else {\n            el("list-status").textContent = "";\n        }\n    \n\n        el("action-result").textContent =\n            (r.path\n            ? "Сохранено: " + r.path\n            : r.message) ||\n            (r.rc === 0\n                ? "Данные получены"\n                : "Ошибка: " + r.rc);\n\n        if(r.rc === 0 &&\n            ["files","timelapses","history"].includes(r.kind)) {\n\n            el("list-title").textContent =\n                r.kind === "files" ? "Файлы принтера" :\n                r.kind === "history" ? "Локальная история отправок" : "Таймлапсы";\n\n            el("list-content").replaceChildren();\n\n            for(const item of r.items || []) {\n\n                \n                const row = document.createElement("div");\n                row.className = "file-row";\n\n                const preview = document.createElement("div");\n                preview.className = "file-preview";\n\n                preview.textContent =\n                    r.kind === "timelapses" ? "▶" : "3D";\n\n                if(r.kind === "timelapses" &&\n                    item.thumbnail &&\n                    /^https:\\/\\//i.test(item.thumbnail)) {\n\n                    const img = document.createElement("img");\n\n                    img.src = item.thumbnail;\n                    img.referrerPolicy = "no-referrer";\n                    img.onerror = () => {\n                        preview.textContent = "▶";\n                    };\n\n                    preview.replaceChildren(img);\n                }\n\n                const info = document.createElement("div");\n                info.className = "file-info";\n\n                const name = document.createElement("div");\n                name.className = "file-name";\n                name.textContent = item.name || "Без названия";\n\n                const meta = document.createElement("div");\n                meta.className = "file-meta";\n\n                const details = [];\n\n                if(Number.isFinite(item.weight)) {\n                    details.push(item.weight.toFixed(2) + " г");\n                }\n\n                if(Number.isFinite(item.time)) {\n                    details.push(duration(item.time));\n                }\n\n                if(r.kind === "history") {\n                    const when = item.created ? new Date(item.created).toLocaleString() : "—";\n                    details.push(when, item.acknowledged ? "Принято принтером" : "Не подтверждено");\n                    details.push("Архив: " + (item.files || []).length + "/" + item.expected);\n                    details.push((item.mapping || []).map(x => "T"+x.slot+" "+x.material+" "+x.target).join(" · "));\n                }\n                meta.textContent = details.join(" · ");\n\n                info.append(name, meta);\n\n                const actions = document.createElement("div");\n                actions.className = "file-actions";\n\n                if(r.kind === "timelapses" &&\n                    item.id && item.available) {\n\n                    for(const open of [false,true]) {\n\n                        const btn = document.createElement("button");\n\n                        btn.textContent = open\n                            ? "Скачать и открыть"\n                            : "Скачать";\n\n                        btn.onclick = () => {\n\n                            if(latest.action_busy) return;\n\n                            el("list-status").textContent =\n                                "Скачивание: " + item.name;\n\n                            command("download_video", {\n                                id: item.id,\n                                open: open\n                            });\n                        };\n\n                        actions.appendChild(btn);\n                    }\n\n                } else if(r.kind === "history") {\n                    const btn = document.createElement("button");\n                    btn.textContent = "Повторить";\n                    btn.dataset.ff515Repeat = item.can_repeat ? "yes" : "no";\n                    btn.disabled = !(item.can_repeat && ff515RepeatAvailable(latest));\n                    btn.title = item.can_repeat ? "Повторно отправить сохранённый 3MF" : "Нет подтверждённого полного архива";\n                    btn.onclick = () => {\n                        if(btn.disabled || !ff515RepeatAvailable(latest)) return;\n                        const mats = (item.mapping || []).map(x => "T"+x.slot+" "+x.material+" "+x.target).join("\\n");\n                        if(!confirm("Повторно отправить «"+item.name+"»?\\n\\n"+mats+"\\n\\nПодтвердите, что стол очищен, а материалы совпадают. Задание начнёт печататься сразу.")) return;\n                        btn.disabled = true;\n                        ff515RepeatPending = true;\n                        el("list-status").textContent = "Проверка и отправка сохранённого задания…";\n                        command("repeat_history", {id:item.id});\n                    };\n                    actions.appendChild(btn);\n                    const zip = document.createElement("button");\n                    zip.textContent = "ZIP";\n                    zip.title = "Экспорт выбранного задания";\n                    zip.onclick = () => ff517Export(item.id);\n                    actions.appendChild(zip);\n                } else if(r.kind === "files") {\n\n                    const btn = document.createElement("button");\n\n                    btn.textContent = "▶ Печатать";\n                    btn.disabled = true;\n\n                    btn.title =\n                        "Повторная печать ещё не подключена";\n\n                    actions.appendChild(btn);\n                }\n\n                row.append(preview, info, actions);\n                el("list-content").appendChild(row);\n\n\n            }\n\n            if(!(r.items || []).length) {\n                el("list-content").textContent =\n                    "Список пуст";\n            }\n\n            el("list-panel").hidden = false;\n        }\n    }\n}\n\ndocument.addEventListener("click", event => {\n\n    const b = event.target.closest("button");\n\n    if(!b || b.disabled) return;\n\n    if(b.dataset.tool) {\n\n        editingSlot = Number(b.dataset.tool);\n\n        const t =\n            latest.tools?.["T"+editingSlot] || {};\n\n        el("editor-title").textContent =\n            "Настройки головы T"+editingSlot;\n\n        el("editor-material").value =\n            ["PLA", "PETG", "PLA-CF", "PETG-CF", "ABS", "ASA", "SILK", "PET-CF", "PAHT-CF", "S-PAHT", "S-Multi", "PA-CF", "HIPS", "PVA", "TPU-90A", "TPU-95A", "TPU-64D", "BVOH", "ASA-CF", "ASA-GF", "ABS-GF", "PPA-CF", "PPS-CF"].includes(t.material)\n                ? t.material : "";\n\n        el("editor-color").value =\n            /^#[0-9a-f]{6}$/i.test(t.color || "")\n                ? t.color : "#ffffff";\n\n        \n        const editor = el("material-editor");\n\n        editor.hidden = false;\n\n        const anchor = b.closest(".card")\n            .getBoundingClientRect();\n\n        editor.style.left = Math.max(\n            12, Math.min(\n                anchor.left,\n                innerWidth-editor.offsetWidth-12\n            )\n        ) + "px";\n\n        editor.style.top = Math.max(\n            12, Math.min(\n                anchor.top,\n                innerHeight-editor.offsetHeight-12\n            )\n        ) + "px";\n\n        renderMaterialEditor();\n\n\n        return;\n    }\n\n    if(!b.dataset.cmd) return;\n\n    let action = b.dataset.action;\n\n    if(b.dataset.cmd === "light") {\n        action = latest.light === "open"\n            ? "close" : "open";\n    }\n\n    if(b.dataset.cmd === "job" &&\n        action === "cancel" &&\n        !confirm("Отменить текущее задание?")) {\n        return;\n    }\n\n    \n    if(b.dataset.cmd === "camera") {\n        \n        \n        cameraWanted = action === "open";\n\n        cameraFailures = 0;\n        cameraRetryAt = 0;\n\n        cameraStartAt = cameraWanted\n            ? performance.now() + 3000\n            : 0;\n\n        traceLog(\n            cameraWanted\n                ? "[VIDEO] Waiting for stream initialization"\n                : "[VIDEO] Automatic retry cancelled"\n        );\n\n\n        // Retry the same URL on explicit request.\n        currentVideoUrl = "";\n    \n    }\n\n    command(b.dataset.cmd,\n        action ? {action} : {});\n\n});\n\nel("editor-save").onclick = () => {\n\n    const material = el("editor-material").value;\n\n    \n        if(!editingSlot || !material) return;\n\n        const selected = el("editor-color")\n            .value.toUpperCase();\n\n        if(!palette.includes(selected) ||\n            selected === "#D584DE") {\n\n            el("action-result").textContent =\n                "Выберите подтверждённый цвет Flashforge";\n\n            return;\n        }\n        \n\n    command("material", {\n        slot: editingSlot,\n        material: material,\n        color: el("editor-color").value\n    });\n};\n\nel("editor-close").onclick = () => {\n    el("material-editor").hidden = true;\n};\n\nel("list-close").onclick = () => {\n    el("list-panel").hidden = true;\n};\n\n\n\nlet traceLines = [];\nconst diagnosticSeen = {native:0, python:0};\n\nfunction diagnosticText() {\n\n    const filter =\n        el("diag-filter")?.value || "all";\n\n    const patterns = {\n\n        cloud: /\\[(AUTH|HTTPS)\\]/i,\n\n        mqtt: /\\[(MQTT|TELEMETRY)\\]|STATE source=/i,\n\n        commands: /\\[CMD\\]|ACTION_RESULT|USER /i,\n\n        agent: /\\[AGENT\\]/i,\n\n        video: /\\[VIDEO\\]|VIDEO |PLAYER#|camera|URL#/i,\n\n        errors: /\\[ERROR\\]|exception|failed|result=-[0-9]+|error=[1-9]/i\n    };\n\n    return traceLines.filter(\n        line => filter === "all" ||\n            patterns[filter]?.test(line)\n    ).join("\\n");\n}\n\nfunction ingestDiagnostics(d) {\n\n    if(!traceEnabled) return;\n\n    for(const entry of d.diagnostics || []) {\n\n        const source = entry.origin;\n\n        if(!(source in diagnosticSeen))\n            continue;\n\n        if(entry.id <= diagnosticSeen[source])\n            continue;\n\n        diagnosticSeen[source] = entry.id;\n\n        const stamp = new Date(\n            entry.timestamp * 1000\n        ).toLocaleTimeString();\n\n        traceLog(\n            stamp + " [" + entry.category + "] " +\n            entry.message\n        );\n    }\n}\n\nlet traceEnabled = true;\n\nlet traceStart = performance.now();\n\nlet tracePrevious = "";\nlet traceResult = null;\n\nconst traceUrls = new Map();\nconst tracePlayers = new WeakMap();\n\nlet tracePlayerCounter = 0;\n\nfunction traceLog(message) {\n\n    if(!traceEnabled) return;\n\n    const sec = (\n        (performance.now()-traceStart)/1000\n    ).toFixed(2);\n\n    traceLines.push(\n        "[" + sec + "s] " + message\n    );\n\n    if(traceLines.length > 2000) {\n        traceLines.shift();\n    }\n\n    const output = el("trace-output");\n\n    if(!el("camera-trace").hidden &&\n        document.activeElement !== output) {\n        output.value = diagnosticText();\n        output.scrollTop = output.scrollHeight;\n    }\n}\n\nfunction traceUrl(raw) {\n\n    if(!raw) return "EMPTY";\n\n    if(!traceUrls.has(raw)) {\n\n        traceUrls.set(\n            raw,\n            traceUrls.size + 1\n        );\n    }\n\n    const id = "URL#" + traceUrls.get(raw);\n\n    try {\n\n        const u = new URL(raw);\n\n        return id + " " +\n            u.protocol.replace(":","") +\n            " " +\n            (u.pathname.toLowerCase().endsWith(".m3u8")\n                ? "HLS" : "OTHER");\n\n    } catch(e) {\n\n        return id + " INVALID";\n    }\n}\n\nfunction tracePlayer(v) {\n\n    if(!tracePlayers.has(v)) {\n\n        tracePlayers.set(\n            v, ++tracePlayerCounter\n        );\n    }\n\n    return "PLAYER#" + tracePlayers.get(v);\n}\n\nfunction traceState(d) {\n\n    const state = [\n        "source=" + (d.source || "none"),\n        "mqtt=" + !!d.mqtt,\n        "auth=" + !!d.authenticated,\n        "camera=" + !!d.camera,\n        "wanted=" + cameraWanted,\n        traceUrl(d.camera_url || "")\n    ].join(" ");\n\n    if(state !== tracePrevious) {\n\n        tracePrevious = state;\n\n        traceLog("STATE " + state);\n    }\n\n    if(d.action_result &&\n        d.action_result.id !== traceResult) {\n\n        traceResult = d.action_result.id;\n\n        traceLog(\n            "ACTION_RESULT rc=" +\n            d.action_result.rc\n        );\n    }\n}\n\nfunction traceVideo(v) {\n\n    let buffered = "-";\n\n    try {\n\n        if(v.buffered.length) {\n\n            buffered = (\n                v.buffered.end(\n                    v.buffered.length-1\n                ) - v.currentTime\n            ).toFixed(2);\n        }\n\n    } catch(e) {}\n\n    let frames = "-";\n    let dropped = "-";\n\n    if(v.getVideoPlaybackQuality) {\n\n        const quality =\n            v.getVideoPlaybackQuality();\n\n        frames = quality.totalVideoFrames;\n        dropped = quality.droppedVideoFrames;\n    }\n\n    return [\n        tracePlayer(v),\n        "time=" + v.currentTime.toFixed(2),\n        "buffer=" + buffered,\n        "ready=" + v.readyState,\n        "network=" + v.networkState,\n        "paused=" + v.paused,\n        "size=" + v.videoWidth + "x" + v.videoHeight,\n        "frames=" + frames,\n        "dropped=" + dropped\n    ].join(" ");\n}\n\nfor(const event of [\n    "loadstart",\n    "loadedmetadata",\n    "loadeddata",\n    "canplay",\n    "playing",\n    "waiting",\n    "stalled",\n    "pause",\n    "ended",\n    "emptied",\n    "abort",\n    "error",\n    "resize"\n]) {\n\n    document.addEventListener(\n        event,\n        e => {\n\n            const v = e.target;\n\n            if(!(v instanceof HTMLVideoElement))\n                return;\n\n            traceLog(\n                "VIDEO " + event + " " +\n                traceVideo(v) +\n                " error=" + (v.error?.code || 0)\n            );\n        },\n        true\n    );\n}\n\ndocument.addEventListener(\n    "click",\n    e => {\n\n        const b = e.target.closest("button");\n\n        if(b?.dataset.cmd === "camera") {\n\n            traceLog(\n                "USER camera " +\n                b.dataset.action\n            );\n        }\n    },\n    true\n);\n\nlet lastPlayer = null;\n\nconst traceObserver = new MutationObserver(() => {\n\n    const player =\n        el("camera").querySelector("video");\n\n    if(player !== lastPlayer) {\n\n        if(lastPlayer) {\n\n            traceLog(\n                "REMOVED " +\n                tracePlayer(lastPlayer)\n            );\n        }\n\n        if(player) {\n\n            traceLog(\n                "CREATED " +\n                tracePlayer(player)\n            );\n        }\n\n        lastPlayer = player;\n    }\n});\n\ntraceObserver.observe(\n    el("camera"),\n    {childList:true, subtree:true}\n);\n\nsetInterval(() => {\n\n    const v =\n        el("camera").querySelector("video");\n\n    if(v && cameraWanted) {\n\n        traceLog(\n            "SAMPLE " +\n            traceVideo(v)\n        );\n\n    } else if(cameraWanted) {\n\n        traceLog(\n            "SAMPLE no video element " +\n            traceUrl(latest.camera_url || "")\n        );\n    }\n\n}, 2000);\n\nel("trace-toggle").onclick = () => {\n\n    el("camera-trace").hidden =\n        !el("camera-trace").hidden;\n\n    el("trace-output").value =\n        diagnosticText();\n};\n\nel("trace-close").onclick = () => {\n\n    el("camera-trace").hidden = true;\n};\n\nel("trace-clear").onclick = () => {\n\n    traceLines = [];\n    tracePrevious = "";\n    traceResult = null;\n    traceStart = performance.now();\n    traceEnabled = true;\n\n    el("trace-freeze").textContent =\n        "Остановить запись";\n\n    traceLog("NEW CAPTURE");\n    traceState(latest);\n};\n\nel("trace-freeze").onclick = () => {\n\n    if(traceEnabled) {\n\n        traceLog("CAPTURE STOPPED");\n\n        traceEnabled = false;\n\n        el("trace-freeze").textContent =\n            "Продолжить запись";\n\n        el("trace-output").value =\n            diagnosticText();\n\n    } else {\n\n        traceEnabled = true;\n\n        el("trace-freeze").textContent =\n            "Остановить запись";\n\n        traceLog("CAPTURE RESUMED");\n    }\n};\n\n\nel("diag-filter").onchange = () => {\n\n    el("trace-output").value =\n        diagnosticText();\n};\n\nel("diag-select").onclick = () => {\n\n    const output = el("trace-output");\n\n    output.value = diagnosticText();\n    output.focus();\n    output.select();\n};\n\ndocument.addEventListener(\n    "click",\n    e => {\n\n        const button = e.target.closest("button");\n\n        if(!button || button.disabled)\n            return;\n\n        if(button.dataset.cmd &&\n            button.dataset.cmd !== "camera") {\n\n            traceLog(\n                "[CMD] UI " + button.dataset.cmd +\n                " " + (button.dataset.action || "")\n            );\n        }\n\n        if(button.dataset.tool) {\n\n            traceLog(\n                "[CMD] Open settings T" +\n                button.dataset.tool\n            );\n        }\n    },\n    true\n);\n\ntraceLog("PLUGIN DIAGNOSTICS v0.5.20");\n\n\n\n// Independent material synchronization control.\n\nconst ffOriginalUpdateControls = updateControls;\n\nupdateControls = function(d) {\n\n    ffOriginalUpdateControls(d);\n\n    const button = document.querySelector(\n        \'[data-cmd="sync_materials"]\'\n    );\n\n    if(!button) return;\n\n    const age =\n        Date.now()/1000 - Number(d.updated || 0);\n\n    const available =\n        !!d.authenticated &&\n        d.running !== false &&\n        age >= 0 &&\n        age <= 15;\n\n    button.disabled = !available;\n\n    button.title = available\n        ? "Синхронизировать четыре головы с Orca"\n        : "Нет актуальных данных принтера";\n};\n\ndocument.addEventListener("click", e => {\n\n    const button = e.target.closest(\n        \'[data-cmd="sync_materials"]\'\n    );\n\n    if(!button || button.disabled)\n        return;\n\n    e.preventDefault();\n    e.stopImmediatePropagation();\n\n    traceLog("[AGENT] Manual filament sync requested");\n\n    \n    if(ffSyncPending) return;\n\n    ffSyncPending = ++ffSyncSequence;\n    ffSyncStarted = performance.now();\n\n    button.dataset.syncState = "working";\n    button.disabled = true;\n\n    command("sync_materials", {\n        sync_id: ffSyncPending\n    });\n\n\n}, true);\n\n\n\n\nlet ffSyncSequence = 0;\nlet ffSyncPending = 0;\nlet ffSyncStarted = 0;\nlet ffSyncTimer = null;\n\nconst ffFixedUpdate = updateControls;\n\nupdateControls = function(d) {\n\n    ffFixedUpdate(d);\n\n    const button = document.querySelector(\n        \'[data-cmd="sync_materials"]\'\n    );\n\n    if(!button || !ffSyncPending)\n        return;\n\n    button.disabled = true;\n\n    const feedback = d.sync_feedback;\n\n    if(feedback && feedback.id === ffSyncPending) {\n\n        ffSyncPending = 0;\n\n        button.dataset.syncState =\n            feedback.ok ? "success" : "error";\n\n        button.textContent = feedback.ok\n            ? "Данные переданы"\n            : "Не удалось";\n\n        clearTimeout(ffSyncTimer);\n\n        ffSyncTimer = setTimeout(() => {\n\n            if(ffSyncPending) return;\n\n            delete button.dataset.syncState;\n\n            button.textContent =\n                "Получить материалы";\n\n        }, 1600);\n\n    } else if(\n        performance.now()-ffSyncStarted > 15000\n    ) {\n\n        ffSyncPending = 0;\n\n        delete button.dataset.syncState;\n\n        button.textContent =\n            "Получить материалы";\n\n        traceLog("[ERROR] Sync response timeout");\n    }\n};\n\n\n\n\nfunction ff050ConnectionIndicator(d) {\n\n    let indicator = el("ff050-connection-dot");\n\n    if(!indicator) {\n\n        const headings = Array.from(\n            document.querySelectorAll("h1, h2, h3")\n        );\n\n        const heading = headings.find(\n            h => h.textContent.includes(\n                "Flashforge Creator 5 Pro"\n            )\n        );\n\n        if(!heading) return;\n\n        indicator = document.createElement("span");\n        indicator.id = "ff050-connection-dot";\n        heading.prepend(indicator);\n    }\n\n    const age =\n        Date.now()/1000 - Number(d.updated || 0);\n\n    const online =\n        !!d.authenticated &&\n        !!d.mqtt &&\n        age >= 0 &&\n        age <= 15;\n\n    let state;\n\n    if(online) {\n\n        state = "online";\n        indicator.title = "Принтер подключён";\n\n    } else if(\n        d.running &&\n        !d.worker_error &&\n        (!d.authenticated || !d.mqtt) &&\n        d.service_start_age < 30\n    ) {\n\n        state = "pending";\n        indicator.title = "Подключение";\n\n    } else {\n\n        state = "offline";\n        indicator.title = "Нет актуальной связи";\n    }\n\n    indicator.dataset.state = state;\n    indicator.setAttribute(\n        "aria-label",\n        indicator.title\n    );\n}\n\n\nwindow.orca.onMessage(d => {\n    ff518AccountState(d);\n    ff050ConnectionIndicator(d);\n    ingestDiagnostics(d);\n    traceState(d);\n    render(d);\n    updateControls(d);\n    ff515RenderSettings(d);\n});\n\n\nlet ff515PollTimer = null;\nlet ff515UiMs = 500;\nfunction ff515SetUiMs(ms) {\n    if (![250,500,1000].includes(ms)) return;\n    if(ff515PollTimer !== null && ms === ff515UiMs) return;\n    clearInterval(ff515PollTimer);\n    ff515UiMs = ms;\n    ff515PollTimer = setInterval(() => send("state"), ms);\n}\n\n\n// ===== LAN CAMERA v0.5.4g =====\n\nlet ffCameraMode = "off";\nlet ffCameraDeadline = 0;\nlet ffLocalImage = null;\nlet ffLocalUrl = "";\nlet ffCloudRequested = false;\n\nconst ffOriginalCameraRender047 = renderCamera;\nconst ffOriginalCommand047 = command;\n\nfunction ffValidLocalIp(raw) {\n\n    const value = String(raw || "").trim();\n\n    const m = value.match(\n        /^(\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3})(?::\\d{1,5})?$/\n    );\n\n    if(!m) return "";\n\n    const p = m[1].split(".").map(Number);\n\n    if(p.some(n => n < 0 || n > 255))\n        return "";\n\n    const privateAddress =\n        p[0] === 10 ||\n        (p[0] === 172 &&\n         p[1] >= 16 && p[1] <= 31) ||\n        (p[0] === 192 && p[1] === 168);\n\n    return privateAddress ? p.join(".") : "";\n}\n\nfunction ffRemoveLocalCamera() {\n\n    if(ffLocalImage) {\n\n        ffLocalImage.onload = null;\n        ffLocalImage.onerror = null;\n\n        ffLocalImage.removeAttribute("src");\n        ffLocalImage.remove();\n\n        ffLocalImage = null;\n    }\n\n    ffLocalUrl = "";\n}\n\nfunction ffClearCameraBox() {\n\n    ffRemoveLocalCamera();\n\n    const box = el("camera");\n\n    const player = box.querySelector("video");\n\n    if(player) {\n\n        player.pause();\n        player.removeAttribute("src");\n        player.load();\n    }\n\n    box.replaceChildren();\n\n    currentVideoUrl = "";\n}\n\nfunction ffCloudFallback(reason) {\n\n    if(!cameraWanted)\n        return;\n\n    ffRemoveLocalCamera();\n\n    ffCameraMode = "fallback";\n\n    el("camera").textContent =\n        "Локальная камера недоступна. " +\n        "Подключение через облако...";\n\n    traceLog(\n        "[VIDEO] LAN fallback: " + reason\n    );\n}\n\nfunction ffStartLocalCamera(ip) {\n\n    const url =\n        "http://" + ip +\n        ":8080/?action=stream";\n\n    if(ffLocalImage && ffLocalUrl === url)\n        return;\n\n    ffClearCameraBox();\n\n    const box = el("camera");\n\n    const image = document.createElement("img");\n\n    const label = document.createElement("div");\n\n    label.className = "camera-message";\n\n    label.textContent =\n        "Подключение к локальной камере...";\n\n    image.style.width = "100%";\n    image.style.height = "100%";\n    image.style.objectFit = "contain";\n    image.alt = "Камера Creator 5 Pro";\n\n    ffLocalImage = image;\n    ffLocalUrl = url;\n\n    ffCameraMode = "local_pending";\n\n    ffCameraDeadline =\n        performance.now() + 7000;\n\n    function connected() {\n\n        if(ffLocalImage !== image ||\n           !cameraWanted ||\n           ffCameraMode !== "local_pending")\n            return;\n\n        if(!image.naturalWidth)\n            return;\n\n        ffCameraMode = "local";\n\n        label.textContent =\n            "LAN · MJPEG · " +\n            image.naturalWidth + "×" +\n            image.naturalHeight;\n\n        traceLog(\n            "[VIDEO] Local MJPEG connected; " +\n            image.naturalWidth + "x" +\n            image.naturalHeight\n        );\n    }\n\n    image.onload = connected;\n\n    image.onerror = () => {\n\n        if(ffLocalImage === image &&\n           cameraWanted) {\n\n            ffCloudFallback(\n                "MJPEG image connection failed"\n            );\n        }\n    };\n\n    box.append(image, label);\n\n    image.src = url;\n\n    traceLog("[VIDEO] Trying local MJPEG");\n}\n\ncommand = function(cmd, args={}) {\n\n    if(cmd !== "camera")\n        return ffOriginalCommand047(cmd, args);\n\n    if(args.action === "open") {\n\n        if(ffCloudRequested &&\n           ffCameraMode === "cloud")\n            return;\n\n        ffClearCameraBox();\n\n        ffCameraMode = "discover";\n        ffCloudRequested = false;\n\n        ffCameraDeadline =\n            performance.now() + 3000;\n\n        el("camera").textContent =\n            "Получение локального адреса...";\n\n        traceLog(\n            "[VIDEO] Automatic LAN priority"\n        );\n\n        return;\n    }\n\n    if(args.action === "close") {\n\n        const closeCloud = ffCloudRequested;\n\n        ffCloudRequested = false;\n        ffCameraMode = "off";\n\n        ffClearCameraBox();\n\n        if(closeCloud)\n            return ffOriginalCommand047(cmd, args);\n\n        traceLog("[VIDEO] Local camera stopped");\n\n        return;\n    }\n\n    return ffOriginalCommand047(cmd, args);\n};\n\nrenderCamera = function(d) {\n\n    if(!cameraWanted) {\n\n        ffRemoveLocalCamera();\n\n        ffCameraMode = "off";\n\n        return ffOriginalCameraRender047(d);\n    }\n\n    if(ffCameraMode === "discover") {\n\n        const ip = ffValidLocalIp(d.lan_ip);\n\n        if(ip && d.authenticated) {\n\n            ffStartLocalCamera(ip);\n            return;\n        }\n\n        if(performance.now() > ffCameraDeadline) {\n\n            ffCloudFallback(\n                "Device LAN address unavailable"\n            );\n        }\n\n        return;\n    }\n\n    if(ffCameraMode === "local_pending") {\n\n        if(ffLocalImage &&\n           ffLocalImage.naturalWidth > 0) {\n\n            ffCameraMode = "local";\n\n            const label = el("camera")\n                .querySelector(".camera-message");\n\n            if(label) {\n\n                label.textContent =\n                    "LAN · MJPEG · " +\n                    ffLocalImage.naturalWidth +\n                    "×" +\n                    ffLocalImage.naturalHeight;\n            }\n\n            traceLog(\n                "[VIDEO] Local MJPEG frames received"\n            );\n\n            return;\n        }\n\n        if(performance.now() > ffCameraDeadline) {\n\n            ffCloudFallback(\n                "Local connection timeout"\n            );\n        }\n\n        return;\n    }\n\n    if(ffCameraMode === "local") {\n\n        const ip = ffValidLocalIp(d.lan_ip);\n\n        if(ip) {\n\n            const url =\n                "http://" + ip +\n                ":8080/?action=stream";\n\n            if(url !== ffLocalUrl) {\n\n                traceLog(\n                    "[VIDEO] Device IP changed"\n                );\n\n                ffStartLocalCamera(ip);\n            }\n        }\n\n        return;\n    }\n\n    if(ffCameraMode === "fallback") {\n\n        if(d.authenticated &&\n           d.mqtt &&\n           !d.action_busy) {\n\n            ffCameraMode = "cloud";\n            ffCloudRequested = true;\n\n            cameraStartAt =\n                performance.now() + 3000;\n\n            cameraFailures = 0;\n            cameraRetryAt = 0;\n\n            currentVideoUrl = "";\n\n            ffOriginalCommand047(\n                "camera", {action:"open"}\n            );\n\n            traceLog(\n                "[VIDEO] Cloud HLS fallback started"\n            );\n        }\n\n        return;\n    }\n\n    return ffOriginalCameraRender047(d);\n};\n\nconst ffCameraFooter047 =\n    document.querySelector("footer");\n\nif(ffCameraFooter047) {\n\n    ffCameraFooter047.textContent =\n        "Flashforge Cloud v0.5.4g · " +\n        "DirectCloud v0.47 · ARM64";\n}\n\n\n\n\n\n// ===== DASHBOARD v0.5.6 =====\n\nconst ff56Style = document.createElement("style");\n\nff56Style.textContent = `\n    [hidden] {\n        display: none !important;\n    }\n\n    body {\n        padding-bottom: 48px !important;\n    }\n\n    footer {\n        position: fixed !important;\n        bottom: 14px;\n        left: 14px;\n        margin: 0 !important;\n        font-size: 11px;\n        opacity: .7;\n        z-index: 180;\n        pointer-events: none;\n    }\n\n    #tools {\n        display: grid;\n        grid-template-columns:\n            repeat(auto-fit, minmax(112px, 1fr));\n        gap: 8px;\n    }\n\n    #tools > .card {\n        min-width: 0;\n        margin: 0;\n        padding: 10px;\n    }\n\n    #tools .tool-header {\n        display: flex;\n        align-items: center;\n        justify-content: space-between;\n        gap: 6px;\n    }\n\n    #tools .tool-header button {\n        width: 27px;\n        height: 27px;\n        padding: 5px;\n        display: grid;\n        place-items: center;\n    }\n\n    #tools .temp {\n        font-size: 22px;\n        font-variant-numeric: tabular-nums;\n    }\n\n    #tools .ff56-material {\n        margin: 7px 0;\n        font-size: 12px;\n    }\n\n    .ff56-target {\n        display: block;\n        min-height: 15px;\n        font-size: 11px;\n        opacity: .75;\n    }\n\n    .ff56-temperature {\n        cursor: pointer;\n        font-variant-numeric: tabular-nums;\n        transition: color .12s;\n    }\n\n    .ff56-temperature:hover {\n        color: #43b9a7;\n        text-decoration: underline;\n        text-underline-offset: 4px;\n    }\n\n    .ff56-temperature[aria-disabled="true"] {\n        cursor: default;\n        text-decoration: none;\n    }\n\n    #ff56-metrics {\n        display: grid;\n        grid-template-columns:\n            repeat(3, minmax(0,1fr)) 42px;\n        align-items: center;\n        gap: 12px;\n    }\n\n    #ff56-metrics > div {\n        min-width: 0;\n    }\n\n    #ff56-metrics b {\n        font-size: 17px;\n        font-variant-numeric: tabular-nums;\n    }\n\n    #light-button {\n        width: 38px;\n        height: 38px;\n        padding: 8px;\n        display: grid;\n        place-items: center;\n        justify-self: end;\n    }\n\n    #light-button[data-on="false"] {\n        background: transparent !important;\n        color: inherit;\n        border: 1px solid #8886;\n    }\n\n    #light-button[data-on="true"] {\n        background: #d6ad3725 !important;\n        color: #f0c64c !important;\n        border: 1px solid #d6ad3777;\n    }\n\n    .ff56-icon {\n        width: 18px;\n        height: 18px;\n        flex-shrink: 0;\n    }\n\n    #ff56-utilities {\n        display: grid;\n        grid-template-columns: 1fr 1fr;\n        gap: 8px;\n        margin: 10px 0;\n    }\n\n    #ff56-utilities button {\n        display: flex;\n        align-items: center;\n        justify-content: center;\n        gap: 7px;\n        min-height: 33px;\n        margin: 0;\n        background: transparent;\n        border: 1px solid #8885;\n    }\n\n    #ff56-info {\n        margin: 8px 0;\n    }\n\n    #ff56-info-grid {\n        display: grid;\n        grid-template-columns: 1fr 1fr;\n        gap: 10px 16px;\n    }\n\n    #ff56-info-grid span {\n        text-align: right;\n        overflow-wrap: anywhere;\n    }\n\n    #ff56-file-tabs {\n        display: flex;\n        gap: 8px;\n        margin: 12px 0;\n    }\n\n    #ff56-file-tabs button {\n        flex: 1;\n    }\n\n    #ff56-file-tabs button[data-active="false"] {\n        background: transparent;\n        border: 1px solid #8885;\n    }\n\n    #ff56-overlay {\n        position: fixed;\n        inset: 0;\n        z-index: 240;\n        background: #0005;\n        display: grid;\n        place-items: center;\n    }\n\n    #ff56-editor {\n        width: min(250px, calc(100vw - 32px));\n        padding: 14px;\n        margin: 0;\n        background: var(--orca-bg, #292a2d);\n        border: 1px solid #8885;\n        border-radius: 9px;\n        box-shadow: 0 12px 40px #0007;\n        display: grid;\n        gap: 12px;\n    }\n\n    #ff56-heading {\n        display: flex;\n        align-items: center;\n        justify-content: space-between;\n        gap: 8px;\n    }\n\n    #ff56-heading h2 {\n        margin: 0;\n        font-size: 15px;\n    }\n\n    #ff56-current {\n        font-size: 11px;\n        white-space: nowrap;\n    }\n\n    #ff56-value-row {\n        display: grid;\n        grid-template-columns: 48px minmax(0,1fr) 48px;\n        gap: 8px;\n    }\n\n    #ff56-value-row button,\n    #ff56-input {\n        height: 36px;\n        margin: 0;\n        box-sizing: border-box;\n    }\n\n    #ff56-input {\n        width: 100%;\n        min-width: 0;\n        border-radius: 5px;\n        background: transparent;\n        color: inherit;\n        border: 1px solid #777;\n        font-size: 20px;\n        text-align: center;\n        appearance: textfield;\n    }\n\n    #ff56-input::-webkit-inner-spin-button,\n    #ff56-input::-webkit-outer-spin-button {\n        -webkit-appearance: none;\n        margin: 0;\n    }\n\n    #ff56-apply {\n        width: 100%;\n        height: 34px;\n        margin: 0;\n    }\n\n    #ff56-apply[data-mode="off"] {\n        background: #984b4b !important;\n        color: white;\n    }\n\n    #ff56-apply[data-mode="close"] {\n        background: #505255 !important;\n        color: white;\n    }\n\n    #ff56-notice {\n        font-size: 12px;\n        padding: 7px 0;\n        line-height: 1.4;\n    }\n\n    #ff56-notice[data-state="ok"] {\n        color: #35bd78;\n    }\n\n    #ff56-notice[data-state="warning"] {\n        color: #d3a95f;\n    }\n\n    #ff56-notice[data-state="error"] {\n        color: #dc5555;\n    }\n\n    @media (max-width: 900px) {\n        #tools {\n            grid-template-columns:\n                repeat(2,minmax(0,1fr));\n        }\n    }\n`;\n\ndocument.head.appendChild(ff56Style);\n\n// ==========================================\n// ICONS\n// ==========================================\n\nfunction ff56Icon(name) {\n\n    const shapes = {\n\n        bulb: `\n            <path d="M9 18h6M10 22h4"/>\n            <path d="M9 18v-2a7 7 0 1 1 6 0v2"/>\n        `,\n\n        folder: `\n            <path d="M3 5h6l2 3h10v12H3z"/>\n        `,\n\n        info: `\n            <circle cx="12" cy="12" r="9"/>\n            <path d="M12 11v6M12 7h.01"/>\n        `,\n\n        edit: `\n            <path d="m15 4 5 5M4 20l5-1L21 7l-4-4L5 15z"/>\n        `\n    };\n\n    return `\n        <svg class="ff56-icon"\n             viewBox="0 0 24 24"\n             fill="none"\n             stroke="currentColor"\n             stroke-width="1.7"\n             stroke-linecap="round"\n             stroke-linejoin="round"\n             aria-hidden="true">\n            ${shapes[name] || ""}\n        </svg>\n    `;\n}\n\n// ==========================================\n// REARRANGE EXISTING DASHBOARD\n// ==========================================\n\nconst ff56Tools = el("tools");\n\nconst ff56Metrics = el("bed").closest(".metrics");\n\nconst ff56MetricsCard =\n    ff56Metrics.closest(".card");\n\nff56Metrics.id = "ff56-metrics";\n\nconst ff56Light = el("light-button");\n\nconst ff56OldControlCard =\n    ff56Light.closest(".card");\n\nconst ff56Files = document.querySelector(\n    \'button[data-cmd="files"]\'\n);\n\nconst ff56Timelapses = document.querySelector(\n    \'button[data-cmd="timelapses"]\'\n);\n\n// Move the original light button.\n// Keep its original command handler.\n\nff56Metrics.appendChild(ff56Light);\n\n// Four compact extruder cards.\n\nfor(let i=1; i<=4; i++) {\n\n    const card = el("tool"+i);\n\n    const title = card.querySelector(\n        ".tool-header b"\n    );\n\n    if(title)\n        title.textContent = "T"+i;\n\n    const settings = card.querySelector(\n        "button[data-tool]"\n    );\n\n    if(settings) {\n\n        settings.innerHTML = ff56Icon("edit");\n        settings.title = "Материал и цвет T"+i;\n\n        settings.setAttribute(\n            "aria-label",\n            "Настройки материала T"+i\n        );\n    }\n\n    el("material"+i).classList.add(\n        "ff56-material"\n    );\n\n    const target = el("target"+i);\n\n    target.classList.add("ff56-target");\n\n    const actual = el("actual"+i);\n\n    const row = actual.parentElement;\n\n    row.style.display = "block";\n\n    row.appendChild(target);\n}\n\n// Move extruders above the bed/chamber controls.\n\nconst ff56ToolsHeading =\n    ff56Tools.previousElementSibling;\n\nif(ff56ToolsHeading &&\n   ff56ToolsHeading.textContent.includes(\n       "Печатающие головы"\n   )) {\n\n    const heading =\n        ff56ToolsHeading.matches("h2")\n            ? ff56ToolsHeading\n            : ff56ToolsHeading.querySelector("h2");\n\n    if(heading)\n        heading.textContent = "Экструдеры";\n\n    ff56MetricsCard.before(\n        ff56ToolsHeading,\n        ff56Tools\n    );\n\n} else {\n\n    ff56MetricsCard.before(ff56Tools);\n}\n\n// ==========================================\n// FILES AND PRINTER INFORMATION\n// ==========================================\n\nconst ff56Utilities = document.createElement("div");\n\nff56Utilities.id = "ff56-utilities";\n\nff56Files.innerHTML =\n    ff56Icon("folder") + "<span>Файлы</span>";\n\nff56Utilities.appendChild(ff56Files);\n\nconst ff56InfoButton =\n    document.createElement("button");\n\nff56InfoButton.innerHTML =\n    ff56Icon("info") + "<span>О принтере</span>";\n\nff56InfoButton.setAttribute(\n    "aria-expanded", "false"\n);\n\nff56Utilities.appendChild(ff56InfoButton);\n\nff56MetricsCard.after(ff56Utilities);\n\nconst ff56Info = document.createElement("section");\n\nff56Info.id = "ff56-info";\nff56Info.className = "card";\nff56Info.hidden = true;\n\nff56Info.innerHTML = `\n    <div id="ff56-info-grid">\n        <b>Модель</b>\n        <span>Creator 5 Pro</span>\n\n        <b>Прошивка</b>\n        <span id="ff56-firmware">—</span>\n\n        <b>Локальный IP</b>\n        <span id="ff56-lan-ip">—</span>\n\n        <b>Подключение</b>\n        <span id="ff56-connection">—</span>\n\n        <b>Экструдеры</b>\n        <span>4</span>\n\n        <b>Источник камеры</b>\n        <span id="ff56-camera-source">—</span>\n    </div>\n`;\n\nff56Utilities.after(ff56Info);\n\nff56InfoButton.onclick = () => {\n\n    ff56Info.hidden = !ff56Info.hidden;\n\n    ff56InfoButton.setAttribute(\n        "aria-expanded",\n        String(!ff56Info.hidden)\n    );\n};\n\n// Combine files and timelapses inside one panel.\n\nconst ff56FileTabs = document.createElement("div");\n\nff56FileTabs.id = "ff56-file-tabs";\n\nconst ff56FileTab =\n    document.createElement("button");\n\nff56FileTab.dataset.cmd = "files";\nff56FileTab.dataset.active = "true";\nff56FileTab.textContent = "Файлы печати";\n\nff56Timelapses.dataset.active = "false";\nff56Timelapses.textContent = "Таймлапсы";\n\nconst ff515HistoryTab = document.createElement("button");\nff515HistoryTab.dataset.cmd = "history";\nff515HistoryTab.dataset.active = "false";\nff515HistoryTab.textContent = "История";\nff515HistoryTab.title = "Последние 10 локальных отправок";\nff56FileTabs.append(ff56FileTab, ff56Timelapses);\n\nel("list-content").before(ff56FileTabs);\n\n// Remove the old control block only after\n// all working buttons have been relocated.\n\nif(ff56OldControlCard &&\n   ff56OldControlCard !== ff56MetricsCard) {\n\n    ff56OldControlCard.remove();\n}\n\nlet ff56LastFileResult = null;\n\ndocument.addEventListener("click", event => {\n\n    const button = event.target.closest("button");\n\n    if(!button || button.disabled)\n        return;\n\n    if(!["files","timelapses","history"]\n            .includes(button.dataset.cmd))\n        return;\n\n    el("list-panel").hidden = false;\n\n    el("list-title").textContent = "Файлы";\n\n    el("list-content").textContent =\n        "Получение данных...";\n\n    ff56FileTab.dataset.active = String(\n        button.dataset.cmd === "files"\n    );\n\n    ff56Timelapses.dataset.active = String(\n        button.dataset.cmd === "timelapses"\n    );\n    ff515HistoryTab.dataset.active = String(button.dataset.cmd === "history");\n\n    el("list-panel").scrollIntoView({\n        block:"nearest"\n    });\n\n}, true);\n\n// ==========================================\n// TEMPERATURE EDITOR\n// ==========================================\n\nconst ff56Limits = {\n    T1:320, T2:320, T3:320, T4:320,\n    bed:120, chamber:65\n};\n\nconst ff56Names = {\n    T1:"T1", T2:"T2", T3:"T3", T4:"T4",\n    bed:"Стол", chamber:"Камера"\n};\n\nlet ff56Selected = "";\nlet ff56Initial = null;\nlet ff56Pending = null;\nlet ff56NoticeTimer = null;\n\nconst ff56Anchors = {};\n\nfunction ff56Part(d, heater) {\n\n    return /^T[1-4]$/.test(heater)\n        ? d.tools?.[heater] || {}\n        : d[heater] || {};\n}\n\nfunction ff56Target(d, heater) {\n\n    const value = ff56Part(d, heater).target;\n\n    if(!Number.isFinite(value))\n        return null;\n\n    return value === -100 ? 0 : value;\n}\n\nfunction ff56Fresh(d) {\n\n    const age =\n        Date.now()/1000 - Number(d.updated || 0);\n\n    return !!d.authenticated &&\n           !!d.mqtt &&\n           !!d.running &&\n           age >= 0 &&\n           age <= 15;\n}\n\n\n// ===== ASYNC TEMPERATURE QUEUE v0.5.10 =====\n\nconst ff510Pending = new Map();\n\nlet ff510Sending = null;\n\nfunction ff510Text(node, value) {\n\n    if(!node) return;\n\n    const text = String(value ?? "");\n\n    if(node.textContent !== text)\n        node.textContent = text;\n}\n\nfunction ff510CanEdit(d) {\n\n    return ff56Fresh(d) &&\n           d.material_action === 0 &&\n           d.status === "ready";\n}\n\nfunction ff510Locked(heater) {\n\n    const p = ff510Pending.get(heater);\n\n    return !!p &&\n        ["queued","sending"].includes(p.phase);\n}\n\nfunction ff510Desired(d, heater) {\n\n    const p = ff510Pending.get(heater);\n\n    return p?.phase === "sent"\n        ? p.target\n        : ff56Target(d, heater);\n}\n\nfunction ff510Fail(p, reason) {\n\n    p.phase = "error";\n    p.message = reason;\n\n    traceLog(\n        "[ERROR] Temperature " +\n        p.heater + ": " + reason\n    );\n}\n\nfunction ff510CancelQueue(reason) {\n\n    for(const p of ff510Pending.values()) {\n\n        if(p.phase === "queued")\n            ff510Fail(p, reason);\n    }\n}\n\nfunction ff510Pump(d) {\n\n    if(!ff510CanEdit(d)) {\n\n        ff510CancelQueue(\n            "Cancelled: printer unavailable"\n        );\n\n        return;\n    }\n\n    if(ff510Sending || d.action_busy)\n        return;\n\n    for(const p of ff510Pending.values()) {\n\n        if(p.phase !== "queued")\n            continue;\n\n        if(performance.now()-p.created > 30000) {\n\n            ff510Fail(p, "Queue expired");\n            continue;\n        }\n\n        p.phase = "sending";\n        p.started = performance.now();\n        p.sentWall = Date.now()/1000;\n\n        ff510Sending = p;\n\n        traceLog(\n            "[CMD] Temperature " +\n            p.heater + " -> " + p.target\n        );\n\n        try {\n\n            command("temperature", {\n                heater:p.heater,\n                target:p.target,\n                request_id:p.requestId\n            });\n\n        } catch(error) {\n\n            ff510Fail(p, "Request delivery failed");\n            ff510Sending = null;\n\n            ff510CancelQueue(\n                "Cancelled after transport error"\n            );\n        }\n\n        break;\n    }\n}\n\nfunction ff510Process(d) {\n\n    const now = performance.now();\n    const result = d.action_result;\n\n    if(ff510Sending) {\n\n        const p = ff510Sending;\n\n        if(result &&\n           result.request_id === p.requestId) {\n\n            ff510Sending = null;\n\n            if(result.rc === 0) {\n\n                p.phase = "sent";\n                p.published = now;\n\n                traceLog(\n                    "[CMD] Temperature " +\n                    p.heater +\n                    " published; waiting for MQTT"\n                );\n\n            } else {\n\n                ff510Fail(\n                    p,\n                    (result.message || "Send failed") +\n                    " (" + result.rc + ")"\n                );\n            }\n\n        } else if(now-p.started > 30000) {\n\n            ff510Fail(p, "Response timeout");\n\n            ff510Sending = null;\n\n            ff510CancelQueue(\n                "Cancelled after response timeout"\n            );\n        }\n    }\n\n    for(const [heater,p]\n            of ff510Pending.entries()) {\n\n        if(p.phase !== "sent")\n            continue;\n\n        const observed = ff56Target(d, heater);\n\n        const freshMQTT =\n            ff56Fresh(d) &&\n            d.source === "MQTT" &&\n            Number(d.updated || 0) >= p.sentWall;\n\n        if(freshMQTT &&\n           observed !== null &&\n           Math.abs(observed-p.target) < 0.5) {\n\n            traceLog(\n                "[CMD] Temperature confirmed: " +\n                heater + " -> " + p.target\n            );\n\n            ff510Pending.delete(heater);\n\n        } else if(now-p.published > 30000) {\n\n            ff510Fail(\n                p,\n                "Target not confirmed by MQTT"\n            );\n        }\n    }\n\n    ff510Pump(d);\n}\n\nfunction ff56Available(d) {\n\n    return ff510CanEdit(d);\n}\n\n\n// Feedback without an additional modal.\n\nconst ff56Notice = document.createElement("div");\n\nff56Notice.id = "ff56-notice";\nff56Notice.hidden = true;\nff56Notice.setAttribute("role","status");\n\nff56MetricsCard.appendChild(ff56Notice);\n\nfunction ff56Report(message, state, timeout=0) {\n\n    clearTimeout(ff56NoticeTimer);\n\n    ff56Notice.hidden = false;\n    ff56Notice.textContent = message;\n    ff56Notice.dataset.state = state;\n\n    if(timeout > 0) {\n\n        ff56NoticeTimer = setTimeout(() => {\n            ff56Notice.hidden = true;\n        }, timeout);\n    }\n}\n\nconst ff56Overlay = document.createElement("div");\n\nff56Overlay.id = "ff56-overlay";\nff56Overlay.hidden = true;\n\nff56Overlay.innerHTML = `\n    <section id="ff56-editor"\n             role="dialog"\n             aria-modal="true"\n             aria-labelledby="ff56-title">\n\n        <div id="ff56-heading">\n            <h2 id="ff56-title"></h2>\n            <span id="ff56-current"\n                  class="muted"></span>\n        </div>\n\n        <div id="ff56-value-row">\n            <button id="ff56-minus">−5°</button>\n\n            <input id="ff56-input"\n                   type="number"\n                   min="0"\n                   step="1"\n                   aria-label="Температура">\n\n            <button id="ff56-plus">+5°</button>\n        </div>\n\n        <button id="ff56-apply">Закрыть</button>\n\n    </section>\n`;\n\ndocument.body.appendChild(ff56Overlay);\n\nconst ff56Input = el("ff56-input");\nconst ff56Apply = el("ff56-apply");\n\nfunction ff56Close() {\n\n    ff56Overlay.hidden = true;\n\n    const anchor = ff56Anchors[ff56Selected];\n\n    ff56Selected = "";\n    ff56Initial = null;\n\n    if(anchor)\n        anchor.focus();\n}\n\nfunction ff56Plan(d) {\n\n    if(!ff56Selected ||\n       ff56Input.value.trim() === "") {\n\n        return {mode:"invalid"};\n    }\n\n    const value = Number(ff56Input.value);\n\n    const part = ff56Part(d, ff56Selected);\n    const target = ff510Desired(d, ff56Selected);\n\n    if(!Number.isInteger(value) ||\n       value < 0 ||\n       value > ff56Limits[ff56Selected] ||\n       !Number.isFinite(part.actual) ||\n       target === null ||\n       target < 0) {\n\n        return {mode:"invalid"};\n    }\n\n    if(value === ff56Initial ||\n       value === target) {\n\n        return {mode:"close"};\n    }\n\n    if(value === 0) {\n\n        return target === 0\n            ? {mode:"close"}\n            : {mode:"off",target:0};\n    }\n\n    return {mode:"apply",target:value};\n}\n\nfunction ff56RefreshEditor() {\n\n    if(ff56Overlay.hidden)\n        return;\n\n    const part =\n        ff56Part(latest, ff56Selected);\n\n    ff510Text(el("ff56-current"), "Сейчас: " + deg(part.actual));\n\n    const plan = ff56Plan(latest);\n\n    ff56Apply.dataset.mode = plan.mode;\n\n    ff56Apply.title =\n        plan.mode === "off"\n            ? "0 °C — отключение нагревателя"\n            : plan.mode === "apply"\n                ? "Установить " + plan.target + " °C"\n                : "";\n\n    const labels = {\n        close:"Закрыть",\n        off:"Применить",\n        apply:"Применить",\n        invalid:"Недопустимое значение"\n    };\n\n    ff510Text(ff56Apply, labels[plan.mode]);\n\n    ff56Apply.disabled =\n        plan.mode === "invalid" ||\n        (\n            plan.mode !== "close" &&\n            !ff56Available(latest)\n        );\n}\n\nfunction ff56Open(heater) {\n\n    if(!ff56Available(latest) ||\n       ff510Locked(heater))\n        return;\n\n    const part = ff56Part(latest,heater);\n    const target = ff510Desired(latest,heater);\n\n    if(!Number.isFinite(part.actual) ||\n       target === null ||\n       target < 0)\n        return;\n\n    ff56Selected = heater;\n\n    ff56Initial = Math.max(\n        0,\n        Math.min(\n            ff56Limits[heater],\n            Math.round(\n                target > 0\n                    ? target\n                    : part.actual\n            )\n        )\n    );\n\n    ff510Text(el("ff56-title"), ff56Names[heater]);\n\n    ff56Input.max = ff56Limits[heater];\n    ff56Input.value = ff56Initial;\n\n    ff56Overlay.hidden = false;\n\n    ff56RefreshEditor();\n\n    ff56Input.focus();\n    ff56Input.select();\n}\n\nfunction ff56Step(delta) {\n\n    if(!ff56Selected)\n        return;\n\n    const value = Number(\n        ff56Input.value || ff56Initial || 0\n    );\n\n    ff56Input.value = Math.max(\n        0,\n        Math.min(\n            ff56Limits[ff56Selected],\n            value + delta\n        )\n    );\n\n    ff56RefreshEditor();\n}\n\nel("ff56-minus").onclick = () => ff56Step(-5);\n\nel("ff56-plus").onclick = () => ff56Step(5);\n\nff56Input.addEventListener(\n    "input",ff56RefreshEditor\n);\n\nff56Overlay.addEventListener("click",event => {\n\n    if(event.target === ff56Overlay)\n        ff56Close();\n});\n\ndocument.addEventListener("keydown",event => {\n\n    if(!ff56Overlay.hidden &&\n       event.key === "Escape") {\n\n        event.preventDefault();\n        ff56Close();\n    }\n});\n\n// Only explicit Apply sends a temperature command.\n\n\nff56Apply.onclick = () => {\n\n    const plan = ff56Plan(latest);\n\n    if(plan.mode === "close") {\n\n        ff56Close();\n        return;\n    }\n\n    const heater = ff56Selected;\n\n    if(plan.mode === "invalid" ||\n       !ff56Available(latest) ||\n       ff510Locked(heater))\n        return;\n\n    const requestId =\n        "temperature-" + Date.now() +\n        "-" + Math.random().toString(36).slice(2);\n\n    ff510Pending.set(heater, {\n        heater,\n        target:plan.target,\n        requestId,\n        created:performance.now(),\n        phase:"queued"\n    });\n\n    traceLog(\n        "[CMD] Temperature queued: " +\n        heater + " -> " + plan.target\n    );\n\n    ff56Close();\n\n    ff510Process(latest);\n};\n\n\nff56Input.addEventListener("keydown",event => {\n\n    if(event.key === "Enter") {\n\n        event.preventDefault();\n\n        if(!ff56Apply.disabled)\n            ff56Apply.click();\n    }\n});\n\n// Make the existing temperatures clickable.\n\nfunction ff56Bind(heater,id) {\n\n    const node = el(id);\n\n    if(!node) return;\n\n    node.classList.add("ff56-temperature");\n\n    node.setAttribute("role","button");\n    node.setAttribute("aria-disabled","true");\n\n    node.tabIndex = 0;\n\n    node.onclick = () => ff56Open(heater);\n\n    node.addEventListener("keydown",event => {\n\n        if(event.key === "Enter" ||\n           event.key === " ") {\n\n            event.preventDefault();\n            ff56Open(heater);\n        }\n    });\n\n    ff56Anchors[heater] = node;\n}\n\nfor(let i=1; i<=4; i++) {\n\n    ff56Bind("T"+i,"actual"+i);\n}\n\nff56Bind("bed","bed");\nff56Bind("chamber","chamber");\n\n// ==========================================\n// LIVE DASHBOARD UPDATES\n// ==========================================\n\nconst ff56PreviousControls = updateControls;\n\nupdateControls = function(d) {\n\n    ff56PreviousControls(d);\n\n    // Restore the bulb icon after the original\n    // renderer updates the light button.\n\n    \n\n    ff56Light.dataset.on = String(\n        d.light === "open"\n    );\n\n    ff56Light.title = d.light === "open"\n        ? "Выключить свет"\n        : "Включить свет";\n\n    ff56Light.setAttribute(\n        "aria-label",ff56Light.title\n    );\n\n    ff56Light.setAttribute(\n        "aria-pressed",\n        ff56Light.dataset.on\n    );\n\n    // Printer information.\n\n    el("ff56-firmware").textContent =\n        d.firmware || "—";\n\n    el("ff56-lan-ip").textContent =\n        d.lan_ip || "—";\n\n    el("ff56-connection").textContent =\n        d.mqtt && d.authenticated\n            ? "Cloud · MQTT"\n            : d.authenticated\n                ? "Cloud · HTTPS"\n                : "Не подключено";\n\n    el("ff56-camera-source").textContent =\n        typeof ffCameraMode !== "undefined" &&\n        ffCameraMode === "local"\n            ? "LAN · MJPEG"\n            : cameraWanted\n                ? "Подключение / Cloud"\n                : "Выключена";\n\n    const result = d.action_result;\n\n    // Files panel tabs.\n\n    if(result &&\n       result.id !== ff56LastFileResult &&\n       result.rc === 0 &&\n       ["files","timelapses","history"]\n           .includes(result.kind)) {\n\n        ff56LastFileResult = result.id;\n\n        el("list-title").textContent = "Файлы";\n\n        ff56FileTab.dataset.active = String(\n            result.kind === "files"\n        );\n\n        ff56Timelapses.dataset.active = String(\n            result.kind === "timelapses"\n        );\n        ff515HistoryTab.dataset.active = String(result.kind === "history");\n        if(result.kind === "history") el("list-title").textContent = "Локальная история";\n    }\n\n    ff510Process(d);\n\n\n    // Compact extruder temperature display.\n\n    const available = ff56Available(d);\n\n    for(const [heater,node]\n            of Object.entries(ff56Anchors)) {\n\n        const part = ff56Part(d,heater);\n        const target = ff56Target(d,heater);\n\n        const pending = ff510Pending.get(heater);\n        const locked = ff510Locked(heater);\n        const isTool = /^T[1-4]$/.test(heater);\n\n        const shown =\n            !isTool && target !== null && target > 0\n                ? deg(part.actual) + " / " + deg(target)\n                : deg(part.actual);\n\n        ff510Text(node, shown);\n\n        node.setAttribute(\n            "aria-disabled",\n            String(!available || locked)\n        );\n\n        node.title = pending?.phase === "error"\n            ? "Ошибка команды. См. диагностику."\n            : locked\n                ? "Команда отправляется"\n                : available\n                    ? "Изменить температуру"\n                    : "Управление недоступно";\n\n        node.style.color =\n            pending?.phase === "error"\n                ? "#dc5555"\n                : "";\n\n        if(isTool) {\n\n            const i = heater.slice(1);\n            const secondary = el("target"+i);\n\n            secondary.hidden = false;\n\n            secondary.style.visibility =\n                target !== null && target > 0\n                    ? "visible"\n                    : "hidden";\n\n            ff510Text(\n                secondary,\n                target !== null && target > 0\n                    ? "→ " + deg(target)\n                    : "—"\n            );\n\n            ff510Text(\n                el("material"+i),\n                part.present === false\n                    ? "Не загружен"\n                    : part.material || "—"\n            );\n        }\n    }\n\n    ff56RefreshEditor();\n};\n\n\n// Correct obsolete HLS diagnostics for MJPEG.\n\nconst ff55OldTrace = traceLog;\n\ntraceLog = function(message) {\n\n    if(typeof ffCameraMode !== "undefined" &&\n       ffCameraMode === "local" &&\n       String(message).startsWith(\n           "SAMPLE no video element"\n       ))\n        return;\n\n    ff55OldTrace(message);\n};\n\nsetInterval(() => {\n\n    if(typeof ffCameraMode !== "undefined" &&\n       ffCameraMode === "local" &&\n       ffLocalImage) {\n\n        traceLog(\n            "SAMPLE LAN MJPEG " +\n            ffLocalImage.naturalWidth +\n            "x" +\n            ffLocalImage.naturalHeight\n        );\n    }\n\n}, 10000);\n\n// Consistent version labels.\n\nconst ff55Footer =\n    document.querySelector("footer");\n\nif(ff55Footer) {\n\n    ff55Footer.textContent =\n        "Flashforge Cloud v0.5.20 · " +\n        "DirectCloud v0.53 · FlashNetwork v0.25 · ARM64";\n}\n\n\n\n\n// ===== DASHBOARD v0.5.7 =====\n\nconst ff57Style =\n    document.createElement("style");\n\nff57Style.textContent = `\n    #ff56-metrics {\n        grid-template-columns:\n            repeat(3,minmax(0,1fr)) 114px;\n        gap: 12px;\n        align-items: center;\n    }\n\n    #light-button {\n        width: 114px !important;\n        height: 114px !important;\n        min-width: 114px;\n        padding: 18px !important;\n        border-radius: 9px;\n        gap: 8px;\n        align-content: center;\n        justify-items: center;\n    }\n\n    #light-button .ff56-icon {\n        width: 48px;\n        height: 48px;\n    }\n\n    #light-button .ff57-light-label {\n        font-size: 11px;\n        font-weight: 400;\n        white-space: nowrap;\n    }\n\n    #light-button[data-on="true"] {\n        background: #d6ad3725 !important;\n        color: #f0c64c !important;\n    }\n\n    @media (max-width: 950px) {\n\n        #ff56-metrics {\n            grid-template-columns:\n                repeat(2,minmax(0,1fr)) 114px;\n        }\n\n        #light-button {\n            grid-column: 3;\n            grid-row: 1 / span 2;\n        }\n    }\n\n    @media (max-width: 650px) {\n\n        #ff56-metrics {\n            grid-template-columns:\n                minmax(0,1fr) 114px;\n        }\n\n        #light-button {\n            grid-column: 2;\n            grid-row: 1 / span 3;\n        }\n    }\n`;\n\ndocument.head.appendChild(ff57Style);\n\nconst ff57PreviousControls = updateControls;\n\nupdateControls = function(d) {\n\n    ff57PreviousControls(d);\n\n    const light = el("light-button");\n\n    const on = d.light === "open";\n\n    if(light.dataset.ff510State !== String(on)) {\n        light.innerHTML = ff56Icon("bulb") +\n        \'<span class="ff57-light-label">\' +\n        (on ? "Свет включён" : "Свет выключен") +\n        \'</span>\';\n        light.dataset.ff510State = String(on);\n    }\n\n    light.dataset.on = String(on);\n\n    light.setAttribute(\n        "aria-pressed", String(on)\n    );\n\n    light.title = on\n        ? "Выключить свет"\n        : "Включить свет";\n};\n\n\n\n\n\n// ===== STABLE DASHBOARD v0.5.10 =====\n\nconst ff510Style = document.createElement("style");\n\nff510Style.textContent = `\n\n    #ff56-notice,\n    #action-result {\n        display: none !important;\n    }\n\n    #session {\n        display: inline-block;\n        min-width: 17ch;\n        text-align: right;\n        white-space: nowrap;\n        font-variant-numeric: tabular-nums;\n    }\n\n    #tools .temp,\n    #ff56-metrics b,\n    .ff56-target,\n    #ff56-current {\n        font-variant-numeric: tabular-nums;\n    }\n\n    #tools > .card {\n        box-sizing: border-box;\n    }\n\n    #tools .ff56-target {\n        display: block;\n        min-height: 15px;\n        line-height: 15px;\n    }\n\n    #light-button {\n        box-sizing: border-box;\n        flex-shrink: 0;\n    }\n\n    #ff56-apply {\n        box-sizing: border-box;\n        min-height: 34px;\n    }\n`;\n\ndocument.head.appendChild(ff510Style);\n\ntraceLog(\n    "[UI] Stable dashboard; "\n    + "temperature events in diagnostics only"\n);\n\n\n</script>\n\n<script>\n(() => {\n    const session = document.getElementById("session");\n    const diagnostic = document.getElementById("trace-toggle");\n\n    if(session && diagnostic) {\n        const footer = document.createElement("div");\n        footer.id = "ff514-footer";\n\n        footer.append(session, diagnostic);\n        document.body.append(footer);\n    }\n\n    for(const action of ["open", "close"]) {\n        const button = document.querySelector(\n            `button[data-cmd="camera"][data-action="${action}"]`\n        );\n\n        if(!button) continue;\n\n        button.title = action === "open"\n            ? "Запустить камеру"\n            : "Остановить камеру";\n\n        button.setAttribute(\n            "aria-label", button.title\n        );\n    }\n})();\n\nlet ff515RepeatPending = false;\nlet ff515RepeatStarted = 0;\nfunction ff515RepeatAvailable(d) {\n    return !ff515RepeatPending && ff56Fresh(d) && !d.action_busy &&\n           d.status === "ready" && d.material_action === 0 && !ff510Sending &&\n           !Array.from(ff510Pending.values()).some(p => ["queued","sending","sent"].includes(p.phase));\n}\nconst ff515PreviousControls = updateControls;\nupdateControls = function(d) {\n    ff515PreviousControls(d);\n    if(!ff515RepeatPending) ff515RepeatStarted = 0;\n    else if(!ff515RepeatStarted) ff515RepeatStarted = performance.now();\n    // If the host rejected the message before queuing it, unblock UI; never retry automatically.\n    else if(!d.action_busy && performance.now()-ff515RepeatStarted>10000) {\n        ff515RepeatPending=false;\n        el("list-status").textContent="Отправка не подтверждена. Проверьте принтер.";\n    }\n    ff515HistoryTab.disabled = !!d.action_busy || ff515RepeatPending;\n    document.querySelectorAll("[data-ff515-repeat]").forEach(b=> {\n        b.disabled = b.dataset.ff515Repeat !== "yes" || !ff515RepeatAvailable(d);\n    });\n};\nconst ff515Settings = document.createElement("section");\nff515Settings.id="ff515-settings";\nff515Settings.className="card";\nff515Settings.hidden=true;\nff515Settings.innerHTML=`\n<div class="row"><h2>Настройки C5 Pro</h2><button id="ff515-close">Закрыть</button></div>\n<div class="row"><label for="ff515-mqtt">Опрос MQTT</label><select id="ff515-mqtt"><option value="500">500 мс</option><option value="1000">1 сек</option><option value="2000">2 сек</option><option value="5000">5 сек</option></select></div>\n<div class="row"><label for="ff515-ui">Обновление интерфейса</label><select id="ff515-ui"><option value="250">250 мс</option><option value="500">500 мс</option><option value="1000">1 сек</option></select></div>\n<p class="muted">Частота опроса не меняет скорость печати.</p>\n<div class="row"><button id="ff515-reset">По умолчанию</button><button id="ff515-save">Сохранить</button></div>\n<p id="ff515-feedback" role="status" class="muted"></p>`;\ndocument.body.appendChild(ff515Settings);\nconst ff515Style=document.createElement("style");\nff515Style.textContent=`#ff515-settings{position:fixed;bottom:50px;right:12px;width:min(350px,calc(100vw - 24px));z-index:202;background:var(--orca-bg,#292a2d);box-shadow:0 12px 40px #0008} #ff515-settings .row{margin-bottom:10px} #ff515-settings h2{margin:0} #ff515-gear{width:30px;height:30px;padding:4px;display:grid;place-items:center} #ff515-feedback{min-height:14px} `;\ndocument.head.appendChild(ff515Style);\nconst ff515Gear=document.createElement("button");\nff515Gear.id="ff515-gear";ff515Gear.title="Настройки";ff515Gear.setAttribute("aria-label","Настройки");\nff515Gear.innerHTML=\'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M10 2h4l.7 2.8 2 .9 2.6-1.4 2.8 2.8-1.4 2.6.9 2L24 12l-2.4.7-.9 2 1.4 2.6-2.8 2.8-2.6-1.4-2 .9L14 22h-4l-.7-2.8-2-.9-2.6 1.4-2.8-2.8 1.4-2.6-.9-2L0 12l2.4-.7.9-2-1.4-2.6L4.7 4l2.6 1.4 2-.9z" transform="translate(1 1) scale(.92)"/><circle cx="12" cy="12" r="3"/></svg>\';\nconst footer515=el("ff514-footer");\nif(footer515) footer515.insertBefore(ff515Gear,el("trace-toggle"));\nelse el("trace-toggle").before(ff515Gear);\nlet ff515Current={mqtt_ms:1000,ui_ms:500};\nlet ff515SaveId=null;\nfunction ff515Fill(c){el("ff515-mqtt").value=String(c.mqtt_ms);el("ff515-ui").value=String(c.ui_ms);}\nff515Gear.onclick=()=>{\n    if(ff515Settings.hidden){el("camera-trace").hidden=true;ff515Fill(ff515Current);el("ff515-feedback").textContent="";}\n    ff515Settings.hidden=!ff515Settings.hidden;\n};\nel("ff515-close").onclick=()=>ff515Settings.hidden=true;\nel("ff515-reset").onclick=()=>ff515Fill({mqtt_ms:1000,ui_ms:500});\nel("ff515-save").onclick=()=>{\n    if(ff515SaveId!==null)return;\n    ff515SaveId=Date.now();el("ff515-save").disabled=true;\n    el("ff515-feedback").textContent="Сохранение…";\n    window.orca.postMessage({type:"ff515_settings",id:ff515SaveId,config:{mqtt_ms:Number(el("ff515-mqtt").value),ui_ms:Number(el("ff515-ui").value)}});\n    const id=ff515SaveId;\n    setTimeout(()=>{if(ff515SaveId===id){ff515SaveId=null;el("ff515-save").disabled=false;el("ff515-feedback").textContent="Нет подтверждения сохранения";}},5000);\n};\nfunction ff515RenderSettings(d){\n    if(d.settings){ff515Current=d.settings;ff515SetUiMs(Number(d.settings.ui_ms));}\n    if(ff515SaveId!==null && d.settings_feedback?.id===ff515SaveId){\n        const ok=d.settings_feedback.ok;\n        ff515SaveId=null;el("ff515-save").disabled=false;\n        el("ff515-feedback").textContent=ok?"Сохранено":"Не удалось сохранить";\n        if(ok) ff515Fill(ff515Current);\n    }\n}\n\nff515SetUiMs(500);\nsend("ready");\n</script>\n<style>\n#ff516-login-panel {position:fixed;inset:0;z-index:250;display:grid;place-items:center;background:#0007}\n#ff516-login-panel[hidden]{display:none!important}\n#ff516-login-form{width:min(360px,calc(100vw - 32px));padding:20px;background:var(--orca-bg,#292a2d);border:1px solid var(--orca-border,#555);border-radius:9px;box-shadow:0 12px 40px #0008;display:grid;gap:12px}\n#ff516-login-form input{width:100%;margin-top:5px;padding:9px;background:transparent;color:inherit;border:1px solid #888;border-radius:5px;font:inherit}\n#ff516-login-form button[type=submit]{background:#087e73;color:white;padding:9px}\n#ff516-login-note{min-height:1em;overflow-wrap:anywhere;color:var(--orca-muted,#999)}\n</style>\n<div id="ff516-login-panel" hidden>\n<form id="ff516-login-form" autocomplete="on">\n<div class="row"><h2>Вход в Flashforge</h2><button type="button" id="ff516-login-close">Закрыть</button></div>\n<label>Электронная почта<input id="ff516-user" name="username" type="email" autocomplete="username" required maxlength="320"></label>\n<label>Пароль<input id="ff516-password" name="password" type="password" autocomplete="current-password" required maxlength="1024"></label>\n<label><input id="ff-remember-login" type="checkbox" style="width:auto;margin:0 6px 0 0">Запомнить вход на этом Mac</label>\n<button type="submit" id="ff516-login-submit">Войти</button>\n<div id="ff516-login-note" role="status"></div>\n</form></div>\n<script>\nlet ff517ExportJob = null, ff517LastExport = null;\nfunction ff517Export(jobId = null) {\n    if(latest.export_busy) return;\n    ff517ExportJob = jobId;\n    ff517LastExport = null;\n    el(jobId ? "list-status" : "ff517-export-status").textContent = "Создание ZIP…";\n    window.orca.postMessage({type:"ff517_export", job_id:jobId});\n}\n(()=>{\n const panel=el("ff516-login-panel"), form=el("ff516-login-form"), user=el("ff516-user"), password=el("ff516-password"), submit=el("ff516-login-submit"), note=el("ff516-login-note");\n const login=document.createElement("button");login.id="ff516-login";login.textContent="Войти";el("connect").before(login);\n const account = document.createElement("section");\n account.innerHTML = `<h2>Аккаунт Flashforge</h2><p id="ff517-account-status" role="status"></p><div class="actions"></div><hr>`;\n ff515Settings.insertBefore(account, ff515Settings.children[1]);\n const savedLogin = document.createElement("button"), forgetLogin = document.createElement("button");\n savedLogin.textContent = "Войти на этом Mac";\n forgetLogin.textContent = "Забыть сохранённый вход";\n savedLogin.hidden = true;\n forgetLogin.hidden = true;\n savedLogin.onclick = () => send("ff_saved_login");\n forgetLogin.onclick = () => send("ff_forget_login");\n account.querySelector(".actions").append(login, savedLogin, el("connect"), el("disconnect"), el("logout"), forgetLogin);\n el("connect").textContent = "Подключить сессию";\n el("logout").textContent = "Выйти из аккаунта";\n const exportSection = document.createElement("section");\n exportSection.innerHTML = `<hr><div class="actions"><button id="ff517-local-history">История отправок</button><button id="ff517-journal-export">Экспорт журнала ZIP</button></div><p id="ff517-export-status" role="status" style="overflow-wrap:anywhere;user-select:text"></p>`;\n el("camera-trace").append(exportSection);\n el("ff517-journal-export").onclick = () => ff517Export();\n el("ff517-local-history").onclick = () => {\n    el("camera-trace").hidden = true;\n    el("list-panel").hidden = false;\n    el("list-title").textContent = "Локальная история";\n    el("list-content").textContent = "Получение данных…";\n    command("history");\n };\n\n let pending=false, started=0, seenRunning=false;\n login.onclick=()=>{panel.hidden=false;note.textContent="";user.focus();};\n el("ff516-login-close").onclick=()=>{panel.hidden=true;password.value="";};\n form.onsubmit=(event)=>{\n   event.preventDefault();if(pending||latest.running)return;\n   pending=true;started=performance.now();seenRunning=false;submit.disabled=true;note.textContent="Вход в аккаунт…";\n   try{window.orca.postMessage({type:"ff516_login",username:user.value.trim(),password:password.value,remember:el("ff-remember-login").checked});}\n   catch(e){pending=false;submit.disabled=false;note.textContent="Не удалось отправить запрос";}\n   finally{password.value="";}\n };\n const old=updateControls;\n updateControls=function(d){\n   old(d);\n   const auth=!!d.authenticated, busy=!!d.running||!!d.logging_out;\n   login.hidden=auth;login.disabled=busy||pending;\n   savedLogin.hidden = auth || !d.remembered_login;\n   savedLogin.disabled = busy || pending;\n   forgetLogin.hidden = !d.remembered_login;\n   forgetLogin.disabled = !!d.ff516_login_busy;\n   el("ff517-account-status").textContent = auth ? (d.telemetry_state === "fresh" ? "Аккаунт и принтер подключены" : "Вход выполнен. Ожидаем данные принтера") : busy ? "Подключение…" : (d.error || "Вход не выполнен");\n   el("ff517-journal-export").disabled = !!d.export_busy;\n   if(d.export_feedback && d.export_feedback.message !== ff517LastExport) {\n      ff517LastExport = d.export_feedback.message;\n      el("ff517-export-status").textContent = d.export_feedback.message;\n      if(ff517ExportJob) el("list-status").textContent = d.export_feedback.message;\n   }\n   el("connect").hidden=auth||!!d.ff516_auth_required;\n   el("disconnect").hidden=!d.running;\n   el("logout").hidden=!auth;\n   if(auth){panel.hidden=true;password.value="";pending=false;submit.disabled=false;return;}\n   if(pending){\n      if(d.running||d.ff516_login_busy)seenRunning=true;\n      if(!d.running && !d.ff516_login_busy && (seenRunning||performance.now()-started>2000)){\n         pending=false;submit.disabled=false;note.textContent=d.error||"Вход не подтверждён. Повторите попытку.";\n      }\n   }\n   if(!pending)submit.disabled=busy;\n };\n})();\n</script>\n\n\n<script>\nfunction ff518AccountState(d) {\n if (d.authenticated) {\n  el("ff516-login-panel").hidden = true;\n  el("ff516-password").value = "";\n  el("ff516-login-note").textContent = "";\n } else if (d.running || d.ff516_login_busy) {\n  el("ff516-login-note").textContent = "Подключаемся к Flashforge. Ожидаем ответ…";\n }\n}\n</script>\n\n\n<script>\n(() => {\n const words = {"Подтвердите, что стол очищен, а материалы совпадают. Задание начнёт печататься сразу.": "Confirm that the plate is clear and materials match. Printing will start immediately.", "DNS не смог найти сервер входа Flashforge. Проверьте подключение и повторите вход.": "Could not resolve Flashforge sign-in server. Check your connection and try again.", "Сервер входа Flashforge не найден через DNS и в резервном подключении.": "Could not resolve Flashforge server using either connection.", "Аккаунт подключён. Ожидаем данные от принтера": "Account connected. Waiting for printer data", "Отправка не подтверждена. Проверьте принтер.": "Submission not confirmed. Check printer.", "Сервер входа Flashforge не ответил вовремя.": "Flashforge sign-in server timed out.", "Удалить локальную авторизацию Flashforge?": "Remove the local Flashforge session and saved sign-in?", "Подключаемся к Flashforge. Ожидаем ответ…": "Connecting to Flashforge. Waiting for a response…", "Частота опроса не меняет скорость печати.": "Polling frequency does not change print speed.", "Проверка и отправка сохранённого задания…": "Checking and resubmitting saved job…", "Вход отклонён. Проверьте почту и пароль.": "Sign-in rejected. Check email and password.", "Вход не подтверждён. Повторите попытку.": "Sign-in was not confirmed. Try again.", "Выберите подтверждённый цвет Flashforge": "Select a supported Flashforge colour", "Вход выполнен. Ожидаем данные принтера": "Signed in. Waiting for printer data", "Неподдерживаемый протокол видеопотока": "Unsupported stream protocol", "Синхронизировать четыре головы с Orca": "Sync four toolheads with Orca", "Требуется вход в аккаунт Flashforge.": "Sign in to Flashforge.", "На этом Mac нет сохранённого входа.": "No saved sign-in on this Mac.", "Повторно отправить сохранённый 3MF": "Resubmit saved 3MF", "Нет подтверждённого полного архива": "No complete confirmed archive", "Повторная печать ещё не подключена": "Repeat printing unavailable", "Подключение к локальной камере...": "Connecting to local camera…", "Камера доступна. Запустите поток.": "Camera available. Start stream.", "Облачная команда ещё не проверена": "Cloud command has not been verified", "Ошибка команды. См. диагностику.": "Command failed. See diagnostics.", "Подключаемся к Flashforge Cloud": "Connecting to Flashforge Cloud", "Сохранено в Загрузки/Flashforge": "Saved to Downloads/Flashforge", "Последние 10 локальных отправок": "Last 10 submissions on this Mac", "Нет актуальных данных принтера": "No fresh printer data", "Получение локального адреса...": "Getting local address…", "Flashforge Cloud — диагностика": "Flashforge Cloud — diagnostics", "0 °C — отключение нагревателя": "0 °C turns heater off", "Локальная авторизация удалена": "Local session and saved sign-in removed", "Аккаунт и принтер подключены": "Account and printer connected", "Нет подтверждения сохранения": "Save was not confirmed", "Локальная камера недоступна.": "Local camera unavailable.", "Не удалось отправить запрос": "Could not send request", "Подключение через облако...": "Connecting through cloud…", "Ожидание адреса видеопотока": "Waiting for stream URL", "Воспроизведение остановлено": "Playback stopped", "Запомнить вход на этом Mac": "Remember sign-in on this Mac", "Ожидание актуальных данных": "Waiting for fresh data", "Свежие данные не поступают": "Fresh data is not arriving", "Локальная история отправок": "Local submission history", "Подключение к видеопотоку": "Connecting to stream", "Подготовка видеопотока...": "Preparing stream…", "Отменить текущее задание?": "Cancel current print?", "Забыть сохранённый вход": "Forget saved sign-in", "Принтер готов к печати": "Printer ready", "Температура и скорость": "Temperature and speed", "Ожидание первого кадра": "Waiting for first frame", "Нажмите Play на плеере": "Press Play in player", "Настройки материала T": "Material settings T", "Обновление интерфейса": "UI refresh", "Сохранить на принтере": "Save to printer", "Видеопоток недоступен": "Video stream unavailable", "Переподключение через": "Reconnecting in", "Недопустимое значение": "Invalid value", "Выполняется запрос...": "Request in progress…", "Принтер не подключён": "Printer disconnected", "Нет актуальной связи": "No current connection", "Не удалось сохранить": "Could not save", "Повторно отправить «": "Resubmit “", "Состояние неизвестно": "Unknown state", "Изменить температуру": "Change temperature", "Камера Creator 5 Pro": "Creator 5 Pro camera", "Ошибка декодирования": "Decoding error", "Команда отправляется": "Sending command", "Облако и авторизация": "Cloud and sign-in", "Управление принтером": "Printer controls", "Подключение / Cloud": "Connection / Cloud", "Экспорт журнала ZIP": "Export diagnostic ZIP", "Получение данных...": "Loading…", "Аккаунт Flashforge": "Flashforge account", "Настройки головы T": "Toolhead settings T", "Состояние принтера": "Printer status", "Сетевой агент Orca": "Orca printer agent", "Неизвестная ошибка": "Unknown error", "Команды управления": "Control commands", "Получить материалы": "Get materials", "Войти на этом Mac": "Sign in on this Mac", "Выйти из аккаунта": "Sign out", "Вход в Flashforge": "Sign in to Flashforge", "Электронная почта": "Email", "Подключить сессию": "Connect saved session", "Принтер подключён": "Printer connected", "Локальная история": "Local history", "Получение данных…": "Loading…", "Скачать и открыть": "Download and open", "Принято принтером": "Accepted by printer", "Печатающие головы": "Toolheads", "Остановить камеру": "Stop camera", "Остановить запись": "Stop recording", "Продолжить запись": "Resume recording", "Ошибка скачивания": "Download failed", "MQTT и телеметрия": "MQTT and telemetry", "Материал и цвет T": "Material and colour T", "Вход не выполнен": "Signed out", "Последние данные": "Last known data", "последние данные": "last known data", "Настройки C5 Pro": "C5 Pro settings", "Настройки головы": "Toolhead settings", "История отправок": "Submission history", "Расчётное время:": "Estimated duration:", "Запустить камеру": "Start camera", "Вход в аккаунт…": "Signing in…", "Ожидание данных": "Waiting for data", "Не подтверждено": "Unconfirmed", "Камера принтера": "Printer camera", "Запустить поток": "Start stream", "Источник камеры": "Camera source", "Перемещение XYZ": "XYZ movement", "Данные переданы": "Data sent", "Данные получены": "Data received", "Выбранный цвет:": "Selected colour:", "Переход в паузу": "Pausing", "Подключение...": "Connecting…", "Выключить свет": "Turn light off", "Сетевая ошибка": "Network error", "Не подключено": "Disconnected", "Создание ZIP…": "Creating ZIP…", "Включить свет": "Turn light on", "Свет выключен": "Light off", "Подключение…": "Connecting…", "По умолчанию": "Defaults", "Файлы печати": "Print files", "Без названия": "Untitled", "Свет включён": "Light on", "Локальный IP": "Local IP", "Подключение": "Connection", "Отключиться": "Disconnect", "Сохранение…": "Saving…", "Список пуст": "No files", "Скачивание:": "Downloading:", "Температура": "Temperature", "Буферизация": "Buffering", "Все события": "All events", "Вентиляторы": "Fans", "Не загружен": "Not loaded", "Опрос MQTT": "MQTT polling", "Сохранено:": "Saved:", "Не удалось": "Failed", "О принтере": "About printer", "Экструдеры": "Toolheads", "Остановить": "Stop", "Продолжить": "Resume", "Калибровки": "Calibrations", "Калибровка": "Calibration", "Настройки": "Settings", "Сохранить": "Save", "Сохранено": "Saved", "Таймлапсы": "Timelapses", "Повторить": "Repeat", "Осталось:": "Remaining:", "Освещение": "Lighting", "Применить": "Apply", "Выключена": "Off", "Завершено": "Completed", "сек назад": "seconds ago", "Прошивка": "Firmware", "Голова T": "Toolhead T", "Скорость": "Speed", "Материал": "Material", "Отменено": "Cancelled", "Закрыть": "Close", "Скачать": "Download", "Принято": "Accepted", "Сейчас:": "Current:", "Прошло:": "Elapsed:", "Ошибка:": "Error:", "История": "History", "Пароль": "Password", "Архив:": "Archive:", "Модель": "Model", "Камера": "Chamber", "Ошибки": "Errors", "Ошибка": "Error", "Отмена": "Cancel", "Печать": "Printing", "Нагрев": "Heating", "Войти": "Sign in", "Файлы": "Files", "Цель:": "Target:", "Слой:": "Layer:", "Пауза": "Pause", "Занят": "Busy", "Готов": "Ready", "Стол": "Bed", "Цвет": "Colour", "сек": "s", "мин": "min", "мс": "ms", "ч ": "h "};\n let language = "ru";\n const originals = new WeakMap(), attributes = new WeakMap();\n const selector = document.createElement("select");\n selector.id = "ff-language";\n selector.setAttribute("aria-label", "Language / Язык");\n selector.innerHTML = \'<option value="ru">Русский</option><option value="en">English</option>\';\n const label = document.createElement("label");\n label.textContent = "Language / Язык ";\n label.appendChild(selector);\n ff515Settings.insertBefore(label, ff515Settings.children[1]);\n const pattern = new RegExp("Подтвердите,\\\\ что\\\\ стол\\\\ очищен,\\\\ а\\\\ материалы\\\\ совпадают\\\\.\\\\ Задание\\\\ начнёт\\\\ печататься\\\\ сразу\\\\.|DNS\\\\ не\\\\ смог\\\\ найти\\\\ сервер\\\\ входа\\\\ Flashforge\\\\.\\\\ Проверьте\\\\ подключение\\\\ и\\\\ повторите\\\\ вход\\\\.|Сервер\\\\ входа\\\\ Flashforge\\\\ не\\\\ найден\\\\ через\\\\ DNS\\\\ и\\\\ в\\\\ резервном\\\\ подключении\\\\.|Аккаунт\\\\ подключён\\\\.\\\\ Ожидаем\\\\ данные\\\\ от\\\\ принтера|Отправка\\\\ не\\\\ подтверждена\\\\.\\\\ Проверьте\\\\ принтер\\\\.|Сервер\\\\ входа\\\\ Flashforge\\\\ не\\\\ ответил\\\\ вовремя\\\\.|Удалить\\\\ локальную\\\\ авторизацию\\\\ Flashforge\\\\?|Подключаемся\\\\ к\\\\ Flashforge\\\\.\\\\ Ожидаем\\\\ ответ…|Частота\\\\ опроса\\\\ не\\\\ меняет\\\\ скорость\\\\ печати\\\\.|Проверка\\\\ и\\\\ отправка\\\\ сохранённого\\\\ задания…|Вход\\\\ отклонён\\\\.\\\\ Проверьте\\\\ почту\\\\ и\\\\ пароль\\\\.|Вход\\\\ не\\\\ подтверждён\\\\.\\\\ Повторите\\\\ попытку\\\\.|Выберите\\\\ подтверждённый\\\\ цвет\\\\ Flashforge|Вход\\\\ выполнен\\\\.\\\\ Ожидаем\\\\ данные\\\\ принтера|Неподдерживаемый\\\\ протокол\\\\ видеопотока|Синхронизировать\\\\ четыре\\\\ головы\\\\ с\\\\ Orca|Требуется\\\\ вход\\\\ в\\\\ аккаунт\\\\ Flashforge\\\\.|На\\\\ этом\\\\ Mac\\\\ нет\\\\ сохранённого\\\\ входа\\\\.|Повторно\\\\ отправить\\\\ сохранённый\\\\ 3MF|Нет\\\\ подтверждённого\\\\ полного\\\\ архива|Повторная\\\\ печать\\\\ ещё\\\\ не\\\\ подключена|Подключение\\\\ к\\\\ локальной\\\\ камере\\\\.\\\\.\\\\.|Камера\\\\ доступна\\\\.\\\\ Запустите\\\\ поток\\\\.|Облачная\\\\ команда\\\\ ещё\\\\ не\\\\ проверена|Ошибка\\\\ команды\\\\.\\\\ См\\\\.\\\\ диагностику\\\\.|Подключаемся\\\\ к\\\\ Flashforge\\\\ Cloud|Сохранено\\\\ в\\\\ Загрузки/Flashforge|Последние\\\\ 10\\\\ локальных\\\\ отправок|Нет\\\\ актуальных\\\\ данных\\\\ принтера|Получение\\\\ локального\\\\ адреса\\\\.\\\\.\\\\.|Flashforge\\\\ Cloud\\\\ —\\\\ диагностика|0\\\\ °C\\\\ —\\\\ отключение\\\\ нагревателя|Локальная\\\\ авторизация\\\\ удалена|Аккаунт\\\\ и\\\\ принтер\\\\ подключены|Нет\\\\ подтверждения\\\\ сохранения|Локальная\\\\ камера\\\\ недоступна\\\\.|Не\\\\ удалось\\\\ отправить\\\\ запрос|Подключение\\\\ через\\\\ облако\\\\.\\\\.\\\\.|Ожидание\\\\ адреса\\\\ видеопотока|Воспроизведение\\\\ остановлено|Запомнить\\\\ вход\\\\ на\\\\ этом\\\\ Mac|Ожидание\\\\ актуальных\\\\ данных|Свежие\\\\ данные\\\\ не\\\\ поступают|Локальная\\\\ история\\\\ отправок|Подключение\\\\ к\\\\ видеопотоку|Подготовка\\\\ видеопотока\\\\.\\\\.\\\\.|Отменить\\\\ текущее\\\\ задание\\\\?|Забыть\\\\ сохранённый\\\\ вход|Принтер\\\\ готов\\\\ к\\\\ печати|Температура\\\\ и\\\\ скорость|Ожидание\\\\ первого\\\\ кадра|Нажмите\\\\ Play\\\\ на\\\\ плеере|Настройки\\\\ материала\\\\ T|Обновление\\\\ интерфейса|Сохранить\\\\ на\\\\ принтере|Видеопоток\\\\ недоступен|Переподключение\\\\ через|Недопустимое\\\\ значение|Выполняется\\\\ запрос\\\\.\\\\.\\\\.|Принтер\\\\ не\\\\ подключён|Нет\\\\ актуальной\\\\ связи|Не\\\\ удалось\\\\ сохранить|Повторно\\\\ отправить\\\\ «|Состояние\\\\ неизвестно|Изменить\\\\ температуру|Камера\\\\ Creator\\\\ 5\\\\ Pro|Ошибка\\\\ декодирования|Команда\\\\ отправляется|Облако\\\\ и\\\\ авторизация|Управление\\\\ принтером|Подключение\\\\ /\\\\ Cloud|Экспорт\\\\ журнала\\\\ ZIP|Получение\\\\ данных\\\\.\\\\.\\\\.|Аккаунт\\\\ Flashforge|Настройки\\\\ головы\\\\ T|Состояние\\\\ принтера|Сетевой\\\\ агент\\\\ Orca|Неизвестная\\\\ ошибка|Команды\\\\ управления|Получить\\\\ материалы|Войти\\\\ на\\\\ этом\\\\ Mac|Выйти\\\\ из\\\\ аккаунта|Вход\\\\ в\\\\ Flashforge|Электронная\\\\ почта|Подключить\\\\ сессию|Принтер\\\\ подключён|Локальная\\\\ история|Получение\\\\ данных…|Скачать\\\\ и\\\\ открыть|Принято\\\\ принтером|Печатающие\\\\ головы|Остановить\\\\ камеру|Остановить\\\\ запись|Продолжить\\\\ запись|Ошибка\\\\ скачивания|MQTT\\\\ и\\\\ телеметрия|Материал\\\\ и\\\\ цвет\\\\ T|Вход\\\\ не\\\\ выполнен|Последние\\\\ данные|последние\\\\ данные|Настройки\\\\ C5\\\\ Pro|Настройки\\\\ головы|История\\\\ отправок|Расчётное\\\\ время:|Запустить\\\\ камеру|Вход\\\\ в\\\\ аккаунт…|Ожидание\\\\ данных|Не\\\\ подтверждено|Камера\\\\ принтера|Запустить\\\\ поток|Источник\\\\ камеры|Перемещение\\\\ XYZ|Данные\\\\ переданы|Данные\\\\ получены|Выбранный\\\\ цвет:|Переход\\\\ в\\\\ паузу|Подключение\\\\.\\\\.\\\\.|Выключить\\\\ свет|Сетевая\\\\ ошибка|Не\\\\ подключено|Создание\\\\ ZIP…|Включить\\\\ свет|Свет\\\\ выключен|Подключение…|По\\\\ умолчанию|Файлы\\\\ печати|Без\\\\ названия|Свет\\\\ включён|Локальный\\\\ IP|Подключение|Отключиться|Сохранение…|Список\\\\ пуст|Скачивание:|Температура|Буферизация|Все\\\\ события|Вентиляторы|Не\\\\ загружен|Опрос\\\\ MQTT|Сохранено:|Не\\\\ удалось|О\\\\ принтере|Экструдеры|Остановить|Продолжить|Калибровки|Калибровка|Настройки|Сохранить|Сохранено|Таймлапсы|Повторить|Осталось:|Освещение|Применить|Выключена|Завершено|сек\\\\ назад|Прошивка|Голова\\\\ T|Скорость|Материал|Отменено|Закрыть|Скачать|Принято|Сейчас:|Прошло:|Ошибка:|История|Пароль|Архив:|Модель|Камера|Ошибки|Ошибка|Отмена|Печать|Нагрев|Войти|Файлы|Цель:|Слой:|Пауза|Занят|Готов|Стол|Цвет|(?<![А-Яа-яЁё])сек(?![А-Яа-яЁё])|(?<![А-Яа-яЁё])мин(?![А-Яа-яЁё])|(?<![А-Яа-яЁё])мс(?![А-Яа-яЁё])|(?<![А-Яа-яЁё])ч\\\\ (?![А-Яа-яЁё])", "g");\n function translate(value) { return language === "en" ? value.replace(pattern, match => words[match]) : value; }\n function visit(root) {\n  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);\n  let node;\n  while ((node = walker.nextNode())) {\n   if (node.parentElement?.closest("script,style,textarea,input,.file-name,#list-status,#ff517-export-status,#trace-log")) continue;\n   const old = originals.get(node);\n   const source = old && node.nodeValue === old.last ? old.source : node.nodeValue;\n   const next = translate(source);\n   originals.set(node, {source:source,last:next});\n   if(node.nodeValue !== next) node.nodeValue = next;\n  }\n  for(const element of root.querySelectorAll?.("[title],[aria-label],[placeholder]") || []) {\n   let cache = attributes.get(element) || {};\n   for(const name of ["title","aria-label","placeholder"]) {\n    if(!element.hasAttribute(name)) continue;\n    const value = element.getAttribute(name), old = cache[name];\n    const source = old && value === old.last ? old.source : value;\n    const next = translate(source);\n    cache[name] = {source:source,last:next};\n    if(value !== next) element.setAttribute(name,next);\n   }\n   attributes.set(element,cache);\n  }\n  document.documentElement.lang = language;\n }\n const observer = new MutationObserver(() => {\n  observer.disconnect();\n  visit(document.body);\n  observe();\n });\n function observe() {\n  observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:["title","aria-label","placeholder"]});\n }\n observe();\n function setLanguage(value) {\n  const next = value === "en" ? "en" : "ru";\n  selector.value = next;\n  if(language === next) return;\n  language=next; visit(document.body);\n }\n selector.onchange = () => {\n  setLanguage(selector.value);\n  window.orca.postMessage({type:"ff_language",language:selector.value});\n };\n const previous = ff515RenderSettings;\n ff515RenderSettings = function(d) {\n  previous(d);\n  if(d.settings) setLanguage(d.settings.language);\n };\n})();\n</script>\n\n</body>\n</html>\n'


import csv
import re

pa = orca.printer_agent
LOCAL_HOST = "127.0.0.1"
UNSUPPORTED = -7010

_ACTIVE_PAGE = None


def fresh_state():

    page = _ACTIVE_PAGE

    if page is None or page.lib is None:
        return None

    try:

        d = json.loads(page.lib.ff_snapshot())

        age = time.time() - float(
            d.get("updated", 0)
        )

        if not d.get("authenticated"):
            return None

        if not 0 <= age <= _FF_STALE_SECONDS:
            return None

        d["connected"] = True

        return d

    except Exception as exc:

        _record(
            "ERROR",
            "Native state: " + type(exc).__name__
        )

        return None



def _ff514_original_native_action(lib, payload):
    import os
    import json

    request = json.loads(payload)

    if request.get("cmd") != "upload_probe":
        return lib.ff_action(payload)

    live = request.get("live") is True

    settings = {
        "FLASHNETWORK_UPLOAD_ONLY": "1"
    }

    settings["FLASHNETWORK_PRINT_ENABLE"] = "1" if live else "0"

    previous = {
        key: os.environ.get(key)
        for key in settings
    }

    try:
        for key, value in settings.items():
            os.environ[key] = value

        _record(
            "PRINT",
            "Native cloud submission enabled"
            if live else "Upload-only diagnostic"
        )

        return lib.ff_action(payload)

    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

        _record(
            "PRINT",
            "Native submission permissions restored"
        )




def _ff511_wait(page, envelope, update_fn, cancel_fn):
    import ctypes

    lib = page.lib

    for name in ("ff511_begin", "ff511_end", "ff511_cancel"):
        fn = getattr(lib, name)
        fn.argtypes = []
        fn.restype = (
            ctypes.c_int
            if name == "ff511_begin"
            else None
        )

    lib.ff511_progress.argtypes = [
        ctypes.POINTER(ctypes.c_longlong),
        ctypes.POINTER(ctypes.c_longlong)
    ]
    lib.ff511_progress.restype = ctypes.c_int

    if lib.ff511_begin() != 0:
        raise RuntimeError("Another upload is active")

    sent = ctypes.c_longlong()
    total = ctypes.c_longlong()

    last_percent = -1
    cancelled_upload = False

    def notify(percent, message):
        nonlocal update_fn

        if update_fn is None:
            return

        try:
            update_fn(1, percent, message)
        except Exception as exc:
            _record(
                "ERROR",
                "Orca progress callback: " +
                type(exc).__name__ + ": " + str(exc)
            )
            update_fn = None

    def check_cancel():
        nonlocal cancelled_upload

        if cancelled_upload or cancel_fn is None:
            return

        try:
            requested = bool(cancel_fn())
        except Exception:
            requested = True

        if requested:
            cancelled_upload = True
            lib.ff511_cancel()
            _record("PRINT", "Upload cancellation requested")

    def progress():
        nonlocal last_percent

        stage = lib.ff511_progress(
            ctypes.byref(sent),
            ctypes.byref(total)
        )

        if stage == 1 and total.value > 0:

            percent = min(
                99,
                max(0, sent.value * 100 // total.value)
            )

            msg = (
                f"Загрузка: {sent.value / 1048576:.2f}"
                f" / {total.value / 1048576:.2f} МБ"
            )

        elif stage == 2:
            percent = 99
            msg = "Создание задания"

        elif stage == 3:
            percent = 99
            msg = "Подтверждение"

        elif stage == 4:
            percent = 100
            msg = "Принято"

        else:
            return

        signature = (stage, percent)

        if signature == last_percent:
            return

        last_percent = signature

        if not cancelled_upload or stage == 4:
            notify(percent, msg)

        _record(
            "PRINT",
            f"PROGRESS stage={stage}; percent={percent}"
        )

    try:
        check_cancel()

        if cancelled_upload:
            return {"rc": -2301}

        notify(0, "Подготовка")

        page.commands.put_nowait(envelope)

        while not envelope["done"].wait(0.1):

            check_cancel()
            progress()

            worker = getattr(page, "worker", None)

            if worker is not None and not worker.is_alive():
                raise RuntimeError("Cloud worker stopped")

        progress()

        return envelope["result"] or {}

    finally:
        lib.ff511_end()




def _ff514_name(value):
    import unicodedata
    import re

    value = unicodedata.normalize(
        "NFC", str(value or "")
    )

    value = re.sub(
        r'\.(?:gcode|3mf)$',
        "", value, flags=re.I
    )

    value = re.sub(
        r'[<>:"/\\|?*\x00-\x1f\x7f]',
        "_", value
    ).strip(" .")

    while len(value.encode("utf-8")) > 100:
        value = value[:-1]

    return (value.rstrip(" .") or "Object") + ".3mf"


def _ff514_json(path, data):
    import json
    import os

    tmp = path.with_suffix(path.suffix + ".tmp")

    tmp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            default=str
        ),
        encoding="utf-8"
    )

    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _ff514_root():
    folder = _FF_PROJECT_HOME / "PrintHistory"

    folder.mkdir(
        mode=0o700,
        parents=True,
        exist_ok=True
    )

    return folder


def _ff514_prune():
    import shutil

    folders = sorted(
        (
            p for p in _ff514_root().iterdir()
            if p.is_dir()
            and not p.is_symlink()
            and p.name.startswith("job-")
            and (p / ".ff-history").is_file()
            and (p / "result.json").is_file()
        ),
        key=lambda p: p.name,
        reverse=True
    )

    for p in folders[10:]:
        shutil.rmtree(p)


def _ff514_capture(params, envelope):
    from pathlib import Path
    from datetime import datetime
    import shutil
    import hashlib
    import zipfile
    import json
    import uuid

    req = envelope["request"]

    project = str(
        getattr(params, "project_name", "") or ""
    )

    name = _ff514_name(project)

    req["name"] = name

    identifier = (
        "job-" +
        datetime.now().strftime(
            "%Y%m%d-%H%M%S-%f"
        ) +
        "-" + uuid.uuid4().hex[:8]
    )

    folder = _ff514_root() / identifier

    folder.mkdir(mode=0o700)

    (folder / ".ff-history").write_text("1")

    try:
        source = Path(req["file"])
        thumb = Path(req["thumb"])

        archive = folder / "original.3mf"

        shutil.copy2(source, archive)
        shutil.copy2(thumb, folder / "preview.png")

        digest = hashlib.sha256()

        with archive.open("rb") as f:
            for chunk in iter(
                lambda: f.read(1048576), b""
            ):
                digest.update(chunk)

        plate = int(req.get("plate", 1))

        if plate < 1:
            raise RuntimeError("Invalid archive plate")

        wanted = {
            f"Metadata/plate_{plate}.gcode",
            "Metadata/slice_info.config",
            "Metadata/model_settings.config",
            "Metadata/project_settings.config",
            f"Metadata/filament_settings_{plate}.config"
        }

        with zipfile.ZipFile(archive) as z:
            for entry in wanted:
                if entry not in z.namelist():
                    continue

                target = folder / Path(entry).name

                with z.open(entry) as src:
                    with target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

        fields = (
            "project_name",
            "plate_index",
            "connection_type",
            "ams_mapping",
            "ams_mapping2",
            "ams_mapping_info",
            "nozzle_mapping",
            "nozzles_info",
            "task_bed_leveling",
            "task_flow_cali",
            "task_vibration_cali",
            "task_layer_inspect",
            "task_record_timelapse",
            "task_use_ams",
            "auto_bed_leveling",
            "auto_flow_cali",
            "auto_offset_cali"
        )

        data = {}

        for key in fields:
            value = getattr(params, key, None)

            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except Exception:
                    pass

            data[key] = value

        _ff514_json(
            folder / "orca_params.json",
            data
        )

        allowed = (
            "cmd", "name", "live", "plate",
            "mapping", "gcode_md5",
            "gcode_size", "thumb_md5",
            "thumb_size", "leveling",
            "flow", "inspection", "timelapse",
            "use_ms", "repeat_history"
        )

        _ff514_json(
            folder / "agent_request.json",
            {
                key: req[key]
                for key in allowed
                if key in req
            }
        )

        _ff514_json(
            folder / "manifest.json",
            {
                "project": project,
                "filename": name,
                "created": datetime.now().isoformat(),
                "sha256": digest.hexdigest(),
                "bytes": archive.stat().st_size,
                "plugin": _FF_VERSION,
                "flashnetwork": "0.25",
                "plate": plate
            }
        )

        try:
            settings = _ff517_print_settings(folder, plate)
            _ff514_json(folder / "print_settings.json", settings)
            _ff517_journal("job_settings", {
                "job_id": identifier, "filename": name, "plate": plate,
                "mapping": req.get("mapping"),
                "print_options": {key: req[key] for key in ("leveling", "flow", "inspection", "timelapse", "use_ms") if key in req},
                "settings": settings
            })
        except (OSError, ValueError) as exc:
            _record("ERROR", "Print settings: " + type(exc).__name__)

        _record("PRINT", "Job filename: " + name)

        _record(
            "PRINT",
            "History saved: " + identifier
        )

        return folder

    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _ff514_diag(lib):
    import json

    try:
        raw = lib.ff_diag_snapshot()
        return json.loads(raw) if raw else []
    except Exception:
        return []


def _ff514_wait(
    page, envelope, update_fn, cancel_fn, params
):
    from datetime import datetime
    import re

    folder = None
    outcome = None

    try:
        folder = _ff514_capture(params, envelope)

        envelope["request"]["_ff514_history"] = str(folder)

    except Exception as exc:
        _record(
            "ERROR",
            "History capture: " + type(exc).__name__
        )

    previous = _ff514_diag(page.lib)

    baseline = max(
        (
            int(row.get("id", 0))
            for row in previous
            if isinstance(row, dict)
        ),
        default=0
    )

    try:
        outcome = _ff511_wait(
            page, envelope, update_fn, cancel_fn
        )

        return outcome

    finally:
        _ff515_finish_history(folder, page, baseline, outcome)


def _ff515_finish_history(folder, page, baseline, outcome):
    from datetime import datetime
    if folder is not None:

        try:
            entries = []

            for row in _ff514_diag(page.lib):

                if not isinstance(row, dict):
                    continue

                if int(row.get("id", 0)) <= baseline:
                    continue

                category = str(
                    row.get("category", "")
                )

                if category not in (
                    "PRINT", "ERROR", "CMD",
                    "HTTPS", "MQTT"
                ):
                    continue

                message = _ff517_safe_message(row.get("message", ""))

                entries.append({
                    "id": row.get("id"),
                    "timestamp": row.get("timestamp"),
                    "category": category,
                    "message": message
                })

            _ff514_json(
                folder / "diagnostics.json",
                entries
            )

            result = (
                outcome
                if isinstance(outcome, dict)
                else {}
            )

            _ff514_json(
                folder / "result.json",
                {
                    "rc": result.get("rc"),
                    "acknowledged": (
                        result.get("rc") == 0
                    ),
                    "finished": (
                        datetime.now().isoformat()
                    ),
                    "create_payload_saved": (
                        folder /
                        "cloud_create_job.json"
                    ).exists(),
                    "mqtt_payload_saved": (
                        folder /
                        "mqtt_start_job.json"
                    ).exists()
                }
            )

            _ff517_journal("job_submission", {
                "job_id": folder.name, "rc": result.get("rc"),
                "acknowledged": result.get("rc") == 0
            })
            _ff514_prune()

        except Exception as exc:
            _record(
                "ERROR",
                "History finalization: " +
                type(exc).__name__
            )


def _ff_native_action(lib, payload):
    import json
    import os
    from pathlib import Path

    request = json.loads(payload)

    folder = request.pop("_ff514_history", None)

    if request.get("cmd") != "upload_probe" or not folder:
        return _ff514_original_native_action(
            lib, payload
        )

    key = "FF514_HISTORY_DIR"
    previous = os.environ.get(key)

    try:
        location = Path(folder).resolve()

        if location.parent != _ff514_root().resolve():
            raise RuntimeError("Invalid history folder")

        os.environ[key] = str(location)

        return _ff514_original_native_action(
            lib,
            json.dumps(request).encode("utf-8")
        )

    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous



def capture_print(params, cancel_fn=None, update_fn=None):

    import os
    if os.environ.get("FF_OPTIONS_PROBE") == "1":
        _record("PRINT", "Options probe only")
        for key in (
            "task_bed_leveling",
            "task_flow_cali",
            "task_record_timelapse",
            "auto_bed_leveling",
            "auto_flow_cali"
        ):
            _record("PRINT", key + "=" +
                str(getattr(params, key, None)))
        return -18
    
    import tempfile
    import zipfile
    import threading
    import queue
    from pathlib import Path

    try:
        page = _ACTIVE_PAGE

        if not page or not page._running():
            raise RuntimeError("Cloud worker not ready")

        if page.action_busy:
            raise RuntimeError("Cloud worker busy")

        source = Path(str(params.filename))
        plate = int(params.plate_index)

        if not source.is_file():
            raise RuntimeError("3MF not found")

        if plate < 1:
            raise RuntimeError("Invalid plate")

        with tempfile.TemporaryDirectory(
            prefix="ff-upload-"
        ) as directory:

            thumb = Path(directory) / "preview.png"

            with zipfile.ZipFile(source) as archive:

                png_name = f"Metadata/plate_{plate}.png"
                gcode_name = f"Metadata/plate_{plate}.gcode"

                if gcode_name not in archive.namelist():
                    raise RuntimeError("Missing G-code")

                info = archive.getinfo(png_name)

                if not 0 < info.file_size < 20000000:
                    raise RuntimeError("Invalid PNG size")

                png = archive.read(png_name)

                if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise RuntimeError("Invalid PNG")

                thumb.write_bytes(png)

            _record("PRINT", "3MF archive validated")
            _record("PRINT", "PNG extracted")

            if callable(cancel_fn) and cancel_fn():
                return -18


            import os
            import json
            import hashlib
            import xml.etree.ElementTree as ET
            import uuid

            live = os.environ.get("FF_LIVE_TEST", "1") == "1"
            extra = {}
            job_name = "Orca-upload-test.3mf"

            if live:

                if plate != 1:
                    raise RuntimeError(
                        "Initial test supports plate 1 only"
                    )

                def decode(value):
                    return (
                        json.loads(value)
                        if isinstance(value, str)
                        else value
                    )

                slots = decode(params.ams_mapping)
                info = decode(params.ams_mapping_info)

                def rgb(value):
                    value = str(value).lstrip("#")
                    if len(value) not in (6, 8):
                        raise RuntimeError("Invalid color")
                    int(value, 16)
                    return "#" + value[:6].upper()

                with zipfile.ZipFile(source) as archive:
                    xml = ET.fromstring(
                        archive.read(
                            "Metadata/slice_info.config"
                        )
                    )

                model = xml.find(
                    ".//metadata[@key='printer_model_id']"
                )

                if (
                    model is None or
                    model.get("value") !=
                    "Flashforge-Creator-5-Pro"
                ):
                    raise RuntimeError("Wrong printer model")

                rows = []

                for f in xml.findall(".//filament"):

                    index = int(f.get("id")) - 1
                    tool = int(f.get("group_id"))

                    if not 0 <= tool <= 3:
                        raise RuntimeError("Invalid tool")

                    if index != tool:
                        raise RuntimeError(
                            "Non-identity tool mapping"
                        )

                    if not 0 <= index < len(slots):
                        raise RuntimeError(
                            "Missing material slot"
                        )

                    slot = int(slots[index])

                    if slot != tool:
                        raise RuntimeError(
                            "Physical tool remapping blocked"
                        )

                    color = rgb(f.get("color"))

                    matching = [
                        x for x in info
                        if int(x.get("ams", -1)) == slot
                        and rgb(x.get("sourceColor")) == color
                    ]

                    if len(matching) != 1:
                        raise RuntimeError(
                            "Ambiguous material mapping"
                        )

                    entry = matching[0]

                    if entry["filamentType"] != f.get("type"):
                        raise RuntimeError(
                            "Material type mismatch"
                        )

                    rows.append({
                        "tool": tool,
                        "slot": slot + 1,
                        "material": f.get("type"),
                        "source": color,
                        "target": rgb(entry["targetColor"])
                    })

                if not rows or len(rows) > 4:
                    raise RuntimeError("Invalid tool count")

                if len({r["tool"] for r in rows}) != len(rows):
                    raise RuntimeError("Duplicate tool")

                with source.open("rb") as file:
                    digest = hashlib.md5()

                    for chunk in iter(
                        lambda: file.read(1048576), b""
                    ):
                        digest.update(chunk)

                job_name = _ff514_name(params.project_name)

                extra = {
                    "live": True,
                    "device": str(params.dev_id),
                    "plate": plate,
                    "mapping": rows,
                    "gcode_md5": digest.hexdigest(),
                    "gcode_size": source.stat().st_size,
                    "thumb_md5": hashlib.md5(png).hexdigest(),
                    "thumb_size": len(png),
                    "leveling": bool(params.task_bed_leveling),
                    "flow": bool(params.task_flow_cali),
                    "inspection": bool(params.task_layer_inspect),
                    "timelapse": bool(params.task_record_timelapse),
                    "use_ms": bool(params.task_use_ams)
                }

                _record("PRINT", "LIVE TEST PREPARED")


            envelope = {
                "_ff_upload_probe": True,
                "done": threading.Event(),
                "request": {
                    "cmd": "upload_probe",
                    "file": str(source),
                    "thumb": str(thumb),
                    "name": job_name,
                    **extra
                },
                "result": None
            }

            result = _ff514_wait(page, envelope, update_fn, cancel_fn, params=params)
            rc = result.get("rc", -1)

            _record("PRINT", "Cloud submission rc=" + str(rc))

            if rc == 0 and live:
                _record("PRINT", "CLOUD JOB ACKNOWLEDGED")
                return 0
            if rc == 0:
                _record("PRINT", "UPLOAD ONLY PASSED")
            else:
                _record("PRINT", "UPLOAD VERIFIED; NO PRINT" if rc == -2300 else "SUBMISSION FAILED: " + str(rc))

            if rc == 3002:
                return -2060  # Orca upload timeout.
            if rc != -2301:
                return -1

    except Exception as exc:
        _record(
            "PRINT",
            "Upload probe error: " +
            type(exc).__name__ + ": " + str(exc)
        )

    # Do not report a real print as successful.
    return -18



_FF515_DEFAULTS = {"mqtt_ms": 1000, "ui_ms": 500, "language": "ru"}


def _ff515_config(raw):
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raw = {}
    result = dict(_FF515_DEFAULTS)
    if raw.get("language") in ("ru", "en"):
        result["language"] = raw["language"]
    for key, choices in (("mqtt_ms", (500,1000,2000,5000)),
                         ("ui_ms", (250,500,1000))):
        value = raw.get(key)
        if type(value) is int and value in choices:
            result[key] = value
    return result


def _ff515_apply_config(page, config):
    page._ff515_config = dict(config)
    if page.lib is not None:
        setter = page.lib.ff515_set_mqtt_interval
        setter.argtypes = [ctypes.c_int]
        setter.restype = ctypes.c_int
        if setter(config["mqtt_ms"]) != 0:
            raise RuntimeError("MQTT interval rejected")


def _ff515_history_dir(identifier):
    import re
    if not isinstance(identifier, str) or not re.fullmatch(
        r"job-\d{8}-\d{6}-\d{6}-[0-9a-f]{8}", identifier
    ):
        raise ValueError("Invalid archive ID")
    root = _ff514_root().resolve()
    folder = root / identifier
    if folder.is_symlink() or not folder.is_dir() or not (folder / ".ff-history").is_file():
        raise ValueError("Archive missing")
    return folder


def _ff515_read(folder, filename):
    path = folder / filename
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2000000:
        raise ValueError("Invalid archive metadata")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid archive metadata")
    return data


def _ff515_history():
    items = []
    for folder in sorted(_ff514_root().iterdir(), reverse=True):
        if not folder.name.startswith("job-"):
            continue
        try:
            folder = _ff515_history_dir(folder.name)
            manifest = _ff515_read(folder, "manifest.json")
            try:
                result = _ff515_read(folder, "result.json")
            except Exception:
                result = {}
            try:
                req = _ff515_read(folder, "agent_request.json")
            except Exception:
                req = {}
            mapping = req.get("mapping", [])
            if not isinstance(mapping, list): mapping = []
            files = ["original.3mf", "preview.png", "manifest.json", "orca_params.json", "agent_request.json",
                     "slice_info.config", "result.json", "cloud_create_job.json", "mqtt_start_job.json"]
            files.append(f"plate_{manifest.get('plate', 1)}.gcode")
            if (folder / "print_settings.json").is_file():
                files.append("print_settings.json")
            present = [f for f in files if (folder/f).is_file() and not (folder/f).is_symlink()]
            acknowledged = result.get("rc") == 0 and result.get("acknowledged") is True
            items.append({"id":folder.name,"name":str(manifest.get("filename", "Без названия")),
                          "created":str(manifest.get("created", "")), "rc":result.get("rc"),
                          "acknowledged":acknowledged, "files":present,"expected":len(files),
                          "mapping":[{k:r.get(k) for k in ("slot","material","target")} for r in mapping if isinstance(r,dict)],
                          "can_repeat":acknowledged and req.get("live") is True and req.get("plate")==1
                              and bool(mapping) and all(f in present for f in ("original.3mf","preview.png","agent_request.json","orca_params.json","manifest.json","result.json"))})
            if len(items) >= 10: break
        except Exception as exc:
            _record("ERROR", "History index: " + type(exc).__name__)
    return {"rc":0,"kind":"history","items":items}


def _ff515_check_repeat(folder, state):
    import hashlib
    import zipfile
    import xml.etree.ElementTree as ET
    if not state or not state.get("mqtt") or state.get("status") != "ready" or state.get("material_action") != 0:
        raise ValueError("Принтер не готов")
    manifest = _ff515_read(folder,"manifest.json")
    previous = _ff515_read(folder,"result.json")
    req = _ff515_read(folder,"agent_request.json")
    params = _ff515_read(folder,"orca_params.json")
    if previous.get("rc") != 0 or previous.get("acknowledged") is not True or req.get("live") is not True or req.get("plate") != 1:
        raise ValueError("Нет подтверждённой отправки")
    if req.get("name") != manifest.get("filename") or _ff514_name(params.get("project_name")) != req.get("name"):
        raise ValueError("Имя задания не совпадает")
    archive = folder / "original.3mf"
    thumb = folder / "preview.png"
    if any(p.is_symlink() or not p.is_file() for p in (archive,thumb)):
        raise ValueError("Файлы задания отсутствуют")
    if archive.stat().st_size != req.get("gcode_size") or archive.stat().st_size != manifest.get("bytes"):
        raise ValueError("Размер 3MF не совпадает")
    sha = hashlib.sha256(); md5 = hashlib.md5()
    with archive.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            sha.update(chunk); md5.update(chunk)
    if sha.hexdigest() != manifest.get("sha256") or md5.hexdigest() != req.get("gcode_md5"):
        raise ValueError("Контрольная сумма 3MF не совпадает")
    if not 0 < thumb.stat().st_size < 20000000:
        raise ValueError("Некорректное превью")
    png=thumb.read_bytes()
    if len(png)!=req.get("thumb_size") or hashlib.md5(png).hexdigest()!=req.get("thumb_md5") or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Контрольная сумма превью не совпадает")
    with zipfile.ZipFile(archive) as z:
        if "Metadata/plate_1.gcode" not in z.namelist() or z.read("Metadata/plate_1.png") != png:
            raise ValueError("Неверное содержимое 3MF")
        x=ET.fromstring(z.read("Metadata/slice_info.config"))
    model=x.find(".//metadata[@key='printer_model_id']")
    if model is None or model.get("value")!="Flashforge-Creator-5-Pro":
        raise ValueError("Неверная модель принтера")
    def color(v):
        v=str(v).lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}(?:[0-9A-F]{2})?",v): raise ValueError("Неверный цвет")
        return "#"+v[:6]
    actual={}
    for f in x.findall(".//filament"):
        tool=int(f.get("group_id")); index=int(f.get("id"))-1
        if not 0<=tool<=3 or tool!=index or tool in actual: raise ValueError("Неверное соответствие головок")
        actual[tool]=(f.get("type"),color(f.get("color")))
    rows=req.get("mapping")
    if not isinstance(rows,list) or not 1<=len(rows)<=4 or len(rows)!=len(actual):
        raise ValueError("Неверное число головок")
    used=set()
    for r in rows:
        t=r["tool"]; slot=r["slot"]
        if type(t) is not int or type(slot) is not int or t not in actual or slot!=t+1 or t in used:
            raise ValueError("Неверное соответствие головок")
        used.add(t)
        if actual[t]!=(r["material"],color(r["source"])): raise ValueError("Материал архива не совпадает")
        current=state.get("tools",{}).get("T"+str(slot),{})
        if current.get("present") is not True or str(current.get("material","")).upper()!=r["material"].upper() or color(current.get("color"))!=color(r["target"]):
            raise ValueError("Материал или цвет T"+str(slot)+" изменился")
    for key in ("leveling","flow","inspection","timelapse","use_ms"):
        if type(req.get(key)) is not bool: raise ValueError("Некорректные флаги задания")
    return req, params, archive, thumb


def _ff515_repeat(page, identifier):
    from types import SimpleNamespace
    folder=None; baseline=0; outcome=None; acquired=False
    lib=page.lib
    try:
        if page.stop_event.is_set(): raise ValueError("Принтер отключается")
        selected=_ff_active_agent
        if not selected or not getattr(selected,"selected",""):
            raise ValueError("Выберите Creator 5 Pro Cloud")
        source=_ff515_history_dir(identifier)
        refresh=json.loads(lib.ff_action(b'{"cmd":"refresh"}'))
        if refresh.get("rc")!=0: raise ValueError("Нет актуального состояния")
        req,params,archive,thumb=_ff515_check_repeat(source,fresh_state())
        lib.ff511_begin.argtypes=[]; lib.ff511_begin.restype=ctypes.c_int
        lib.ff511_end.argtypes=[]; lib.ff511_end.restype=None
        if lib.ff511_begin()!=0: raise ValueError("Другая отправка уже выполняется")
        acquired=True
        req=dict(req,cmd="upload_probe",file=str(archive),thumb=str(thumb),
                 device=str(selected.selected),repeat_history=True)
        folder=_ff514_capture(SimpleNamespace(**params),{"request":req})
        req["_ff514_history"]=str(folder)
        baseline=max((int(r.get("id",0)) for r in _ff514_diag(lib) if isinstance(r,dict)),default=0)
        if page.stop_event.is_set(): raise ValueError("Принтер отключается")
        outcome=json.loads(_ff_native_action(lib,json.dumps(req).encode()))
        rc=outcome.get("rc",-1)
        message = ("Задание принято принтером" if rc == 0 else
                   "Принтер занят или материалы изменились" if rc == -2316 else
                   "Отправка не подтверждена. Проверьте принтер; не повторяйте автоматически.")
        return {"rc":rc,"kind":"repeat_history","message":message}
    except Exception as exc:
        outcome={"rc":-1}
        _record("ERROR", "Archive repeat: "+type(exc).__name__)
        return {"rc":-1,"kind":"repeat_history","message":str(exc) if isinstance(exc,ValueError) else "Ошибка повторной отправки. См. диагностику."}
    finally:
        if acquired: lib.ff511_end()
        _ff515_finish_history(folder,page,baseline,outcome)


# ===== v0.5.16: explicit Flashforge account sign-in =====
class _FF516LoginError(Exception):
    pass


def _ff516_request_token(username, password, native=None):
    import http.client
    import socket
    import ssl
    from urllib.parse import urlencode, quote
    # The factory 1.7.24 library sends an empty POST with these query parameters.
    # Never log the request URL or response body. TLS verification is mandatory.
    params = urlencode({"grant_type":"password", "scope":"*", "password_type":"password",
                        "client_id":"9157eef8-14fe-4791-8b70-3bef0d4e0070",
                        "username":username, "password":password}, quote_via=quote, safe="*")
    conn = http.client.HTTPSConnection("auth.voxelshare.com", 443, timeout=15,
                                      context=ssl.create_default_context())
    try:
        try:
            conn.request("POST", "/oauth/token?" + params, body=b"", headers={
                "Accept": "application/json", "Accept-Language": "en-US",
                "User-Agent": "FlashNetwork/3.5.0"})
            response = conn.getresponse()
            status = response.status
            body = response.read(1024*1024+1)
        except socket.gaierror:
            if native is None:
                raise
            _record("AUTH", "Python DNS failed; trying native HTTPS")
            buffer = ctypes.create_string_buffer(1024*1024+2)
            http = ctypes.c_long()
            try:
                rc = native(params.encode("ascii"), buffer, ctypes.sizeof(buffer), ctypes.byref(http))
                _record("AUTH", f"Native HTTPS result={rc}; HTTP={http.value}")
                if rc == 6:
                    raise _FF516LoginError("Сервер входа Flashforge не найден через DNS и в резервном подключении.")
                if rc == 28:
                    raise _FF516LoginError("Сервер входа Flashforge не ответил вовремя.")
                if rc:
                    raise _FF516LoginError(f"Ошибка защищённого соединения с Flashforge (код {rc}).")
                status, body = http.value, buffer.value
            finally:
                ctypes.memset(buffer, 0, ctypes.sizeof(buffer))
        if len(body) > 1024*1024:
            raise _FF516LoginError("Слишком большой ответ сервера")
        try:
            result = json.loads(body)
        except (ValueError, UnicodeError):
            raise _FF516LoginError("Сервис вернул неожиданный ответ (HTTP %d)" % status) from None
        if not isinstance(result, dict):
            raise _FF516LoginError("Некорректный ответ авторизации")
        error = result.get("error")
        if error in ("invalid_grant", "invalid_validation") or status == 401:
            raise _FF516LoginError("Вход отклонён. Проверьте почту и пароль.")
        if status != 200 or error:
            raise _FF516LoginError("Сервис отклонил вход (HTTP %d)" % status)
        token = result.get("access_token")
        if not isinstance(token, str) or not token or any(c in token for c in "\r\n\x00"):
            raise _FF516LoginError("Сервис не выдал токен доступа")
        return token
    except _FF516LoginError:
        raise
    except socket.gaierror:
        raise _FF516LoginError("DNS не смог найти сервер входа Flashforge. Проверьте подключение и повторите вход.") from None
    except TimeoutError:
        raise _FF516LoginError("Сервер входа Flashforge не ответил вовремя. Повторите попытку.") from None
    except ssl.SSLError:
        raise _FF516LoginError("Не удалось установить защищённое соединение с Flashforge.") from None
    except Exception as exc:
        # Do not expose exception text: it can contain request details.
        raise _FF516LoginError("Ошибка соединения с Flashforge: " + type(exc).__name__) from None
    finally:
        conn.close()


class FlashforgePage(
    orca.pages.PagesPluginCapabilityBase
):

    def __init__(self):
        super().__init__()

        global _ACTIVE_PAGE
        _ACTIVE_PAGE = self
        self.lib = None
        self.worker = None
        self.stop_event = threading.Event()

        self.started_once = False
        self.logging_out = False
        self._ff516_login_busy = False
        self._remembered_login = False
        self._ff516_auth_required = False
        self.worker_error = ""
        self.commands = queue.Queue(maxsize=1)
        self.action_busy = False
        self.action_result = None
        self.action_counter = 0
        self._ff515_config = dict(_FF515_DEFAULTS)
        self._ff515_settings_feedback = None
        self._ff517_last_state = None
        self._ff517_native_id = 0
        self._ff517_export_feedback = None
        self._ff517_export_busy = False

    def get_default_config(self):
        return dict(_FF515_DEFAULTS)

    def get_name(self):
        return "Flashforge"

    def get_ui(self):
        return PAGE

    def _load_library(self):

        if self.lib is not None:
            return

        lib = ctypes.CDLL(DIRECT_LIBRARY)

        for name in (
            "ff_open",
            "ff_tick",
            "ff_forget_token"
        ):
            fn = getattr(lib, name)
            fn.argtypes = []
            fn.restype = ctypes.c_int

        for name in (
            "ff_close",
            "ff_request_stop"
        ):
            fn = getattr(lib, name)
            fn.argtypes = []
            fn.restype = None

        lib.ff_store_token.argtypes = [ctypes.c_char_p]
        lib.ff_store_token.restype = ctypes.c_int

        lib.ff_snapshot.argtypes = []
        lib.ff_snapshot.restype = ctypes.c_char_p

        lib.ff_action.argtypes = [ctypes.c_char_p]
        lib.ff_action.restype = ctypes.c_char_p

        lib.ff_diag_snapshot.argtypes = []
        lib.ff_diag_snapshot.restype = ctypes.c_char_p

        lib.ff_store_remembered_login.argtypes = [ctypes.c_char_p]
        lib.ff_store_remembered_login.restype = ctypes.c_int
        lib.ff_read_remembered_login.argtypes = [ctypes.POINTER(ctypes.c_char), ctypes.c_size_t]
        lib.ff_read_remembered_login.restype = ctypes.c_int
        lib.ff_has_remembered_login.argtypes = []
        lib.ff_has_remembered_login.restype = ctypes.c_int
        lib.ff_forget_remembered_login.argtypes = []
        lib.ff_forget_remembered_login.restype = ctypes.c_int
        native = getattr(lib, "ff_login_https", None)
        if native is not None:
            native.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_char),
                               ctypes.c_size_t, ctypes.POINTER(ctypes.c_long)]
            native.restype = ctypes.c_int
        self.lib = lib
        _ff515_apply_config(self, self._ff515_config)

        _record("AUTH", "Native library loaded")

    def _saved_login(self):
        buffer = ctypes.create_string_buffer(8192)
        try:
            rc = self.lib.ff_read_remembered_login(buffer, ctypes.sizeof(buffer))
            if rc == -25300:
                self._remembered_login = False
                return None
            if rc:
                raise _FF516LoginError(f"Связка ключей недоступна (код {rc}).")
            login = json.loads(buffer.value)
            self._remembered_login = True
            return login["username"], login["password"]
        finally:
            ctypes.memset(buffer, 0, ctypes.sizeof(buffer))

    def _authenticate(self, login):
        token = _ff516_request_token(*login, native=getattr(self.lib, "ff_login_https", None))
        if self.stop_event.is_set():
            return False
        rc = self.lib.ff_store_token(token.encode("utf-8"))
        if rc:
            raise _FF516LoginError(f"Не удалось сохранить сессию (код {rc}).")
        _record("AUTH", "Cloud session renewed")
        return True

    def _open_session(self):
        for attempt in range(3):
            if self.stop_event.is_set():
                return -1
            rc = self.lib.ff_open()
            if rc != 3002 or attempt == 2:
                return rc
            delay = (2, 5)[attempt]
            _record("AUTH", f"Cloud connection timed out; retry {attempt + 2}/3 in {delay}s")
            if self.stop_event.wait(delay):
                return -1
        return rc

    def _run(self, forget_only=False, login=None, saved_only=False):
        sampling_stop = threading.Event()
        sampler = None

        def sample_telemetry():
            while not sampling_stop.is_set():
                _ff517_sample(self)
                sampling_stop.wait(5)

        try:
            self._load_library()

            if not forget_only:

                if self.stop_event.is_set():
                    return

                has_login = getattr(self.lib, "ff_has_remembered_login", None)
                if has_login:
                    self._remembered_login = has_login() == 0
                renewed = False
                try:
                    if login is not None:
                        username, password, remember = login
                        if not self._authenticate((username, password)):
                            return
                        renewed = True
                        if remember:
                            data = json.dumps({"username": username, "password": password}, ensure_ascii=False)
                            rc = self.lib.ff_store_remembered_login(data.encode("utf-8"))
                        else:
                            rc = self.lib.ff_forget_remembered_login()
                        if rc:
                            self.worker_error = f"Не удалось изменить сохранённый вход (код {rc})."
                        else:
                            self._remembered_login = remember
                    elif saved_only:
                        saved = self._saved_login()
                        if not saved:
                            raise _FF516LoginError("На этом Mac нет сохранённого входа.")
                        if not self._authenticate(saved):
                            return
                        renewed = True
                    rc = self._open_session()
                    if rc in (2001, -25300) and not renewed and not self.stop_event.is_set():
                        saved = self._saved_login()
                        if saved and self._authenticate(saved):
                            renewed = True
                            rc = self._open_session()
                finally:
                    login = saved = username = password = data = None
                    self._ff516_login_busy = False

                if rc:
                    self._ff516_auth_required = rc in (2001, -25300)
                    if self._ff516_auth_required:
                        self.worker_error = "Требуется вход в аккаунт Flashforge."
                    else:
                        native_state = json.loads(self.lib.ff_snapshot())
                        self.worker_error = _ff_cloud_error(native_state.get("error"), rc)
                    _record("AUTH", self.worker_error)
                    return
                self._ff516_auth_required = False

                sampler = threading.Thread(target=sample_telemetry, daemon=True)
                sampler.start()
                while not self.stop_event.is_set():

                    try:
                        request = self.commands.get_nowait()
                    except queue.Empty:
                        request = None

                    if (
                        isinstance(request, dict)
                        and request.get("_ff_upload_probe")
                    ):
                        envelope = request
                        request = None

                        try:
                            envelope["result"] = json.loads(
                                _ff_native_action(self.lib, 
                                    json.dumps(
                                        envelope["request"]
                                    ).encode()
                                )
                            )
                        except Exception as exc:
                            envelope["result"] = {
                                "rc": -1,
                                "message": type(exc).__name__
                            }
                        finally:
                            envelope["done"].set()

                    if request is not None:

                        try:
                            if request.get("cmd") == "repeat_history":
                                result = _ff515_repeat(self, request.get("id"))
                            else:
                                result = json.loads(
                                    _ff_native_action(self.lib,
                                        json.dumps(request).encode()
                                    )
                                )

                        except Exception as exc:
                            result = {
                                "rc": -1,
                                "message": type(exc).__name__
                            }

                        self.action_counter += 1
                        if isinstance(request, dict) and request.get("cmd") == "temperature":
                            result["request_id"] = request.get("request_id")
                            result["kind"] = "temperature"
                            result["heater"] = request.get("heater")
                        result["id"] = self.action_counter
                        self.action_result = result
                        self.action_busy = False


                    rc = self.lib.ff_tick()

                    if rc:
                        if rc == 2001 and not renewed and not self.stop_event.is_set():
                            saved = self._saved_login()
                            if saved:
                                renewed = True
                                try:
                                    if self._authenticate(saved) and self._open_session() == 0:
                                        continue
                                finally:
                                    saved = None
                        if rc == 2001:
                            self._ff516_auth_required = True
                            self.worker_error = "Требуется вход в аккаунт Flashforge"
                        break

                    self.stop_event.wait(0.5)

        except _FF516LoginError as exc:
            self._ff516_auth_required = True
            self.worker_error = str(exc)
        except Exception as exc:
            self.worker_error = f"Сбой облачного подключения ({type(exc).__name__})."
        finally:
            sampling_stop.set()
            if sampler is not None:
                sampler.join()

            if self.lib:

                self.lib.ff_close()
                _ff517_sample(self, force=True)

                if self.logging_out:

                    rc = self.lib.ff_forget_token()
                    forget_rc = self.lib.ff_forget_remembered_login()
                    if not forget_rc:
                        self._remembered_login = False
                    rc = rc or forget_rc

                    self.worker_error = (
                        "Локальная авторизация удалена"
                        if rc == 0
                        else "Keychain error: " + str(rc)
                    )

            self._ff516_login_busy = False
            self.logging_out = False

    def _running(self):

        return (
            self.worker is not None and
            self.worker.is_alive()
        )

    def _start(self, forget_only=False, login=None, saved_only=False):

        if self._running():
            return

        self.worker_error = ""
        self._ff516_login_busy = login is not None or saved_only

        while not self.commands.empty():
            try:
                self.commands.get_nowait()
            except queue.Empty:
                break

        self.action_busy = False
        self.action_result = None
        self.stop_event.clear()

        self.worker = threading.Thread(
            target=self._run,
            args=(forget_only, login, saved_only),
            name="FlashforgeCloudDirect",
            daemon=True
        )

        _record("AUTH", "Cloud worker starting")
        self.worker.start()

    def _stop(self):

        _record("AUTH", "Cloud worker stop requested")
        self.stop_event.set()

        if self.lib:
            self.lib.ff_request_stop()

    def _state(self):

        result = {}

        if self.lib:
            try:
                result = json.loads(
                    self.lib.ff_snapshot()
                )
            except Exception:
                pass

        result["running"] = self._running()
        result["action_busy"] = self.action_busy
        result["action_result"] = self.action_result
        result["settings"] = dict(self._ff515_config)
        result["settings_feedback"] = self._ff515_settings_feedback
        result["export_feedback"] = self._ff517_export_feedback
        result["export_busy"] = self._ff517_export_busy
        result["telemetry_state"] = _ff517_telemetry_state(result, time.time())

        result["logging_out"] = self.logging_out
        result["remembered_login"] = self._remembered_login
        result["ff516_login_busy"] = self._ff516_login_busy
        result["ff516_auth_required"] = self._ff516_auth_required

        native_error = result.get("error")
        if result["running"] and not result.get("authenticated") and self._ff516_login_busy:
            native_error = ""
        if self._ff516_auth_required and not result["running"] and not self.worker_error:
            native_error = "Требуется вход в аккаунт Flashforge."
        result["error"] = self.worker_error or _ff_cloud_error(native_error)


        result["lan_ip"] = ""

        if self.lib:

            try:
                self.lib.ff_lan_ip.argtypes = []
                self.lib.ff_lan_ip.restype = ctypes.c_char_p

                raw = self.lib.ff_lan_ip()

                if raw:
                    result["lan_ip"] = raw.decode(
                        "utf-8", errors="replace"
                    )

            except Exception:
                pass

        return result

    def on_message(self, data):

        if not isinstance(data, dict):
            return

        kind = data.get("type")

        if kind == "ready":

            if not self.started_once:

                self.started_once = True

                self._start()

        elif kind == "ff517_export" and not self._ff517_export_busy:
            self._ff517_export_busy = True
            self._ff517_export_feedback = None

            def export():
                try:
                    path = _ff517_export(data.get("job_id"))
                    self._ff517_export_feedback = {"ok": True, "message": path}
                except Exception as exc:
                    self._ff517_export_feedback = {
                        "ok": False, "message": "Не удалось создать ZIP"
                    }
                    _record("ERROR", "ZIP export: " + type(exc).__name__)
                finally:
                    self._ff517_export_busy = False

            threading.Thread(target=export, daemon=True).start()

        elif kind == "ff_language":
            if data.get("language") in ("ru", "en"):
                config = dict(self._ff515_config, language=data["language"])
                try:
                    if not self.save_config(json.dumps(config)):
                        raise RuntimeError("Settings not saved")
                    self._ff515_config = config
                except Exception:
                    self.worker_error = "Не удалось сохранить язык / Could not save language"
        elif kind == "ff515_settings":
            try:
                values = dict(self._ff515_config)
                values.update(data.get("config", {}))
                config = _ff515_config(values)
                if not self.save_config(json.dumps(config)):
                    raise RuntimeError("Settings not saved")
                _ff515_apply_config(self, config)
                self._ff515_settings_feedback = {"id":data.get("id"), "ok":True}
                _record("UI", "Settings saved")
            except Exception as exc:
                self._ff515_settings_feedback = {"id":data.get("id"), "ok":False}
                _record("ERROR", "Settings: " + type(exc).__name__)

        elif kind == "action" and isinstance(data.get("request"), dict) and data["request"].get("cmd") == "history":
            try:
                result = _ff515_history()
            except OSError:
                result = {"rc": -1, "kind": "history", "message": "История недоступна"}
            self.action_counter += 1
            self.action_result = {**result, "id": self.action_counter}

        elif kind == "action":

            request = data.get("request")

            if (
                isinstance(request, dict)
                and request.get("cmd") in {
                    "material", "temperature", "light", "camera",
                    "job", "refresh",
                    "files", "timelapses", "download_video",
                    "repeat_history"
                }
                and self._running()
                and not self.stop_event.is_set()
                and not self.action_busy
                and self._state().get("authenticated")
                and (request["cmd"] not in {"material", "temperature", "light", "job", "repeat_history"}
                     or self._state()["telemetry_state"] == "fresh")
            ):

                self.action_busy = True

                try:
                    self.commands.put_nowait(request)
                except queue.Full:
                    self.action_busy = False

        elif kind == "ff516_login":
            if not self._running() and not self.logging_out and not self._state().get("authenticated"):
                username = data.get("username")
                password = data.get("password")
                if (isinstance(username, str) and isinstance(password, str)
                        and 0 < len(username.strip()) <= 320 and 0 < len(password) <= 1024):
                    self._start(login=(username.strip(), password, data.get("remember") is True))
                else:
                    self.worker_error = "Введите почту и пароль"
            # Never include credentials in a response or diagnostics.
        elif kind == "ff_saved_login":
            if not self._running() and not self.logging_out:
                self._start(saved_only=True)
        elif kind == "ff_forget_login" and self.lib and not self._ff516_login_busy:
            rc = self.lib.ff_forget_remembered_login()
            if rc:
                self.worker_error = f"Не удалось удалить сохранённый вход (код {rc})."
            else:
                self._remembered_login = False
                self.worker_error = ""
        elif kind == "connect":
            if not self._ff516_auth_required:
                self._start()

        elif kind == "disconnect":
            self._stop()

        elif kind == "logout":

            self.logging_out = True
            self._ff516_auth_required = True

            if self._running():

                self._stop()

            else:

                self._start(forget_only=True)

        state = self._state()

        with _py_diag_lock:
            journal = list(_py_diag)

        if self.lib:

            try:

                for entry in json.loads(
                    self.lib.ff_diag_snapshot()
                ):

                    entry["origin"] = "native"
                    entry["message"] = _ff517_safe_message(entry.get("message", ""))
                    journal.append(entry)

            except Exception:
                pass

        state["diagnostics"] = sorted(
            journal,
            key=lambda entry: entry["timestamp"]
        )

        self.post_message(state)

    def on_unload(self):

        self._stop()

        if self._running():

            self.worker.join()


def current_filament_ids():
    result = []

    try:
        bundle = orca.host.preset_bundle()

        raw = str(
            bundle.full_config_value(
                "filament_ids"
            ) or ""
        )

        ids = next(csv.reader(
            [raw], delimiter=";"
        ))

        presets = bundle.current_filament_presets()

        for preset, fid in zip(presets, ids):

            material = str(
                preset.config_value("filament_type")
            ).strip('"').split(";")[0].upper()

            result.append(
                (material, fid.strip('"'))
            )

    except Exception:
        pass

    return result

def filament_payload(state):

    selected = current_filament_ids()

    trays = []
    bits = 0

    for i in range(4):

        tool = state.get("tools", {}).get(
            f"T{i+1}", {}
        )

        present = bool(tool.get("present"))

        material = str(
            tool.get("material", "")
        ).upper()

        color = str(
            tool.get("color", "")
        ).lstrip("#").upper()

        if not re.fullmatch(
            r"[0-9A-F]{6}", color
        ):
            return None

        fid = ""

        if present:
            bits |= 1 << i

            # Prefer the currently selected profile
            # for the same slot and material type.
            if i < len(selected):
                if selected[i][0] == material:
                    fid = selected[i][1]

            if not fid:
                fid = next((
                    f for m, f in selected
                    if m == material and f
                ), "")

            if not fid:
                fid = "FF_" + material

        entry = {
            "id": str(i),
            "tag_uid": "0000000000000000",
            "tray_type": material if present else "",
            "tray_info_idx": fid,
            "tray_color": color + "FF"
                if present else "00000000"
        }

        if not present:
            entry["tray_slot_placeholder"] = "1"

        trays.append(entry)

    _ff_payload = {
        "print": {
            "command": "push_status",
            "msg": 0,
            "printer_type": "Flashforge-Creator-5-Pro",
            "flashforge_c5_pro": {
                "tools": state.get("tools", {}),
                "active_slot": state.get("active_slot"),
            },
            "ams": {
                "ams": [{
                    "id": "0",
                    "info": "0002",
                    "tray": trays
                }],
                "ams_exist_bits": "1",
                "tray_exist_bits": format(bits, "X")
            },
            "sdcard": True
        }
    }
    _ff_report = _ff_payload["print"]
    _ff_report["support_bed_leveling"] = 1
    _ff_report["support_flow_calibration"] = True
    _ff_report["support_timelapse"] = True
    _ff_report["home_flag"] = (
        (int(_ff_report.get("home_flag", 0))
         & ~(3 << 8))
        | (1 << 8)
        | (1 << 15)
        | (1 << 16)
    )
    return _ff_payload

class FlashforgeCloudAgent(pa.PrinterAgentBase):

    def __init__(self):
        super().__init__()
        self.callbacks = {}
        self.selected = ""

    def get_name(self):
        return "Flashforge Cloud ARM64"

    def get_agent_info(self):
        return pa.AgentInfo(
            "flashforge_cloud_arm64",
            "Flashforge Cloud",
            "0.5.15",
            "Creator 5 Pro native cloud agent"
        )

    def _store(self, key, fn):
        self.callbacks[key] = fn
        return 0

    def set_server_callback(self, fn):
        return self._store("server", fn)

    def set_on_ssdp_msg_fn(self, fn):
        return self._store("discovery", fn)

    def set_on_printer_connected_fn(self, fn):
        return self._store("connected", fn)

    def set_on_subscribe_failure_fn(self, fn):
        return self._store("subscribe_failure", fn)

    def set_on_message_fn(self, fn):
        return self._store("message", fn)

    def set_on_user_message_fn(self, fn):
        return self._store("user_message", fn)

    def set_on_local_connect_fn(self, fn):
        return self._store("local_connect", fn)

    def set_on_local_message_fn(self, fn):
        return self._store("local_message", fn)

    def set_queue_on_main_fn(self, fn):
        return self._store("main", fn)


    def start_discovery(self, start, sending):

        if not start:
            return True

        d = fresh_state()

        if not d:
            return True

        fn = self.callbacks.get("discovery")

        if fn:
            fn(json.dumps({
                "dev_id": LOCAL_HOST,
                "dev_name": "Flashforge Creator 5 Pro",
                "dev_ip": LOCAL_HOST,
                "dev_type": "Flashforge-Creator-5-Pro",
                "dev_signal": "0",
                "connect_type": "lan",
                "bind_state": "free"
            }))

        return True

    def get_user_selected_machine(self):
        return self.selected

    def set_user_selected_machine(self, dev_id):
        self.selected = dev_id
        return 0


    def connect_printer(self, params):

        host = str(params.host).split(":")[0]

        if host != LOCAL_HOST:
            return UNSUPPORTED

        if not fresh_state():
            return -1

        self.selected = (
            str(params.dev_id) or LOCAL_HOST
        )

        fn = self.callbacks.get("local_connect")

        if fn:
            fn(0, self.selected, "Cloud backend")

        fn = self.callbacks.get("connected")

        if fn:
            fn(self.selected)

        self.fetch_filament_info(
            self.selected,
            pa.FilamentSyncMode.Pull
        )

        return 0

    def disconnect_printer(self):

        self.selected = ""
        return 0

    def send_message(
        self, dev_id, json_str, qos, flag
    ):
        return self._handle_host_message(
            dev_id, json_str
        )

    def send_message_to_printer(
        self, dev_id, json_str, qos, flag
    ):
        return self._handle_host_message(
            dev_id, json_str
        )

    def _handle_host_message(
        self, dev_id, json_str
    ):
        import sys

        try:
            msg = json.loads(json_str)

            if str(dev_id).split(":")[0] != LOCAL_HOST:
                return -7010

            state = fresh_state()

            if not state:
                print(
                    "[FF HOST] No fresh telemetry",
                    file=sys.stderr,
                    flush=True
                )
                return -1

            callback = self.callbacks.get(
                "local_message"
            )

            if not callback:
                return -1

            pushing = msg.get("pushing", {})
            info = msg.get("info", {})
            system = msg.get("system", {})

            if pushing.get("command") in ("pushall", "start"):

                payload = filament_payload(state)

                if not payload:
                    return -1

                report = payload["print"]

                status = state.get("status", "")

                report["gcode_state"] = {
                    "ready": "IDLE",
                    "printing": "RUNNING",
                    "heating": "PREPARE",
                    "pause": "PAUSE",
                    "pausing": "PAUSE",
                    "completed": "FINISH",
                    "cancel": "FAILED",
                    "error": "FAILED"
                }.get(status, "UNKNOWN")

                report["mc_percent"] = max(
                    0, min(100, round(
                        state.get("progress", 0)
                    ))
                )

                report["layer_num"] = int(
                    state.get("layer", 0)
                )

                report["total_layer_num"] = int(
                    state.get("layers", 0)
                )

                bed = state.get("bed", {})

                if "actual" in bed:
                    report["bed_temper"] = (
                        bed["actual"]
                    )

                if "target" in bed:
                    report["bed_target_temper"] = (
                        bed["target"]
                    )

                tools = state.get("tools", {})
                slot = state.get("active_slot")
                tool = tools.get(f"T{slot}") or tools.get("T1", {})
                for source, target in (("actual", "nozzle_temper"),
                                       ("target", "nozzle_target_temper")):
                    if source in tool:
                        report[target] = tool[source]

                chamber = state.get("chamber", {})
                if "actual" in chamber:
                    report["chamber_temper"] = chamber["actual"]

                speed = state.get("speed")
                if isinstance(speed, (int, float)) and speed > 0:
                    report["spd_mag"] = round(speed)

                if state.get("has_job"):
                    filename = state.get("filename")
                    if isinstance(filename, str) and filename:
                        report["gcode_file"] = filename
                        report["subtask_name"] = filename
                    elapsed, total = state.get("duration"), state.get("estimated")
                    if isinstance(elapsed, (int, float)) and isinstance(total, (int, float)) and total > 0:
                        report["mc_remaining_time"] = max(0, int((total - elapsed + 59) // 60))

                callback(
                    dev_id,
                    json.dumps(payload)
                )

                print(
                    "[FF HOST] pushing." + pushing.get("command", "") + " OK",
                    file=sys.stderr,
                    flush=True
                )

                return 0

            if info.get("command") == "get_version":

                # Last confirmed firmware from the
                # real device detail test.
                version = state.get("firmware", "")

                callback(
                    dev_id,
                    json.dumps({
                        "info": {
                            "command": "get_version",
                            "result": "success",
                            "module": [{
                                "name": "ota",
                                "sw_ver": version,
                                "product_name":
                                    "Flashforge Creator 5 Pro"
                            }]
                        }
                    })
                )

                print(
                    "[FF HOST] get_version OK",
                    file=sys.stderr,
                    flush=True
                )

                return 0

            if system.get("command") == "get_access_code":

                # Orca's default placeholder for
                # our localhost transport.
                # Not a Flashforge credential.

                callback(
                    dev_id,
                    json.dumps({
                        "system": {
                            "command": "get_access_code",
                            "access_code": "88888888"
                        }
                    })
                )

                print(
                    "[FF HOST] Local bridge access",
                    file=sys.stderr,
                    flush=True
                )

                return 0

            # No physical control commands are
            # forwarded by this compatibility layer.

            print(
                "[FF HOST] Unsupported control",
                file=sys.stderr,
                flush=True
            )

            return -7010

        except Exception as exc:
            print(
                "[FF HOST] Error:",
                type(exc).__name__,
                file=sys.stderr,
                flush=True
            )
            return -1


    def start_print(
        self, params, update_fn, cancel_fn, wait_fn
    ):
        return capture_print(params, cancel_fn, update_fn=update_fn)

    def start_local_print(
        self, params, update_fn, cancel_fn
    ):
        return capture_print(params, cancel_fn, update_fn=update_fn)

    def start_local_print_with_record(
        self, params, update_fn, cancel_fn, wait_fn
    ):
        return capture_print(params, cancel_fn, update_fn=update_fn)

    def start_send_gcode_to_sdcard(
        self, params, update_fn, cancel_fn, wait_fn
    ):
        from pathlib import Path

        if (
            getattr(params, "project_name", "") == "verify_job"
            and Path(str(params.filename)).name
                == "check_access_code.txt"
            and getattr(params, "connection_type", "") == "lan"
        ):
            device = str(getattr(params, "dev_id", ""))
            selected = str(self.selected or "")

            if (
                selected
                and device == selected
                and device.split(":")[0] == LOCAL_HOST
                and fresh_state()
            ):
                _record(
                    "PRINT",
                    "Virtual bridge verification OK"
                )
                return 0

            _record(
                "PRINT",
                "Virtual bridge verification rejected"
            )
            return -1

        return capture_print(params, cancel_fn, update_fn=update_fn)

    def start_sdcard_print(
        self, params, update_fn, cancel_fn
    ):
        return UNSUPPORTED

    def bind_detect(self, dev_ip, sec_link, detect):
        return UNSUPPORTED

    def check_cert(self):
        return UNSUPPORTED

    def ping_bind(self, ping_code):
        return UNSUPPORTED

    def bind(
        self, dev_ip, dev_id, dev_model,
        sec_link, timezone, improved, update_fn
    ):
        return UNSUPPORTED

    def unbind(self, dev_id):
        return UNSUPPORTED

    def request_bind_ticket(self):
        return (UNSUPPORTED, "")


    def get_filament_sync_mode(self):
        return pa.FilamentSyncMode.Pull

    def fetch_filament_info(
        self, dev_id, sync_mode=None
    ):

        if not self.selected or dev_id != self.selected:
            return False

        d = fresh_state()

        if not d:
            return False

        payload = filament_payload(d)

        fn = self.callbacks.get("local_message")

        if not payload or not fn:
            return False

        fn(dev_id, json.dumps(payload))

        print("[FF SYNC] Four toolheads reported")

        return True


    def get_camera_stream_mode(self):
        return pa.CameraStreamMode.None_


def _diagnostic_wrapper(name, original):

    @wraps(original)
    def wrapped(*args, **kwargs):

        _record("AGENT", name + " called")

        try:

            result = original(*args, **kwargs)

            if isinstance(result, (int, bool)):

                _record(
                    "AGENT",
                    name + " result=" + str(result)
                )

            else:

                _record(
                    "AGENT",
                    name + " returned " +
                    type(result).__name__
                )

            return result

        except Exception as exc:

            _record(
                "ERROR",
                name + ": " +
                type(exc).__name__
            )

            raise

    return wrapped

for _method in (
    "connect_printer",
    "disconnect_printer",
    "send_message",
    "send_message_to_printer",
    "fetch_filament_info",
    "start_print",
    "start_local_print",
    "start_sdcard_print"
):

    _original = getattr(
        FlashforgeCloudAgent,
        _method,
        None
    )

    if callable(_original):

        setattr(
            FlashforgeCloudAgent,
            _method,
            _diagnostic_wrapper(
                _method,
                _original
            )
        )



_ff_active_agent = None

_ff_original_init = FlashforgeCloudAgent.__init__

def _ff_agent_init(self, *args, **kwargs):

    global _ff_active_agent

    _ff_original_init(self, *args, **kwargs)

    _ff_active_agent = self

FlashforgeCloudAgent.__init__ = _ff_agent_init


def _ff_sync_mode(self):

    return pa.FilamentSyncMode.Pull


def _ff_fetch_filament_info(
    self, dev_id, sync_mode=None
):

    _record("AGENT", "Filament synchronization requested")

    selected = str(
        getattr(self, "selected", "") or ""
    )

    if not selected or str(dev_id) != selected:

        _record(
            "ERROR",
            "Filament sync: target is not selected"
        )

        return False

    state = fresh_state()

    if not state:

        _record(
            "ERROR",
            "Filament sync: no fresh cloud state"
        )

        return False

    tools = state.get("tools", [])

    if len(tools) != 4:

        _record(
            "ERROR",
            "Filament sync: expected four heads"
        )

        return False

    try:

        payload = filament_payload(state)

        if isinstance(payload, str):
            payload = json.loads(payload)

        trays = payload["print"]["ams"]["ams"][0]["tray"]

        if len(trays) != 4:

            _record(
                "ERROR",
                "Filament sync: incorrect tray count"
            )

            return False

        callback = self.callbacks.get("local_message")

        if callback is None:

            _record(
                "ERROR",
                "Filament sync: Orca callback unavailable"
            )

            return False

        # Do not silently introduce fictitious
        # material profile IDs.

        for tray in trays:

            fid = str(
                tray.get("tray_info_idx", "")
            )

            if fid.startswith("FF_"):
                tray["tray_info_idx"] = ""

            _record(
                "AGENT",
                "Tray " +
                str(tray.get("id")) +
                ": " +
                str(tray.get("tray_type", "")) +
                " " +
                str(tray.get("tray_color", "")) +
                "; preset=" +
                str(tray.get("tray_info_idx", ""))
            )

        callback(
            dev_id,
            json.dumps(payload)
        )

        _record(
            "AGENT",
            "Four heads delivered to Orca device model"
        )

        return True

    except Exception as exc:

        _record(
            "ERROR",
            "Filament sync: " +
            type(exc).__name__
        )

        return False


FlashforgeCloudAgent.get_filament_sync_mode = _ff_sync_mode

FlashforgeCloudAgent.fetch_filament_info = (
    _ff_fetch_filament_info
)


# Also allow synchronization from the
# custom Flashforge dashboard.

_ff_original_message = FlashforgePage.on_message

def _ff_page_message(self, data):

    try:

        event = (
            json.loads(data)
            if isinstance(data, str)
            else data
        )

    except Exception:

        return _ff_original_message(self, data)

    if isinstance(event, dict):

        request = event.get("request", {})

        if (
            event.get("type") == "action"
            and isinstance(request, dict)
            and request.get("cmd") == "sync_materials"
        ):

            agent = _ff_active_agent

            if agent is None:

                _record(
                    "ERROR",
                    "Select Creator 5 Pro Cloud preset"
                )

                return

            selected = getattr(agent, "selected", "")

            result = agent.fetch_filament_info(selected)

            _record(
                "AGENT",
                "Dashboard sync result=" + str(result)
            )

            return

    return _ff_original_message(self, data)

FlashforgePage.on_message = _ff_page_message


# =============================
# ORCA PRINT JOB PARAMETERS
# =============================

def _ff_record_print_params(method, params):

    _record(
        "PRINT",
        "Orca called " + method
    )

    fields = (
        "project_name",
        "plate_index",
        "connection_type",
        "ams_mapping",
        "ams_mapping2",
        "ams_mapping_info",
        "nozzle_mapping",
        "nozzles_info",
        "task_bed_leveling",
        "task_flow_cali",
        "task_vibration_cali",
        "task_layer_inspect",
        "task_record_timelapse",
        "task_use_ams",
        "auto_bed_leveling",
        "auto_flow_cali",
        "auto_offset_cali"
    )

    for field in fields:

        try:
            value = getattr(params, field)
        except AttributeError:
            continue

        _record(
            "PRINT",
            field + "=" + str(value)[:3000]
        )

    try:

        import os
        import zipfile

        filename = params.filename

        _record(
            "PRINT",
            "File=" + os.path.basename(filename)
        )

        if os.path.isfile(filename):

            _record(
                "PRINT",
                "Bytes=" + str(os.path.getsize(filename))
            )

            if zipfile.is_zipfile(filename):

                with zipfile.ZipFile(filename) as archive:

                    for name in archive.namelist():

                        if (
                            name.lower().endswith(
                                (".gcode", ".png", ".config")
                            )
                        ):

                            _record(
                                "PRINT",
                                "Archive entry: " +
                                name[:250]
                            )

    except Exception as exc:

        _record(
            "ERROR",
            "Job archive inspection: " +
            type(exc).__name__
        )


def _ff_print_wrapper(method, original):

    def wrapped(self, params, *args, **kwargs):

        _ff_record_print_params(method, params)

        result = original(
            self, params, *args, **kwargs
        )

        _record(
            "PRINT",
            method + " returned " + str(result)
        )

        return result

    return wrapped


for _ff_method in (
    "start_print",
    "start_local_print",
    "start_local_print_with_record",
    "start_send_gcode_to_sdcard",
    "start_sdcard_print"
):

    _ff_original = getattr(
        FlashforgeCloudAgent,
        _ff_method,
        None
    )

    if callable(_ff_original):

        setattr(
            FlashforgeCloudAgent,
            _ff_method,
            _ff_print_wrapper(
                _ff_method,
                _ff_original
            )
        )




# Cloud connection and Orca device selection
# are separate lifecycle events.

def _ff_is_logical_host(value):

    value = str(value or "").strip()

    for prefix in ("http://", "https://"):

        if value.startswith(prefix):
            value = value[len(prefix):]

    return value.rstrip("/").split(":")[0] in (
        "127.0.0.1", "localhost"
    )


def _ff_live_callback(self, key):

    return getattr(
        self, "callbacks", {}
    ).get(key)


def _ff_complete_connection(self):

    target = getattr(
        self, "_ff_pending_device", ""
    )

    if not target:
        return False

    if not fresh_state():
        return False

    if not _ff_live_callback(
        self, "local_message"
    ):
        return False

    callback = _ff_live_callback(
        self, "local_connect"
    )

    if callback is None:
        return False

    if getattr(
        self, "_ff_connected_device", ""
    ) == target:

        return True

    self.selected = target
    self._ff_connected_device = target

    _record(
        "AGENT",
        "Cloud state ready; completing Orca connection"
    )

    try:

        callback(0, target, "")

        _record(
            "AGENT",
            "Orca connection callback delivered"
        )

        return True

    except Exception as exc:

        self._ff_connected_device = ""

        _record(
            "ERROR",
            "Connection callback: " +
            type(exc).__name__
        )

        return False


def _ff_connect_v048(self, params):

    global _ff_active_agent

    host = str(params.host or "")
    target = str(params.dev_id or host)

    _record(
        "AGENT",
        "connect_printer requested; logical host=" +
        str(_ff_is_logical_host(host))
    )

    if not _ff_is_logical_host(host):

        _record(
            "ERROR",
            "Unrecognized printer host"
        )

        return -1

    if not target:
        return -1

    _ff_active_agent = self

    self.selected = target
    self._ff_pending_device = target
    self._ff_connected_device = ""

    if not _ff_complete_connection(self):

        _record(
            "AGENT",
            "Selection retained; waiting for cloud"
        )

    # Accepted asynchronously. Connection success
    # is delivered separately through the callback.
    return 0


def _ff_select_v048(self, dev_id):

    global _ff_active_agent

    target = str(dev_id or "")

    if not target:

        self.selected = ""
        self._ff_pending_device = ""
        self._ff_connected_device = ""

        _record("AGENT", "Printer deselected")

        return 0

    known = getattr(
        self, "_ff_pending_device", ""
    )

    if not (
        target == known or
        _ff_is_logical_host(target)
    ):

        _record(
            "ERROR",
            "Selection requires connection parameters"
        )

        return -1

    _ff_active_agent = self

    self.selected = target
    self._ff_pending_device = target

    _record("AGENT", "Printer selection retained")

    return 0


def _ff_get_selected_v048(self):

    return str(
        getattr(self, "selected", "") or ""
    )


_ff_old_disconnect_v048 = (
    FlashforgeCloudAgent.disconnect_printer
)

def _ff_disconnect_v048(self, *args, **kwargs):

    self._ff_pending_device = ""
    self._ff_connected_device = ""
    self.selected = ""

    _record(
        "AGENT",
        "Orca device disconnected"
    )

    return _ff_old_disconnect_v048(
        self, *args, **kwargs
    )


FlashforgeCloudAgent.connect_printer = (
    _ff_connect_v048
)

FlashforgeCloudAgent.set_user_selected_machine = (
    _ff_select_v048
)

FlashforgeCloudAgent.get_user_selected_machine = (
    _ff_get_selected_v048
)

FlashforgeCloudAgent.disconnect_printer = (
    _ff_disconnect_v048
)


# Use the actual live agent instance, not merely
# the most recently constructed instance.

_ff_old_set_callback_v048 = (
    FlashforgeCloudAgent.set_on_local_message_fn
)

def _ff_set_callback_v048(self, callback):

    global _ff_active_agent

    result = _ff_old_set_callback_v048(
        self, callback
    )

    if callback is not None:

        _ff_active_agent = self

        _record(
            "AGENT",
            "Orca local-message callback registered"
        )

    elif _ff_active_agent is self:

        _ff_active_agent = None

        self.selected = ""
        self._ff_pending_device = ""
        self._ff_connected_device = ""

        _record(
            "AGENT",
            "Orca agent detached"
        )

    return result


FlashforgeCloudAgent.set_on_local_message_fn = (
    _ff_set_callback_v048
)


_ff_old_fetch_v048 = (
    FlashforgeCloudAgent.fetch_filament_info
)

def _ff_fetch_v048(
    self, dev_id, sync_mode=None
):

    target = str(dev_id or "")

    _record(
        "AGENT",
        "Native filament pull requested; target=" +
        ("present" if target else "empty")
    )

    if not _ff_complete_connection(self):

        _record(
            "ERROR",
            "Filament pull: no ready selected device"
        )

        return False

    if target != self.selected:

        _record(
            "ERROR",
            "Filament pull: device ID mismatch"
        )

        return False

    return _ff_old_fetch_v048(
        self, target, sync_mode
    )


FlashforgeCloudAgent.fetch_filament_info = (
    _ff_fetch_v048
)


# Complete pending connection on the next
# dashboard state update, without blocking UI.

_ff_old_page_message_v048 = (
    FlashforgePage.on_message
)

def _ff_page_message_v048(self, data):

    try:

        event = (
            json.loads(data)
            if isinstance(data, str)
            else data
        )

    except Exception:

        event = None

    agent = _ff_active_agent

    if agent is not None:

        _ff_complete_connection(agent)

    if isinstance(event, dict):

        request = event.get("request", {})

        if (
            event.get("type") == "action"
            and isinstance(request, dict)
            and request.get("cmd") == "sync_materials"
        ):

            if agent is None:

                _record(
                    "ERROR",
                    "Cloud printer agent is not active"
                )

                return

            target = str(
                getattr(agent, "selected", "")
            )

            result = agent.fetch_filament_info(target)

            _record(
                "AGENT",
                "Dashboard sync result=" + str(result)
            )

            return

    return _ff_old_page_message_v048(self, data)


FlashforgePage.on_message = (
    _ff_page_message_v048
)




_ff010_previous_state = FlashforgePage._state

def _ff010_state(self):

    state = _ff010_previous_state(self)

    state["sync_feedback"] = getattr(
        self, "_ff010_feedback", None
    )

    return state

FlashforgePage._state = _ff010_state


_ff010_previous_message = FlashforgePage.on_message

def _ff010_message(self, data):

    try:

        event = (
            json.loads(data)
            if isinstance(data, str)
            else data
        )

    except Exception:

        return _ff010_previous_message(self, data)

    if not isinstance(event, dict):
        return _ff010_previous_message(self, data)

    request = event.get("request", {})

    if not (
        event.get("type") == "action"
        and isinstance(request, dict)
        and request.get("cmd") == "sync_materials"
    ):
        return _ff010_previous_message(self, data)

    ok = False

    try:

        agent = _ff_active_agent

        if agent is not None:

            selected = getattr(agent, "selected", "")

            ok = bool(
                agent.fetch_filament_info(selected)
            )

    except Exception as exc:

        _record(
            "ERROR",
            "Sync: " + type(exc).__name__
        )

    finally:

        self._ff010_feedback = {
            "id": request.get("sync_id"),
            "ok": ok
        }

        _record(
            "AGENT",
            "Dashboard sync result=" + str(ok)
        )

FlashforgePage.on_message = _ff010_message



from functools import wraps as _ff010_wraps

def _ff010_command_wrapper(name, original):

    @_ff010_wraps(original)
    def wrapped(self, dev_id, json_str, qos, flag):

        commands = []

        try:

            data = json.loads(json_str)

            if isinstance(data, dict):

                for category, obj in data.items():

                    if not isinstance(obj, dict):
                        continue

                    command = obj.get("command", "")

                    if (
                        isinstance(command, str)
                        and re.fullmatch(
                            r"[A-Za-z0-9_]{1,60}",
                            command
                        )
                        and re.fullmatch(
                            r"[A-Za-z0-9_]{1,40}",
                            category
                        )
                    ):

                        commands.append(
                            category + "." + command
                        )

        except Exception:
            pass

        label = ", ".join(commands) or "unknown"

        result = original(
            self, dev_id, json_str, qos, flag
        )

        _record(
            "AGENT",
            name + ": " + label +
            "; result=" + str(result)
        )

        return result

    return wrapped

for _ff010_name in (
    "send_message",
    "send_message_to_printer"
):

    _ff010_original = getattr(
        FlashforgeCloudAgent,
        _ff010_name,
        None
    )

    if callable(_ff010_original):

        setattr(
            FlashforgeCloudAgent,
            _ff010_name,
            _ff010_command_wrapper(
                _ff010_name,
                _ff010_original
            )
        )




# The page capability owns a single persistent
# cloud worker. The HTML page is only its view.

_ff050_original_load = FlashforgePage.__dict__.get("on_load")

_ff050_original_unload = FlashforgePage.__dict__.get("on_unload")

_ff050_original_start = FlashforgePage._start
_ff050_original_message = FlashforgePage.on_message
_ff050_original_state = FlashforgePage._state
_ff050_original_load_library = FlashforgePage._load_library

_ff050_lock = threading.RLock()


def _ff050_start(self, *args, **kwargs):

    with _ff050_lock:

        if self._running():

            _record(
                "AUTH",
                "Existing cloud session retained"
            )

            return

        self._ff050_started_at = time.monotonic()

        return _ff050_original_start(
            self, *args, **kwargs
        )


FlashforgePage._start = _ff050_start


def _ff050_load(self):

    global _ACTIVE_PAGE

    if getattr(self, "_ff050_loaded", False):
        return

    self._ff050_loaded = True

    if callable(_ff050_original_load):

        _ff050_original_load(self)
    self._ff050_started_at = time.monotonic()

    _ACTIVE_PAGE = self
    try:
        self._ff515_config = _ff515_config(self.get_config())
    except Exception as exc:
        self._ff515_config = dict(_FF515_DEFAULTS)
        _record("UI", "Using default settings: " + type(exc).__name__)

    _record(
        "AUTH",
        "Plugin loaded; automatic cloud startup"
    )

    # Read-only SDK inventory for future navigation support; no GUI method is invoked.
    try:
        modules = (("pages", orca.pages), ("host", orca.host),
                   ("host.ui", getattr(orca.host, "ui", None)),
                   ("page-base", orca.pages.PagesPluginCapabilityBase))
        for name, obj in modules:
            if obj is None: continue
            members = [x for x in dir(obj) if not x.startswith("_") and
                       (name == "page-base" or re.search(r"tab|page|select|activat|switch|navigat",x,re.I))]
            _record("UI", "SDK " + name + ": " + ", ".join(members))
    except Exception as exc:
        _record("UI", "SDK inventory: " + type(exc).__name__)

    # Existing _start creates the worker thread.
    # No blocking network call on the UI thread.

    self._start()


def _ff050_unload(self):

    global _ACTIVE_PAGE

    self._ff050_loaded = False

    _record(
        "AUTH",
        "Plugin unloading; stopping cloud worker"
    )

    try:

        if callable(_ff050_original_unload):

            _ff050_original_unload(self)

        else:

            self._stop()

    finally:

        if _ACTIVE_PAGE is self:
            _ACTIVE_PAGE = None


FlashforgePage.on_load = _ff050_load
FlashforgePage.on_unload = _ff050_unload


def _ff050_state(self):

    state = _ff050_original_state(self)

    state["service_start_age"] = (
        time.monotonic() -
        getattr(
            self,
            "_ff050_started_at",
            time.monotonic()
        )
    )

    return state


FlashforgePage._state = _ff050_state


def _ff050_message(self, data):

    try:

        event = (
            json.loads(data)
            if isinstance(data, str)
            else data
        )

    except Exception:

        return _ff050_original_message(
            self, data
        )

    if isinstance(event, dict):

        if event.get("type") == "ready":

            _record(
                "UI",
                "Dashboard opened; using existing service"
            )

            # Opening the page must not start
            # or restart the cloud session.

            event = dict(event)
            event["type"] = "state"

            return _ff050_original_message(
                self, event
            )

    return _ff050_original_message(self, data)


FlashforgePage.on_message = _ff050_message

FlashforgePage.get_name = lambda self: "C5 Pro"


# =============================
# AGENT CONNECTION COMPLETION
# =============================

# The host supplies a callback for scheduling
# work on the Orca main/UI thread.

_ff050_original_queue_setter = FlashforgeCloudAgent.__dict__.get(
    "set_queue_on_main_fn"
)


def _ff050_queue_setter(self, callback):

    self._ff050_main_queue = callback

    if callable(_ff050_original_queue_setter):

        return _ff050_original_queue_setter(
            self, callback
        )

    return 0


FlashforgeCloudAgent.set_queue_on_main_fn = (
    _ff050_queue_setter
)


def _ff050_after_tick(page):

    if not getattr(page, "_ff050_loaded", False):
        return

    agent = _ff_active_agent

    if agent is None:
        return

    pending = getattr(
        agent, "_ff_pending_device", ""
    )

    if not pending:
        return

    if getattr(
        agent, "_ff_connected_device", ""
    ) == pending:
        return

    if not fresh_state():
        return

    schedule = getattr(
        agent, "_ff050_main_queue", None
    )

    if not callable(schedule):

        return

    with _ff050_lock:

        if getattr(agent, "_ff050_queued", False):
            return

        agent._ff050_queued = True

    def complete():

        try:

            if (
                _ff_active_agent is agent and
                getattr(page, "_ff050_loaded", False)
            ):

                _ff_complete_connection(agent)

        except Exception as exc:

            _record(
                "ERROR",
                "Background connection completion: " +
                type(exc).__name__
            )

        finally:

            agent._ff050_queued = False

    try:

        schedule(complete)

    except Exception as exc:

        agent._ff050_queued = False

        _record(
            "ERROR",
            "Main-thread scheduling: " +
            type(exc).__name__
        )


def _ff050_load_library(self, *args, **kwargs):

    result = _ff050_original_load_library(
        self, *args, **kwargs
    )

    lib = getattr(self, "lib", None)

    if lib is not None:

        if not getattr(
            self, "_ff050_tick_hooked", False
        ):

            original_tick = lib.ff_tick

            def tick(*tick_args):

                rc = original_tick(*tick_args)

                try:

                    _ff050_after_tick(self)

                except Exception as exc:

                    _record(
                        "ERROR",
                        "Background agent update: " +
                        type(exc).__name__
                    )

                return rc

            lib.ff_tick = tick

            self._ff050_tick_hooked = True

            _record(
                "AUTH",
                "Background agent connection hook installed"
            )

    return result


FlashforgePage._load_library = (
    _ff050_load_library
)


@orca.plugin
class FlashforgeCloudPlugin(orca.base):

    def register_capabilities(self):
        history = str(_FF_PROJECT_HOME / "PrintHistory")

        permissions = dict(
            fs_read=[DIRECT_LIBRARY, NETWORK_LIBRARY] + [
                str(_FF_PROJECT_HOME / "DirectCloud" / name) for name in
                ("libpaho-mqtt3cs.1.dylib", "libssl.4.dylib", "libcrypto.4.dylib")
            ],
            network_http=["https://api.voxelshare.com", "https://auth.voxelshare.com"],
            network_socket=["('auth.voxelshare.com', 443)", "('api.voxelshare.com', 443)",
                            "('mqtt.voxelshare.com', 8083)"],
            threading=True
        )
        try:
            orca.request_permissions(fs_readwrite=[history], **permissions)
        except TypeError:
            # Older SDK: retain the original permission declaration.
            orca.request_permissions(**permissions)
            _record("UI", "Archive write permission handled by host on demand")

        orca.register_capability(FlashforgePage)
        orca.register_capability(FlashforgeCloudAgent)
