# -*- coding: utf-8 -*-
"""KizilBypass GUI на PySide6 (Qt) — metallic-sleek.

Дизайн-направление (frontend-design): тёмный brushed-металл, один
холодный циановый акцент, тонкие кромки вместо «карточек», плоские
поверхности с едва заметными градиентами кромок. Никаких неоновых
градиентов текста, tracked-out eyebrow-лейблов и одинаковых теней
под каждой карточкой: иерархия — типографикой, отступами и одним
акцентным элементом (тумблером).

Палитра (металл):
  фон окна        #0B0E13 (глубокий графит)
  поверхность    #12161D -> #171C26 (brush вертикально)
  поле ввода     #0E1219, кромка #2A3342, фокус #3E6D99
  кнопка         #1B222E, hover #232D3C, кромка #35414F
  акцент         #22D3EE (циан: прогресс, включённое состояние)
  текст          #E8EEF4, вторичный #9AA7B8, приглушённый #66738A
Тип: Segoe UI (как в Tk-версии); заголовок простого режима крупно,
остальное — 9pt с чёткой иерархией размеров, без tracked caps.

Архитектура зеркалит Tkinter-версию (gui.py) по поведению:
фоновые задачи через QThreadPool + Worker-сигналы, снимок UI на
главном потоке, header_tick 5 с, вотчдог busy 90 с. Откат на
Tkinter: KIZILBYPASS_GUI=tk.
"""

import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal, Slot, Property
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSystemTrayIcon, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import __app_name__, __version__, appupdate, bootstrap, combined, diag, exclusions, geoproxy, goodcheck, paths, warp, wiresock, zapret_mgr
from . import settings as settings_mod
from .util import is_admin, open_path, physical_default_ipv4, process_running, relaunch_admin

METALLIC_QSS = """
QMainWindow, QWidget { background: #0B0E13; color: #E8EEF4; font-family: "Segoe UI"; font-size: 9pt; }
QWidget#metalPanel { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #171C26, stop:0.5 #12161D, stop:1 #141922); border: 1px solid #2A3342; border-radius: 10px; }
QGroupBox { background: transparent; border: 1px solid #232B38; border-radius: 8px; margin-top: 10px; padding-top: 10px; color: #9AA7B8; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #9AA7B8; }
QLabel { color: #C7D2DE; background: transparent; }
QLabel#headerStatus { color: #E8EEF4; font-size: 11pt; font-weight: 700; padding: 3px 0px 4px 0px; }
QLabel#adminLabel { color: #E8B54D; font-weight: 600; }
QLabel#muted { color: #66738A; }
QLabel#sectionHint { color: #66738A; }
QPushButton { background: #1B222E; color: #DCE6F0; border: 1px solid #35414F; border-radius: 6px; padding: 6px 12px; font-weight: 600; }
QPushButton:hover { background: #232D3C; border-color: #46566B; }
QPushButton:pressed { background: #141A23; }
QPushButton:disabled { background: #12161D; color: #4A5566; border-color: #232B38; }
QPushButton:focus { outline: none; border-color: #3E6D99; }
QLineEdit, QComboBox, QSpinBox { background: #0E1219; color: #E8EEF4; border: 1px solid #2A3342; border-radius: 6px; padding: 5px 8px; selection-background-color: #155E75; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #3E6D99; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { width: 0; height: 0; border-left: 5px solid transparent; border-right: 5px solid transparent; border-top: 6px solid #9AA7B8; margin-right: 8px; }
QComboBox QAbstractItemView { background: #12161D; color: #E8EEF4; border: 1px solid #35414F; selection-background-color: #155E75; }
QCheckBox { color: #C7D2DE; spacing: 6px; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid #46566B; background: #0E1219; }
QCheckBox::indicator:checked { background: #22D3EE; border-color: #22D3EE; }
QTabWidget::pane { border: 1px solid #232B38; border-radius: 8px; background: #0E1219; }
QTabBar::tab { background: #141922; color: #9AA7B8; border: 1px solid #232B38; border-bottom: none; border-top-left-radius: 8px; border-top-right-radius: 8px; padding: 7px 14px; font-weight: 600; }
QTabBar::tab:selected { background: #155E75; color: #FFFFFF; }
QTabBar::tab:hover:!selected { background: #1B222E; color: #DCE6F0; }
QPlainTextEdit { background: #0A0E14; color: #C9DCEC; border: 1px solid #232B38; border-radius: 8px; font-family: Consolas; font-size: 9pt; selection-background-color: #155E75; }
QProgressBar { background: #0E1219; border: 1px solid #2A3342; border-radius: 5px; height: 10px; text-align: center; }
QProgressBar::chunk { background: #22D3EE; border-radius: 4px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #2A3342; border-radius: 5px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #3E6D99; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMessageBox { background: #12161D; }
"""


class PowerSwitch(QWidget):
    """Кликaбельный росток: ВЫКЛ — семечко в почве, ВКЛ — выросший ананас.

    Рост анимируется параметром growth 0..1 (property animValue):
    g<0.35 — росток со стеблем и двумя листиками; дальше из стебля
    набухает плод с ромбовидной кожурой и зелёной короной сверху.
    busy — полу-росток (g~0.55), error — завяший росток.
    Палитра — как у pineapple-иконки: золото плода, зелень кроны.
    """

    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Только minimum, не fixed: родительский layout может дать виджету
        # больше или меньше места. Рисование масштабируется под реальную
        # геометрию, поэтому ананас не обрежется ни при каком размере окна.
        self.setMinimumSize(230, 196)
        self.setFixedWidth(230)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._on = False
        self._error = False
        self._anim_value = 0.0
        from PySide6.QtCore import QPropertyAnimation, QEasingCurve
        self._anim = QPropertyAnimation(self, b"animValue", self)
        self._anim.setDuration(900)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get_anim(self):
        return self._anim_value

    def _set_anim(self, v):
        self._anim_value = float(v)
        self.update()

    animValue = Property(float, _get_anim, _set_anim)

    def is_on(self):
        return self._on

    def _animate_to(self, target):
        self._anim.stop()
        self._anim.setStartValue(self._anim_value)
        self._anim.setEndValue(float(target))
        self._anim.start()

    def set_on(self, on, animate=True):
        self._on = bool(on)
        self._error = False
        if animate:
            self._animate_to(1.0 if on else 0.0)
        else:
            self._anim.stop()
            self._anim_value = 1.0 if on else 0.0
            self.update()

    def set_busy(self):
        self._error = False
        # Полувыросший росток: подключается прямо на глазах.
        self._animate_to(0.55)

    def set_error(self):
        self._on = False
        self._error = True
        self._anim.stop()
        self._anim_value = 0.22
        self.update()

    def mousePressEvent(self, ev):
        if self.isEnabled():
            self.toggled.emit(not self._on)
        super().mousePressEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.isEnabled():
            self.toggled.emit(not self._on)
            return
        super().keyPressEvent(ev)

    # --- drawing helpers ---
    @staticmethod
    def _leaf(p, cx, cy, length, width, angle_deg, color):
        from PySide6.QtGui import QPainterPath
        leaf = QPainterPath()
        leaf.moveTo(0, 0)
        leaf.quadTo(width * 0.55, -length * 0.35, 0, -length)
        leaf.quadTo(-width * 0.55, -length * 0.35, 0, 0)
        p.save()
        p.translate(cx, cy)
        p.rotate(angle_deg)
        p.setPen(QColor("#2F7A1E"))
        p.setBrush(QColor(color))
        p.drawPath(leaf)
        p.setPen(QColor(255, 255, 255, 70))
        p.drawLine(0, -2, 0, -length * 0.85)
        p.restore()

    def paintEvent(self, ev):
        from PySide6.QtGui import QPainter, QPainterPath
        p = QPainter(self)
        p.setRenderHint(p.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        # Масштаб под реальную геометрию: рисуем в координатах 230x196
        # с запасом 6 px, чтобы при любом размере виджета рисунок
        # целиком помещался внутрь и не касался краёв.
        base_w, base_h = 230.0, 196.0
        scale = min(W / base_w, H / base_h)
        if scale <= 0:
            scale = 1.0
        p.translate((W - base_w * scale) / 2.0, (H - base_h * scale) / 2.0)
        p.scale(scale, scale)
        W, H = base_w, base_h
        cx = W / 2.0
        soil_y = H - 26.0
        g = max(0.0, min(1.0, float(self._anim_value)))
        err = bool(getattr(self, "_error", False))
        stem_col = "#8A7A52" if err else "#5DBB1F"
        leaf_col = "#7A8A4D" if err else "#7ED321"
        leaf_col2 = "#6B7F43" if err else "#5DBB1F"
        body_top_col = "#CBB27A" if err else "#F7C873"
        body_bot_col = "#A08B5E" if err else "#E8A44A"
        dia_col = "#8F7B4E" if err else "#D98E32"

        def smooth(u):
            u = max(0.0, min(1.0, u))
            return u * u * (3.0 - 2.0 * u)

        # Почва: тёмный холмик, на котором всё растёт.
        p.setPen(QColor("#241A10"))
        p.setBrush(QColor("#3A2A18"))
        p.drawEllipse(int(cx - 62), int(soil_y - 8), 124, 22)
        p.setBrush(QColor("#55432E"))
        p.drawEllipse(int(cx - 44), int(soil_y - 10), 88, 14)
        p.setPen(QColor("#6B5638"))
        for dx, dy in ((-38, 2), (-12, 5), (18, 3), (40, 6)):
            p.drawPoint(int(cx + dx), int(soil_y + dy))

        if g <= 0.02 and not err:
            # ВЫКЛ: одно семечко в почве.
            p.setPen(QColor("#2A1D0F"))
            p.setBrush(QColor("#8A6844"))
            p.drawEllipse(int(cx - 6), int(soil_y - 10), 12, 9)
            p.setPen(QColor(255, 255, 255, 60))
            p.drawPoint(int(cx - 2), int(soil_y - 6))
            p.end()
            return

        fruit = smooth((g - 0.32) / 0.68)          # набухание плода 0..1
        sprout = smooth(g / 0.45)                  # росток 0..1
        wilt = 38.0 if err else 0.0                # error: листья понуро вниз

        # Стебель: от почвы к будущему плоду / кроне.
        stem_top = soil_y - 6 - (18 + 118 * g) * (1.0 - 0.45 * fruit)
        p.setPen(QColor(stem_col))
        _pen = QPen(QColor(stem_col)); _pen.setWidth(5); p.setPen(_pen)
        p.drawLine(int(cx), int(soil_y - 4), int(cx), int(stem_top + 26 * fruit))
        _pen = QPen(QColor(stem_col)); _pen.setWidth(1); p.setPen(_pen)

        # Первые листики ростка (исчезают, когда плод созрел).
        if fruit < 0.85:
            ls = sprout * (1.0 - smooth((fruit - 0.45) / 0.4) * 0.7)
            tip_y = soil_y - 6 - 18 - 62 * sprout
            if ls > 0.03:
                self._leaf(p, cx, tip_y + 14, 30 * ls, 13 * ls, -52 - wilt, leaf_col)
                self._leaf(p, cx, tip_y + 14, 30 * ls, 13 * ls, 52 + wilt, leaf_col2)
                self._leaf(p, cx, tip_y + 10, 24 * ls, 11 * ls, 0 - wilt * 0.3, leaf_col)

        if fruit > 0.02:
            # Плод ананаса: золотое тело, ромбовидная кожура, корона.
            # Высота ограничена доступным местом виджета: корона занимает
            # верхние 52 px, почва внизу. Без этого ограничения при
            # промежуточном росте плод уходил за край виджета и обрезался.
            bw = 26 + 74 * fruit
            max_bh = max(24.0, soil_y - 58.0)
            bh = min(24 + 104 * fruit, max_bh)
            bx, by = cx - bw / 2.0, soil_y - 4 - bh
            from PySide6.QtGui import QLinearGradient
            grad = QLinearGradient(bx, by, bx, by + bh)
            grad.setColorAt(0, body_top_col)
            grad.setColorAt(1, body_bot_col)
            body = QPainterPath()
            body.addEllipse(int(bx), int(by), int(bw), int(bh))
            p.setPen(QColor("#9A6A24" if not err else "#6E5F43"))
            p.setBrush(grad)
            p.drawPath(body)
            # Ромбы кожуры: клип по телу плода.
            p.save()
            p.setClipPath(body)
            p.setPen(QColor(dia_col))
            step_x, step_y = bw / 4.2, bh / 5.2
            off = (int(g * 6) % 2) * step_x * 0.5
            y = by + step_y * 0.4
            row = 0
            while y < by + bh:
                x = bx - step_x + off * (row % 2)
                while x < bx + bw:
                    s = step_x * 0.34
                    dia = QPainterPath()
                    dia.moveTo(x, y - s)
                    dia.lineTo(x + s, y)
                    dia.lineTo(x, y + s)
                    dia.lineTo(x - s, y)
                    dia.closeSubpath()
                    p.setBrush(QColor(dia_col))
                    p.setPen(Qt.NoPen)
                    p.drawPath(dia)
                    x += step_x
                y += step_y
                row += 1
            p.restore()
            p.setPen(QColor("#9A6A24" if not err else "#6E5F43"))
            p.setBrush(Qt.NoBrush)
            p.drawPath(body)
            # Корона: три-четыре зелёных пера из макушки. Длина ограничена
            # местом до верха виджета, чтобы перья не уезжали за край.
            if fruit > 0.30:
                cs = smooth((fruit - 0.30) / 0.70)
                ty = by + 6
                max_leaf = max(8.0, ty - 4.0)
                self._leaf(p, cx, ty, min(42 * cs, max_leaf), 15 * cs, -34 - wilt, leaf_col)
                self._leaf(p, cx, ty, min(48 * cs, max_leaf), 16 * cs, -10 - wilt * 0.4, leaf_col2)
                self._leaf(p, cx, ty, min(48 * cs, max_leaf), 16 * cs, 14 + wilt * 0.4, leaf_col)
                self._leaf(p, cx, ty, min(40 * cs, max_leaf), 14 * cs, 36 + wilt, leaf_col2)
        p.end()



class WorkerSignals(QObject):
    log = Signal(str)
    progress = Signal(int, int, str)
    diag = Signal(str)
    finished = Signal(str, object)
    failed = Signal(str, str)
    dotnet_missing = Signal(str, str, str, str)
    update_available = Signal(str, str)


class TaskWorker(QRunnable):
    def __init__(self, name, fn, signals):
        super().__init__()
        self.name = name
        self.fn = fn
        self.signals = signals

    def _log(self, msg):
        # Окно могло закрыться, пока задача работает: emit в мёртвый
        # QObject бросает RuntimeError — гасим, задача обязана дойти до конца.
        try:
            self.signals.log.emit(str(msg))
        except Exception:
            pass

    def run(self):
        try:
            val = self.fn(self._log)
            try:
                self.signals.finished.emit(self.name, val)
            except Exception:
                pass
        except wiresock.DotNetRuntimeMissingError as exc:
            try:
                self.signals.dotnet_missing.emit(self.name, str(exc), getattr(exc, "download_url", "") or "", getattr(exc, "required", "10.0.0") or "10.0.0")
            except Exception:
                pass
        except Exception:
            try:
                self.signals.failed.emit(self.name, traceback.format_exc())
            except Exception:
                pass


def _panel(title, parent=None):
    from PySide6.QtWidgets import QGroupBox
    g = QGroupBox(title, parent)
    g.setObjectName("metalPanel")
    return g


def _scroll_page(title, tabs):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(8)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    inner = QWidget()
    ilay = QVBoxLayout(inner)
    ilay.setContentsMargins(2, 2, 2, 2)
    ilay.setSpacing(8)
    scroll.setWidget(inner)
    lay.addWidget(scroll)
    tabs.addTab(w, title)
    return inner, ilay


def _row(widgets):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    for x in widgets:
        h.addWidget(x)
    h.addStretch(1)
    return w


def _btn(text, fn=None):
    b = QPushButton(text)
    if fn is not None:
        b.clicked.connect(fn)
    return b


def _combo(items, current=None, editable=False):
    c = QComboBox()
    c.setEditable(editable)
    c.addItems([str(x) for x in items])
    if current is not None:
        idx = c.findText(str(current))
        if idx >= 0:
            c.setCurrentIndex(idx)
        elif editable:
            c.setCurrentText(str(current))
        elif c.count():
            c.setCurrentIndex(0)
    return c


def _line(text="", width=None, password=False):
    e = QLineEdit(str(text))
    if password:
        e.setEchoMode(QLineEdit.Password)
    if width:
        e.setFixedWidth(width)
    return e


def _check(text, checked=False):
    c = QCheckBox(text)
    c.setChecked(bool(checked))
    return c


class ExclusionsDialog(QDialog):
    """Окно исключений KizilBypass: слева URL/сайты, справа процессы."""

    def __init__(self, parent, urls_text: str, apps_text: str, tun_apps_text: str = "", tun_ips_text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Исключения KizilBypass")
        self.setModal(True)
        self.resize(820, 520)
        root = QVBoxLayout(self)
        inst_box = _panel("Найденные установки Zapret и WireSock", self)
        inst_layout = QVBoxLayout(inst_box)
        self.installed_label = QLabel("Читаю установленные сервисы...")
        self.installed_label.setWordWrap(True)
        self.installed_label.setObjectName("muted")
        inst_layout.addWidget(self.installed_label)
        inst_layout.addWidget(_btn("Обновить из сервисов", lambda: self.refresh_installed()))
        root.addWidget(inst_box)
        self._installed_snapshot = {}
        hint = QLabel("Исключённое не идёт в обход. URL исключаются из Zapret, а в TUN гео-выходе выходят напрямую. Процессы исключаются из WireSock туннеля и из TUN гео-выхода. Изменения Zapret применяются при следующем запуске обхода. WireSock применяет процессы после записи настроек службы и перезапуска служб. Кнопка обновления подмешивает уже существующие исключения из установленных Zapret и WireSock в эти списки.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        root.addWidget(hint)
        cols = QHBoxLayout()
        root.addLayout(cols)
        left = QVBoxLayout()
        cols.addLayout(left, 1)
        left.addWidget(QLabel("Сайты и URL"))
        self.url_list = QListWidget()
        for item in exclusions.split_urls(urls_text):
            self.url_list.addItem(item)
        left.addWidget(self.url_list, 1)
        url_row = QHBoxLayout()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("example.com или https://example.com")
        self.url_edit.returnPressed.connect(self._add_url)
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(_btn("Добавить", self._add_url))
        left.addLayout(url_row)
        left.addWidget(_btn("Удалить выбранный сайт", self._remove_url))
        right = QVBoxLayout()
        cols.addLayout(right, 1)
        right.addWidget(QLabel("Процессы компьютера"))
        self.app_list = QListWidget()
        for item in exclusions.split_apps(apps_text):
            self.app_list.addItem(item)
        right.addWidget(self.app_list, 1)
        app_row = QHBoxLayout()
        self.app_edit = QLineEdit()
        self.app_edit.setPlaceholderText("firefox.exe или C:\\Games\\game.exe")
        self.app_edit.returnPressed.connect(self._add_app)
        app_row.addWidget(self.app_edit, 1)
        app_row.addWidget(_btn("Добавить", self._add_app))
        right.addLayout(app_row)
        right.addWidget(_btn("Удалить выбранный процесс", self._remove_app))
        tun_box = _panel("ЭКСПЕРИМЕНТАЛЬНО: выборочный TUN (только выбранное)", self)
        tun_layout = QVBoxLayout(tun_box)
        tun_hint = QLabel("БЕСПЛАТНЫЕ туннели не выдерживают трафик всего компьютера. Используйте на свой риск. В TUN уйдут только процессы и IP/домены ниже. Всё остальное пойдёт напрямую и не нагрузит бесплатный узел. Если список пуст, TUN ничего не будет туннелировать.")
        tun_hint.setWordWrap(True)
        tun_hint.setObjectName("muted")
        tun_layout.addWidget(tun_hint)
        tun_cols = QHBoxLayout()
        tun_layout.addLayout(tun_cols)
        tun_left = QVBoxLayout()
        tun_cols.addLayout(tun_left, 1)
        tun_left.addWidget(QLabel("Процессы в TUN"))
        self.tun_app_list = QListWidget()
        for item in exclusions.split_apps(tun_apps_text):
            self.tun_app_list.addItem(item)
        tun_left.addWidget(self.tun_app_list, 1)
        tun_app_row = QHBoxLayout()
        self.tun_app_edit = QLineEdit()
        self.tun_app_edit.setPlaceholderText("firefox.exe или C:\\Games\\game.exe")
        self.tun_app_edit.returnPressed.connect(self._add_tun_app)
        tun_app_row.addWidget(self.tun_app_edit, 1)
        tun_app_row.addWidget(_btn("Добавить", self._add_tun_app))
        tun_left.addLayout(tun_app_row)
        tun_left.addWidget(_btn("Удалить выбранный процесс", self._remove_tun_app))
        tun_right = QVBoxLayout()
        tun_cols.addLayout(tun_right, 1)
        tun_right.addWidget(QLabel("IP, подсети и домены в TUN"))
        self.tun_ip_list = QListWidget()
        for item in exclusions.split_urls(tun_ips_text):
            self.tun_ip_list.addItem(item)
        tun_right.addWidget(self.tun_ip_list, 1)
        tun_ip_row = QHBoxLayout()
        self.tun_ip_edit = QLineEdit()
        self.tun_ip_edit.setPlaceholderText("1.2.3.4, 1.2.3.0/24 или example.com")
        self.tun_ip_edit.returnPressed.connect(self._add_tun_ip)
        tun_ip_row.addWidget(self.tun_ip_edit, 1)
        tun_ip_row.addWidget(_btn("Добавить", self._add_tun_ip))
        tun_right.addLayout(tun_ip_row)
        tun_right.addWidget(_btn("Удалить выбранный IP/домен", self._remove_tun_ip))
        root.addWidget(tun_box)
        self.apply_ws_check = _check("Сразу записать процессы в WireSock (DisallowedApps) и перезапустить службы", False)
        root.addWidget(self.apply_ws_check)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _add_url(self):
        for item in exclusions.split_urls(self.url_edit.text()):
            if self.url_list.findItems(item, Qt.MatchExactly):
                continue
            self.url_list.addItem(item)
        self.url_edit.clear()

    def _remove_url(self):
        for item in self.url_list.selectedItems():
            self.url_list.takeItem(self.url_list.row(item))

    def _add_app(self):
        for item in exclusions.split_apps(self.app_edit.text()):
            exists = any(self.app_list.item(i).text().lower() == item.lower() for i in range(self.app_list.count()))
            if not exists:
                self.app_list.addItem(item)
        self.app_edit.clear()

    def _remove_app(self):
        for item in self.app_list.selectedItems():
            self.app_list.takeItem(self.app_list.row(item))

    def refresh_installed(self):
        try:
            snap = exclusions.installed_services_snapshot()
        except Exception as exc:
            self.installed_label.setText("Не удалось прочитать установленные сервисы: %s" % str(exc)[:220])
            return
        self._installed_snapshot = snap
        z = snap.get("zapret", {}) or {}
        w = snap.get("wiresock", {}) or {}
        zroots = ", ".join(z.get("roots") or []) or "не найден"
        zstate = z.get("service_state") or "служба не установлена"
        zstrat = z.get("registry_strategy") or "стратегия службы не задана"
        wroots = ", ".join(w.get("install_roots") or []) or "не найден"
        wcli = w.get("external_cli") or w.get("bundled_cli") or "CLI не найден"
        self.installed_label.setText("Zapret: %s | корни: %s | в реестре: %s\nWireSock: %s | корни: %s | CLI: %s" % (zstate, zroots, zstrat, w.get("which") or "...", wroots, wcli))
        settings = {"excl_urls": self.urls_value(), "excl_apps": self.apps_value()}
        existing = exclusions.existing_exclusions(settings)
        for item in existing.get("urls", []):
            if not self.url_list.findItems(item, Qt.MatchExactly):
                self.url_list.addItem(item)
        for item in existing.get("apps", []):
            exists = any(self.app_list.item(i).text().lower() == item.lower() for i in range(self.app_list.count()))
            if not exists:
                self.app_list.addItem(item)

    def _add_tun_app(self):
        for item in exclusions.split_apps(self.tun_app_edit.text()):
            exists = any(self.tun_app_list.item(i).text().lower() == item.lower() for i in range(self.tun_app_list.count()))
            if not exists:
                self.tun_app_list.addItem(item)
        self.tun_app_edit.clear()

    def _remove_tun_app(self):
        for item in self.tun_app_list.selectedItems():
            self.tun_app_list.takeItem(self.tun_app_list.row(item))

    def _add_tun_ip(self):
        for item in exclusions.split_urls(self.tun_ip_edit.text()):
            if not self.tun_ip_list.findItems(item, Qt.MatchExactly):
                self.tun_ip_list.addItem(item)
        self.tun_ip_edit.clear()

    def _remove_tun_ip(self):
        for item in self.tun_ip_list.selectedItems():
            self.tun_ip_list.takeItem(self.tun_ip_list.row(item))

    def urls_value(self) -> str:
        return exclusions.join_urls([self.url_list.item(i).text() for i in range(self.url_list.count())])

    def apps_value(self) -> str:
        return exclusions.join_apps([self.app_list.item(i).text() for i in range(self.app_list.count())])

    def tun_apps_value(self) -> str:
        return exclusions.join_apps([self.tun_app_list.item(i).text() for i in range(self.tun_app_list.count())])

    def tun_ips_value(self) -> str:
        return exclusions.join_urls([self.tun_ip_list.item(i).text() for i in range(self.tun_ip_list.count())])


class TrayPopup(QWidget):
    """Маленькое окно статуса по одиночному клику в трее."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setWindowTitle("KizilBypass")
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(4000)
        self._hide_timer.timeout.connect(self.hide)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        self.title_label = QLabel("KizilBypass")
        f = QFont("Segoe UI", 11)
        f.setBold(True)
        self.title_label.setFont(f)
        lay.addWidget(self.title_label)
        self.state_label = QLabel("…")
        self.state_label.setWordWrap(True)
        lay.addWidget(self.state_label)
        self.path_label = QLabel("")
        self.path_label.setWordWrap(True)
        self.path_label.setObjectName("muted")
        lay.addWidget(self.path_label)
        self.setStyleSheet(METALLIC_QSS)
        self.setMinimumWidth(300)
        self.setMaximumWidth(380)

    def set_status(self, state_text: str, path_text: str):
        # state_text может содержать rich-разметку цветной точки ● (см. _tray_status_texts)
        if state_text and "<span" in state_text:
            self.state_label.setTextFormat(Qt.RichText)
        else:
            self.state_label.setTextFormat(Qt.PlainText)
        self.state_label.setText(state_text or "…")
        self.path_label.setTextFormat(Qt.PlainText)
        self.path_label.setText(path_text or "")
        self.adjustSize()

    def show_near_tray(self, tray_icon):
        try:
            geo = tray_icon.geometry()
            screen = self.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen else geo
            x = geo.x() + geo.width() - self.width()
            y = geo.y() - self.height() - 8
            if y < avail.y():
                y = geo.y() + geo.height() + 8
            x = max(avail.x() + 4, min(x, avail.x() + avail.width() - self.width() - 4))
            y = max(avail.y() + 4, min(y, avail.y() + avail.height() - self.height() - 4))
            self.move(x, y)
        except Exception:
            pass
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            self._hide_timer.start()
        except Exception:
            pass

    def hideEvent(self, event):
        try:
            self._hide_timer.stop()
        except Exception:
            pass
        super().hideEvent(event)


class KizilApp(QMainWindow):
    MASK_DOMAINS = ("vk.ru", "vkvideo.ru", "max.ru", "web.max.ru", "lenta.ru", "ya.ru", "yandex.ru", "mail.ru", "ok.ru", "google.com", "microsoft.com", "apple.com", "common.dot.dns.yandex.net")
    MASK_PROTOCOLS = ("quic", "dns", "stun", "sip")
    MASK_BROWSERS = ("curl", "random", "chrome", "firefox")

    def __init__(self):
        super().__init__()
        self.s = settings_mod.load()
        self.pool = QThreadPool.globalInstance()
        # Сигналы ПРИВЯЗАНЫ к окну (parent=self): без родителя QObject после
        # GC умирал, и воркеры на shutdown ловили "Signal source has been deleted".
        self.signals = WorkerSignals(self)
        self.proc = zapret_mgr.ZapretProcess()
        self.geo_proc = geoproxy.GeoProxyProcess()
        self.gc_runner = None
        self.ws_probe_stop = threading.Event()
        self.combined_probe_stop = threading.Event()
        self.simple_stop = threading.Event()
        self.simple_busy = False
        self.simple_state = "off"
        self._simple_busy_since = 0.0
        self._header_ws_connected = False
        self._header_z_running = False
        self._gc_best = []
        self.signals.log.connect(self._append_log)
        self.signals.progress.connect(self._on_simple_progress)
        self.signals.diag.connect(self._on_diag_signal)
        self.signals.finished.connect(self._on_result_dispatch)
        self.signals.failed.connect(self._on_failed_dispatch)
        self.signals.dotnet_missing.connect(self._on_dotnet_missing)
        self.signals.update_available.connect(self._on_update_available)
        self._quit_requested = False
        self._tray_single_timer = QTimer(self)
        self._tray_single_timer.setSingleShot(True)
        self._tray_single_timer.timeout.connect(self._show_tray_popup)
        self._build()
        self._setup_tray()
        self._sync_from_settings()
        self._refresh_status()
        self._refresh_combined_status()
        self._header_timer = QTimer(self)
        self._header_timer.timeout.connect(self._header_tick)
        self._header_timer.start(5000)
        QTimer.singleShot(600, self._startup_tasks)

    # ---------- helpers ----------
    def _log(self, msg):
        self.signals.log.emit(str(msg))

    def _run_bg(self, name, fn):
        self.pool.start(TaskWorker(name, fn, self.signals))

    def _simple_probe_live_set(self, text):
        try:
            if not hasattr(self, "simple_probe_live_label"):
                return
            s = " ".join(str(text or "").replace(chr(13), " ").replace(chr(10), " ").split())
            if len(s) > 118:
                s = s[:115] + "..."
            self.simple_probe_live_label.setText(s)
        except Exception:
            pass

    def _simple_probe_live_clear(self):
        try:
            if hasattr(self, "simple_probe_live_label"):
                self.simple_probe_live_label.setText("")
        except Exception:
            pass

    def _on_simple_progress(self, done, total, label):
        self._simple_set_status("Проверяю способы: %s (%s/%s)" % (label, done + 1, total))
        self._simple_probe_live_set("Сейчас: %s (%s/%s)" % (label, done + 1, total))
        self._simple_progress_set(done, total, label)

    def _on_diag_signal(self, report):
        self._set_diag_text(report)
        self._append_log("Диагностика завершена")

    def _append_log(self, msg):
        try:
            self.logtxt.appendPlainText(str(msg))
            self.logtxt.verticalScrollBar().setValue(self.logtxt.verticalScrollBar().maximum())
        except Exception:
            pass
        try:
            if getattr(self, "_simple_probe_running", False):
                self._simple_probe_live_set(msg)
        except Exception:
            pass

    def _save_settings(self):
        try:
            self.s["strategy"] = self.strategy_combo.currentText()
            self.s["game_filter_mode"] = self.game_mode_combo.currentText()
            self.s["game_tcp_range"] = self.game_tcp_edit.text().strip() or "1024-65535"
            self.s["game_udp_range"] = self.game_udp_edit.text().strip() or "1024-65535"
            self.s["youtube_ws_mode"] = self.yt_ws_combo.currentText()
            self.s["check_updates"] = bool(self.check_upd_check.isChecked())
            settings_mod.save(self.s)
        except Exception:
            pass

    # ---------- layout ----------
    def _build(self):
        self.setWindowTitle("%s v%s" % (__app_name__, __version__))
        # Всегда открываемся в простом режиме: сохранённый ui_mode=manual игнорируем при старте.
        self._initial_manual = False
        try:
            if (self.s.get("ui_mode") or "simple") != "simple":
                self.s["ui_mode"] = "simple"
                settings_mod.save(self.s)
        except Exception:
            pass
        self.resize(1020, 760) if self._initial_manual else self.resize(900, 700)
        self.setMinimumSize(860, 620)
        self.setStyleSheet(METALLIC_QSS)
        try:
            icon_png = paths.assets_dir() / "pineapple.png"
            if icon_png.exists():
                from PySide6.QtGui import QIcon
                self.setWindowIcon(QIcon(str(icon_png)))
        except Exception:
            pass
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # Тонкая металлическая кромка сверху (акцент, без градиентного текста).
        strip = QFrame()
        strip.setFixedHeight(3)
        strip.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #155E75, stop:0.5 #22D3EE, stop:1 #3E6D99);")
        root.addWidget(strip)
        top = QWidget()
        th = QHBoxLayout(top)
        th.setContentsMargins(16, 10, 16, 6)
        self.status_label = QLabel("...")
        self.status_label.setObjectName("headerStatus")
        self.status_label.setTextFormat(Qt.RichText)
        self.status_label.setMinimumHeight(28)
        self.status_label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        th.addWidget(self.status_label)
        th.addStretch(1)
        self.admin_label = QLabel("")
        self.admin_label.setObjectName("adminLabel")
        th.addWidget(self.admin_label)
        self.btn_admin = _btn("Режим админа", self._elevate)
        th.addWidget(self.btn_admin)
        self._refresh_admin_button()
        root.addWidget(top)
        self._build_modebar(root)
        # Простой режим целиком.
        self.simple_frame = QWidget()
        self._build_simple(self.simple_frame)
        root.addWidget(self.simple_frame)
        # Ручной режим: весь прежний интерфейс.
        # manual_frame ОБЯЗАН быть в root layout главного окна (parent=central),
        # иначе setVisible() откроет его отдельным top-level окном поверх главного.
        self.manual_frame = QWidget(central)
        ml = QVBoxLayout(self.manual_frame)
        ml.setContentsMargins(8, 4, 8, 8)
        comb = _panel("Общий статус", self.manual_frame)
        ch = QHBoxLayout(comb)
        self.combined_status_label = QLabel("Общий статус: ...")
        ch.addWidget(self.combined_status_label)
        ch.addStretch(1)
        ch.addWidget(_btn("Обновить общий статус", self._refresh_combined_status))
        ml.addWidget(comb)
        self.tabs = QTabWidget()
        ml.addWidget(self.tabs, 1)
        self._build_zapret(self.tabs)
        self._build_goodcheck(self.tabs)
        self._build_wiresock(self.tabs)
        self._build_combined(self.tabs)
        self._build_diag(self.tabs)
        self._build_geoexit(self.tabs)
        log_panel = _panel("Лог", self.manual_frame)
        ll = QVBoxLayout(log_panel)
        self.logtxt = QPlainTextEdit()
        self.logtxt.setReadOnly(True)
        self.logtxt.setMaximumBlockCount(5000)
        ll.addWidget(self.logtxt)
        brow = _row([_btn("Очистить лог", self._clear_log), _btn("Сохранить лог", self._save_log), _btn("Открыть папку данных", lambda: open_path(paths.work_dir()))])
        ll.addWidget(brow)
        ml.addWidget(log_panel)
        root.addWidget(self.manual_frame)
        if self._initial_manual:
            self.simple_frame.setVisible(False)
        else:
            self.manual_frame.setVisible(False)
        self._refresh_modebar()
        self._simple_paint()

    def _build_modebar(self, parent_layout):
        bar = QWidget()
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 4, 16, 4)
        self.mode_label = QLabel("Самостоятельный режим" if not self._initial_manual else "Ручной режим")
        self.btn_mode_simple = _btn("Самостоятельный режим", self._show_simple)
        self.btn_mode_manual = _btn("Ручной режим", self._show_manual)
        h.addWidget(self.btn_mode_simple)
        h.addWidget(self.btn_mode_manual)
        h.addWidget(self.mode_label)
        h.addStretch(1)
        parent_layout.addWidget(bar)

    def _refresh_modebar(self):
        try:
            manual = (self.s.get("ui_mode") or "simple") == "manual"
            self.mode_label.setText("Ручной режим" if manual else "Самостоятельный режим")
            self.btn_mode_simple.setEnabled(manual)
            self.btn_mode_manual.setEnabled(not manual)
        except Exception:
            pass

    def _show_simple(self):
        self.s["ui_mode"] = "simple"
        settings_mod.save(self.s)
        self.manual_frame.setVisible(False)
        self.simple_frame.setVisible(True)
        self.resize(900, 700)
        self._refresh_modebar()
        self._simple_paint()

    def _show_manual(self):
        self.s["ui_mode"] = "manual"
        settings_mod.save(self.s)
        self.simple_frame.setVisible(False)
        self.manual_frame.setVisible(True)
        self.resize(1020, 760)
        self._refresh_modebar()

    def _clear_log(self):
        self.logtxt.clear()

    def _save_log(self):
        try:
            p = paths.logs_dir() / "app-log.txt"
            p.write_text(self.logtxt.toPlainText(), encoding="utf-8")
            self._log("Лог сохранён: " + str(p))
        except Exception as exc:
            QMessageBox.critical(self, __app_name__, str(exc))

    def _check_dotnet_at_startup(self):
        try:
            cli = wiresock.cli_path()
        except Exception:
            return
        try:
            wiresock.check_dotnet_runtime(cli)
        except wiresock.DotNetRuntimeMissingError as exc:
            QTimer.singleShot(350, lambda: self._on_dotnet_missing("startup", str(exc), getattr(exc, "download_url", "") or "", getattr(exc, "required", "10.0.0") or "10.0.0"))
        except Exception:
            pass

    def _startup_admin_hint(self):
        try:
            if is_admin():
                return
            if self.s.get("admin_startup_hint") is False:
                return
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Warning)
            msg.setWindowTitle(__app_name__)
            msg.setText("Приложение запущено без прав администратора.")
            msg.setInformativeText("Для Zapret и WireSock желательно запускать KizilBypass от администратора: иначе Zapret может падать с WinError 740, а проверка способов не сможет подготовить конфиги WireSock. Перезапустить сейчас с правами администратора?")
            msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            msg.setButtonText(QMessageBox.Yes, "Режим админа")
            msg.setButtonText(QMessageBox.No, "Продолжить без прав")
            msg.setDefaultButton(QMessageBox.Yes)
            if msg.exec() == QMessageBox.Yes:
                self._elevate()
        except Exception:
            pass

    def _startup_tasks(self):
        self._startup_admin_hint()
        self._check_dotnet_at_startup()
        if self.s.get("check_app_updates", True):
            def app_task(log):
                try:
                    res = appupdate.check_latest(timeout=20)
                    latest = str(res.get("latest") or "").strip()
                    url = str(res.get("url") or appupdate.RELEASES_URL).strip()
                    if latest and appupdate.is_newer(latest, __version__):
                        skip = str(self.s.get("app_update_skip_version") or "").strip()
                        if skip and not appupdate.is_newer(latest, skip):
                            log("KizilBypass %s уже доступен, но вы выбрали «Пропустить эту версию». Ссылка: %s" % (latest, url))
                            return {"latest": latest, "url": url, "skipped": True}
                        log("Доступна новая версия KizilBypass %s (установлена v%s). Релиз: %s" % (latest, __version__, url))
                        try:
                            self.signals.update_available.emit(latest, url)
                        except Exception:
                            pass
                        return {"latest": latest, "url": url, "prompted": True}
                    log("KizilBypass актуален: установлена v%s, последняя на GitHub %s" % (__version__, latest or "?"))
                    return {"latest": latest, "url": url}
                except Exception as exc:
                    log("Проверка обновления KizilBypass пропущена: %s" % str(exc)[:400])
                    return {"error": str(exc)[:400]}
            self._run_bg("app_update", app_task)
        if self.s.get("check_updates", True):
            def task(log):
                try:
                    local, remote = zapret_mgr.check_updates()
                    if remote and local and remote != local:
                        log("Доступна новая версия zapret Flowseal: %s (установлена %s). Релизы: https://github.com/Flowseal/zapret-discord-youtube/releases" % (remote, local))
                    else:
                        log("Фаза актуальна: %s" % (local or "?")) if False else log("zapret Flowseal актуален: %s" % (local or "?"))
                except Exception as exc:
                    log("Проверка обновлений zapret пропущена: %s" % exc)
            self._run_bg("updates", task)

    def _setup_tray(self):
        self.tray_icon = None
        self.tray_popup = TrayPopup(self)
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            icon = self.windowIcon()
            if icon.isNull():
                png = paths.assets_dir() / "pineapple.png"
                if png.exists():
                    icon = QIcon(str(png))
            self.tray_icon = QSystemTrayIcon(icon, self)
            self.tray_icon.setToolTip("KizilBypass")
            menu = QMenu()
            act_off = menu.addAction("Выключить")
            act_off.triggered.connect(self._tray_turn_off)
            act_restart = menu.addAction("Перезапустить конфиг")
            act_restart.triggered.connect(self._tray_restart_config)
            menu.addSeparator()
            act_stop_exit = menu.addAction("Остановить и выйти")
            act_stop_exit.triggered.connect(self._tray_stop_and_exit)
            act_exit = menu.addAction("Выйти")
            act_exit.triggered.connect(self._quit_app)
            self.tray_icon.setContextMenu(menu)
            self.tray_icon.activated.connect(self._on_tray_activated)
            self.tray_icon.show()
        except Exception:
            pass

    def _on_tray_activated(self, reason):
        try:
            if reason == QSystemTrayIcon.Trigger:
                self._tray_single_timer.start(280)
            elif reason == QSystemTrayIcon.DoubleClick:
                self._tray_single_timer.stop()
                self._hide_tray_popup()
                self._show_main_window()
        except Exception:
            pass

    def _show_main_window(self):
        try:
            self._hide_tray_popup()
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass

    def _hide_tray_popup(self):
        try:
            if getattr(self, "tray_popup", None) is not None:
                self.tray_popup.hide()
        except Exception:
            pass

    def _tray_status_texts(self):
        st = getattr(self, "_last_header_status", {}) or {}
        connected = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "simple_state", "off") == "on")
        z_on = bool(getattr(self, "_header_z_running", False))
        if getattr(self, "simple_busy", False) or getattr(self, "simple_state", "off") == "busy":
            state = "… VPN: выполняется операция"
        elif connected:
            state = "● VPN включён"
        else:
            state = "● VPN выключен"
        parts = []
        header = ""
        try:
            header = self.status_label.text().strip()
            # RichText-шапка: text() отдаёт разметку, для трея берём plain
            if "<" in header:
                header = __import__("re").sub(r"<[^>]+>", "", header).strip()
                header = header.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        except Exception:
            header = ""
        if header:
            parts.append(header)
        try:
            label = self.simple_status_label.text().strip()
        except Exception:
            label = ""
        if label and label not in ("ВКЛ", "ВЫКЛ"):
            parts.append("Активный путь: " + label)
        zapret_name = (st.get("z_strategy") or "") if isinstance(st, dict) else ""
        ws_dpi = (st.get("ws_dpi_preset_name") or "") if isinstance(st, dict) else ""
        active_prof = (st.get("ws_active_profile") or st.get("ws_profile") or "") if isinstance(st, dict) else ""
        if connected:
            path_bits = []
            if zapret_name:
                path_bits.append("Zapret: " + str(zapret_name))
            if active_prof:
                path_bits.append("WireSock: " + str(active_prof))
            if ws_dpi:
                path_bits.append("DPI WireSock: " + str(ws_dpi))
            if path_bits:
                parts.append("Сейчас: " + " | ".join(path_bits))
        elif z_on:
            parts.append("Zapret работает, WireSock туннель выключен")
        return state, "\n".join([p for p in parts if p])

    def _show_tray_popup(self):
        try:
            if getattr(self, "tray_icon", None) is None or getattr(self, "tray_popup", None) is None:
                return
            state_text, path_text = self._tray_status_texts()
            # Цветная точка в попапе: эмодзи 🟢/🔴 клипятся в Qt (Segoe UI Emoji вне строкового бокса),
            # используем увеличенный ● обычного Segoe UI в RichText.
            if state_text.startswith("● VPN включён"):
                state_text = '<span style="font-size:14pt;color:#34D399">●</span>' + state_text[1:]
            elif state_text.startswith("● VPN выключен"):
                state_text = '<span style="font-size:14pt;color:#F87171">●</span>' + state_text[1:]
            self.tray_popup.set_status(state_text, path_text)
            self.tray_popup.show_near_tray(self.tray_icon)
        except Exception:
            pass

    def _tray_turn_off(self):
        try:
            self._tray_single_timer.stop()
            self._hide_tray_popup()
            if getattr(self, "simple_busy", False):
                return
            if getattr(self, "simple_state", "off") == "on" or getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False):
                self._simple_stop()
            elif getattr(self, "geo_proc", None) is not None and self.geo_proc.is_running():
                self._geo_stop()
        except Exception:
            pass

    def _tray_restart_config(self):
        try:
            self._tray_single_timer.stop()
            self._hide_tray_popup()
            if getattr(self, "simple_busy", False):
                return
            was_on = getattr(self, "simple_state", "off") == "on" or getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False)
            if was_on:
                self._simple_stop()
                QTimer.singleShot(2500, self._tray_restart_after_stop)
                self._simple_set_status("Трей: перезапуск конфига — сначала выключаю обход, потом включу заново")
            else:
                self._simple_start()
        except Exception:
            pass

    def _tray_restart_after_stop(self):
        try:
            if not getattr(self, "simple_busy", False):
                self._simple_start()
        except Exception:
            pass

    def _tray_stop_and_exit(self):
        try:
            self._tray_single_timer.stop()
        except Exception:
            pass
        self._hide_tray_popup()
        if getattr(self, "_stop_exit_running", False):
            return
        self._pending_stop_exit = True
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass
        try:
            self._simple_set_status("Останавливаю всё и выхожу…")
        except Exception:
            pass
        self._log("Трей: Остановить и выйти — останавливаю гео-выход, Zapret и WireSock, затем закрываю приложение")
        for _ev in (getattr(self, "simple_stop", None), getattr(self, "ws_probe_stop", None), getattr(self, "combined_probe_stop", None)):
            try:
                if _ev is not None:
                    _ev.set()
            except Exception:
                pass
        if not hasattr(self, "_stop_exit_timer"):
            self._stop_exit_timer = QTimer(self)
            self._stop_exit_timer.timeout.connect(self._tray_stop_exit_tick)
        self._stop_exit_timer.start(400)
        self._tray_stop_exit_tick()

    def _tray_stop_exit_tick(self):
        try:
            if getattr(self, "_stop_exit_running", False) or not getattr(self, "_pending_stop_exit", False):
                return
            if getattr(self, "simple_busy", False) or getattr(self, "simple_state", "off") == "busy":
                return
            try:
                self._stop_exit_timer.stop()
            except Exception:
                pass
            self._start_tray_stop_exit()
        except Exception:
            pass

    def _start_tray_stop_exit(self):
        self._stop_exit_running = True
        self._pending_stop_exit = False
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_paint()
        self._simple_set_status("Останавливаю всё и выхожу…")
        def task(log):
            summary = []
            try:
                if getattr(self, "geo_proc", None) is not None and self.geo_proc.is_running():
                    self.geo_proc.stop(log=log)
                    summary.append("гео-выход остановлен")
                    log("Остановить и выйти: гео-выход (sing-box) остановлен")
                else:
                    summary.append("гео-выход уже выключен")
            except Exception as exc:
                summary.append("гео-выход: ошибка")
                log("Остановить и выйти: гео-выход: %s" % str(exc)[:300])
            try:
                self._geo_ws_before = {}
            except Exception:
                pass
            try:
                if getattr(self, "gc_runner", None) is not None:
                    self.gc_runner.stop()
                    summary.append("GoodCheck остановлен")
                    log("Остановить и выйти: GoodCheck остановлен")
            except Exception as exc:
                log("Остановить и выйти: GoodCheck: %s" % str(exc)[:300])
            try:
                m_start, m_stop, m_run = self._combined_callbacks()
                result = combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
                log("Остановить и выйти: объединённый стоп: %s" % result)
                summary.append("Zapret и туннель WireSock остановлены")
            except Exception as exc:
                summary.append("Zapret и туннель: ошибка")
                log("Остановить и выйти: объединённый стоп: %s" % str(exc)[:300])
            try:
                if zapret_mgr.service_installed() and zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) == "RUNNING":
                    state = zapret_mgr.stop_service_sc(log=log)
                    summary.append("служба zapret: %s" % state)
                    log("Остановить и выйти: служба zapret повторно остановлена: %s" % state)
            except Exception as exc:
                log("Остановить и выйти: служба zapret: %s" % str(exc)[:300])
            try:
                installed = [n for n in wiresock.ALL_SERVICES if wiresock.service_state(n) is not None]
                running = [n for n in installed if wiresock.service_state(n) == "RUNNING"]
                if running:
                    states = wiresock.stop_services_sc(log=log)
                    summary.append("службы WireSock остановлены")
                    log("Остановить и выйти: службы WireSock остановлены: %s" % states)
                elif installed:
                    summary.append("службы WireSock уже остановлены")
                else:
                    summary.append("службы WireSock не установлены")
            except Exception as exc:
                summary.append("службы WireSock: ошибка")
                log("Остановить и выйти: службы WireSock: %s" % str(exc)[:300])
            try:
                if getattr(self, "proc", None) is not None and self.proc.is_running():
                    self.proc.stop()
                    summary.append("ручной winws2 остановлен")
                    log("Остановить и выйти: ручной winws2 остановлен")
            except Exception as exc:
                log("Остановить и выйти: ручной winws2: %s" % str(exc)[:300])
            log("Остановить и выйти: готово (%s). Закрываю приложение." % "; ".join(summary))
            return {"summary": "; ".join(summary)}
        self._run_bg("tray_stop_exit", task)

    def _finish_stop_and_exit(self):
        self._stop_exit_running = False
        self._pending_stop_exit = False
        self.simple_busy = False
        self._simple_busy_since = 0.0
        self._quit_requested = True
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            self._tray_single_timer.stop()
        except Exception:
            pass
        self._hide_tray_popup()
        try:
            if getattr(self, "tray_icon", None) is not None:
                self.tray_icon.hide()
        except Exception:
            pass
        self.close()
        self._final_quit()

    def _final_quit(self):
        try:
            if getattr(self, "_final_quit_done", False):
                return
            self._final_quit_done = True
        except Exception:
            pass
        self._quit_requested = True
        for _name in ("_tray_single_timer", "_header_timer", "_stop_exit_timer"):
            try:
                _obj = getattr(self, _name, None)
                if _obj is not None:
                    _obj.stop()
            except Exception:
                pass
        try:
            if getattr(self, "tray_popup", None) is not None:
                self.tray_popup.hide()
        except Exception:
            pass
        try:
            if getattr(self, "tray_icon", None) is not None:
                self.tray_icon.hide()
        except Exception:
            pass
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None:
                try:
                    self.pool.clear()
                except Exception:
                    pass
                try:
                    self.pool.waitForDone(3000)
                except Exception:
                    pass
                app.quit()
        except Exception:
            pass

    def _quit_app(self):
        self._quit_requested = True
        try:
            self._tray_single_timer.stop()
        except Exception:
            pass
        try:
            self._hide_tray_popup()
        except Exception:
            pass
        try:
            if getattr(self, "tray_icon", None) is not None:
                self.tray_icon.hide()
        except Exception:
            pass
        self.close()
        self._final_quit()

    def closeEvent(self, ev):
        if not getattr(self, "_quit_requested", False) and getattr(self, "tray_icon", None) is not None:
            try:
                self._hide_tray_popup()
            except Exception:
                pass
            try:
                self._save_settings()
            except Exception:
                pass
            ev.ignore()
            self.hide()
            try:
                state_text, path_text = self._tray_status_texts()
                self.tray_icon.showMessage("KizilBypass свёрнут в трей", state_text + ("\n" + path_text if path_text else "") + "\nДвойной клик по иконке — открыть окно, правая кнопка — меню.", self.tray_icon.icon(), 4000)
            except Exception:
                pass
            return
        try:
            if self.gc_runner is not None:
                self.gc_runner.stop()
        except Exception:
            pass
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            if self.proc.is_running():
                self.proc.stop()
        except Exception:
            pass
        try:
            self.geo_proc.stop()
        except Exception:
            pass
        super().closeEvent(ev)
        self._final_quit()

    def _refresh_admin_button(self):
        try:
            if is_admin():
                self.admin_label.setText("Администратор")
                self.btn_admin.setEnabled(False)
                self.btn_admin.setToolTip("Приложение уже запущено с правами администратора")
            else:
                self.admin_label.setText("")
                self.btn_admin.setEnabled(True)
                self.btn_admin.setToolTip("Перезапустить приложение с правами администратора (UAC)")
        except Exception:
            pass

    def _elevate(self):
        try:
            if relaunch_admin():
                self._quit_requested = True
                self.close()
        except Exception as exc:
            QMessageBox.critical(self, __app_name__, str(exc))

    # ---------- Самостоятельный (простой) режим ----------
    def _simple_resolved_for(self, zapret, ws_key):
        return {"zapret": zapret, "ws_dpi": dict(warp.DPI_PRESETS.get(ws_key or "off", {})), "ws_key": ws_key or "off"}

    def _simple_readout(self):
        zapret = (self.s.get("simple_last_zapret") or "").strip()
        ws_key = self.s.get("simple_last_ws_key")
        kind = (self.s.get("simple_last_kind") or "").strip().lower()
        if not zapret and not ws_key:
            zapret = (self.s.get("strategy") or "").strip()
            ws_key = self.s.get("ws_dpi_preset") or "masque"
            kind = "both" if zapret and ws_key else "ws"
        if ws_key is None:
            ws_key = ""
        ws_key = str(ws_key)
        if not kind:
            kind = "zapret" if ws_key == "" else "ws"
        if kind == "zapret":
            ws_key = ""
        elif not ws_key:
            ws_key = "off"
        if not zapret:
            zapret = "off"
        return (zapret, ws_key, kind)

    def _simple_save_choice(self, zapret, ws_key, kind, best_label=None, score=None, total=None):
        try:
            self.s["simple_last_zapret"] = zapret or "off"
            self.s["simple_last_ws_key"] = ws_key if ws_key is not None else ""
            self.s["simple_last_kind"] = kind or "ws"
            if best_label is not None:
                self.s["simple_best_label"] = best_label or ""
            if score is not None:
                self.s["simple_best_score"] = int(score or 0)
            if total is not None:
                self.s["simple_best_total"] = int(total or 0)
            if ws_key:
                self.s["ws_dpi_preset"] = ws_key
            settings_mod.save(self.s)
        except Exception:
            pass

    def _simple_best_text(self):
        score = int(self.s.get("simple_best_score") or 0)
        total = int(self.s.get("simple_best_total") or 0)
        if total > 0:
            return "Лучший способ: %s — %d/%d откликов" % (self.s.get("simple_best_label") or "—", score, total)
        return "Способы ещё не проверялись — нажмите «Проверить способы»"

    def _simple_on_text(self, zapret="", ws_key="", kind=""):
        """Короткий статус под ананасом: без пресета "?" и без списка DPI-ключей WireSock."""
        try:
            parts = []
            z = str(zapret or "").strip()
            if z and z.lower() not in ("off", "none", "manual", "service"):
                name = z.replace("\\", "/").split("/")[-1].strip()
                if name and len(name) <= 48:
                    parts.append("Zapret: " + name)
                else:
                    parts.append("Zapret")
            elif z and z.lower() in ("manual", "service"):
                parts.append("Zapret")
            k = str(ws_key or "").strip()
            if k and k.lower() not in ("off", "none"):
                parts.append("WireSock")
            if parts:
                return "VPN включён: " + " + ".join(parts)
        except Exception:
            pass
        return "VPN включён"

    def _simple_set_status(self, text):
        try:
            self.simple_status_label.setText(text)
        except Exception:
            pass

    def _simple_paint(self, animate=True):
        try:
            state = getattr(self, "simple_state", "off")
            if state == "on":
                self.power_switch.set_on(True, animate=animate)
                self.simple_label.setText("ВКЛ")
                self.simple_power_btn.setText("ВЫКЛ")
                self.simple_power_btn.setToolTip("Выключить обход")
                self.simple_power_btn.setEnabled(True)
            elif state == "busy":
                self.power_switch.set_busy()
                self.simple_label.setText("…")
                self.simple_power_btn.setText("…")
                self.simple_power_btn.setEnabled(False)
            elif state == "error":
                self.power_switch.set_error()
                self.simple_label.setText("ОШИБКА")
                self.simple_power_btn.setText("ВКЛ")
                self.simple_power_btn.setToolTip("Включить обход")
                self.simple_power_btn.setEnabled(True)
            else:
                self.power_switch.set_on(False, animate=animate)
                self.simple_label.setText("ВЫКЛ")
                self.simple_power_btn.setText("ВКЛ")
                self.simple_power_btn.setToolTip("Включить обход")
                self.simple_power_btn.setEnabled(True)
            self._simple_probe_refresh()
        except Exception:
            pass

    def _simple_probe_refresh(self):
        try:
            if not hasattr(self, "btn_simple_probe"):
                return
            state = getattr(self, "simple_state", "off")
            busy = bool(getattr(self, "simple_busy", False)) or state == "busy"
            vpn_on = state == "on" or bool(getattr(self, "_header_ws_connected", False)) or bool(getattr(self, "_header_z_running", False))
            enabled = (not busy) and (not vpn_on) and state in ("off", "error")
            self.btn_simple_probe.setEnabled(enabled)
        except Exception:
            pass

    def _toggle_power(self):
        if getattr(self, "simple_busy", False):
            return
        if getattr(self, "simple_state", "off") == "on":
            self._simple_stop()
        else:
            self._simple_start()

    def _simple_arm_watchdog(self):
        self._simple_busy_since = time.time()
        QTimer.singleShot(90000, self._simple_watchdog_fire)

    def _simple_watchdog_fire(self):
        try:
            if not getattr(self, "simple_busy", False) and getattr(self, "simple_state", "off") != "busy":
                return
            since = getattr(self, "_simple_busy_since", 0) or 0
            if since and (time.time() - since) < 85:
                return
            actual_on = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False))
            self._log("Самостоятельный режим: операция не завершилась за 90 с — снимаю busy по фактическому состоянию шапки")
            self.simple_busy = False
            self._simple_busy_since = 0.0
            self.simple_state = "on" if actual_on else "off"
            self._simple_set_status("VPN включён" if actual_on else "VPN выключен")
            self._simple_paint()
        except Exception:
            pass

    def _simple_sync_passive(self):
        try:
            if getattr(self, "_simple_probe_running", False):
                return
            actual_on = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False))
            shown_on = getattr(self, "simple_state", "off") == "on"
            busy = bool(getattr(self, "simple_busy", False)) or getattr(self, "simple_state", "off") == "busy"
            since = getattr(self, "_simple_busy_since", 0) or 0
            # Факт подключения наступил, а фоновая задача (CLI connect/status/endpoint)
            # ещё не дошла до finished: не ждём watchdog 90 с — снимаем ожидание
            # и анимируем росток в полный ананас сразу. Сама задача при завершении
            # уже не нужна для экрана (диспетчер повторно выставит ВКЛ).
            if busy and actual_on:
                self._log("Самостоятельный режим: VPN фактически включён (шапка) — снимаю ожидание, росток дорастает до ананаса")
                self.simple_busy = False
                self._simple_busy_since = 0.0
                self.simple_state = "on"
                self._sync_off_streak = 0
                self._simple_paint(animate=True)
                zapret, ws_key, kind = self._simple_readout()
                self._simple_set_status(self._simple_on_text(zapret, ws_key, kind))
                return
            if busy:
                if since and (time.time() - since) >= 90:
                    self._log("Самостоятельный режим: busy дольше 90 с — привожу к факту (VPN %s)" % ("включён" if actual_on else "выключен"))
                    self.simple_busy = False
                    self._simple_busy_since = 0.0
                    self.simple_state = "on" if actual_on else "off"
                    self._simple_set_status("VPN включён" if actual_on else "VPN выключен")
                    self._simple_paint()
                return
            # Анти-мерцание: одиночный ложный "выключено" от шапки (CLI не ответил
            # за таймаут) не гасит экран — нужно два подряд (тика по 5 с).
            if actual_on:
                self._sync_off_streak = 0
            elif shown_on:
                self._sync_off_streak = int(getattr(self, "_sync_off_streak", 0) or 0) + 1
                if self._sync_off_streak < 2:
                    return
                self._sync_off_streak = 0
            if actual_on and not shown_on:
                self.simple_state = "on"
                # Пассивный sync по шапке — без анимации: факт уже наступил,
                # росток/ананас показываем сразу в финальном виде.
                self._simple_paint(animate=False)
                zapret, ws_key, kind = self._simple_readout()
                self._simple_set_status(self._simple_on_text(zapret, ws_key, kind))
            elif shown_on and not actual_on:
                self.simple_state = "off"
                self._simple_paint(animate=False)
                self._simple_set_status("VPN выключён")
        except Exception:
            pass

    def _simple_bootstrap_in_task(self, log):
        bootstrap.ensure_wiresock_services(log=log)
        prof = bootstrap.ensure_profile(self.s, log=log, ensure_imported=self._ensure_profile_imported)
        if prof and prof != (self.s.get("warp_profile_name") or ""):
            self.s["warp_profile_name"] = prof
        return prof

    def _simple_start(self):
        if self.simple_busy:
            return
        if not self._require_admin_for_probe("Включение обхода"):
            return
        ui = self._capture_ui_state()
        zapret, ws_key, kind = self._simple_readout()
        ui_prof = (ui.get("ws_profile") or "").strip()
        if ui_prof:
            self.s["warp_profile_name"] = ui_prof
        resolved = self._simple_resolved_for(zapret, ws_key)
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_arm_watchdog()
        self._simple_paint()
        self._simple_set_status("Готовлю WireSock и включаю обход…")
        def task(log):
            prof = self._simple_bootstrap_in_task(log)
            log("Самостоятельный режим: профиль для запуска: %s" % prof)
            m_start, m_stop, m_run = self._combined_callbacks()
            if kind == "zapret":
                combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
                m_start(zapret)
                log("Самостоятельный режим: Zapret запущен вручную: %s (WireSock отключён)" % zapret)
                result = {"zapret": "manual", "ws": "untouched"}
            else:
                result = combined.start_combined(log, self.s, resolved, ws_profile=prof, ws_opts=ui.get("ws_opts"), zapret_mode="manual", manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)
            return {"result": result, "zapret": zapret, "ws_key": ws_key, "kind": kind, "prof": prof}
        self._run_bg("simple_start", task)

    def _simple_stop(self):
        if self.simple_busy:
            return
        ui = self._capture_ui_state()
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_arm_watchdog()
        self._simple_paint()
        self._simple_set_status("Выключаю обход…")
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            result = combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            return {"result": result}
        self._run_bg("simple_stop", task)

    def _simple_progress_set(self, done, total, label=None):
        try:
            total = int(total or 0)
            done = int(done or 0)
        except Exception:
            return
        try:
            if total > 0:
                shown = max(0, min(done, total))
                self.simple_progress.setMaximum(total)
                self.simple_progress.setValue(shown)
                pct = int(100.0 * shown / total) if total else 0
                self.simple_progress_label.setText("Проверено %d из %d (%d%%)" % (shown, total, pct))
            else:
                self.simple_progress.setMaximum(100)
                self.simple_progress.setValue(0)
                self.simple_progress_label.setText("")
        except Exception:
            pass

    def _simple_progress_reset(self):
        try:
            self.simple_progress.setMaximum(100)
            self.simple_progress.setValue(0)
            self.simple_progress_label.setText("")
        except Exception:
            pass

    def _require_admin_for_probe(self, action: str) -> bool:
        try:
            if is_admin():
                return True
        except Exception:
            return True
        msg = "%s требует прав администратора: Zapret без повышения падает с WinError 740, а изоляция WireSock не может записать конфиги. Перезапустите приложение кнопкой «Режим админа» в шапке, затем повторите." % action
        self._simple_set_status(msg)
        try:
            self._append_log(msg)
        except Exception:
            pass
        try:
            self.btn_admin.setFocus()
        except Exception:
            pass
        return False

    def _simple_probe_start(self):
        if self.simple_busy:
            return
        if not self._require_admin_for_probe("Проверка способов"):
            return
        if getattr(self, "simple_state", "off") == "on" or getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False):
            self._simple_set_status("VPN включён — сначала выключите его (тумблер или вкладки), затем можно проверять способы")
            return
        ui = self._capture_ui_state()
        ui_prof = (ui.get("ws_profile") or "").strip()
        if ui_prof:
            self.s["warp_profile_name"] = ui_prof
        level = (self.s.get("simple_test_level") or "quick")
        try:
            if hasattr(self, "simple_level_combo"):
                level = "full" if "Полн" in self.simple_level_combo.currentText() else "quick"
        except Exception:
            pass
        self.s["simple_test_level"] = level
        if QMessageBox.question(self, __app_name__, "Проверить способы обхода (%s)?\n\nПо очереди будут подняты Zapret/WireSock, замерено число откликов и выбран лучший. Исходный DPI профиля не изменится (probe на клоне), в конце лучший способ будет применён.%s Продолжить?" % ("полные тесты — все стратегии, дольше" if level == "full" else "простые тесты — быстрый набор", "\nЕсли простые ничего не дадут, автоматически запустятся полные." if level == "quick" else ""), QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self._save_settings()
        self.simple_stop.clear()
        self._simple_probe_running = True
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_arm_watchdog()
        self._simple_paint()
        try:
            self.btn_simple_probe.setText("Проверяю…")
            self.btn_simple_probe.setEnabled(False)
        except Exception:
            pass
        try:
            self.btn_simple_probe_stop.setEnabled(True)
        except Exception:
            pass
        self._simple_set_status("Проверяю способы обхода…")
        self._simple_probe_live_set("Сейчас: подготовка WireSock и списка способов…")
        self._simple_progress_reset()
        checklist = self.s.get("combined_checklist") or "default - youtube telegram.txt"
        timeout = int(self.s.get("combined_probe_timeout") or 4)
        def task(log):
            prof = self._simple_bootstrap_in_task(log)
            log("Самостоятельный режим: профиль для проверки: %s" % prof)
            m_start, m_stop, m_run = self._combined_callbacks()
            tried = []
            results = {}
            if level == "full":
                cands = combined.full_candidates(self.s)
                log("Самостоятельный режим: ПОЛНЫЕ тесты, способов: %d (все стратегии Zapret × WS-DPI + Zapret-only)" % len(cands))
            else:
                cands = combined.simple_candidates(self.s)
                log("Самостоятельный режим: ПРОСТЫЕ тесты, способов: %d" % len(cands))
            def _prog(done, total, label):
                self.signals.progress.emit(done, total, label)
            results = combined.probe_matrix(log, self.s, prof, cands, checklist_name=checklist, timeout=timeout, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported, stop_check=lambda: self.simple_stop.is_set(), zapret_mode="manual", on_progress=_prog)
            tried = list(cands)
            best_label, best = combined.best_candidate(results)
            if not best_label and level == "quick" and not self.simple_stop.is_set():
                log("Самостоятельный режим: простые тесты дали 0 — автоматически запускаю ПОЛНЫЕ тесты (все стратегии)")
                extra = combined.missing_candidates(combined.full_candidates(self.s), tried)
                log("Самостоятельный режим: дополнительно способов: %d" % len(extra))
                if extra:
                    def _prog2(done, total, label):
                        self.signals.progress.emit(len(tried) + done, len(tried) + total, label)
                    res2 = combined.probe_matrix(log, self.s, prof, extra, checklist_name=checklist, timeout=timeout, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported, stop_check=lambda: self.simple_stop.is_set(), zapret_mode="manual", on_progress=_prog2)
                    results.update(res2)
                    best_label, best = combined.best_candidate(results)
            if best_label:
                log("Самостоятельный режим: лучший способ: %s (%s) — %s/%s откликов" % (best_label, combined.describe_resolved(best) if best else "—", best.get("score"), best.get("total")))
            else:
                log("Самостоятельный режим: ни один способ не дал откликов (все 0) — лучший не выбран, текущий способ не меняю. Проверьте службы WireSock в ручном режиме.")
            return {"results": results, "best_label": best_label, "best": best, "prof": prof, "ui_opts": ui.get("ws_opts"), "level": level}
        self._run_bg("simple_probe", task)

    def _simple_probe_apply(self, val, log):
        best = (val or {}).get("best") or {}
        best_label = (val or {}).get("best_label") or ""
        prof = (val or {}).get("prof") or ""
        if not best_label or best.get("score") is None:
            log("Самостоятельный режим: ни один способ не дал откликов — применяю текущий")
            return
        zapret = best.get("zapret") or "off"
        ws_key = best.get("ws_key") or "off"
        kind = best.get("kind") or (("zapret" if ws_key == "" else "ws"))
        applied = {"zapret": zapret, "ws_dpi": dict(best.get("ws_dpi") or {}), "ws_key": ws_key, "label": best_label}
        self._simple_save_choice(zapret, ws_key, kind, best_label=best_label, score=best.get("score"), total=best.get("total"))
        log("Самостоятельный режим: применяю лучший способ: %s (kind=%s)" % (best_label, kind))
        m_start, m_stop, m_run = self._combined_callbacks()
        if kind == "zapret":
            combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            m_start(zapret)
            log("Самостоятельный режим: Zapret запущен вручную: %s (WireSock отключён)" % zapret)
        else:
            combined.start_combined(log, self.s, applied, ws_profile=prof, ws_opts=(val or {}).get("ui_opts"), zapret_mode="manual", manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)

    def _build_simple(self, parent):
        col = QVBoxLayout(parent)
        col.setContentsMargins(18, 14, 18, 14)
        col.setSpacing(6)
        self.simple_label = QLabel("ВЫКЛ")
        f = QFont("Segoe UI", 20)
        f.setBold(True)
        self.simple_label.setFont(f)
        self.simple_label.setAlignment(Qt.AlignCenter)
        col.addWidget(self.simple_label)
        sub = QLabel("Самостоятельный режим")
        sub.setAlignment(Qt.AlignCenter)
        sub.setObjectName("muted")
        col.addWidget(sub)
        wrap = QWidget()
        wh = QHBoxLayout(wrap)
        wh.setAlignment(Qt.AlignCenter)
        self.power_switch = PowerSwitch()
        self.power_switch.toggled.connect(lambda on: self._toggle_power())
        wh.addWidget(self.power_switch)
        # Выбор страны гео-выхода рядом с питанием: одна кнопка поверх
        # уже работающего вкладочного механизма (sing-box SOCKS 2080).
        _gcodes = list(geoproxy.COUNTRY_LABELS.keys())
        _gcur = str(self.s.get("geo_country") or "DE").upper()
        if _gcur not in _gcodes:
            _gcodes = [_gcur] + _gcodes
        self.simple_geo_combo = _combo([geoproxy.COUNTRY_LABELS.get(c, c) for c in _gcodes], current=geoproxy.COUNTRY_LABELS.get(_gcur, _gcur))
        self.simple_geo_combo.setToolTip("Страна выхода для приложений через прокси. После включения заданного прокси SOCKS5 127.0.0.1:2080 или HTTP 127.0.0.1:2081 в браузере или программе сайты и сервисы будут видеть эту страну.")
        self.simple_geo_combo.currentTextChanged.connect(lambda _t: self._simple_geo_collect())
        wh.addWidget(self.simple_geo_combo)
        self.simple_geo_mode_combo = _combo(["Прокси", "TUN выборочный (эксперимент)"], current="TUN выборочный (эксперимент)" if str(self.s.get("geo_mode") or "socks").lower() == "tun" else "Прокси")
        self.simple_geo_mode_combo.setToolTip("Прокси: только приложения с SOCKS5 127.0.0.1:2080. TUN выборочный (эксперимент): в туннель идут только процессы и IP из окна исключений. Остальное напрямую. Бесплатные туннели слабые, используйте на свой риск. Нужен запуск от администратора.")
        self.simple_geo_mode_combo.currentTextChanged.connect(lambda _t: self._simple_geo_collect())
        wh.addWidget(self.simple_geo_mode_combo)
        self.btn_simple_geo = _btn("Регион: RU", self._simple_geo_toggle)
        self.btn_simple_geo.setToolTip("Включить или выключить гео-прокси выбранной страны. WireSock и Zapret при этом не отключаются.")
        wh.addWidget(self.btn_simple_geo)
        self.simple_power_btn = _btn("ВКЛ", self._toggle_power)  # дублирующая кнопка скрыта: клик идёт по ростку
        self.simple_power_btn.setVisible(False)
        wh.addWidget(self.simple_power_btn)
        col.addWidget(wrap)
        self.simple_status_label = QLabel(self._simple_best_text())
        self.simple_status_label.setWordWrap(True)
        self.simple_status_label.setAlignment(Qt.AlignCenter)
        col.addWidget(self.simple_status_label)
        self.simple_progress = QProgressBar()
        self.simple_progress.setMaximum(100)
        self.simple_progress.setValue(0)
        self.simple_progress.setTextVisible(False)
        col.addWidget(self.simple_progress)
        self.simple_progress_label = QLabel("")
        self.simple_progress_label.setAlignment(Qt.AlignCenter)
        self.simple_progress_label.setObjectName("muted")
        col.addWidget(self.simple_progress_label)
        self.simple_probe_live_label = QLabel("")
        self.simple_probe_live_label.setAlignment(Qt.AlignCenter)
        self.simple_probe_live_label.setObjectName("muted")
        self.simple_probe_live_label.setWordWrap(False)
        self.simple_probe_live_label.setToolTip("Последняя строка лога проверки способов. Подробный лог остаётся в ручном режиме на вкладке «Лог».")
        col.addWidget(self.simple_probe_live_label)
        lvl = _row([QLabel("Тесты:")])
        self.simple_level_combo = _combo(["Простые тесты", "Полные тесты"], current="Полные тесты" if (self.s.get("simple_test_level") or "quick") == "full" else "Простые тесты")
        lvl.layout().insertWidget(1, self.simple_level_combo)
        col.addWidget(lvl, alignment=Qt.AlignCenter)
        brow = QWidget()
        bh = QHBoxLayout(brow)
        bh.setAlignment(Qt.AlignCenter)
        self.btn_simple_probe = _btn("Проверить способы", self._simple_probe_start)
        bh.addWidget(self.btn_simple_probe)
        col.addWidget(brow)
        srow = QWidget()
        sh = QHBoxLayout(srow)
        sh.setAlignment(Qt.AlignCenter)
        self.btn_simple_probe_stop = _btn("Стоп проверки", lambda: self.simple_stop.set())
        self.btn_simple_probe_stop.setEnabled(False)
        sh.addWidget(self.btn_simple_probe_stop)
        col.addWidget(srow)
        erow = QWidget()
        eh = QHBoxLayout(erow)
        eh.setAlignment(Qt.AlignCenter)
        self.btn_simple_exclusions = _btn("Настроить исключения", self._open_exclusions_dialog)
        self.btn_simple_exclusions.setToolTip("Сайты и процессы, которые не идут в обход: Zapret пропустит URL, WireSock пропустит процессы, TUN гео-выход выпустит их напрямую.")
        eh.addWidget(self.btn_simple_exclusions)
        self.simple_excl_label = QLabel("")
        self.simple_excl_label.setObjectName("muted")
        eh.addWidget(self.simple_excl_label)
        col.addWidget(erow, alignment=Qt.AlignCenter)
        hint = QLabel("Клик по ростку включает лучший найденный способ обхода (или текущий, если проверка ещё не запускалась): росток вырастет в ананас, когда подключение активно. Рядом кнопка региона: выберите страну и включите прокси, затем задайте SOCKS5 127.0.0.1:2080 или HTTP 127.0.0.1:2081 в браузере или программе. Простые тесты — быстрый набор; если они ничего не дали, автоматически запустятся полные (все стратегии Zapret). Детали — кнопка «Ручной режим» сверху.")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignCenter)
        hint.setObjectName("muted")
        col.addWidget(hint)
        col.addStretch(1)
        self._simple_geo_paint()
        self._simple_excl_paint()

    def _simple_excl_paint(self):
        try:
            if not hasattr(self, "simple_excl_label"):
                return
            urls = exclusions.split_urls(self.s.get("excl_urls") or "")
            apps = exclusions.split_apps(self.s.get("excl_apps") or "")
            if urls or apps:
                self.simple_excl_label.setText("Исключено: сайтов %d, процессов %d" % (len(urls), len(apps)))
            else:
                self.simple_excl_label.setText("")
        except Exception:
            pass

    def _open_exclusions_dialog(self):
        dlg = ExclusionsDialog(self, str(self.s.get("excl_urls") or ""), str(self.s.get("excl_apps") or ""), str(self.s.get("tun_apps") or ""), str(self.s.get("tun_ips") or ""))
        if dlg.exec() != QDialog.Accepted:
            return
        self.s["excl_urls"] = dlg.urls_value()
        self.s["excl_apps"] = dlg.apps_value()
        self.s["tun_apps"] = dlg.tun_apps_value()
        self.s["tun_ips"] = dlg.tun_ips_value()
        settings_mod.save(self.s)
        self._simple_excl_paint()
        urls_n = len(exclusions.split_urls(self.s["excl_urls"]))
        apps_n = len(exclusions.split_apps(self.s["excl_apps"]))
        tun_apps_n = len(exclusions.split_apps(self.s.get("tun_apps") or ""))
        tun_ips_n = len(exclusions.split_urls(self.s.get("tun_ips") or ""))
        self._simple_set_status("Исключения сохранены: сайтов %d, процессов %d. В TUN выборочно: процессов %d, IP/доменов %d. Zapret применит URL при следующем включении обхода." % (urls_n, apps_n, tun_apps_n, tun_ips_n))
        snapshot = dict(self.s)
        apply_ws = bool(dlg.apply_ws_check.isChecked())
        def task(log):
            try:
                res = exclusions.apply_to_zapret(snapshot, log=log)
                log("Исключения применены к Zapret: %s" % res)
            except Exception as exc:
                log("Исключения Zapret: ошибка записи списков: %s" % str(exc)[:300])
            if apply_ws:
                try:
                    cur = wiresock.read_service_settings()
                    merged = exclusions.merge_apps(cur.get("DisallowedApps") or snapshot.get("ws_disallowed_apps") or "", snapshot.get("excl_apps") or "")
                    changed = wiresock.write_service_settings({"ws_disallowed_apps": merged}, log=log)
                    log("Исключения WireSock записаны в DisallowedApps: %s, файлов: %s" % (merged, changed))
                    wiresock.restart_services(log=log)
                    wiresock.close_external_gui(log=log)
                except Exception as exc:
                    log("Исключения WireSock не применены: %s" % str(exc)[:300])
            return True
        self._run_bg("exclusions_apply", task)

    # ---------- helpers поверх backend ----------
    def _combined_callbacks(self):
        def _start(strategy):
            self.proc.start(strategy, self.s, on_line=lambda line: self.signals.log.emit("[winws2] " + line))
        def _stop():
            self.proc.stop()
        def _running():
            return self.proc.is_running()
        return _start, _stop, _running

    def _capture_ui_state(self):
        ui = {"strategy": self.s.get("strategy") or "", "ws_profile": self.s.get("warp_profile_name") or "", "ws_opts": {}}
        try:
            if hasattr(self, "strategy_combo"):
                ui["strategy"] = self.strategy_combo.currentText()
            if hasattr(self, "ws_profile_combo"):
                ui["ws_profile"] = self.ws_profile_combo.currentText().strip()
            if hasattr(self, "ws_log_combo"):
                ui["ws_opts"]["log_level"] = self.ws_log_combo.currentText() or None
            if hasattr(self, "ws_lac_check"):
                ui["ws_opts"]["lac"] = bool(self.ws_lac_check.isChecked())
            if hasattr(self, "ws_lock_combo"):
                ui["ws_opts"]["network_lock"] = self.ws_lock_combo.currentText().strip() or None
        except Exception:
            pass
        return ui

    def _ensure_profile_imported(self, prof, log):
        prof = (prof or "").strip()
        if not prof:
            return False
        try:
            if prof in wiresock.list_profiles():
                return True
        except Exception as exc:
            log("Проверка профиля %s не удалась: %s" % (prof, exc))
            return False
        cands = []
        wf = ""
        try:
            wf = (self.warp_file_edit.text() or "").strip()
        except Exception:
            pass
        if not wf:
            wf = str(self.s.get("warp_last_file") or "").strip()
        if wf:
            cands.append(Path(wf))
        try:
            cands.append(paths.warp_dir() / (prof + ".conf"))
        except Exception:
            pass
        for cand in cands:
            try:
                if cand.exists() and cand.stem == prof:
                    out = wiresock.import_profile(str(cand))
                    if out:
                        log(out)
                    log("Профиль %s отсутствовал в WireSock — импортирован из %s" % (prof, cand))
                    return prof in wiresock.list_profiles()
            except Exception as exc:
                log("Автоимпорт профиля %s из %s не удался: %s" % (prof, cand, exc))
        return False

    def _ws_save_opts(self):
        self.s["ws_log_level"] = self.ws_log_combo.currentText()
        self.s["ws_lac"] = bool(self.ws_lac_check.isChecked())
        self.s["ws_network_lock"] = self.ws_lock_combo.currentText().strip()
        self.s["warp_last_file"] = self.warp_file_edit.text().strip()
        self.s["warp_profile_name"] = self.ws_profile_combo.currentText().strip()
        try:
            self._warp_collect_options()
        except Exception:
            pass
        settings_mod.save(self.s)

    def _ws_emb_refresh(self):
        try:
            internal, states = wiresock.embedded_status()
            if internal:
                txt = "Встроенные службы: RUNNING"
            else:
                try:
                    ext_running, ext_states, _c = wiresock.external_status()
                except Exception:
                    ext_running, ext_states = False, {}
                if ext_running:
                    txt = "Внешние службы WireSock: RUNNING — работаем через них (GUI закроется перед операциями)"
                elif any(states.values()) or any(ext_states.values()):
                    txt = "Службы WireSock установлены, но не запущены"
                else:
                    txt = "Службы WireSock не установлены"
            self.ws_emb_label.setText(txt)
        except Exception as exc:
            self.ws_emb_label.setText("WireSock: " + str(exc))

    def _ws_dpi_preset_name(self, dpi):
        if not dpi:
            return "без DPI"
        keys = frozenset((dpi or {}).keys())
        for name, preset in warp.DPI_PRESETS.items():
            if frozenset(preset.keys()) == keys:
                return name
        return "свой (%s)" % (", ".join(sorted(keys)) or "пустой")

    def _format_dpi_status(self, st):
        # Эмодзи 🟢/🔴 в QLabel клипятся (глиф Segoe UI Emoji выше строкового бокса Qt),
        # поэтому шапка собирается RichText-ом: увеличенный цветной ● обычного Segoe UI.
        # В tray/notification текст берётся из status_label.text() — Qt отдаст plain-text с ●.
        import html as _html
        def _esc(v):
            return _html.escape(str(v))
        def _dot(on):
            color = "#34D399" if on else "#F87171"
            return '<span style="font-size:16pt;color:%s">●</span>' % color
        if not isinstance(st, dict):
            return "%s <b>DPI:</b> — | <b>WireSock:</b> —" % _dot(False)
        z_on = bool(st.get("z_manual") or st.get("z_proc") or (st.get("z_installed") and st.get("z_state") == "RUNNING"))
        if st.get("z_error"):
            zdpi = "ошибка"
        elif st.get("z_installed") and st.get("z_state") == "RUNNING":
            zdpi = "служба работает"
        elif st.get("z_installed"):
            zdpi = "служба %s" % (st.get("z_state") or "?")
        elif st.get("z_manual") or st.get("z_proc"):
            zdpi = "winws2 вручную"
        else:
            zdpi = "выкл"
        strat = st.get("z_strategy")
        if strat and zdpi != "выкл":
            zdpi += " · " + str(strat)
        wdpi = st.get("ws_dpi_preset_name") or ""
        if st.get("ws_dpi_error"):
            wdpi = "ошибка" if not wdpi else wdpi + " (ошибка чтения)"
        elif not wdpi and st.get("ws_profile"):
            wdpi = "не читается"
        elif not wdpi:
            wdpi = "нет профиля"
        if st.get("ws_error"):
            ws = "ошибка"
        elif st.get("ws_connected"):
            ws = "подключён"
            ap = st.get("ws_active_profile")
            if ap:
                ws += " · " + str(ap)
            elif st.get("ws_profile"):
                ws += " · " + str(st["ws_profile"])
        elif st.get("ws_internal"):
            ws = "службы готовы"
        elif st.get("ws_states") and any(st["ws_states"].values()):
            ws = "службы работают, туннель выкл"
        else:
            ws = "выкл"
        ws_on = bool(st.get("ws_connected") or st.get("ws_internal"))
        return "%s <b>DPI Zapret:</b> %s | <b>DPI WireSock:</b> %s | %s <b>WireSock:</b> %s" % (
            _dot(z_on), _esc(zdpi), _esc(wdpi), _dot(ws_on), _esc(ws))

    def _gather_status(self, strategy="", ws_profile=""):
        st = {}
        try:
            st["z_installed"] = zapret_mgr.service_installed()
            st["z_state"] = zapret_mgr.service_state(zapret_mgr.SERVICE_NAME)
            st["z_manual"] = self.proc.is_running()
            st["z_proc"] = process_running("winws2.exe")
            st["z_strategy"] = zapret_mgr.current_strategy_from_registry() or strategy or self.s.get("strategy", "")
        except Exception as exc:
            st["z_error"] = str(exc)
        try:
            st["ws_internal"], st["ws_states"] = wiresock.embedded_status()
        except Exception as exc:
            st["ws_error"] = str(exc)
        try:
            st["ws_connected"] = wiresock.is_connected()
        except Exception:
            st["ws_connected"] = False
        try:
            st["ws_active_profile"] = wiresock._active_profile_name() or ""
        except Exception:
            st["ws_active_profile"] = ""
        st["ws_profile"] = ws_profile or (self.s.get("warp_profile_name") or "")
        st["gc_last"] = self.s.get("mode_last_check") or ""
        st["together"] = bool(self.s.get("mode_together"))
        st["prefer"] = self.s.get("mode_prefer") or "auto"
        return st

    def _format_combined(self, st):
        if not isinstance(st, dict):
            return "Общий статус: —"
        if st.get("z_error"):
            z = "ошибка"
        elif st.get("z_installed"):
            z = "служба %s" % (st.get("z_state") or "?")
        elif st.get("z_manual") or st.get("z_proc"):
            z = "запущен вручную"
        else:
            z = "выкл"
        if st.get("z_strategy") and z != "выкл":
            z += " · " + str(st["z_strategy"])
        if st.get("ws_error"):
            w = "ошибка"
        elif st.get("ws_connected"):
            w = "подключён" + ((" · " + st["ws_profile"]) if st.get("ws_profile") else "")
        elif st.get("ws_internal"):
            w = "службы готовы"
        elif st.get("ws_states") and any(st["ws_states"].values()):
            w = "внешние службы"
        else:
            w = "выкл"
        gc = st.get("gc_last") or "не запускался"
        mode = " · вместе" if st.get("together") else ""
        return "Zapret: %s | WireSock: %s | GoodCheck: %s%s" % (z, w, gc, mode)

    def _gather_status_deep(self, log=lambda m: None):
        ui_prof = (self.s.get("warp_profile_name") or "").strip()
        st = self._gather_status(ws_profile=ui_prof)
        active = st.get("ws_active_profile") or ""
        target = active or ui_prof
        if not target:
            try:
                found, _src = bootstrap.find_existing_profile(self.s, log=lambda _m: None)
                target = found or ""
                if target and not ui_prof:
                    st["ws_profile"] = target
            except Exception as exc:
                log("Шапка статуса: поиск профиля: %s" % exc)
        dpi, dpi_err = {}, ""
        if target:
            try:
                dpi = wiresock.get_profile_dpi(target)
            except Exception as exc:
                dpi_err = str(exc)
                log("Шапка статуса: не прочитал DPI профиля %s: %s" % (target, exc))
        st["ws_dpi"] = dpi
        st["ws_dpi_error"] = dpi_err
        st["ws_dpi_preset_name"] = self._ws_dpi_preset_name(dpi) if (dpi or dpi_err) else ""
        return st

    def _refresh_status(self):
        def task(log):
            return self._gather_status_deep(log)
        self._run_bg("header_status", task)
        try:
            self.ipset_label.setText("IPSet фильтр: " + zapret_mgr.ipset_status())
        except Exception:
            pass

    def _refresh_combined_status(self):
        ui = self._capture_ui_state()
        def task(log):
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("combined_status", task)

    def _update_tray_icon(self):
        try:
            if getattr(self, "tray_icon", None) is None:
                return
            connected = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "simple_state", "off") == "on" or getattr(self, "_header_z_running", False))
            icon_name = "pineapple.png" if connected else "pineapple_off.png"
            png = paths.assets_dir() / icon_name
            if not png.exists() and icon_name != "pineapple.png":
                png = paths.assets_dir() / "pineapple.png"
            if png.exists():
                self.tray_icon.setIcon(QIcon(str(png)))
        except Exception:
            pass

    def _header_tick(self):
        try:
            self._refresh_status()
        except Exception:
            pass

    # ---------- Zapret tab ----------
    def _build_zapret(self, tabs):
        f, lay = _scroll_page("Zapret (Flowseal)", tabs)
        strata = zapret_mgr.list_strategies()
        r1 = _panel("Стратегия winws2", f)
        lay.addWidget(r1)
        l1 = QVBoxLayout(r1)
        self.strategy_combo = _combo(strata, current=self.s.get("strategy") or (strata[0] if strata else ""), editable=False)
        rr = _row([self.strategy_combo, _btn("Запустить вручную", self._zapret_start), _btn("Остановить", self._zapret_stop), QLabel("Ручной запуск = winws2 в фоне (лог ниже). Для автозагрузки — служба.")])
        l1.addWidget(rr)
        r2 = _panel("Служба Windows (zapret)", f)
        lay.addWidget(r2)
        l2 = QVBoxLayout(r2)
        l2.addWidget(_row([_btn("Установить/переустановить службу", self._zapret_install), _btn("Удалить службы", self._zapret_remove), _btn("Обновить статус", self._refresh_status), _btn("Открыть service.bat", self._open_service_bat)]))
        r3 = _panel("Настройки стратегии", f)
        lay.addWidget(r3)
        g3 = QGridLayout(r3)
        g3.addWidget(QLabel("Game Filter:"), 0, 0)
        self.game_mode_combo = _combo(list(zapret_mgr.GAME_FILTER_MODES), current=self.s.get("game_filter_mode") or "disabled")
        g3.addWidget(self.game_mode_combo, 0, 1)
        g3.addWidget(QLabel("TCP ports:"), 0, 2)
        self.game_tcp_edit = _line(self.s.get("game_tcp_range") or "1024-65535", 140)
        g3.addWidget(self.game_tcp_edit, 0, 3)
        g3.addWidget(QLabel("UDP ports:"), 0, 4)
        self.game_udp_edit = _line(self.s.get("game_udp_range") or "1024-65535", 140)
        g3.addWidget(self.game_udp_edit, 0, 5)
        g3.addWidget(QLabel("YouTube WS:"), 1, 0)
        self.yt_ws_combo = _combo(list(zapret_mgr.YOUTUBE_WS_MODES), current=self.s.get("youtube_ws_mode") or "ws-disorder")
        g3.addWidget(self.yt_ws_combo, 1, 1)
        self.check_upd_check = _check("Проверять обновления zapret при старте", bool(self.s.get("check_updates", True)))
        g3.addWidget(self.check_upd_check, 1, 2, 1, 4)
        g3.addWidget(_btn("Сохранить настройки", lambda: (self._save_settings(), self._log("Настройки zapret сохранены"))), 2, 0)
        hint = QLabel("Настройки применяются при (пере)запуске стратегии/службы.")
        hint.setObjectName("muted")
        g3.addWidget(hint, 2, 1, 1, 5)
        r4 = _panel("Списки и файлы", f)
        lay.addWidget(r4)
        l4 = QVBoxLayout(r4)
        self.ipset_label = QLabel("IPSet: ...")
        l4.addWidget(_row([self.ipset_label, _btn("Переключить IPSet (loaded/none/any)", self._ipset_cycle), _btn("Обновить ipset-all.txt", self._ipset_update), _btn("Проверить hosts", self._hosts_check)]))
        r5 = _panel("Фейковые пакеты (Replace Active Fakes)", f)
        lay.addWidget(r5)
        l5 = QVBoxLayout(r5)
        l5.addWidget(QLabel("Текущие: Discord / Game"))
        self.fake_cur_label = QLabel("...")
        l5.addWidget(self.fake_cur_label)
        self.fake_combo = _combo([], editable=False)
        l5.addWidget(_row([QLabel("Файл фейка (.bin):"), self.fake_combo, _btn("Для Discord", lambda: self._fake_apply("discord")), _btn("Для Game", lambda: self._fake_apply("game")), _btn("Обновить список", self._fake_refresh), QLabel("После замены перезапустите стратегию/службу.")]))
        r6 = _panel("Совместный режим Zapret + WireSock", f)
        lay.addWidget(r6)
        l6 = QVBoxLayout(r6)
        self.mode_together_check = _check("Работать вместе", bool(self.s.get("mode_together")))
        self.mode_together_check.toggled.connect(lambda _v: self._mode_collect())
        self.mode_prefer_combo = _combo(["auto", "zapret", "wiresock"], current=self.s.get("mode_prefer") or "auto")
        self.mode_restore_check = _check("Восстанавливать после GoodCheck", bool(self.s.get("mode_restore_after_gc", True)))
        self.mode_restore_check.toggled.connect(lambda _v: self._mode_collect())
        l6.addWidget(_row([self.mode_together_check, QLabel("Приоритет:"), self.mode_prefer_combo, self.mode_restore_check]))
        l6.addWidget(_row([_btn("Вместе: старт", self._mode_start_all), _btn("Вместе: стоп", self._mode_stop_all), _btn("Статус всех", self._refresh_combined_status)]))
        note = QLabel("GoodCheck восстанавливает Zapret/WireSock после проверки.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        l6.addWidget(note)
        lay.addStretch(1)
        self._fake_refresh()

    def _mode_collect(self):
        try:
            if hasattr(self, "mode_together_check"):
                self.s["mode_together"] = bool(self.mode_together_check.isChecked())
            if hasattr(self, "mode_prefer_combo"):
                self.s["mode_prefer"] = self.mode_prefer_combo.currentText().strip() or "auto"
            if hasattr(self, "mode_restore_check"):
                self.s["mode_restore_after_gc"] = bool(self.mode_restore_check.isChecked())
            settings_mod.save(self.s)
        except Exception:
            pass

    def _open_service_bat(self):
        pth = zapret_mgr.zapret_root() / "service.bat"
        if pth.exists():
            open_path(pth)
        else:
            QMessageBox.warning(self, __app_name__, "service.bat не найден: " + str(pth))

    def _zapret_start(self):
        self._save_settings()
        name = self.strategy_combo.currentText()
        def task(log):
            if zapret_mgr.service_installed():
                log("ВНИМАНИЕ: служба zapret установлена. Ручной запуск может конфликтовать — остановите службу или удалите её.")
            self.proc.start(name, self.s, on_line=lambda line: self.signals.log.emit("[winws2] " + line))
            log("winws2 запущен: " + name)
            return name
        self._run_bg("zapret_start", task)

    def _zapret_stop(self):
        self.proc.stop()
        self._log("winws2 остановлен")
        QTimer.singleShot(400, self._refresh_status)

    def _zapret_install(self):
        self._save_settings()
        name = self.strategy_combo.currentText()
        if not is_admin():
            if QMessageBox.question(self, __app_name__, "Нужны права администратора. Перезапустить от администратора?", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                self._elevate()
            return
        def task(log):
            msg = zapret_mgr.install_service(name, self.s)
            log(msg)
            return msg
        self._run_bg("zapret_install", task)

    def _zapret_remove(self):
        if not is_admin():
            QMessageBox.warning(self, __app_name__, "Нужны права администратора")
            return
        if QMessageBox.question(self, __app_name__, "Удалить службы zapret/WinDivert и остановить winws2?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        def task(log):
            self.proc.stop()
            zapret_mgr.remove_services()
            log("Службы удалены")
            return True
        self._run_bg("zapret_remove", task)

    def _ipset_cycle(self):
        def task(log):
            st = zapret_mgr.ipset_cycle()
            log("IPSet фильтр: " + st)
            return st
        self._run_bg("ipset_cycle", task)

    def _ipset_update(self):
        def task(log):
            st = zapret_mgr.update_ipset_list(log=log)
            log("IPSet обновлён, режим: " + st)
            return st
        self._run_bg("ipset_update", task)

    def _hosts_check(self):
        def task(log):
            st = zapret_mgr.hosts_status()
            if st == "ok":
                log("hosts актуален")
            elif st == "needs_update":
                log("hosts НЕ актуален. Откройте: " + zapret_mgr.HOSTS_URL)
                url = Path(r"C:\Windows\System32\drivers\etc\hosts")
                local = zapret_mgr.zapret_root() / ".service" / "hosts"
                if local.exists():
                    open_path(local)
                open_path(url.parent)
            else:
                log("Не удалось проверить hosts (статус: %s). URL: %s" % (st, zapret_mgr.HOSTS_URL))
            return st
        self._run_bg("hosts", task)

    def _fake_refresh(self):
        try:
            fakes, current, _h = diag.list_fake_files()
        except Exception as exc:
            self._log("Фейки: ошибка — " + str(exc))
            return
        self.fake_combo.clear()
        self.fake_combo.addItems(fakes)
        if fakes and self.fake_combo.currentText() not in fakes:
            self.fake_combo.setCurrentIndex(0)
        self.fake_cur_label.setText("Discord UDP: %s | Game UDP: %s" % (current.get("discord", "?"), current.get("game", "?")))

    def _fake_apply(self, kind):
        fn = self.fake_combo.currentText().strip()
        if not fn:
            QMessageBox.warning(self, __app_name__, "Выберите файл фейка (.bin)")
            return
        def task(log):
            diag.replace_active_fake(kind, fn)
            log("Активный фейк (%s) заменён на %s" % (kind, fn))
            return True
        self._run_bg("fake_" + kind, task)

    def _mode_start_all(self):
        self._mode_collect()
        self._save_settings()
        prefer = (self.s.get("mode_prefer") or "auto").strip().lower()
        key = "auto"
        zapret_mode = "auto"
        if prefer == "zapret":
            key = "zapret_only"
        elif prefer == "wiresock":
            key = "wiresock_only"
        resolved = combined.resolve_preset(key, self.s)
        ui = self._capture_ui_state()
        def task(log):
            log("Совместный запуск (prefer=%s -> пресет %s, zapret_mode=%s): %s" % (prefer, key, zapret_mode, combined.describe_resolved(resolved)))
            m_start, m_stop, m_run = self._combined_callbacks()
            combined.start_combined(log, self.s, resolved, ws_profile=ui["ws_profile"], ws_opts=ui["ws_opts"], zapret_mode=zapret_mode, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("mode_start", task)

    def _mode_stop_all(self):
        if QMessageBox.question(self, __app_name__, "Остановить Zapret и отключить WireSock? Службы не удаляются.", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        ui = self._capture_ui_state()
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("mode_stop", task)

    def _ensure_zapret_up(self, log, strategy=None):
        from .util import run_capture
        if zapret_mgr.service_installed():
            if zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) != "RUNNING":
                rc, out, err = run_capture(["sc", "start", zapret_mgr.SERVICE_NAME], timeout=30)
                log("zapret: запуск службы rc=%s %s" % (rc, (out or err).strip()[:200]))
            else:
                log("zapret: служба уже запущена")
            return True
        if self.proc.is_running() or process_running("winws2.exe"):
            log("zapret: winws2 уже запущен")
            return True
        name = strategy or self.s.get("strategy") or ""
        m_start, _m_stop, _m_run = self._combined_callbacks()
        m_start(name)
        log("zapret: winws2 запущен вручную: " + str(name))
        return True

    def _ensure_wiresock_up(self, log, prof=None, ws_opts=None):
        prof = (prof or self.s.get("warp_profile_name") or "").strip()
        if not prof:
            log("WireSock: профиль не выбран — пропуск")
            return False
        wiresock.guard(log=log)
        if wiresock.is_connected():
            cur = wiresock._active_profile_name()
            if cur == prof:
                log("WireSock: уже подключён профиль " + prof)
                return True
            log("WireSock: активно соединение " + str(cur) + " — переключаю на " + prof)
        kw = {}
        if ws_opts:
            if ws_opts.get("log_level"):
                kw["log_level"] = ws_opts["log_level"]
            kw["lac"] = bool(ws_opts.get("lac"))
            if ws_opts.get("network_lock"):
                kw["network_lock"] = ws_opts["network_lock"]
        out = wiresock.connect(prof, **kw)
        if out:
            log(out)
        log("WireSock: подключён профиль " + prof)
        return True

    def _snapshot_before_gc(self, log, ui=None):
        snap = {}
        try:
            snap["z_service"] = zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) == "RUNNING"
        except Exception:
            snap["z_service"] = False
        snap["z_manual"] = self.proc.is_running()
        snap["z_proc"] = process_running("winws2.exe")
        snap["z_was"] = bool(snap["z_service"] or snap["z_manual"] or snap["z_proc"])
        snap["strategy"] = (ui or {}).get("strategy") or self.s.get("strategy") or ""
        try:
            snap["ws_connected"] = wiresock.is_connected()
        except Exception:
            snap["ws_connected"] = False
        snap["ws_profile"] = (ui or {}).get("ws_profile") or (self.s.get("warp_profile_name") or "")
        if snap["ws_connected"]:
            iface = None
            if self.s.get("gc_keep_wiresock", True):
                try:
                    iface = physical_default_ipv4()
                except Exception:
                    iface = None
            if iface:
                snap["gc_iface"] = iface
                log("GoodCheck: WireSock НЕ отключается; curl напрямую через интерфейс " + str(iface))
            else:
                try:
                    wiresock.disconnect()
                    log("GoodCheck: WireSock отключён на время проверки (curl напрямую, а не через туннель)")
                except Exception as exc:
                    log("GoodCheck: не удалось отключить WireSock: %s" % exc)
        return snap

    def _restore_after_gc(self, snap, log, ui=None):
        if not self.s.get("mode_restore_after_gc", True):
            log("GoodCheck: автовосстановление выключено")
            return
        if not isinstance(snap, dict) or not snap.get("z_was") and not snap.get("ws_connected"):
            return
        log("GoodCheck: восстанавливаю состояние после проверки...")
        if snap.get("z_service"):
            try:
                from .util import run_capture
                rc, out, err = run_capture(["sc", "start", zapret_mgr.SERVICE_NAME], timeout=30)
                if rc != 0:
                    log("zapret: sc start rc=%s, переустанавливаю службу..." % rc)
                    log(zapret_mgr.install_service(snap.get("strategy") or self.s.get("strategy") or "", self.s))
                else:
                    log("zapret: служба снова запущена")
            except Exception as exc:
                log("zapret восстановление: %s" % exc)
        elif snap.get("z_was"):
            try:
                if not process_running("winws2.exe"):
                    name = snap.get("strategy") or (ui or {}).get("strategy") or self.s.get("strategy") or ""
                    m_start, _m_stop, _m_run = self._combined_callbacks()
                    m_start(name)
                    log("zapret: winws2 перезапущен вручную: " + str(name))
            except Exception as exc:
                log("zapret восстановление: %s" % exc)
        if snap.get("ws_connected"):
            try:
                self._ensure_wiresock_up(log, snap.get("ws_profile") or None, (ui or {}).get("ws_opts"))
            except Exception as exc:
                log("WireSock восстановление: %s" % exc)

    # ---------- GoodCheck tab ----------
    def _build_goodcheck(self, tabs):
        f, lay = _scroll_page("GoodCheck", tabs)
        r = _panel("Параметры проверки DPI-стратегий", f)
        lay.addWidget(r)
        g = QGridLayout(r)
        g.addWidget(QLabel("Движок:"), 0, 0)
        self.gc_engine_combo = _combo(["zapret2", "winws1", "gdpi", "byedpi"], current=self.s.get("gc_engine") or "zapret2")
        self.gc_engine_combo.currentTextChanged.connect(lambda _t: self._gc_refresh_files())
        g.addWidget(self.gc_engine_combo, 0, 1)
        g.addWidget(QLabel("Файл стратегий:"), 0, 2)
        self.gc_file_combo = _combo([], editable=False)
        g.addWidget(self.gc_file_combo, 0, 3, 1, 3)
        g.addWidget(QLabel("Чеклист:"), 1, 0)
        self.gc_check_combo = _combo(goodcheck.list_checklists(), current=self.s.get("gc_checklist") or "default - all.txt", editable=True)
        g.addWidget(self.gc_check_combo, 1, 1, 1, 2)
        g.addWidget(QLabel("Проходов:"), 1, 3)
        self.gc_passes_spin = QSpinBox()
        self.gc_passes_spin.setRange(1, 9)
        self.gc_passes_spin.setValue(int(self.s.get("gc_passes") or 1))
        g.addWidget(self.gc_passes_spin, 1, 4)
        g.addWidget(QLabel("Таймаут curl (сек):"), 2, 0)
        self.gc_timeout_spin = QSpinBox()
        self.gc_timeout_spin.setRange(1, 30)
        self.gc_timeout_spin.setValue(int(self.s.get("gc_timeout") or 2))
        g.addWidget(self.gc_timeout_spin, 2, 1)
        self.gc_doh_check = _check("DoH", bool(self.s.get("gc_doh", True)))
        self.gc_tls12_check = _check("Тест TLS 1.2", bool(self.s.get("gc_tls12_test")))
        self.gc_skipgcs_check = _check("Пропустить GCS провайдера", bool(self.s.get("gc_skip_gcs")))
        checks = QWidget()
        ch = QHBoxLayout(checks)
        for w in (self.gc_doh_check, self.gc_tls12_check, self.gc_skipgcs_check):
            ch.addWidget(w)
        ch.addStretch(1)
        g.addWidget(checks, 2, 2, 1, 4)
        g.addWidget(QLabel("Доп. ключи curl:"), 3, 0)
        self.gc_extra_edit = _line(self.s.get("gc_curl_extra") or "")
        g.addWidget(self.gc_extra_edit, 3, 1, 1, 5)
        self.gc_keep_check = _check("Не отключать WireSock", bool(self.s.get("gc_keep_wiresock", True)))
        g.addWidget(self.gc_keep_check, 4, 1, 1, 5)
        self.gc_progress = QProgressBar()
        self.gc_progress.setMaximum(100)
        lay.addWidget(self.gc_progress)
        self.gc_status_label = QLabel("Готово к проверке")
        lay.addWidget(self.gc_status_label)
        self.btn_gc_run = _btn("Запустить проверку", self._gc_run)
        self.btn_gc_stop = _btn("Остановить", self._gc_stop)
        self.btn_gc_stop.setEnabled(False)
        lay.addWidget(_row([self.btn_gc_run, self.btn_gc_stop, _btn("Применить лучшую (zapret2)", self._gc_apply_best)]))
        note = QLabel("Проверка останавливает другие обходчики (purge) и гоняет стратегии по очереди. Для zapret2 пустой файл = все general*.bat.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        self._gc_best = []
        self._gc_refresh_files()

    def _gc_refresh_files(self):
        try:
            engine = self.gc_engine_combo.currentText().strip() or "zapret2"
        except Exception:
            engine = "zapret2"
        try:
            files = goodcheck.list_strategy_files(engine)
        except Exception:
            files = []
        cur = ""
        try:
            cur = self.gc_file_combo.currentText().strip()
        except Exception:
            cur = ""
        self.gc_file_combo.clear()
        self.gc_file_combo.addItems(files)
        if engine == "zapret2":
            if cur in files:
                self.gc_file_combo.setCurrentText(cur)
            else:
                self.gc_file_combo.setCurrentIndex(-1)
        elif cur not in files:
            if files:
                self.gc_file_combo.setCurrentIndex(0)

    def _gc_collect_settings(self):
        self.s["gc_engine"] = self.gc_engine_combo.currentText()
        self.s["gc_strategy_file"] = self.gc_file_combo.currentText().strip()
        self.s["gc_checklist"] = self.gc_check_combo.currentText()
        try:
            self.s["gc_passes"] = max(1, int(self.gc_passes_spin.value()))
        except Exception:
            self.s["gc_passes"] = 1
        try:
            self.s["gc_timeout"] = max(1, int(self.gc_timeout_spin.value()))
        except Exception:
            self.s["gc_timeout"] = 2
        self.s["gc_doh"] = bool(self.gc_doh_check.isChecked())
        self.s["gc_tls12_test"] = bool(self.gc_tls12_check.isChecked())
        self.s["gc_skip_gcs"] = bool(self.gc_skipgcs_check.isChecked())
        self.s["gc_keep_wiresock"] = bool(self.gc_keep_check.isChecked())
        self.s["gc_curl_extra"] = self.gc_extra_edit.text()
        settings_mod.save(self.s)

    def _gc_on_progress(self, done, total, text):
        def upd():
            if total:
                self.gc_progress.setMaximum(int(total))
                self.gc_progress.setValue(int(done))
            self.gc_status_label.setText("%s (%s/%s)" % (text or "", done, total))
        QTimer.singleShot(0, upd)

    def _gc_run(self):
        self._gc_collect_settings()
        engine = self.gc_engine_combo.currentText().strip()
        sfile = self.gc_file_combo.currentText().strip()
        checklist = self.gc_check_combo.currentText().strip()
        if engine != "zapret2" and not sfile:
            QMessageBox.warning(self, __app_name__, "Выберите файл стратегий для движка " + engine)
            return
        if QMessageBox.question(self, __app_name__, "Запустить GoodCheck? Другие обходчики и службы WinDivert/GoodbyeDPI будут остановлены.", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.btn_gc_run.setEnabled(False)
        self.btn_gc_stop.setEnabled(True)
        self.gc_progress.setValue(0)
        runner = goodcheck.GoodCheckRunner(self.s, self._log, on_progress=self._gc_on_progress)
        self.gc_runner = runner
        ui = self._capture_ui_state()
        def task(log):
            snap = self._snapshot_before_gc(log, ui)
            try:
                res = runner.run(engine, sfile, checklist, direct_interface=snap.get("gc_iface"))
                try:
                    self.s["mode_last_check"] = "%s %s: %s/%s" % (engine, sfile or "все", res.get("best_score", "?"), res.get("total_sites", "?"))
                    settings_mod.save(self.s)
                except Exception:
                    pass
                return res
            finally:
                self._restore_after_gc(snap, log, ui)
        self._run_bg("goodcheck", task)

    def _gc_stop(self):
        if self.gc_runner is not None:
            self.gc_runner.stop()
            self._log("GoodCheck: запрошена остановка...")

    def _gc_apply_best(self):
        best = getattr(self, "_gc_best", [])
        if not best:
            QMessageBox.warning(self, __app_name__, "Сначала запустите проверку GoodCheck для zapret2")
            return
        name = best[0]
        if name.startswith("zapret2:"):
            name = name.split(":", 1)[1].strip()
        if not name.endswith(".bat"):
            QMessageBox.warning(self, __app_name__, "Лучший результат не является general*.bat: " + name)
            return
        self.strategy_combo.setCurrentText(name)
        self.s["strategy"] = name
        self._save_settings()
        self._log("Применена лучшая стратегия zapret2: " + name)
        QMessageBox.information(self, __app_name__, "Выбрана стратегия: " + name + "\nПерезапустите winws2 или переустановите службу.")

    # ---------- Объединённый режим ----------
    def _combined_collect(self):
        try:
            if hasattr(self, "combined_preset_combo"):
                self.s["combined_preset"] = combined.preset_key_by_label(self.combined_preset_combo.currentText())
            if hasattr(self, "combined_zapret_mode_combo"):
                self.s["combined_zapret_mode"] = self.combined_zapret_mode_combo.currentText().strip() or "auto"
            if hasattr(self, "combined_checklist_combo"):
                self.s["combined_checklist"] = self.combined_checklist_combo.currentText().strip()
            if hasattr(self, "combined_timeout_spin"):
                self.s["combined_probe_timeout"] = max(1, int(self.combined_timeout_spin.value()))
            settings_mod.save(self.s)
        except Exception:
            pass

    def _combined_resolved(self):
        key = combined.preset_key_by_label(self.combined_preset_combo.currentText()) if hasattr(self, "combined_preset_combo") else (self.s.get("combined_preset") or "auto")
        override = None
        try:
            override = self._ws_dpi_collect()
        except Exception:
            override = None
        return combined.resolve_preset(key, self.s, ws_dpi_override=override)

    def _combined_preview(self):
        try:
            txt = combined.describe_resolved(self._combined_resolved())
        except Exception as exc:
            txt = "Ошибка пресета: " + str(exc)
        try:
            self.combined_preview_label.setText(txt)
        except Exception:
            pass
        return txt

    def _build_combined(self, tabs):
        f, lay = _scroll_page("Zapret + WireSock", tabs)
        r1 = _panel("Объединённый DPI-режим (единый запуск)", f)
        lay.addWidget(r1)
        l1 = QVBoxLayout(r1)
        self.combined_preset_combo = _combo([combined.PRESET_LABELS[k] for k in combined.PRESET_ORDER], current=combined.PRESET_LABELS.get(self.s.get("combined_preset") or "auto", combined.PRESET_LABELS["auto"]))
        self.combined_preset_combo.currentTextChanged.connect(lambda _t: self._combined_preview())
        self.combined_zapret_mode_combo = _combo(["auto", "manual", "service"], current=self.s.get("combined_zapret_mode") or "auto")
        l1.addWidget(_row([QLabel("Пресет:"), self.combined_preset_combo, QLabel("Zapret:"), self.combined_zapret_mode_combo]))
        self.combined_preview_label = QLabel("...")
        self.combined_preview_label.setWordWrap(True)
        l1.addWidget(self.combined_preview_label)
        l1.addWidget(_row([_btn("Старт объединённого режима", self._combined_start), _btn("Стоп объединённого режима", self._combined_stop), _btn("Проверить конфликты", self._combined_check)]))
        note = QLabel("Порядок запуска: WireSock (DPI + подключение) → endpoint туннеля в исключения Zapret → Zapret. Профиль и сборку DPI берите на вкладке WireSock.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        l1.addWidget(note)
        r2 = _panel("Совместное прощупывание (probe на клоне)", f)
        lay.addWidget(r2)
        l2 = QVBoxLayout(r2)
        self.combined_axis_combo = _combo(["ws", "zapret"], current="ws")
        self.combined_checklist_combo = _combo(goodcheck.list_checklists(), current=self.s.get("combined_checklist") or "default - youtube telegram.txt", editable=True)
        self.combined_timeout_spin = QSpinBox()
        self.combined_timeout_spin.setRange(1, 20)
        self.combined_timeout_spin.setValue(int(self.s.get("combined_probe_timeout") or 4))
        l2.addWidget(_row([QLabel("Ось перебора:"), self.combined_axis_combo, QLabel("Чеклист:"), self.combined_checklist_combo, QLabel("Таймаут:"), self.combined_timeout_spin]))
        self.btn_combined_probe_stop = _btn("Стоп probe", lambda: self.combined_probe_stop.set())
        self.btn_combined_probe_stop.setEnabled(False)
        l2.addWidget(_row([_btn("Probe: WS-DPI × текущая Zapret-стратегия", lambda: self._combined_probe("ws")), _btn("Probe: Zapret-стратегии × текущая WS-DPI", lambda: self._combined_probe("zapret")), self.btn_combined_probe_stop]))
        self.combined_probe_status_label = QLabel("")
        l2.addWidget(self.combined_probe_status_label)
        note2 = QLabel("Probe ставит Zapret+WireSock по очереди на КЛОНЕ профиля (исходный DPI не меняется), в конце удаляет клон и восстанавливает исходное состояние обоих.")
        note2.setObjectName("muted")
        note2.setWordWrap(True)
        l2.addWidget(note2)
        lay.addStretch(1)
        self._combined_preview()

    def _combined_check(self):
        self._combined_collect()
        resolved = self._combined_resolved()
        ui = self._capture_ui_state()
        def task(log):
            log(combined.describe_resolved(resolved))
            manual_now = self.proc.is_running()
            conflicts = combined.check_conflicts(self.s, resolved, ui["ws_profile"], endpoint=None, zapret_manual_running=manual_now)
            if conflicts:
                for w in conflicts:
                    log("ВНИМАНИЕ: " + w)
            else:
                log("Конфликтов не найдено")
            snap = combined.snapshot_state(self.s, ui["ws_profile"], manual_running=lambda: self.proc.is_running())
            log("Снимок: Zapret was=%s service=%s | WireSock connected=%s active=%s target=%s endpoint=%s" % (snap.get("z_was"), snap.get("z_service_running"), snap.get("ws_connected"), snap.get("ws_active"), snap.get("ws_target"), snap.get("ws_endpoint")))
            return {"conflicts": conflicts, "resolved": resolved}
        self._run_bg("combined_check", task)

    def _combined_start(self):
        self._combined_collect()
        self._save_settings()
        try:
            self._ws_save_opts()
        except Exception:
            pass
        resolved = self._combined_resolved()
        if QMessageBox.question(self, __app_name__, "Запустить объединённый режим?\n\n" + combined.describe_resolved(resolved) + "\n\nБудут применены WireSock DPI + подключение, затем Zapret. Продолжить?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        ui = self._capture_ui_state()
        mode = self.s.get("combined_zapret_mode") or "auto"
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            result = combined.start_combined(log, self.s, resolved, ws_profile=ui["ws_profile"], ws_opts=ui["ws_opts"], zapret_mode=mode, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)
            try:
                self.s["combined_last_result"] = "start zapret=%s ws=%s" % (result.get("zapret"), result.get("ws"))
                settings_mod.save(self.s)
            except Exception:
                pass
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("combined_start", task)

    def _combined_stop(self):
        if QMessageBox.question(self, __app_name__, "Остановить Zapret и отключить WireSock (объединённый стоп)?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        ui = self._capture_ui_state()
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            result = combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            log("Объединённый стоп: %s" % result)
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("combined_stop", task)

    def _combined_probe(self, axis=None):
        self._combined_collect()
        prof = self.ws_profile_combo.currentText().strip() if hasattr(self, "ws_profile_combo") else ""
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock на вкладке WireSock")
            return
        axis = axis or (self.combined_axis_combo.currentText().strip() if hasattr(self, "combined_axis_combo") else "ws")
        if QMessageBox.question(self, __app_name__, "Запустить совместное прощупывание?\n\nОсь: %s\nПрофиль-образец: %s\n\nProbe работает на клоне профиля; исходные Zapret/WireSock будут восстановлены. Продолжить?" % (axis, prof), QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.combined_probe_stop.clear()
        try:
            self.btn_combined_probe_stop.setEnabled(True)
        except Exception:
            pass
        try:
            self.combined_probe_status_label.setText("Выполняется совместное прощупывание...")
        except Exception:
            pass
        checklist = self.s.get("combined_checklist") or "default - youtube telegram.txt"
        timeout = int(self.s.get("combined_probe_timeout") or 4)
        resolved = self._combined_resolved()
        ui_capture = self._capture_ui_state()
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            if axis == "zapret":
                cands = combined.candidates_zapret_axis(resolved.get("ws_dpi") or {}, ws_key_label=resolved.get("ws_key") or "current")
            else:
                strat = resolved.get("zapret")
                if strat in ("", "off", None):
                    strat = self.s.get("strategy") or "general.bat"
                cands = combined.candidates_ws_axis(strat)
            log("Совместный probe: кандидатов %d, ось=%s" % (len(cands), axis))
            results = combined.probe_matrix(log, self.s, prof, cands, checklist_name=checklist, timeout=timeout, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported, stop_check=lambda: self.combined_probe_stop.is_set(), zapret_mode="manual")
            scored = sorted(((v.get("score", 0), k) for k, v in results.items()), reverse=True)
            best_label = scored[0][1] if scored else ""
            log("Совместный probe завершён: %s" % scored)
            best = results.get(best_label) or {}
            try:
                self.s["combined_last_result"] = "probe best=%s score=%s/%s" % (best_label, best.get("score"), best.get("total"))
                settings_mod.save(self.s)
            except Exception:
                pass
            if best_label and results:
                log("Лучший кандидат: %s (Zapret=%s, WS-DPI=%s). Применяю его объединённым запуском..." % (best_label, best.get("zapret"), best.get("ws_key")))
                ui2 = ui_capture
                applied = {"zapret": best.get("zapret"), "ws_dpi": dict(best.get("ws_dpi") or {}), "ws_key": best.get("ws_key"), "label": best_label}
                if best.get("kind") == "zapret":
                    combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
                    m_start(best.get("zapret"))
                    log("Объединённый probe: Zapret запущен вручную: %s" % best.get("zapret"))
                else:
                    combined.start_combined(log, self.s, applied, ws_profile=prof, ws_opts=ui2["ws_opts"], zapret_mode="manual", manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)
            return {"best": best_label, "results": results}
        self._run_bg("combined_probe", task)

    # ---------- WireSock tab ----------
    def _build_wiresock(self, tabs):
        f, lay = _scroll_page("WireSock + WARP", tabs)
        top = _panel("WireSock (встроен в KizilBypass)", f)
        lay.addWidget(top)
        lt = QVBoxLayout(top)
        self.ws_profile_combo = _combo([], current=self.s.get("warp_profile_name") or "", editable=True)
        self.ws_log_combo = _combo(list(wiresock.LOG_LEVELS), current=self.s.get("ws_log_level") or "info")
        self.ws_lac_check = _check("LAC (-lac)", bool(self.s.get("ws_lac")))
        self.ws_lock_combo = _combo(["", "enabled", "disabled"], current=self.s.get("ws_network_lock") or "")
        lt.addWidget(_row([QLabel("Профиль:"), self.ws_profile_combo, _btn("Обновить список", lambda: self._ws_refresh(False)), _btn("Подключить", self._ws_connect), _btn("Отключить", self._ws_disconnect), _btn("Статус", self._ws_status)]))
        lt.addWidget(_row([QLabel("log-level:"), self.ws_log_combo, self.ws_lac_check, QLabel("network-lock:"), self.ws_lock_combo, _btn("Сброс network-lock", self._ws_reset_lock)]))
        lt.addWidget(_row([_btn("Импорт .conf", self._ws_import), _btn("Экспорт профиля", self._ws_export), _btn("Удалить профиль", self._ws_delete)]))
        self.ws_emb_label = QLabel("")
        lt.addWidget(self.ws_emb_label)
        lt.addWidget(_row([_btn("Установить службы WireSock", self._ws_install), _btn("Удалить свои службы", self._ws_uninstall), _btn("Проверить встроенный WireSock", self._ws_check_emb), _btn("Использовать внешние службы", self._ws_use_external)]))
        dpi_box = _panel("WireSock: DPI, виртуальный адаптер, локальный трафик", f)
        lay.addWidget(dpi_box)
        self._build_ws_dpi(dpi_box)
        mask_box = _panel("Маскировка протокола", f)
        lay.addWidget(mask_box)
        self._build_ws_mask(mask_box)
        warp_box = _panel("Генератор WARP для WireSock (.conf)", f)
        lay.addWidget(warp_box)
        lw = QVBoxLayout(warp_box)
        self.warp_name_edit = _line("warp", 180)
        lw.addWidget(_row([QLabel("Имя конфига:"), self.warp_name_edit, _btn("Сгенерировать WARP .conf", self._warp_generate), _btn("Импортировать в WireSock", self._warp_import), _btn("Подключить сгенерированный", self._warp_connect)]))
        opt = QGridLayout()
        self.warp_dns_custom_edit = _line(self.s.get("warp_dns_custom") or "", 180)
        self.warp_ipv6_check = _check("IPv6", bool(self.s.get("warp_ipv6", True)))
        self.warp_mtu_edit = _line(str(self.s.get("warp_mtu") or 1280), 70)
        self.warp_allowed_edit = _line(self.s.get("warp_allowed_ips_custom") or "", 180)
        self.warp_endpoint_combo = _combo(warp.ENDPOINT_PRESETS, current=self.s.get("warp_endpoint") or "", editable=True)
        self.warp_ka_on_check = _check("PersistentKeepalive", bool(self.s.get("warp_keepalive_enabled", True)))
        self.warp_ka_edit = _line(str(self.s.get("warp_keepalive") or 25), 70)
        self.warp_psk_edit = _line(self.s.get("warp_preshared_key") or "", 180, password=True)
        dns_keys = ("cloudflare", "cloudflare_v4", "google", "quad9", "adguard", "yandex", "yandex_safe", "yandex_family", "geohide_eu", "geohide_us", "custom", "none")
        self.warp_dns_combo = _combo([warp.DNS_PRESET_LABELS[k] for k in dns_keys], current=warp.DNS_PRESET_LABELS.get(self.s.get("warp_dns_preset") or "cloudflare", warp.DNS_PRESET_LABELS["cloudflare"]))
        self.warp_dns_combo.currentTextChanged.connect(lambda _t: self._warp_dns_toggled())
        self.warp_rout_combo = _combo([warp.ROUTING_LABELS[k] for k in warp.ROUTING_PRESETS], current=warp.ROUTING_LABELS.get(self.s.get("warp_routing") or "all", warp.ROUTING_LABELS["all"]))
        self.warp_rout_combo.currentTextChanged.connect(lambda _t: self._warp_routing_toggled())
        self.warp_dpi_combo = _combo([warp.DPI_PRESET_LABELS[k] for k in ("off", "basic", "masque", "full", "light", "yandex_quic", "yandex_dns", "max_stun", "max_ru_stun", "vkvideo")], current=warp.DPI_PRESET_LABELS.get(self.s.get("warp_dpi_preset") or "off", warp.DPI_PRESET_LABELS["off"]))
        opt.addWidget(QLabel("DNS:"), 0, 0)
        opt.addWidget(self.warp_dns_combo, 0, 1)
        opt.addWidget(self.warp_dns_custom_edit, 0, 2)
        opt.addWidget(self.warp_ipv6_check, 0, 3)
        opt.addWidget(QLabel("MTU:"), 0, 4)
        opt.addWidget(self.warp_mtu_edit, 0, 5)
        opt.addWidget(QLabel("Маршруты:"), 1, 0)
        opt.addWidget(self.warp_rout_combo, 1, 1, 1, 2)
        opt.addWidget(QLabel("Свой AllowedIPs:"), 1, 3)
        opt.addWidget(self.warp_allowed_edit, 1, 4, 1, 2)
        opt.addWidget(QLabel("Endpoint:"), 2, 0)
        opt.addWidget(self.warp_endpoint_combo, 2, 1, 1, 2)
        hint2 = QLabel("(пусто = engage.cloudflareclient.com:2408)")
        hint2.setObjectName("muted")
        opt.addWidget(hint2, 2, 3, 1, 3)
        opt.addWidget(self.warp_ka_on_check, 3, 0)
        opt.addWidget(self.warp_ka_edit, 3, 1)
        opt.addWidget(QLabel("PresharedKey:"), 3, 2)
        opt.addWidget(self.warp_psk_edit, 3, 3, 1, 3)
        opt.addWidget(QLabel("DPI:"), 4, 0)
        opt.addWidget(self.warp_dpi_combo, 4, 1, 1, 2)
        hint3 = QLabel("маски S/J/H/Id в [Interface]")
        hint3.setObjectName("muted")
        opt.addWidget(hint3, 4, 3, 1, 3)
        lw.addLayout(opt)
        self.warp_file_edit = _line(self.s.get("warp_last_file") or "")
        lw.addWidget(_row([QLabel("Файл:"), self.warp_file_edit, _btn("Обзор...", self._warp_browse)]))
        note = QLabel("Только WireSock (.conf): регистрация устройства в Cloudflare (wgcf) + .conf и .json рядом. Имя профиля WireSock = имя файла без расширения.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lw.addWidget(note)
        lay.addStretch(1)
        self._warp_dns_toggled()
        self._warp_routing_toggled()
        self._ws_refresh(True)
        self._ws_emb_refresh()

    def _warp_dns_key(self):
        cur = self.warp_dns_combo.currentText()
        for k, v in warp.DNS_PRESET_LABELS.items():
            if v == cur:
                return k
        return "cloudflare"

    def _warp_routing_key(self):
        cur = self.warp_rout_combo.currentText()
        for k, v in warp.ROUTING_LABELS.items():
            if v == cur:
                return k
        return "all"

    def _warp_dns_toggled(self):
        try:
            self.warp_dns_custom_edit.setEnabled(self._warp_dns_key() == "custom")
            if self._warp_dns_key() == "cloudflare_v4" or self._warp_dns_key().startswith("geohide_"):
                self.warp_ipv6_check.setChecked(False)
        except Exception:
            pass

    def _warp_routing_toggled(self):
        try:
            self.warp_allowed_edit.setEnabled(self._warp_routing_key() == "custom")
        except Exception:
            pass

    def _warp_collect_options(self):
        try:
            mtu = int((self.warp_mtu_edit.text() or "1280").strip())
        except Exception:
            mtu = 1280
        try:
            ka = int((self.warp_ka_edit.text() or "25").strip())
        except Exception:
            ka = 25
        opts = {
            "dns_preset": self._warp_dns_key(),
            "dns_custom": self.warp_dns_custom_edit.text().strip(),
            "ipv6": bool(self.warp_ipv6_check.isChecked()),
            "mtu": mtu,
            "routing": self._warp_routing_key(),
            "allowed_ips_custom": self.warp_allowed_edit.text().strip(),
            "endpoint": self.warp_endpoint_combo.currentText().strip(),
            "keepalive_enabled": bool(self.warp_ka_on_check.isChecked()),
            "keepalive": ka,
            "preshared_key": self.warp_psk_edit.text().strip(),
            "dpi_preset": self._warp_dpi_key(),
        }
        self.s["warp_dns_preset"] = opts["dns_preset"]
        self.s["warp_dns_custom"] = opts["dns_custom"]
        self.s["warp_ipv6"] = opts["ipv6"]
        self.s["warp_mtu"] = opts["mtu"]
        self.s["warp_routing"] = opts["routing"]
        self.s["warp_allowed_ips_custom"] = opts["allowed_ips_custom"]
        self.s["warp_endpoint"] = opts["endpoint"]
        self.s["warp_keepalive_enabled"] = opts["keepalive_enabled"]
        self.s["warp_keepalive"] = opts["keepalive"]
        self.s["warp_preshared_key"] = opts["preshared_key"]
        self.s["warp_dpi_preset"] = opts["dpi_preset"]
        settings_mod.save(self.s)
        return opts

    def _warp_dpi_key(self):
        cur = self.warp_dpi_combo.currentText()
        for k, v in warp.DPI_PRESET_LABELS.items():
            if v == cur:
                return k
        return "off"

    def _warp_generate(self):
        name = (self.warp_name_edit.text().strip() or "warp").replace(" ", "_")
        out = paths.warp_dir() / (name + ".conf")
        try:
            opts = self._warp_collect_options()
            warp.normalize_options(opts)
        except warp.WarpError as exc:
            QMessageBox.warning(self, __app_name__, str(exc))
            return
        except Exception as exc:
            QMessageBox.warning(self, __app_name__, str(exc))
            return
        def task(log):
            meta = warp.generate(out, log=log, opts=opts)
            return meta
        self._run_bg("warp_generate", task)

    def _warp_import(self):
        pth = self.warp_file_edit.text().strip()
        if not pth or not Path(pth).exists():
            QMessageBox.warning(self, __app_name__, "Сначала сгенерируйте или выберите .conf")
            return
        def task(log):
            out = wiresock.import_profile(pth)
            if out:
                log(out)
            return wiresock.list_profiles()
        self._run_bg("ws_import", task)

    def _warp_connect(self):
        pth = self.warp_file_edit.text().strip()
        if not pth or not Path(pth).exists():
            QMessageBox.warning(self, __app_name__, "Сначала сгенерируйте или выберите .conf")
            return
        prof = wiresock.profile_name_from_file(pth)
        self.ws_profile_combo.setCurrentText(prof)
        try:
            self._ws_save_opts()
        except Exception as exc:
            self._append_log("Ошибка сохранения настроек WireSock: %s" % exc)
        _opts = self._capture_ui_state()["ws_opts"]
        def task(log):
            profs = wiresock.list_profiles()
            if prof not in profs:
                log("Профиль отсутствует — импортирую " + pth)
                out = wiresock.import_profile(pth)
                if out:
                    log(out)
            log("WireSock connect: " + prof)
            out = wiresock.connect(prof, log_level=_opts.get("log_level"), lac=bool(_opts.get("lac")), network_lock=_opts.get("network_lock"))
            if out:
                log(out)
            log(wiresock.status_text())
            return prof
        self._run_bg("ws_connect", task)

    def _warp_browse(self):
        pth, _f = QFileDialog.getOpenFileName(self, "WARP conf", "", "WireGuard conf (*.conf);;All (*.*)")
        if pth:
            self.warp_file_edit.setText(pth)
            self.s["warp_last_file"] = pth
            settings_mod.save(self.s)

    def _build_ws_dpi(self, parent):
        self.ws_dpi_vars = {}

        def dpi_group(title, keys):
            fr = QWidget()
            h = QHBoxLayout(fr)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(QLabel(title + ":"))
            for k in keys:
                e = _line(str(self.s.get("ws_dpi_" + k.lower()) or ""), 62)
                h.addWidget(QLabel(k + ":"))
                h.addWidget(e)
                self.ws_dpi_vars[k] = e
            h.addStretch(1)
            return fr

        lay = QVBoxLayout(parent)
        lay.setContentsMargins(10, 8, 10, 8)
        self.ws_dpi_preset_combo = _combo([warp.DPI_PRESET_LABELS[k] for k in ("off", "basic", "masque", "full", "light", "yandex_quic", "yandex_dns", "max_stun", "max_ru_stun", "vkvideo")], current=warp.DPI_PRESET_LABELS.get(self.s.get("ws_dpi_preset") or "full", warp.DPI_PRESET_LABELS["full"]))
        lay.addWidget(_row([QLabel("DPI-пресет:"), self.ws_dpi_preset_combo, _btn("Применить к профилю", self._ws_dpi_apply), _btn("Прочитать DPI профиля", self._ws_dpi_read)]))
        self.ws_probe_status_label = QLabel("")
        lay.addWidget(self.ws_probe_status_label)
        lay.addWidget(dpi_group("S", ("S1", "S2", "S3", "S4")))
        lay.addWidget(dpi_group("J", ("Jc", "Jd", "Jmin", "Jmax")))
        lay.addWidget(dpi_group("H", ("H1", "H2", "H3", "H4")))
        self.ws_dpi_timers_edit = _line(self.s.get("ws_dpi_timers") or "")
        lay.addWidget(_row([QLabel("Таймеры (Key = value):"), self.ws_dpi_timers_edit]))
        self.ws_svc_vars = {}
        svc_bool = [
            ("ws_virtual_adapter", "Виртуальный адаптер (LAC)"),
            ("ws_bypass_lan", "Локальный трафик мимо VPN (Bypass LAN)"),
            ("ws_killswitch", "Kill Switch / network-lock"),
            ("ws_killswitch_preserve", "Kill Switch: сохранять lock"),
            ("ws_split_global", "Сплит-туннель глобально"),
            ("ws_split_override", "Переопределять сплит профилем"),
            ("ws_junk_override", "Переопределять Junk профилем"),
            ("ws_enable_junk", "Junk-пакеты вкл"),
            ("ws_tcp_termination", "TCP socket termination"),
            ("ws_reconnect", "Reconnect при обрыве"),
            ("ws_autoconnect", "Автоподключение"),
            ("ws_graceful_shutdown", "Graceful shutdown VPN"),
        ]
        bool_grid = QWidget()
        bg = QGridLayout(bool_grid)
        bg.setContentsMargins(0, 0, 0, 0)
        for idx, (key, label) in enumerate(svc_bool):
            c = _check(label, bool(self.s.get(key, False)))
            self.ws_svc_vars[key] = c
            bg.addWidget(c, idx // 3, idx % 3)
        lay.addWidget(bool_grid)
        short_row = QWidget()
        sh = QHBoxLayout(short_row)
        sh.setContentsMargins(0, 0, 0, 0)
        for key, label, _w in (("ws_jc", "Jc", 6), ("ws_jd", "Jd", 6), ("ws_jmin", "Jmin", 6), ("ws_jmax", "Jmax", 6), ("ws_connection_timeout", "Таймаут", 6)):
            e = _line(str(self.s.get(key) if self.s.get(key) is not None else ""), 58)
            self.ws_svc_vars[key] = e
            sh.addWidget(QLabel(label + ":"))
            sh.addWidget(e)
        sh.addStretch(1)
        lay.addWidget(short_row)
        ep = _line(str(self.s.get("ws_endpoint_address") if self.s.get("ws_endpoint_address") is not None else ""))
        self.ws_svc_vars["ws_endpoint_address"] = ep
        lay.addWidget(_row([QLabel("Endpoint override:"), ep]))
        for key, label in (("ws_allowed_ips", "AllowedIPs (служба)"), ("ws_disallowed_ips", "DisallowedIPs"), ("ws_allowed_apps", "AllowedApps"), ("ws_disallowed_apps", "DisallowedApps")):
            e = _line(self.s.get(key) or "")
            self.ws_svc_vars[key] = e
            lay.addWidget(_row([QLabel(label + ":"), e]))
        self.btn_probe_stop = _btn("Стоп", lambda: self.ws_probe_stop.set())
        self.btn_probe_stop.setEnabled(False)
        lay.addWidget(_row([_btn("Прочитать настройки службы", self._ws_svc_read), _btn("Записать + перезапуск служб", self._ws_svc_write), _btn("Прощупать DPI (перебор пресетов)", self._ws_probe), self.btn_probe_stop]))
        note = QLabel("Прощупывание: пресеты full→masque→basic→light→off по очереди, проверка чеклиста curl'ом. Нужен админ при смене профиля.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)

    def _build_ws_mask(self, parent):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(10, 8, 10, 8)
        note = QLabel("Маскировка протокола скрывает VPN-трафик под обычный UDP-трафик, похожий на браузер (Chrome/Firefox) при использовании QUIC или DNS.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        saved_id = self.s.get("ws_dpi_id") or self.s.get("ws_junk_id") or "vk.ru"
        saved_ip = self.s.get("ws_dpi_ip") or self.s.get("ws_junk_ip") or "stun"
        saved_ib = self.s.get("ws_dpi_ib") or self.s.get("ws_junk_ib") or "random"
        self.mask_id_combo = _combo(list(self.MASK_DOMAINS), current=saved_id, editable=True)
        self.mask_ip_combo = _combo(list(self.MASK_PROTOCOLS), current=saved_ip, editable=True)
        self.mask_ib_combo = _combo(list(self.MASK_BROWSERS), current=saved_ib, editable=True)
        lay.addWidget(_row([QLabel("Id — домен маскировки:"), self.mask_id_combo]))
        lay.addWidget(_row([QLabel("Ip — протокол маскировки:"), self.mask_ip_combo]))
        lay.addWidget(_row([QLabel("Ib — браузер для маскировки:"), self.mask_ib_combo]))
        lay.addWidget(_row([_btn("Применить к профилю", self._ws_mask_apply_profile), _btn("Применить к службе", self._ws_mask_apply_service), _btn("Прочитать из профиля", self._ws_mask_read)]))
        note2 = QLabel("Значения также пишутся в настройки службы (Id/Ip/Ib) при записи через «Записать + перезапуск служб».")
        note2.setObjectName("muted")
        note2.setWordWrap(True)
        lay.addWidget(note2)

    def _svc_var_get(self, key):
        v = self.ws_svc_vars.get(key)
        if v is None:
            return ""
        if isinstance(v, QCheckBox):
            return bool(v.isChecked())
        return v.text()

    def _svc_var_set(self, key, val):
        v = self.ws_svc_vars.get(key)
        if v is None:
            return
        if isinstance(v, QCheckBox):
            v.setChecked(bool(val))
        else:
            v.setText(str(val))

    def _ws_mask_collect(self):
        vals = {
            "Id": self.mask_id_combo.currentText().strip(),
            "Ip": self.mask_ip_combo.currentText().strip(),
            "Ib": self.mask_ib_combo.currentText().strip(),
        }
        if vals["Ip"].lower() != "quic":
            vals["Ib"] = ""
            self.mask_ib_combo.setCurrentText("")
        for kk, vv in vals.items():
            self.s["ws_dpi_" + kk.lower()] = vv
            self.s["ws_junk_" + kk.lower()] = vv
            if kk in self.ws_dpi_vars:
                self.ws_dpi_vars[kk].setText(vv)
            self._svc_var_set("ws_junk_" + kk.lower(), vv)
        settings_mod.save(self.s)
        return vals

    def _ws_mask_read(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            dpi = wiresock.get_profile_dpi(prof)
            log("Маскировка из профиля %s: Id=%s Ip=%s Ib=%s" % (prof, dpi.get("Id", ""), dpi.get("Ip", ""), dpi.get("Ib", "")))
            for kk in ("Id", "Ip", "Ib"):
                if dpi.get(kk):
                    self.s["ws_dpi_" + kk.lower()] = dpi[kk]
            settings_mod.save(self.s)
            return dpi
        self._run_bg("ws_mask_read", task)

    def _ws_mask_apply_profile(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        vals = self._ws_mask_collect()
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            wiresock.set_profile_dpi(prof, vals)
            log("Маскировка применена к профилю %s: %s" % (prof, vals))
            return vals
        self._run_bg("ws_mask_profile", task)

    def _ws_mask_apply_service(self):
        vals = self._ws_mask_collect()
        if QMessageBox.question(self, __app_name__, "Применить маскировку к службе WireSock и перезапустить службы?\n%s" % vals, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        def task(log):
            changed = wiresock.write_service_settings({"Id": vals["Id"], "Ip": vals["Ip"], "Ib": vals["Ib"]}, log=log)
            log("Маскировка записана в службу, файлов: %s" % changed)
            wiresock.restart_services(log=log)
            wiresock.close_external_gui(log=log)
            return changed
        self._run_bg("ws_mask_service", task)

    def _ws_dpi_preset_key(self):
        label = self.ws_dpi_preset_combo.currentText()
        for k, v in warp.DPI_PRESET_LABELS.items():
            if v == label:
                return k
        return "full"

    def _ws_dpi_collect(self):
        dpi = {}
        for k, w in self.ws_dpi_vars.items():
            v = w.text().strip()
            if v != "":
                dpi[k] = v
        timers = self.ws_dpi_timers_edit.text().strip()
        if timers:
            for part in re.split(r"[;\n]", timers):
                part = part.strip().strip(",")
                if "=" in part:
                    kk, _, vv = part.partition("=")
                    dpi[kk.strip()] = vv.strip()
        for kk, combo in (("Id", self.mask_id_combo), ("Ip", self.mask_ip_combo), ("Ib", self.mask_ib_combo)):
            _v = combo.currentText().strip() if hasattr(self, kk.lower() + "_combo") or True else ""
            if not _v:
                _v = str(self.s.get("ws_dpi_" + kk.lower()) or "").strip()
            if _v:
                dpi.setdefault(kk, _v)
        if str(dpi.get("Ip") or "").strip().lower() != "quic":
            dpi.pop("Ib", None)
        return dpi

    def _ws_dpi_fill(self, dpi):
        for k, w in self.ws_dpi_vars.items():
            w.setText(str(dpi.get(k, "")))
        extra = []
        for k in ("ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime", "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers", "DisableCookies"):
            if k in dpi and str(dpi.get(k, "")).strip() != "":
                extra.append("%s=%s" % (k, dpi[k]))
        self.ws_dpi_timers_edit.setText("; ".join(extra))

    def _ws_dpi_read(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            dpi = wiresock.get_profile_dpi(prof)
            log("DPI профиля %s: %s" % (prof, dpi))
            for k, v in dpi.items():
                self.s["ws_dpi_" + k.lower()] = v
            settings_mod.save(self.s)
            return dpi
        self._run_bg("ws_dpi_read", task)

    def _ws_dpi_apply(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        preset_key = self._ws_dpi_preset_key()
        dpi = dict(warp.DPI_PRESETS.get(preset_key, {}))
        dpi.update(self._ws_dpi_collect())
        self.s["ws_dpi_preset"] = preset_key
        for k, v in dpi.items():
            self.s["ws_dpi_" + k.lower()] = v
        self.s["ws_dpi_timers"] = self.ws_dpi_timers_edit.text().strip()
        settings_mod.save(self.s)
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            wiresock.set_profile_dpi(prof, dpi, replace=True)
            log("DPI применён к профилю %s (пресет %s)" % (prof, preset_key))
            return dpi
        self._run_bg("ws_dpi", task)

    def _ws_svc_read(self):
        def task(log):
            vals = wiresock.read_service_settings()
            log("Настройки службы WireSock: %s" % {k: vals.get(k) for k in ("VirtualAdapterMode", "BypassLanTraffic", "EnableJunkPackets", "Jc", "Jmin", "Jmax", "Id", "Ip", "Ib")})
            return vals
        self._run_bg("ws_svc_read", task)

    def _ws_svc_collect(self):
        out = {}
        for key, w in self.ws_svc_vars.items():
            if isinstance(w, QCheckBox):
                out[key] = bool(w.isChecked())
            else:
                out[key] = w.text().strip()
        self.s.update(out)
        for kk in ("Id", "Ip", "Ib"):
            if str(out.get("ws_junk_" + kk.lower()) or "").strip().lower() != "quic" and kk == "Ib":
                out["ws_junk_ib"] = ""
        if str(out.get("ws_junk_ip") or "").strip().lower() != "quic":
            out["ws_junk_ib"] = ""
            out["ws_dpi_ib"] = ""
        try:
            merged = exclusions.merge_apps(out.get("ws_disallowed_apps") or "", self.s.get("excl_apps") or "")
            if merged != (out.get("ws_disallowed_apps") or ""):
                out["ws_disallowed_apps"] = merged
                self.s["ws_disallowed_apps"] = merged
        except Exception:
            pass
        settings_mod.save(self.s)
        return out

    def _ws_svc_write(self):
        values = self._ws_svc_collect()
        if QMessageBox.question(self, __app_name__, "Записать настройки службы WireSock и перезапустить службы?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        def task(log):
            changed = wiresock.write_service_settings(values, log=log)
            log("Настройки службы записаны, файлов: %s" % changed)
            wiresock.restart_services(log=log)
            wiresock.close_external_gui(log=log)
            return changed
        self._run_bg("ws_svc_write", task)

    def _ws_probe(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        if QMessageBox.question(self, __app_name__, "Прощупать DPI? По очереди применятся пресеты full→masque→basic→light→off, профиль будет подключаться/отключаться. Продолжить?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.ws_probe_stop.clear()
        try:
            self.btn_probe_stop.setEnabled(True)
        except Exception:
            pass
        def task(log):
            results = wiresock.probe_dpi(prof, checklist_name=self.s.get("ws_probe_checklist") or "default - youtube telegram.txt", timeout=int(self.s.get("ws_probe_timeout") or 4), log=log)
            scored = []
            for name, res in results.items():
                ok = sum(1 for c in (res or {}).values() if c != "000")
                scored.append((ok, name))
            scored.sort(reverse=True)
            denom = len(next(iter(results.values())) or {}) if results else 0
            best = scored[0][1] if scored and scored[0][0] == denom else (scored[0][1] if scored else "off")
            log("Прощупывание DPI завершено: %s" % scored)
            try:
                wiresock.set_profile_dpi(prof, warp.DPI_PRESETS.get(best, {}), replace=True)
                self.s["ws_dpi_preset"] = best
                settings_mod.save(self.s)
                log("Лучший DPI-пресет применён к профилю %s: %s" % (prof, best))
            except Exception as exc:
                log("Не удалось применить лучший DPI-пресет %s: %s" % (best, exc))
            return {"best": best, "results": results}
        self._run_bg("ws_probe", task)

    def _ws_use_external(self):
        def task(log):
            internal, states = wiresock.embedded_status()
            if internal:
                log("Встроенные службы активны — внешние не нужны")
                return internal
            ext_running, ext_states, ext_cli = wiresock.external_status()
            log("external_running=%s states=%s cli=%s" % (ext_running, ext_states, ext_cli))
            if not ext_running:
                log("Внешние службы WireSock не запущены/не найдены. Запустите WireSock Secure Connect или установите встроенные службы.")
                return False
            wiresock.close_external_gui(log=log)
            log(wiresock.status_text())
            return True
        self._run_bg("ws_external", task)

    def _ws_install(self):
        if not is_admin():
            if QMessageBox.question(self, __app_name__, "Нужны права администратора для установки служб WireSock. Перезапустить KizilBypass от администратора?", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                if relaunch_admin():
                    self.close()
                else:
                    QMessageBox.critical(self, __app_name__, "Не удалось перезапустить с повышением")
            return
        def task(log):
            wiresock.guard(log=log)
            msg = wiresock.ensure_embedded(log=log)
            log(msg)
            return msg
        self._run_bg("ws_install", task)

    def _ws_uninstall(self):
        if not is_admin():
            QMessageBox.warning(self, __app_name__, "Нужны права администратора")
            return
        if QMessageBox.question(self, __app_name__, "Удалить ВСТРОЕННЫЕ службы WireSock KizilBypass? Внешняя установка не трогается.", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        def task(log):
            wiresock.remove_embedded(log=log)
            return True
        self._run_bg("ws_uninstall", task)

    def _ws_check_emb(self):
        def task(log):
            internal, states = wiresock.embedded_status()
            try:
                ext_running, ext_states, ext_cli = wiresock.external_status()
            except Exception as exc:
                ext_running, ext_states, ext_cli = False, {}, None
                log("external check err: %s" % exc)
            log("embedded=%s states=%s external=%s ext_states=%s ext_cli=%s cli=%s" % (internal, states, ext_running, ext_states, ext_cli, wiresock.cli_path()))
            wiresock.close_external_gui(log=log)
            log(wiresock.status_text())
            return internal
        self._run_bg("ws_check", task)

    def _ws_refresh(self, silent=False):
        def task(log):
            profs = wiresock.list_profiles()
            if not silent:
                log("WireSock профили: " + (", ".join(profs) if profs else "(пусто)"))
            return profs
        self._run_bg("ws_list", task)

    def _ws_status(self):
        def task(log):
            log(wiresock.status_text())
            return True
        self._run_bg("ws_status", task)

    def _ws_connect(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль WireSock")
            return
        # Немедленный отклик в лог: раньше до первого log() задача молча висела в
        # list_profiles()/connect, и выглядело как «кнопка игнорирует нажатие».
        self._append_log("Подключение WireSock: %s…" % prof)
        try:
            self._ws_save_opts()
        except Exception as exc:
            self._append_log("Ошибка сохранения настроек WireSock: %s" % exc)
        _opts = self._capture_ui_state()["ws_opts"]
        def task(log):
            log("WireSock connect: " + prof)
            # Zapret (winws2/WinDivert) конфликтует с WireSock: останавливаем его,
            # иначе connect висит/падает молча (как после простого теста kind=zapret).
            try:
                _m_start, _m_stop, _m_run = self._combined_callbacks()
                if _m_run():
                    log("WireSock connect: останавливаю Zapret (winws2), иначе возможен конфликт драйверов…")
                    _m_stop()
                    log("WireSock connect: Zapret остановлен")
            except Exception as exc:
                log("WireSock connect: не удалось остановить Zapret: %s" % exc)
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            log("WireSock connect: профиль найден, подключаю…")
            out = wiresock.connect(prof, log_level=_opts.get("log_level"), lac=bool(_opts.get("lac")), network_lock=_opts.get("network_lock"))
            if out:
                log(out)
                try:
                    log(wiresock.status_text())
                except Exception as exc:
                    log("WireSock connect: статус после подключения не получен: %s" % exc)
                return prof
            log("WireSock connect: пустой ответ CLI")
            return None
        self._run_bg("ws_connect", task)

    def _ws_disconnect(self):
        self._append_log("Отключение WireSock…")
        def task(log):
            log("WireSock disconnect")
            out = wiresock.disconnect()
            if out:
                log(out)
            try:
                log(wiresock.status_text())
            except Exception as exc:
                log("WireSock disconnect: статус не получен: %s" % exc)
            return True
        self._run_bg("ws_disconnect", task)

    def _ws_reset_lock(self):
        def task(log):
            out = wiresock.reset_network_lock()
            if out:
                log(out)
            log("network-lock сброшен")
            return True
        self._run_bg("ws_reset", task)

    def _ws_import(self):
        pth, _f = QFileDialog.getOpenFileName(self, "WireSock .conf", "", "WireGuard conf (*.conf);;All (*.*)")
        if not pth:
            return
        def task(log):
            out = wiresock.import_profile(pth)
            if out:
                log(out)
            profs = wiresock.list_profiles()
            log("Профиль импортирован: " + wiresock.profile_name_from_file(pth))
            return profs
        self._run_bg("ws_import", task)

    def _ws_export(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль")
            return
        pth, _f = QFileDialog.getSaveFileName(self, "Экспорт профиля", "", "WireGuard conf (*.conf)")
        if not pth:
            return
        if not pth.lower().endswith(".conf"):
            pth += ".conf"
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите «Импортировать в WireSock» или «Обновить список».")
                return None
            out = wiresock.export_profile(prof, pth)
            if out:
                log(out)
            log("Экспортировано: " + pth)
            return True
        self._run_bg("ws_export", task)

    def _ws_delete(self):
        prof = self.ws_profile_combo.currentText().strip()
        if not prof:
            QMessageBox.warning(self, __app_name__, "Выберите профиль")
            return
        if QMessageBox.question(self, __app_name__, "Удалить профиль WireSock: " + prof + "?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        def task(log):
            out = wiresock.delete_profile(prof)
            if out:
                log(out)
            return profs_after_delete(prof)
        def profs_after_delete(_p):
            return wiresock.list_profiles()
        self._run_bg("ws_delete", task)

    # ---------- Диагностика ----------
    def _build_geoexit(self, tabs):
        f, lay = _scroll_page("Гео-выход", tabs)
        box = _panel("Автономный регион без VPS (sing-box, публичные подписки)", f)
        lay.addWidget(box)
        bl = QVBoxLayout(box)
        hint = QLabel("WARP страну не меняет: сайты видят RU при любом endpoint. Этот слой поднимает sing-box поверх текущей сети и даёт страневый выход. Режим Прокси: задайте SOCKS5 127.0.0.1:2080 или HTTP 127.0.0.1:2081 в приложении. Режим TUN выборочный (эксперимент): в туннель идут только процессы и IP/домены из окна «Настроить исключения». Остальной трафик идёт напрямую. Бесплатные туннели слабые и не выдерживают трафик всего компьютера. Используйте на свой риск. TUN требует администратора.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        bl.addWidget(hint)
        countries = list(geoproxy.COUNTRY_LABELS.keys())
        cur = str(self.s.get("geo_country") or "DE").upper()
        if cur not in countries:
            countries = [cur] + countries
        self.geo_country_combo = _combo([geoproxy.COUNTRY_LABELS.get(c, c) for c in countries], current=geoproxy.COUNTRY_LABELS.get(cur, cur))
        self.geo_country_combo.currentTextChanged.connect(lambda _t: self._geo_collect())
        self.geo_max_edit = _line(str(self.s.get("geo_max_nodes") or 12), 70)
        self.geo_socks_check = _check("Оставлять SOCKS и HTTP прокси", bool(self.s.get("geo_socks_enabled", True)))
        self.geo_socks_check.toggled.connect(lambda _v: self._geo_collect())
        self.geo_mode_combo = _combo(["Прокси", "TUN выборочный (эксперимент)"], current="TUN выборочный (эксперимент)" if str(self.s.get("geo_mode") or "socks").lower() == "tun" else "Прокси")
        self.geo_mode_combo.setToolTip("TUN выборочный (эксперимент): группа из 3 узлов страны, urltest каждые 30 секунд, без strict_route. В туннель идут только выбранные процессы и IP из окна исключений. Остальное напрямую.")
        self.geo_mode_combo.currentTextChanged.connect(lambda _t: self._geo_collect())
        bl.addWidget(_row([QLabel("Страна выхода:"), self.geo_country_combo, QLabel("Пробовать узлов:"), self.geo_max_edit]))
        bl.addWidget(_row([QLabel("Режим:"), self.geo_mode_combo, self.geo_socks_check]))
        self.geo_status_label = QLabel("Гео-выход выключен")
        bl.addWidget(self.geo_status_label)
        bl.addWidget(_row([_btn("Подключить регион DE/NL/PL...", lambda: self._geo_start()), _btn("Проверить выход", lambda: self._geo_check()), _btn("Отключить гео-выход", lambda: self._geo_stop())]))
        note = QLabel("Бесплатные публичные узлы видят трафик. Не используйте для банков, почты и паролей. Для чувствительного трафика нужен свой VPS или платный провайдер. Подписки обновляются каждый час у источника, приложение скачивает свежую при каждом подключении.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)

    # ---------- Гео-выход из простого режима (кнопка рядом с питанием) ----------
    def _simple_geo_code(self):
        try:
            if hasattr(self, "simple_geo_combo"):
                txt = self.simple_geo_combo.currentText()
                code = txt.rsplit("(", 1)[-1].rstrip(")").strip().upper()
                if code:
                    return code
        except Exception:
            pass
        return str(self.s.get("geo_country") or "DE").upper()

    def _geo_mode_value(self, source=None):
        try:
            if source == "simple" and hasattr(self, "simple_geo_mode_combo"):
                return "tun" if self.simple_geo_mode_combo.currentText().startswith("TUN") else "socks"
            if source == "manual" and hasattr(self, "geo_mode_combo"):
                return "tun" if self.geo_mode_combo.currentText().startswith("TUN") else "socks"
            for combo in (getattr(self, "simple_geo_mode_combo", None), getattr(self, "geo_mode_combo", None)):
                if combo is not None:
                    return "tun" if combo.currentText().startswith("TUN") else "socks"
        except Exception:
            pass
        return str(self.s.get("geo_mode") or "socks").lower()

    def _simple_geo_collect(self):
        try:
            code = self._simple_geo_code()
            self.s["geo_country"] = code
            self.s["geo_mode"] = self._geo_mode_value("simple")
            try:
                if hasattr(self, "geo_country_combo"):
                    want = geoproxy.COUNTRY_LABELS.get(code, code)
                    if self.geo_country_combo.currentText() != want:
                        self.geo_country_combo.setCurrentText(want)
            except Exception:
                pass
            settings_mod.save(self.s)
            self._simple_geo_paint()
        except Exception:
            pass

    def _simple_geo_paint(self):
        try:
            if not hasattr(self, "btn_simple_geo"):
                return
            busy = bool(getattr(self, "_geo_busy", False))
            running = False
            try:
                running = bool(self.geo_proc.is_running())
            except Exception:
                running = False
            if busy:
                self.btn_simple_geo.setText("Регион: подбор...")
                self.btn_simple_geo.setEnabled(False)
                self.btn_simple_geo.setToolTip("Подбираю живой узел выбранной страны. Дождитесь конца подбора, повторный запуск сейчас собьёт проверку.")
            elif running:
                loc = str(getattr(self.geo_proc, "loc", "") or self.s.get("geo_last_loc") or self._simple_geo_code()).upper()
                mode = str(getattr(self.geo_proc, "mode", "") or self.s.get("geo_mode") or "socks").lower()
                suffix = " TUN" if mode == "tun" else ""
                self.btn_simple_geo.setText("Регион: %s вкл%s" % (loc, suffix))
                self.btn_simple_geo.setEnabled(True)
                if mode == "tun":
                    self.btn_simple_geo.setToolTip("TUN включён: вся система выходит через страну %s. Нажмите, чтобы выключить. WireSock и Zapret не отключаются. Если сеть пропала, выключите регион кнопкой или закройте приложение." % loc)
                else:
                    self.btn_simple_geo.setToolTip("Гео-прокси включён: выход %s. Нажмите, чтобы выключить. WireSock и Zapret не отключаются. Задайте прокси SOCKS5 127.0.0.1:2080 или HTTP 127.0.0.1:2081 в браузере или программе." % loc)
            else:
                self.btn_simple_geo.setText("Регион: %s" % self._simple_geo_code())
                self.btn_simple_geo.setEnabled(True)
                if self._geo_mode_value() == "tun":
                    self.btn_simple_geo.setToolTip("Включить TUN на выбранную страну: весь трафик системы пойдёт через неё. Нужен запуск от администратора. WireSock и Zapret не отключаются, но маршруты системы временно поменяются.")
                else:
                    self.btn_simple_geo.setToolTip("Включить гео-прокси выбранной страны. WireSock и Zapret при этом не отключаются. После включения задайте прокси SOCKS5 127.0.0.1:2080 или HTTP 127.0.0.1:2081 в браузере или программе.")
        except Exception:
            pass

    def _geo_require_admin_for_tun(self, source=None):
        try:
            if self._geo_mode_value(source) == "tun" and not is_admin():
                msg = "TUN не включился: нужен запуск от администратора. Нажмите Режим админа в шапке, приложение перезапустится с правами администратора, потом включите регион снова."
                self._simple_set_status(msg)
                try:
                    self.geo_status_label.setText(msg)
                except Exception:
                    pass
                self._log("Гео-выход TUN: отказ без администратора")
                return False
        except Exception:
            pass
        return True

    def _simple_geo_toggle(self):
        try:
            if getattr(self, "_geo_busy", False):
                return
            if self.geo_proc.is_running():
                self._geo_stop()
            else:
                self._simple_geo_collect()
                if not self._geo_require_admin_for_tun("simple"):
                    return
                country = self._simple_geo_code()
                mx = int(self.s.get("geo_max_nodes") or 12)
                tun = self._geo_mode_value("simple") == "tun"
                tif = str(self.s.get("geo_tun_interface") or "KizilTun")
                self._geo_busy = True
                self._simple_geo_paint()
                self._simple_set_status("Подбираю регион %s..." % country)
                self._geo_ws_before = self._geo_snapshot_wiresock()
                def task(log):
                    return self.geo_proc.probe_country(country, log=log, max_nodes=mx, tun=tun, tun_interface=tif, settings=dict(self.s))
                self._run_bg("geo_start", task)
        except Exception:
            pass

    def _geo_country_code(self):
        try:
            txt = self.geo_country_combo.currentText()
            return txt.rsplit("(", 1)[-1].rstrip(")").strip().upper() or "DE"
        except Exception:
            return str(self.s.get("geo_country") or "DE").upper()

    def _geo_collect(self):
        try:
            self.s["geo_country"] = self._geo_country_code()
            try:
                self.s["geo_max_nodes"] = max(1, min(40, int(self.geo_max_edit.text().strip() or "12")))
            except Exception:
                self.s["geo_max_nodes"] = 12
            self.s["geo_socks_enabled"] = bool(self.geo_socks_check.isChecked())
            self.s["geo_mode"] = self._geo_mode_value("manual")
            try:
                if hasattr(self, "simple_geo_mode_combo"):
                    want_mode = "TUN выборочный (эксперимент)" if self.s["geo_mode"] == "tun" else "Прокси"
                    if self.simple_geo_mode_combo.currentText() != want_mode:
                        self.simple_geo_mode_combo.setCurrentText(want_mode)
            except Exception:
                pass
            try:
                if hasattr(self, "simple_geo_combo"):
                    code = str(self.s.get("geo_country") or "DE").upper()
                    want = geoproxy.COUNTRY_LABELS.get(code, code)
                    if self.simple_geo_combo.currentText() != want:
                        self.simple_geo_combo.setCurrentText(want)
            except Exception:
                pass
            settings_mod.save(self.s)
        except Exception:
            pass

    def _geo_start(self):
        if getattr(self, "_geo_busy", False):
            return
        self._geo_collect()
        if not self._geo_require_admin_for_tun("manual"):
            return
        if hasattr(self, "geo_status_label"):
            pass
        country = self._geo_country_code()
        mx = int(self.s.get("geo_max_nodes") or 12)
        tun = self._geo_mode_value("manual") == "tun"
        tif = str(self.s.get("geo_tun_interface") or "KizilTun")
        self._geo_busy = True
        self._geo_ws_before = self._geo_snapshot_wiresock()
        self._simple_geo_paint()
        self.geo_status_label.setText("Подбираю узел страны %s..." % country)
        def task(log):
            res = self.geo_proc.probe_country(country, log=log, max_nodes=mx, tun=tun, tun_interface=tif, settings=dict(self.s))
            return res
        self._run_bg("geo_start", task)

    def _geo_check(self):
        port = int(getattr(self.geo_proc, "socks_port", 2080) or 2080)
        def task(log):
            if not self.geo_proc.is_running():
                log("Гео-выход: sing-box не запущен")
                return {"running": False}
            tr = geoproxy.trace_via_proxy(port)
            log("Гео-выход: trace loc=%s ip=%s colo=%s" % (tr.get("loc") or "-", tr.get("ip") or "-", tr.get("colo") or "-"))
            return {"running": True, "loc": tr.get("loc") or "", "ip": tr.get("ip") or "", "colo": tr.get("colo") or ""}
        self._run_bg("geo_check", task)

    def _geo_snapshot_wiresock(self):
        try:
            if wiresock.is_connected():
                prof = wiresock._active_profile_name() or str(self.s.get("warp_profile_name") or "")
                return {"connected": True, "profile": prof}
        except Exception:
            pass
        return {"connected": False, "profile": str(self.s.get("warp_profile_name") or "")}

    def _geo_restore_wiresock(self, snap, log):
        try:
            if not snap or not snap.get("connected"):
                return
            prof = str(snap.get("profile") or "").strip()
            if not prof:
                return
            if wiresock.is_connected() and (wiresock._active_profile_name() or "") == prof:
                log("Гео-выход: WireSock уже подключён (%s) после остановки TUN" % prof)
                return
            log("Гео-выход: возвращаю WireSock туннель %s после остановки TUN" % prof)
            wiresock.guard(log=log)
            wiresock.connect(prof, log_level="error")
            time.sleep(2)
            log("Гео-выход: статус WireSock после восстановления: %s" % wiresock.status_text().replace(chr(13), "").replace(chr(10), " | ")[:300])
        except Exception as exc:
            log("Гео-выход: восстановить WireSock не удалось: %s" % str(exc)[:300])

    def _geo_stop(self):
        snap = dict(getattr(self, "_geo_ws_before", {}) or {})
        def task(log):
            self.geo_proc.stop(log=log)
            self._geo_restore_wiresock(snap, log)
            return {"stopped": True}
        self._run_bg("geo_stop", task)

    def _build_diag(self, tabs):
        f, lay = _scroll_page("Диагностика", tabs)
        lay.addWidget(_row([_btn("Запустить диагностику", lambda: self._diag_run(False)), _btn("Диагностика + исправления", lambda: self._diag_run(True)), _btn("Очистить кэш Discord", self._diag_clear_discord), _btn("Открыть папку логов", lambda: open_path(paths.logs_dir()))]))
        self.diagtxt = QPlainTextEdit()
        self.diagtxt.setReadOnly(True)
        lay.addWidget(self.diagtxt, 1)
        note = QLabel("Исправления: TCP timestamps, удаление зависшего WinDivert и конфликтующих служб обхода.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)

    def _diag_run(self, fix):
        def task(log):
            res = diag.run_diagnostics(fix=fix)
            report = diag.format_report(res)
            self.signals.diag.emit(report)
            return report
        self._run_bg("diag_fix" if fix else "diag", task)

    def _diag_clear_discord(self):
        def task(log):
            for m in diag.clear_discord_cache():
                log(m)
            return True
        self._run_bg("discord_cache", task)

    def _set_diag_text(self, text):
        try:
            self.diagtxt.setPlainText(text)
        except Exception:
            pass

    # ---------- маршрутизация результатов ----------
    def _sync_from_settings(self):
        try:
            self.gc_engine_combo.setCurrentText(self.s.get("gc_engine") or "zapret2")
        except Exception:
            pass

    @Slot(str, object)
    def _on_result_dispatch(self, name, val):
        self._on_result(name, val)

    @Slot(str, str)
    def _on_update_available(self, latest, url):
        latest = str(latest or "").strip()
        url = str(url or appupdate.RELEASES_URL).strip()
        if not latest:
            return
        if getattr(self, "_update_dialog_shown", False):
            return
        self._update_dialog_shown = True
        try:
            self.s["app_update_last_seen"] = latest
        except Exception:
            pass
        try:
            repo_url = appupdate.REPO_URL
            box = QMessageBox(self)
            box.setWindowTitle("Доступно обновление KizilBypass")
            box.setIcon(QMessageBox.Information)
            box.setText("Доступна новая версия KizilBypass %s. Установлена v%s." % (latest, __version__))
            box.setInformativeText("Скачайте новый KizilBypass.exe на странице релиза GitHub и замените старый файл. Текущее соединение и настройки WireSock/Zapret при этом не должны пострадать, но приложение перед заменой лучше закрыть.")
            btn_open = box.addButton("Открыть релиз", QMessageBox.AcceptRole)
            btn_skip = box.addButton("Пропустить эту версию", QMessageBox.RejectRole)
            box.addButton("Позже", QMessageBox.RejectRole)
            box.setDefaultButton(btn_open)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_open:
                try:
                    QDesktopServices.openUrl(QUrl(url))
                except Exception as exc:
                    self._append_log("Не удалось открыть релиз автоматически: %s. Ссылка: %s" % (exc, url))
            elif clicked is btn_skip:
                try:
                    self.s["app_update_skip_version"] = latest
                    settings_mod.save(self.s)
                    self._append_log("Проверка обновлений: версия %s пропущена пользователем." % latest)
                    return
                except Exception:
                    pass
            try:
                settings_mod.save(self.s)
            except Exception:
                pass
            self._append_log("Проверка обновлений: доступна %s, релиз: %s (репозиторий: %s)" % (latest, url, repo_url))
        except Exception as exc:
            try:
                self._append_log("Проверка обновлений: не удалось показать диалог: %s" % str(exc)[:300])
            except Exception:
                pass
        finally:
            self._update_dialog_shown = False

    @Slot(str, str, str, str)
    def _on_dotnet_missing(self, name, message, url, required):
        if getattr(self, "_dotnet_dialog_shown", False):
            self._append_log("WireSock [.NET]: %s" % message)
            return
        self._dotnet_dialog_shown = True
        self._append_log("WireSock [.NET]: %s" % message)
        try:
            box = QMessageBox(self)
            box.setWindowTitle("Нужен .NET Runtime")
            box.setIcon(QMessageBox.Warning)
            box.setText(message)
            box.setInformativeText("WireSock CLI из сборки KizilBypass запускается только с нужной версией .NET Desktop Runtime. Скачайте установщик с сайта Microsoft, установите его (можно без перезагрузки), затем повторите действие в KizilBypass.")
            btn_open = box.addButton("Скачать .NET", QMessageBox.AcceptRole)
            box.addButton("Понятно", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is btn_open and url:
                QDesktopServices.openUrl(QUrl(url))
        except Exception as exc:
            try:
                self._append_log("Открыть страницу .NET не удалось: %s. Ссылка: %s" % (exc, url))
            except Exception:
                pass
        finally:
            self._dotnet_dialog_shown = False

    @Slot(str, str)
    def _on_failed_dispatch(self, name, tb):
        self._append_log("ОШИБКА [%s]:\n%s" % (name, tb))
        self._on_error(name, tb)

    def _on_result(self, name, val):
        if name in ("zapret_start", "zapret_install", "zapret_remove"):
            self._refresh_status()
        elif name in ("ipset_cycle", "ipset_update"):
            try:
                self.ipset_label.setText("IPSet фильтр: " + str(val))
            except Exception:
                pass
        elif name in ("ws_list", "ws_import", "ws_delete"):
            try:
                profs = val if isinstance(val, list) else []
                cur = self.ws_profile_combo.currentText().strip()
                self.ws_profile_combo.clear()
                self.ws_profile_combo.addItems(profs)
                if cur in profs:
                    self.ws_profile_combo.setCurrentText(cur)
                elif profs:
                    self.ws_profile_combo.setCurrentIndex(0)
            except Exception:
                pass
        elif name == "ws_connect":
            try:
                if val:
                    self.ws_profile_combo.setCurrentText(str(val))
            except Exception:
                pass
        elif name == "warp_generate":
            try:
                fpath = val.get("file") if isinstance(val, dict) else ""
                if fpath:
                    self.warp_file_edit.setText(fpath)
                    self.s["warp_last_file"] = fpath
                    self.s["warp_profile_name"] = Path(fpath).stem
                    settings_mod.save(self.s)
                    self.ws_profile_combo.setCurrentText(Path(fpath).stem)
                self._append_log("WARP готов: профиль ещё не импортирован. Кнопки работы с профилем импортируют его автоматически, либо нажмите «Импортировать в WireSock».")
            except Exception:
                pass
        elif name == "goodcheck":
            try:
                self.btn_gc_run.setEnabled(True)
                self.btn_gc_stop.setEnabled(False)
                self.gc_status_label.setText("Проверка завершена")
                self._gc_best = (val.get("best") or []) if isinstance(val, dict) else []
                if val.get("log_path"):
                    self._append_log("GoodCheck лог: " + str(val["log_path"]))
            except Exception:
                pass
        elif name in ("fake_discord", "fake_game"):
            self._fake_refresh()
        elif name in ("ws_install", "ws_uninstall", "ws_check", "ws_external"):
            self._ws_emb_refresh()
        elif name in ("ws_dpi_read", "ws_mask_read"):
            try:
                if isinstance(val, dict):
                    self._ws_dpi_fill(val)
                    for kk, combo in (("Id", self.mask_id_combo), ("Ip", self.mask_ip_combo), ("Ib", self.mask_ib_combo)):
                        if val.get(kk):
                            combo.setCurrentText(str(val[kk]))
            except Exception:
                pass
        elif name == "ws_svc_read":
            try:
                if isinstance(val, dict):
                    m = {"VirtualAdapterMode": "ws_virtual_adapter", "BypassLanTraffic": "ws_bypass_lan", "EnableKillSwitch": "ws_killswitch", "KillSwitchPreserveLock": "ws_killswitch_preserve", "EnableSplitTunnelingGlobally": "ws_split_global", "OverrideSplitTunnelingSettings": "ws_split_override", "OverrideJunkPacketsSettings": "ws_junk_override", "EnableJunkPackets": "ws_enable_junk", "TCPSocketTermination": "ws_tcp_termination", "Reconnect": "ws_reconnect", "AutoConnect": "ws_autoconnect", "GracefulShutdownVPN": "ws_graceful_shutdown"}
                    for sk, lk in m.items():
                        if lk in self.ws_svc_vars and sk in val:
                            self._svc_var_set(lk, str(val[sk]).strip().lower() == "true")
                    for lk in ("ws_jc", "ws_jd", "ws_jmin", "ws_jmax", "ws_junk_id", "ws_junk_ib", "ws_junk_ip", "ws_allowed_ips", "ws_disallowed_ips", "ws_allowed_apps", "ws_disallowed_apps", "ws_endpoint_address", "ws_connection_timeout"):
                        mp = {"jc": "Jc", "jd": "Jd", "jmin": "Jmin", "jmax": "Jmax", "junk_id": "Id", "junk_ip": "Ip", "junk_ib": "Ib", "allowed_ips": "AllowedIPs", "disallowed_ips": "DisallowedIPs", "allowed_apps": "AllowedApps", "disallowed_apps": "DisallowedApps", "endpoint_address": "EndpointAddress", "connection_timeout": "ConnectionTimeout"}
                        key = mp.get(lk[3:], lk)
                        if lk in self.ws_svc_vars and key in val:
                            self._svc_var_set(lk, str(val[key]))
                    for kk, combo in (("Id", self.mask_id_combo), ("Ip", self.mask_ip_combo), ("Ib", self.mask_ib_combo)):
                        if val.get(kk):
                            combo.setCurrentText(str(val[kk]))
            except Exception:
                pass
        elif name == "ws_probe":
            try:
                self.btn_probe_stop.setEnabled(False)
                self.ws_probe_status_label.setText("Прощупывание DPI завершено")
            except Exception:
                pass
        elif name == "tray_stop_exit":
            try:
                summ = (val or {}).get("summary") if isinstance(val, dict) else ""
                if summ:
                    self._log("Остановить и выйти: %s" % summ)
            except Exception:
                pass
            self._finish_stop_and_exit()
        elif name == "combined_probe":
            try:
                self.btn_combined_probe_stop.setEnabled(False)
                self.combined_probe_status_label.setText("Совместное прощупывание завершено")
            except Exception:
                pass
            self._refresh_status()
        elif name in ("simple_start", "simple_stop"):
            try:
                self.simple_busy = False
                self._simple_busy_since = 0.0
                _prof = (val or {}).get("prof") or ""
                if _prof:
                    try:
                        self.s["warp_profile_name"] = _prof
                    except Exception:
                        pass
                    try:
                        self.ws_profile_combo.setCurrentText(_prof)
                    except Exception:
                        pass
                    try:
                        settings_mod.save(self.s)
                    except Exception:
                        pass
                res = (val or {}).get("result") or {}
                if name == "simple_start" and ("error" in str(res.get("ws", "")) or "error" in str(res.get("zapret", ""))):
                    self.simple_state = "error"
                    self._simple_set_status("Не удалось включить обход полностью — см. лог")
                elif name == "simple_stop":
                    self.simple_state = "off"
                    self._simple_set_status("Обход выключен")
                else:
                    self.simple_state = "on"
                    _z = (val or {}).get("zapret")
                    _k = (val or {}).get("ws_key")
                    _kind = (val or {}).get("kind") or ""
                    if _z is not None:
                        self._simple_save_choice(_z, _k if _k is not None else "", _kind)
                    self._simple_set_status(self._simple_on_text(_z or "", _k or "", _kind or ""))
                self._simple_paint()
            except Exception:
                pass
            self._refresh_status()
        elif name == "simple_probe":
            try:
                _prof = (val or {}).get("prof") or ""
                if _prof:
                    try:
                        self.s["warp_profile_name"] = _prof
                        self.ws_profile_combo.setCurrentText(_prof)
                        settings_mod.save(self.s)
                    except Exception:
                        pass
                self.simple_busy = False
                self._simple_probe_running = False
                self._simple_probe_live_clear()
                self._simple_busy_since = 0.0
                try:
                    self.btn_simple_probe.setText("Проверить способы")
                except Exception:
                    pass
                try:
                    self.btn_simple_probe_stop.setEnabled(False)
                except Exception:
                    pass
                if isinstance(val, dict) and val.get("best_label"):
                    # Применяем лучший способ в фоне (как в Tk-версии: apply внутри task).
                    self._run_bg("simple_apply", lambda log: (self._simple_probe_apply(val, log), None)[1])
                    self.simple_state = "on"
                    self._simple_set_status(self._simple_best_text())
                    _res = val.get("results") or {}
                    _tot = len(_res)
                    if _tot:
                        self._simple_progress_set(_tot, _tot)
                else:
                    self.simple_state = "off"
                    _res_all = (val or {}).get("results") or {} if isinstance(val, dict) else {}
                    _skipped_n = sum(1 for _r in _res_all.values() if isinstance(_r, dict) and _r.get("score") is None)
                    if _skipped_n and len(_res_all) and _skipped_n >= len(_res_all):
                        _why = "пропущено из-за белого списка/зависшего WireSock"
                        self._simple_set_status("Проверка не выполнена: %d способов %s — см. лог" % (_skipped_n, _why))
                        self._log("Самостоятельный режим: все кандидаты помечены непроверенными (%s). Сеть может быть в режиме белого списка или WireSock завис в «устанавливается соединение»." % _why)
                    elif _skipped_n:
                        self._simple_set_status("Проверка не дала результата: проверено частично, непроверено %d — см. лог" % _skipped_n)
                    else:
                        self._simple_set_status("Проверка не дала результата — см. лог")
                self._simple_paint()
            except Exception:
                pass
            self._refresh_status()
        elif name in ("combined_status", "mode_start", "mode_stop", "combined_start", "combined_stop", "combined_check"):
            try:
                self.combined_status_label.setText(self._format_combined(val))
            except Exception:
                pass
            if name != "combined_status":
                self._refresh_status()
        elif name in ("geo_start", "geo_check", "geo_stop"):
            self._geo_busy = False
            try:
                res = val if isinstance(val, dict) else {}
                if name == "geo_stop":
                    self.geo_status_label.setText("Гео-выход выключен")
                    self._simple_geo_paint()
                elif name == "geo_start" and not self.geo_proc.is_running():
                    tail = ""
                    try:
                        tail = self.geo_proc.read_log_tail()
                    except Exception:
                        tail = ""
                    msg = "Регион не поднялся: sing-box завершился. См. лог приложения момент TUN и файл geoexit/sing-box.log в папке данных."
                    if tail:
                        msg += " Хвост: " + tail.replace(chr(10), " | ")[:900]
                    self.geo_status_label.setText(msg)
                    self._simple_set_status(msg)
                    self._simple_geo_paint()
                elif name == "geo_check" and not res.get("running"):
                    self.geo_status_label.setText("Гео-выход не запущен")
                elif res.get("loc"):
                    self.s["geo_last_loc"] = res.get("loc") or ""
                    self.s["geo_last_tag"] = res.get("tag") or ""
                    try:
                        settings_mod.save(self.s)
                    except Exception:
                        pass
                    _mode = str(res.get("mode") or "socks").lower()
                    if _mode == "tun":
                        self.geo_status_label.setText("TUN включён: вся система через страну %s, выход %s. Выключить можно кнопкой Отключить гео-выход." % (res.get("loc") or "?", res.get("ip") or "?"))
                        self._simple_set_status("TUN включён: вся система выходит через %s. Если сеть пропала, выключите регион кнопкой рядом с питанием." % (res.get("loc") or self._simple_geo_code()))
                    else:
                        self.geo_status_label.setText("Регион %s включён: выход %s, прокси SOCKS %s, HTTP %s" % (res.get("loc") or "?", res.get("ip") or "?", res.get("socks") or "127.0.0.1:2080", res.get("http") or "127.0.0.1:2081"))
                        self._simple_set_status("Регион %s включён: прокси SOCKS5 127.0.0.1:2080, HTTP 127.0.0.1:2081. Задайте прокси в браузере или программе." % (res.get("loc") or self._simple_geo_code()))
                    self._simple_geo_paint()
                else:
                    self.geo_status_label.setText("Гео-выход: см. лог")
            except Exception:
                pass
        elif name == "header_status":
            try:
                if isinstance(val, dict):
                    self._last_header_status = dict(val)
                    self.status_label.setText(self._format_dpi_status(val))
                    try:
                        self.combined_status_label.setText(self._format_combined(val))
                    except Exception:
                        pass
                    self._header_ws_connected = bool(val.get("ws_connected"))
                    self._header_z_running = bool(val.get("z_manual") or val.get("z_proc") or (val.get("z_installed") and val.get("z_state") == "RUNNING"))
                    self._simple_sync_passive()
                    self._simple_probe_refresh()
                    self._update_tray_icon()
            except Exception:
                pass

    def _on_error(self, name, tb):
        if name == "goodcheck":
            try:
                self.btn_gc_run.setEnabled(True)
                self.btn_gc_stop.setEnabled(False)
                self.gc_status_label.setText("Проверка завершена")
            except Exception:
                pass
        if name.startswith("diag"):
            try:
                self._set_diag_text("Ошибка диагностики:\n" + tb)
            except Exception:
                pass
        if name.startswith("geo_"):
            self._geo_busy = False
            try:
                tail = ""
                try:
                    tail = self.geo_proc.read_log_tail()
                except Exception:
                    tail = ""
                err_msg = "Ошибка гео-выхода: " + (tail.replace(chr(10), " | ")[:1200] if tail else "см. лог приложения и geoexit/sing-box.log")
                self.geo_status_label.setText(err_msg)
                self._simple_set_status(err_msg)
                self._simple_set_status("Ошибка региона - см. лог")
                self._simple_geo_paint()
            except Exception:
                pass
        if name.startswith("ws_"):
            try:
                self._ws_emb_refresh()
            except Exception:
                pass
        if name in ("simple_start", "simple_stop", "simple_probe"):
            try:
                self.simple_busy = False
                self._simple_probe_running = False
                self._simple_probe_live_clear()
                self._simple_busy_since = 0.0
                self.simple_state = "error"
                self._simple_set_status("Ошибка — см. лог")
                self._simple_progress_reset()
                try:
                    self.btn_simple_probe.setText("Проверить способы")
                except Exception:
                    pass
                self._simple_paint()
                self.btn_simple_probe_stop.setEnabled(False)
            except Exception:
                pass
        if name == "tray_stop_exit":
            try:
                self._append_log("Остановить и выйти: задача завершилась с ошибкой, закрываю приложение: %s" % tb[:500])
            except Exception:
                pass
            self._finish_stop_and_exit()
        if name == "combined_probe":
            try:
                self.btn_combined_probe_stop.setEnabled(False)
                self.combined_probe_status_label.setText("Ошибка совместного прощупывания")
            except Exception:
                pass
        if name == "ws_probe":
            try:
                self.btn_probe_stop.setEnabled(False)
                self.ws_probe_status_label.setText("Прощупывание DPI завершено")
            except Exception:
                pass


def _single_instance_name():
    try:
        from .singleinstance import _server_name
        return _server_name()
    except Exception:
        return "KizilBypass-SingleInstance"


def _notify_existing_instance(name):
    try:
        sock = QLocalSocket()
        sock.connectToServer(name)
        if not sock.waitForConnected(2500):
            return False
        try:
            sock.write(b"SHOW")
            sock.flush()
            sock.waitForBytesWritten(1000)
        except Exception:
            pass
        try:
            sock.disconnectFromServer()
        except Exception:
            pass
        return True
    except Exception:
        return False


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    try:
        app.setQuitOnLastWindowClosed(False)
    except Exception:
        pass
    _si_name = _single_instance_name()
    if _notify_existing_instance(_si_name):
        return 0
    w = KizilApp()
    # Qt local server: второй запуск попросит показать это окно.
    try:
        _old = QLocalServer()
        try:
            _old.removeServer(_si_name)
        except Exception:
            pass
        _server = QLocalServer(w)
        _server.listen(_si_name)
        def _on_new_connection():
            try:
                _conn = _server.nextPendingConnection()
            except Exception:
                return
            try:
                if _conn is not None:
                    try:
                        _conn.waitForReadyRead(500)
                        _conn.readAll()
                    except Exception:
                        pass
                    try:
                        _conn.disconnectFromServer()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                w._show_main_window()
            except Exception:
                pass
        _server.newConnection.connect(_on_new_connection)
        w._single_instance_server = _server
    except Exception:
        pass
    w.show()
    return app.exec()
