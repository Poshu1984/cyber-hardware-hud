import sys
import os
import re
import ctypes
import ctypes.wintypes
import winreg
from collections import deque

import psutil
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QAbstractNativeEventFilter, QSettings
from PySide6.QtGui import (
    QPainter, QPainterPath, QColor, QFont, QPen, QLinearGradient,
    QAction, QActionGroup, QPixmap, QIcon
)
from PySide6.QtWidgets import QApplication, QWidget, QSystemTrayIcon, QMenu

# 嘗試載入 NVIDIA NVML 讀取顯卡即時數據與動態型號
try:
    import pynvml
    pynvml.nvmlInit()
    NVML_HANDLE = pynvml.nvmlDeviceGetHandleByIndex(0)
    raw_name = pynvml.nvmlDeviceGetName(NVML_HANDLE)
    if isinstance(raw_name, bytes):
        raw_name = raw_name.decode("utf-8", errors="ignore")
    SHORT_GPU_NAME = (
        raw_name.replace("NVIDIA GeForce ", "")
        .replace("NVIDIA ", "")
        .strip()
    )
    if len(SHORT_GPU_NAME) > 16:
        SHORT_GPU_NAME = SHORT_GPU_NAME[:16].strip()
    HAS_NVML = True
except Exception:
    NVML_HANDLE = None
    SHORT_GPU_NAME = "NO NVIDIA GPU"
    HAS_NVML = False

# === Windows API 設定 ===
user32 = ctypes.windll.user32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

FILE_MAP_READ = 0x0004
kernel32.OpenFileMappingW.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
kernel32.OpenFileMappingW.restype = ctypes.c_void_p
kernel32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.c_size_t]
kernel32.MapViewOfFile.restype = ctypes.c_void_p
kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.UnmapViewOfFile.restype = ctypes.wintypes.BOOL
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.wintypes.BOOL

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020

HOTKEY_TOGGLE_SHOW = 1    # Ctrl + Alt + H
HOTKEY_TOGGLE_LOCK = 2    # Ctrl + Alt + L
HOTKEY_TOGGLE_MODE = 3    # Ctrl + Alt + M
HOTKEY_TOGGLE_LAYOUT = 4  # Ctrl + Alt + O

APP_NAME = "CyberHardwareHUD"
TEMP_PATTERN = re.compile(r"<temp><id>(.*?)</id><label>(.*?)</label><value>(.*?)</value></temp>")
CPU_TEMP_PRIORITY = ("TCPUPKG", "TCPU", "TCPUDIO", "TCCD1")

THEMES = ("cyber", "industrial", "dotmatrix")
THEME_LABELS = {
    "cyber": "賽博霓虹 (Cyber)",
    "industrial": "工業條狀 (Industrial)",
    "dotmatrix": "點陣極簡 (Dot-Matrix)",
}

# 5x7 內建點陣字型定義
DOT_FONT_5X7 = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00110", "01000", "10000", "11111"],
    "3": ["01110", "10001", "00001", "00110", "00001", "10001", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
}


def read_aida64_cpu_temp():
    """唯讀存取 AIDA64_SensorValues 共享記憶體，取得 CPU 溫度（整數）或 None"""
    handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, "AIDA64_SensorValues")
    if not handle:
        return None
    ptr = None
    try:
        ptr = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
        if not ptr:
            return None
        raw = ctypes.string_at(ptr)
        text = raw.decode("utf-8", errors="ignore")
        sensors = {}
        fallback = None
        for sid, label, val in TEMP_PATTERN.findall(text):
            sensors[sid.upper()] = val
            if fallback is None and "CPU" in label.upper():
                fallback = val

        for key in CPU_TEMP_PRIORITY:
            if key in sensors:
                return int(float(sensors[key]))
        if fallback is not None:
            return int(float(fallback))
        return None
    except Exception:
        return None
    finally:
        if ptr:
            kernel32.UnmapViewOfFile(ptr)
        kernel32.CloseHandle(handle)


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.callback(msg.wParam)
                return True, 0
        return False, 0


class CyberHUD(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings(APP_NAME, "Preferences")

        saved_theme = str(self.settings.value("theme", "dotmatrix"))
        self.theme = saved_theme if saved_theme in THEMES else "dotmatrix"
        self.layout_mode = str(self.settings.value("layout", "grid"))
        self.scale_factor = float(self.settings.value("scale", 1.0))
        self.opacity_val = float(self.settings.value("opacity", 0.92))
        self.click_through = False
        self.drag_pos = None
        self.hud_notice = ""

        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.clear_notice)

        self.cpu_pct = 0.0
        self.cpu_temp = None
        self.ram_pct = 0.0
        self.ram_used_gb = 0.0
        self.ram_total_gb = psutil.virtual_memory().total / (1024 ** 3)
        self.gpu_name = SHORT_GPU_NAME
        self.gpu_pct = None
        self.gpu_temp = None
        self.vram_used_gb = None
        self.vram_total_gb = None
        self.net_down_mb = 0.0
        self.net_up_mb = 0.0
        self._last_net = psutil.net_io_counters()

        self.cpu_hist = deque([0.0] * 30, maxlen=30)
        self.gpu_hist = deque([0.0] * 30, maxlen=30)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowOpacity(self.opacity_val)
        self.apply_window_size()

        saved_x = int(self.settings.value("pos_x", 40))
        saved_y = int(self.settings.value("pos_y", 40))
        self.move(saved_x, saved_y)

        self.menu = self.build_menu()
        self.setup_tray()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_stats)
        self.timer.start(1000)
        self.update_stats()

    def get_base_size(self):
        if self.theme == "cyber":
            return (710, 140) if self.layout_mode == "horizontal" else (360, 265)
        elif self.theme == "industrial":
            return (720, 76) if self.layout_mode == "horizontal" else (360, 238)
        else:
            return (836, 146) if self.layout_mode == "horizontal" else (500, 304)

    def apply_window_size(self):
        bw, bh = self.get_base_size()
        self.setFixedSize(int(round(bw * self.scale_factor)), int(round(bh * self.scale_factor)))

    def save_prefs(self):
        self.settings.setValue("theme", self.theme)
        self.settings.setValue("layout", self.layout_mode)
        self.settings.setValue("scale", round(self.scale_factor, 2))
        self.settings.setValue("opacity", round(self.opacity_val, 2))
        self.settings.setValue("pos_x", self.x())
        self.settings.setValue("pos_y", self.y())

    def show_notice(self, text):
        self.hud_notice = text
        self.notice_timer.start(1400)
        self.update()

    def clear_notice(self):
        self.hud_notice = ""
        self.update()

    def build_menu(self):
        menu = QMenu()

        act_show = QAction("顯示 / 隱藏 (Ctrl+Alt+H)", self)
        act_show.triggered.connect(self.toggle_visibility)
        menu.addAction(act_show)

        self.act_lock = QAction("遊戲滑鼠穿透鎖定 (Ctrl+Alt+L)", self, checkable=True)
        self.act_lock.triggered.connect(self.toggle_click_through)
        menu.addAction(self.act_lock)

        theme_menu = menu.addMenu("介面皮膚 (Ctrl+Alt+M 循環切換)")
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for t_key in THEMES:
            act = QAction(THEME_LABELS[t_key], self, checkable=True)
            if self.theme == t_key:
                act.setChecked(True)
            act.triggered.connect(lambda checked, k=t_key: self.set_theme(k))
            self.theme_group.addAction(act)
            theme_menu.addAction(act)
            self.theme_actions[t_key] = act

        self.act_layout = QAction("橫向條狀排列 (Ctrl+Alt+O)", self, checkable=True)
        self.act_layout.setChecked(self.layout_mode == "horizontal")
        self.act_layout.triggered.connect(self.toggle_layout)
        menu.addAction(self.act_layout)

        menu.addSeparator()

        opacity_menu = menu.addMenu("透明度 (或 Alt + 滾輪)")
        self.opacity_group = QActionGroup(self)
        self.opacity_actions = {}
        for pct in (100, 90, 80, 70, 55, 40):
            act = QAction(f"{pct}%", self, checkable=True)
            val = pct / 100.0
            if abs(self.opacity_val - val) < 0.05:
                act.setChecked(True)
            act.triggered.connect(lambda checked, v=val: self.set_opacity(v))
            self.opacity_group.addAction(act)
            opacity_menu.addAction(act)
            self.opacity_actions[pct] = act

        scale_menu = menu.addMenu("視窗大小 (或 Ctrl + 滾輪)")
        self.scale_group = QActionGroup(self)
        self.scale_actions = {}
        for pct in (70, 85, 100, 115, 130, 150):
            act = QAction(f"{pct}%", self, checkable=True)
            val = pct / 100.0
            if abs(self.scale_factor - val) < 0.05:
                act.setChecked(True)
            act.triggered.connect(lambda checked, v=val: self.set_scale(v))
            self.scale_group.addAction(act)
            scale_menu.addAction(act)
            self.scale_actions[pct] = act

        menu.addSeparator()

        self.act_autostart = QAction("開機自動啟動", self, checkable=True)
        self.act_autostart.setChecked(self.is_autostart_enabled())
        self.act_autostart.triggered.connect(self.toggle_autostart)
        menu.addAction(self.act_autostart)

        act_quit = QAction("結束程式", self)
        act_quit.triggered.connect(QApplication.quit)
        menu.addAction(act_quit)

        return menu

    def setup_tray(self):
        pix = QPixmap(32, 32)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#0B0C0E"))
        p.setPen(QPen(QColor("#00FF66"), 3))
        p.drawRoundedRect(3, 3, 26, 26, 6, 6)
        p.setPen(QColor("#00FF66"))
        p.setFont(QFont("Orbitron", 11, QFont.Weight.Bold))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "H")
        p.end()

        self.tray = QSystemTrayIcon(QIcon(pix), self)
        self.tray.setToolTip("Cyber Hardware HUD (Ctrl+Alt+H 開關)")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda reason: self.toggle_visibility()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None
        )
        self.tray.show()

    def update_stats(self):
        self.cpu_pct = psutil.cpu_percent(interval=None)
        self.cpu_temp = read_aida64_cpu_temp()

        vm = psutil.virtual_memory()
        self.ram_pct = vm.percent
        self.ram_used_gb = vm.used / (1024 ** 3)

        if HAS_NVML:
            try:
                util = pynvml.nvmlDeviceGetUtilizationRates(NVML_HANDLE)
                mem = pynvml.nvmlDeviceGetMemoryInfo(NVML_HANDLE)
                self.gpu_pct = float(util.gpu)
                self.gpu_temp = pynvml.nvmlDeviceGetTemperature(
                    NVML_HANDLE, pynvml.NVML_TEMPERATURE_GPU
                )
                self.vram_used_gb = mem.used / (1024 ** 3)
                self.vram_total_gb = mem.total / (1024 ** 3)
            except Exception:
                self.gpu_pct = None
                self.gpu_temp = None
                self.vram_used_gb = None
                self.vram_total_gb = None

        cur_net = psutil.net_io_counters()
        self.net_down_mb = max(0.0, (cur_net.bytes_recv - self._last_net.bytes_recv) / (1024 ** 2))
        self.net_up_mb = max(0.0, (cur_net.bytes_sent - self._last_net.bytes_sent) / (1024 ** 2))
        self._last_net = cur_net

        self.cpu_hist.append(self.cpu_pct)
        self.gpu_hist.append(self.gpu_pct if self.gpu_pct is not None else 0.0)
        self.update()

    def handle_hotkey(self, hotkey_id):
        if hotkey_id == HOTKEY_TOGGLE_SHOW:
            self.toggle_visibility()
        elif hotkey_id == HOTKEY_TOGGLE_LOCK:
            self.toggle_click_through()
        elif hotkey_id == HOTKEY_TOGGLE_MODE:
            self.cycle_theme()
        elif hotkey_id == HOTKEY_TOGGLE_LAYOUT:
            self.toggle_layout()

    def toggle_visibility(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def toggle_click_through(self):
        self.click_through = not self.click_through
        self.act_lock.setChecked(self.click_through)
        hwnd = int(self.winId())
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if self.click_through:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT)
        else:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex_style | WS_EX_LAYERED) & ~WS_EX_TRANSPARENT)
        self.update()

    def set_theme(self, theme_key):
        if theme_key not in THEMES:
            return
        self.theme = theme_key
        if theme_key in self.theme_actions:
            self.theme_actions[theme_key].setChecked(True)
        self.apply_window_size()
        self.save_prefs()
        self.show_notice(f"SKIN: {theme_key.upper()}")

    def cycle_theme(self):
        idx = (THEMES.index(self.theme) + 1) % len(THEMES)
        self.set_theme(THEMES[idx])

    def toggle_layout(self):
        self.layout_mode = "horizontal" if self.layout_mode == "grid" else "grid"
        self.act_layout.setChecked(self.layout_mode == "horizontal")
        self.apply_window_size()
        self.save_prefs()
        self.show_notice("LAYOUT: HORIZONTAL" if self.layout_mode == "horizontal" else "LAYOUT: GRID")

    def set_opacity(self, val):
        self.opacity_val = max(0.30, min(1.00, round(val, 2)))
        self.setWindowOpacity(self.opacity_val)
        pct = int(round(self.opacity_val * 100))
        if pct in self.opacity_actions:
            self.opacity_actions[pct].setChecked(True)
        self.save_prefs()
        self.show_notice(f"OPACITY {pct}%")

    def set_scale(self, val):
        self.scale_factor = max(0.60, min(1.80, round(val, 2)))
        self.apply_window_size()
        pct = int(round(self.scale_factor * 100))
        if pct in self.scale_actions:
            self.scale_actions[pct].setChecked(True)
        self.save_prefs()
        self.show_notice(f"SCALE {pct}%")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.click_through:
            self.drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self.drag_pos and event.buttons() == Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_pos)

    def mouseReleaseEvent(self, event):
        if self.drag_pos is not None:
            self.drag_pos = None
            self.save_prefs()

    def contextMenuEvent(self, event):
        if not self.click_through:
            self.menu.exec(event.globalPos())

    def wheelEvent(self, event):
        if self.click_through:
            return
        delta = 1 if event.angleDelta().y() > 0 else -1
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.set_scale(self.scale_factor + delta * 0.05)
        elif mods & Qt.KeyboardModifier.AltModifier:
            self.set_opacity(self.opacity_val + delta * 0.05)

    # === 開機自啟（同時相容 .pyw 與 PyInstaller .exe）===
    def is_autostart_enabled(self):
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_READ
            )
            winreg.QueryValueEx(key, APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            return False

    def toggle_autostart(self, checked):
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE
        )
        if checked:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}"'
            else:
                pythonw = sys.executable.replace("python.exe", "pythonw.exe")
                script = os.path.abspath(__file__)
                cmd = f'"{pythonw}" "{script}"'
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)

    def font_orbitron(self, size, bold=False):
        f = QFont("Orbitron", size)
        f.setStyleHint(QFont.StyleHint.SansSerif)
        if bold:
            f.setWeight(QFont.Weight.Bold)
        return f

    def draw_dot_string(self, p: QPainter, text: str, x: float, y: float, dot_r: float, pitch: float, color: QColor):
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        cursor_x = x
        for ch in text:
            grid = DOT_FONT_5X7.get(ch)
            if not grid:
                cursor_x += pitch * 3
                continue
            for row_i, row_str in enumerate(grid):
                for col_i, bit in enumerate(row_str):
                    if bit == "1":
                        cx = cursor_x + col_i * pitch
                        cy = y + row_i * pitch
                        p.drawEllipse(QPointF(cx, cy), dot_r, dot_r)
            cursor_x += (3.5 if ch == "." else 6.2) * pitch

    def draw_folder_card(self, p: QPainter, rect: QRectF, accent: QColor):
        r = 14
        cut_w = 52
        cut_h = 16
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()

        path = QPainterPath()
        path.moveTo(x + r, y)
        path.lineTo(x + w - cut_w - 8, y)
        path.quadTo(x + w - cut_w, y, x + w - cut_w + 6, y + cut_h / 2)
        path.quadTo(x + w - cut_w + 12, y + cut_h, x + w - cut_w + 22, y + cut_h)
        path.lineTo(x + w - r, y + cut_h)
        path.quadTo(x + w, y + cut_h, x + w, y + cut_h + r)
        path.lineTo(x + w, y + h - r)
        path.quadTo(x + w, y + h, x + w - r, y + h)
        path.lineTo(x + r, y + h)
        path.quadTo(x, y + h, x, y + h - r)
        path.lineTo(x, y + r)
        path.quadTo(x, y, x + r, y)
        path.closeSubpath()

        p.setBrush(QColor(10, 12, 15, 232))
        border_color = QColor(accent)
        border_color.setAlpha(75)
        p.setPen(QPen(border_color, 1.2))
        p.drawPath(path)

        p.setBrush(QColor(180, 185, 195, 180))
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            p.drawEllipse(QPointF(x + w - 28 + i * 8, y + 6), 1.8, 1.8)

    def draw_sparkline(self, p: QPainter, rect: QRectF, data, bg_color: QColor):
        p.setBrush(bg_color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 8, 8)

        if len(data) < 2:
            return
        path = QPainterPath()
        step_x = (rect.width() - 12) / (len(data) - 1)
        for i, val in enumerate(data):
            px = rect.x() + 6 + i * step_x
            py = rect.bottom() - 6 - (min(100.0, max(0.0, val)) / 100.0) * (rect.height() - 12)
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#0B0C0E"), 1.8))
        p.drawPath(path)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.scale_factor, self.scale_factor)

        bw, bh = self.get_base_size()
        if self.theme == "cyber":
            self.paint_cyber_theme(p)
        elif self.theme == "industrial":
            self.paint_industrial_theme(p)
        else:
            self.paint_dotmatrix_theme(p)

        status_parts = []
        if self.click_through:
            status_parts.append("LOCKED [CLICK-THROUGH]")
        if self.hud_notice:
            status_parts.append(self.hud_notice)
        if status_parts:
            c_txt = QColor("#C84B11") if self.theme == "industrial" else QColor("#00FF66")
            p.setPen(c_txt)
            p.setFont(self.font_orbitron(7, bold=True))
            p.drawText(10, bh - 4, "  |  ".join(status_parts))

    def paint_cyber_theme(self, p: QPainter):
        gap = 10
        cw, ch = 165.0, 115.0

        if self.layout_mode == "horizontal":
            rects = [QRectF(gap + i * (cw + gap), gap, cw, ch) for i in range(4)]
        else:
            rects = [
                QRectF(gap, gap, cw, ch),
                QRectF(gap * 2 + cw, gap, cw, ch),
                QRectF(gap, gap * 2 + ch, cw, ch),
                QRectF(gap * 2 + cw, gap * 2 + ch, cw, ch),
            ]

        r1 = rects[0]
        is_gpu_hot = self.gpu_temp is not None and self.gpu_temp >= 78
        c_gpu = QColor("#FF3355") if is_gpu_hot else QColor("#F5E614")
        self.draw_folder_card(p, r1, c_gpu)
        p.setPen(QColor("#9AA0A6"))
        p.setFont(self.font_orbitron(7))
        p.drawText(r1.x() + 12, r1.y() + 20, self.gpu_name)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self.font_orbitron(18, bold=True))
        gpu_pct_str = f"{int(self.gpu_pct)}%" if self.gpu_pct is not None else "N/A"
        p.drawText(r1.x() + 12, r1.y() + 48, gpu_pct_str)
        p.setPen(c_gpu)
        p.setFont(self.font_orbitron(10, bold=True))
        gpu_temp_str = f"{self.gpu_temp}°C" if self.gpu_temp is not None else "--°C"
        p.drawText(r1.x() + 92, r1.y() + 46, gpu_temp_str)
        self.draw_sparkline(p, QRectF(r1.x() + 10, r1.y() + 58, cw - 20, 34), self.gpu_hist, c_gpu)
        p.setPen(QColor("#B0B6BE"))
        p.setFont(self.font_orbitron(7))
        if self.vram_used_gb is not None and self.vram_total_gb is not None:
            vram_str = f"VRAM {self.vram_used_gb:.1f}/{self.vram_total_gb:.0f} GB"
        else:
            vram_str = "VRAM N/A"
        p.drawText(r1.x() + 12, r1.bottom() - 8, vram_str)

        r2 = rects[1]
        is_cpu_hot = self.cpu_temp is not None and self.cpu_temp >= 85
        c_cpu = QColor("#FF3355") if is_cpu_hot else QColor("#00FF66")
        self.draw_folder_card(p, r2, c_cpu)
        p.setPen(QColor("#9AA0A6"))
        p.setFont(self.font_orbitron(8))
        p.drawText(r2.x() + 12, r2.y() + 20, "CPU LOAD")
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self.font_orbitron(18, bold=True))
        p.drawText(r2.x() + 12, r2.y() + 48, f"{int(self.cpu_pct)}%")
        p.setPen(c_cpu)
        p.setFont(self.font_orbitron(10, bold=True))
        cpu_temp_str = f"{self.cpu_temp}°C" if self.cpu_temp is not None else "--°C"
        p.drawText(r2.x() + 92, r2.y() + 46, cpu_temp_str)
        self.draw_sparkline(p, QRectF(r2.x() + 10, r2.y() + 58, cw - 20, 34), self.cpu_hist, c_cpu)
        p.setPen(QColor("#B0B6BE"))
        p.setFont(self.font_orbitron(7))
        src_tag = "AIDA64 LINK" if self.cpu_temp is not None else "AIDA64 OFF"
        p.drawText(r2.x() + 12, r2.bottom() - 8, src_tag)

        r3 = rects[2]
        c_ram = QColor("#FF5500")
        self.draw_folder_card(p, r3, c_ram)
        p.setPen(QColor("#9AA0A6"))
        p.setFont(self.font_orbitron(8))
        p.drawText(r3.x() + 12, r3.y() + 20, "MEMORY")
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self.font_orbitron(18, bold=True))
        p.drawText(r3.x() + 12, r3.y() + 48, f"{int(self.ram_pct)}%")
        bar_bg = QRectF(r3.x() + 10, r3.y() + 66, cw - 20, 22)
        p.setBrush(QColor("#1F2227"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(bar_bg, 6, 6)
        fill_w = max(8.0, (cw - 20) * (self.ram_pct / 100.0))
        p.setBrush(c_ram)
        p.drawRoundedRect(QRectF(bar_bg.x(), bar_bg.y(), fill_w, 22), 6, 6)
        p.setPen(QColor("#B0B6BE"))
        p.setFont(self.font_orbitron(7))
        p.drawText(r3.x() + 12, r3.bottom() - 8, f"{self.ram_used_gb:.1f} / {self.ram_total_gb:.0f} GB RAM")

        r4 = rects[3]
        c_net = QColor("#FF1755")
        self.draw_folder_card(p, r4, c_net)
        p.setPen(QColor("#9AA0A6"))
        p.setFont(self.font_orbitron(8))
        p.drawText(r4.x() + 12, r4.y() + 20, "NET I/O")
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self.font_orbitron(13, bold=True))
        p.drawText(r4.x() + 12, r4.y() + 48, f"D {self.net_down_mb:.1f} MB/s")
        p.setPen(c_net)
        p.setFont(self.font_orbitron(11, bold=True))
        p.drawText(r4.x() + 12, r4.y() + 72, f"U {self.net_up_mb:.1f} MB/s")
        p.setBrush(c_net)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(r4.x() + 10, r4.bottom() - 24, cw - 20, 12), 5, 5)

    def draw_industrial_gauge(self, p: QPainter, gx, gy, gw, gh, pct, style, total_bars=18):
        p.setPen(Qt.PenStyle.NoPen)
        if style == "grad":
            grad = QLinearGradient(gx, gy, gx + gw * 0.72, gy)
            grad.setColorAt(0.0, QColor("#0A0A0A"))
            grad.setColorAt(1.0, QColor("#666666"))
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(gx, gy, gw * 0.70, gh), 4, 4)
            p.setBrush(QColor("#C84B11"))
            p.drawRoundedRect(QRectF(gx + gw * 0.74, gy, gw * 0.26, gh), 4, 4)
            pos_x = gx + (gw * min(100.0, max(0.0, pct)) / 100.0)
            p.setBrush(QColor("#FFFFFF"))
            p.drawRect(QRectF(pos_x - 1.5, gy - 2, 3, gh + 4))
        else:
            active_bars = int(round((pct / 100.0) * total_bars))
            bar_w = (gw - (total_bars - 1) * 3) / total_bars
            warn_idx = int(total_bars * 0.78)
            for b in range(total_bars):
                bx = gx + b * (bar_w + 3)
                if b < active_bars:
                    p.setBrush(QColor("#C84B11") if b >= warn_idx else QColor("#111111"))
                else:
                    p.setBrush(QColor("#999999"))
                p.drawRoundedRect(QRectF(bx, gy, bar_w, gh), 1.5, 1.5)

    def paint_industrial_theme(self, p: QPainter):
        cpu_lbl = f"CPU {self.cpu_temp}°C" if self.cpu_temp is not None else "CPU LOAD"
        gpu_t_str = f"{self.gpu_temp}°C" if self.gpu_temp is not None else "--°C"
        gpu_t_pct = min(100.0, float(self.gpu_temp)) if self.gpu_temp is not None else 0.0
        gpu_l_str = f"{int(self.gpu_pct)}%" if self.gpu_pct is not None else "N/A"
        gpu_l_pct = self.gpu_pct if self.gpu_pct is not None else 0.0

        rows = [
            ("GPU TEMP", gpu_t_str, gpu_t_pct, "grad"),
            ("GPU LOAD", gpu_l_str, gpu_l_pct, "bars"),
            (cpu_lbl, f"{int(self.cpu_pct)}%", self.cpu_pct, "bars"),
            ("RAM USAGE", f"{int(self.ram_pct)}%", self.ram_pct, "grad"),
        ]

        margin = 8
        if self.layout_mode == "horizontal":
            card_w, card_h = 170, 52
            for idx, (label, val_str, pct, style) in enumerate(rows):
                x = margin + idx * (card_w + margin)
                rect = QRectF(x, margin, card_w, card_h)
                p.setBrush(QColor(228, 228, 226, 238))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(rect, 9, 9)

                p.setPen(QColor("#111111"))
                p.setFont(self.font_orbitron(7))
                p.drawText(QRectF(x + 10, margin + 5, 95, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
                p.setFont(self.font_orbitron(11, bold=True))
                p.drawText(QRectF(x + 95, margin + 4, 65, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_str)

                self.draw_industrial_gauge(p, x + 10, margin + 28, card_w - 20, 15, pct, style, total_bars=15)
        else:
            row_h = 48
            w = 360 - margin * 2
            for idx, (label, val_str, pct, style) in enumerate(rows):
                y = margin + idx * (row_h + 8)
                rect = QRectF(margin, y, w, row_h)
                p.setBrush(QColor(228, 228, 226, 238))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(rect, 10, 10)

                p.setPen(QColor("#111111"))
                p.setFont(self.font_orbitron(7))
                p.drawText(rect.x() + 12, rect.y() + 15, label)
                p.setFont(self.font_orbitron(15, bold=True))
                p.drawText(rect.x() + 12, rect.y() + 39, val_str)

                self.draw_industrial_gauge(p, rect.x() + 145, rect.y() + 10, rect.width() - 157, row_h - 20, pct, style, total_bars=18)

    def paint_dotmatrix_theme(self, p: QPainter):
        if self.gpu_temp is None:
            gpu_t_str, gpu_t_state, gpu_t_pct, gpu_hot = "--", "no signal", 0.0, False
        else:
            gpu_t_str = f"{self.gpu_temp}"
            gpu_t_state = "hot" if self.gpu_temp >= 78 else ("warm" if self.gpu_temp >= 65 else "optimal")
            gpu_t_pct = min(100.0, float(self.gpu_temp))
            gpu_hot = self.gpu_temp >= 78

        if self.gpu_pct is None:
            gpu_l_str, gpu_l_state, gpu_l_pct = "--", "no signal", 0.0
            vram_foot = "VRAM N/A"
        else:
            gpu_l_str = f"{int(self.gpu_pct)}"
            gpu_l_state = "active" if self.gpu_pct > 25 else "idle"
            gpu_l_pct = self.gpu_pct
            vram_foot = f"VRAM {self.vram_used_gb:.1f}/{self.vram_total_gb:.0f}G"

        if self.cpu_temp is None:
            cpu_t_str, cpu_t_state, cpu_t_pct, cpu_hot = "--", "aida64 off", 0.0, False
        else:
            cpu_t_str = f"{self.cpu_temp}"
            cpu_t_state = "hot" if self.cpu_temp >= 85 else ("warm" if self.cpu_temp >= 70 else "stable")
            cpu_t_pct = min(100.0, float(self.cpu_temp))
            cpu_hot = self.cpu_temp >= 85

        net_total = self.net_down_mb + self.net_up_mb
        net_val_str = f"{int(round(net_total))}" if net_total >= 10 else f"{net_total:.1f}"

        cards = [
            ("GPU Temp", gpu_t_state, gpu_t_str, "°C", gpu_t_pct, self.gpu_name, "ticks", gpu_hot),
            ("CPU Temp", cpu_t_state, cpu_t_str, "°C", cpu_t_pct, "AIDA64 LINK" if self.cpu_temp is not None else "NO SIGNAL", "dots", cpu_hot),
            ("GPU Load", gpu_l_state, gpu_l_str, "%", gpu_l_pct, vram_foot, "bar", False),
            ("CPU Load", "active" if self.cpu_pct > 35 else "balanced", f"{int(self.cpu_pct)}", "%", self.cpu_pct, f"{psutil.cpu_count()} THREADS", "ticks", False),
            ("RAM Usage", "SYSTEM", f"{int(self.ram_pct)}", "%", self.ram_pct, f"{self.ram_used_gb:.1f}/{self.ram_total_gb:.0f} GB", "bar", self.ram_pct >= 85),
            ("Net I/O", "active" if net_total > 0.5 else "standby", net_val_str, "MB/s", min(100.0, net_total * 2.0), f"D {self.net_down_mb:.1f} U {self.net_up_mb:.1f}", "dots", False),
        ]

        gap = 8
        is_horiz = (self.layout_mode == "horizontal")
        cw = 130.0 if is_horiz else 156.0
        ch = 118.0 if is_horiz else 134.0

        for idx, (title, sub, val_str, unit, pct, foot, viz, is_alert) in enumerate(cards):
            if is_horiz:
                x = gap + idx * (cw + gap)
                y = gap
            else:
                col = idx % 3
                row = idx // 3
                x = gap + col * (cw + gap)
                y = gap + row * (ch + gap)

            rect = QRectF(x, y, cw, ch)
            p.setBrush(QColor(30, 29, 27, 238))
            p.setPen(QPen(QColor(68, 66, 62, 180), 1.0))
            p.drawRoundedRect(rect, 18, 18)

            p.setPen(QColor("#F2F2F0"))
            p.setFont(self.font_orbitron(8 if is_horiz else 9, bold=True))
            p.drawText(x + 12, y + 22, title)

            p.setPen(QColor("#FF4455") if is_alert else QColor("#8E8C88"))
            p.setFont(self.font_orbitron(6 if is_horiz else 7))
            p.drawText(x + 12, y + 34, sub)

            dot_color = QColor("#FF4455") if is_alert else QColor("#FFFFFF")
            pitch = 3.2 if is_horiz else 3.8
            dot_r = 1.25 if is_horiz else 1.45
            self.draw_dot_string(p, val_str, x + 13, y + (46 if is_horiz else 50), dot_r, pitch, dot_color)

            p.setPen(QColor("#A8A6A1"))
            p.setFont(self.font_orbitron(7 if is_horiz else 8))
            p.drawText(QRectF(x + cw - 42, y + (52 if is_horiz else 58), 32, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, unit)

            vy = y + ch - (28 if is_horiz else 32)
            vx = x + 12
            vw = cw - 24
            p.setPen(Qt.PenStyle.NoPen)
            if viz == "bar":
                p.setBrush(QColor("#3A3835"))
                p.drawRoundedRect(QRectF(vx, vy + 2, vw, 4), 2, 2)
                fw = max(4.0, vw * (min(100.0, max(0.0, pct)) / 100.0))
                p.setBrush(dot_color)
                p.drawRoundedRect(QRectF(vx, vy + 2, fw, 4), 2, 2)
            elif viz == "dots":
                n_dots = 10
                active_d = int(round((min(100.0, max(0.0, pct)) / 100.0) * n_dots))
                step = vw / (n_dots - 1)
                for i in range(n_dots):
                    p.setBrush(dot_color if i < active_d else QColor("#4A4844"))
                    r_d = 2.0 if i < active_d else 1.3
                    p.drawEllipse(QPointF(vx + i * step, vy + 4), r_d, r_d)
            else:
                n_ticks = 14
                active_t = int(round((min(100.0, max(0.0, pct)) / 100.0) * n_ticks))
                step = vw / (n_ticks - 1)
                for i in range(n_ticks):
                    is_hi = (i == max(0, active_t - 1) and active_t > 0)
                    p.setBrush(dot_color if is_hi else (QColor("#787672") if i < active_t else QColor("#3A3835")))
                    th = 7 if is_hi else 5
                    p.drawRect(QRectF(vx + i * step - 0.8, vy + (7 - th), 1.6 if not is_hi else 3.2, th))

            p.setPen(QColor("#787672"))
            p.setFont(self.font_orbitron(6))
            p.drawText(x + 12, y + ch - 10, foot)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    hud = CyberHUD()
    hud.show()

    user32.RegisterHotKey(None, HOTKEY_TOGGLE_SHOW, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x48)   # H
    user32.RegisterHotKey(None, HOTKEY_TOGGLE_LOCK, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4C)   # L
    user32.RegisterHotKey(None, HOTKEY_TOGGLE_MODE, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4D)   # M
    user32.RegisterHotKey(None, HOTKEY_TOGGLE_LAYOUT, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4F) # O

    hotkey_filter = GlobalHotkeyFilter(hud.handle_hotkey)
    app.installNativeEventFilter(hotkey_filter)

    ret = app.exec()
    for hk_id in (HOTKEY_TOGGLE_SHOW, HOTKEY_TOGGLE_LOCK, HOTKEY_TOGGLE_MODE, HOTKEY_TOGGLE_LAYOUT):
        user32.UnregisterHotKey(None, hk_id)
    if HAS_NVML:
        pynvml.nvmlShutdown()
    sys.exit(ret)


if __name__ == "__main__":
    main()
