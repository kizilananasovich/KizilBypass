# -*- coding: utf-8 -*-
"""GUI KizilBypass: Zapret (Flowseal) + GoodCheck + WireSock/WARP + Diagnostics."""
import ctypes
import queue
import re
import sys
import threading
import traceback
import webbrowser
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __app_name__, __version__, diag, goodcheck, paths, settings as settings_mod
from . import appupdate, bootstrap, combined, singleinstance, warp, wiresock, zapret_mgr
from .util import is_admin, open_path, physical_default_ipv4, process_running, relaunch_admin


class App:
    def __init__(self, root):
        self.root = root
        self.s = settings_mod.load()
        self.q = queue.Queue()
        self.proc = zapret_mgr.ZapretProcess()
        self.gc_runner = None
        self.gc_thread = None
        self.ws_probe_stop = threading.Event()
        self.combined_probe_stop = threading.Event()
        self.simple_stop = threading.Event()
        self.simple_busy = False
        self._simple_probe_running = False
        self.simple_state = "off"
        self._simple_busy_since = 0.0
        self._header_ws_connected = False
        self._header_z_running = False
        self._build()
        self._sync_from_settings()
        self._refresh_status()
        self._refresh_combined_status()
        self.root.after(5000, self._header_tick)
        self.root.after(150, self._poll)
        self.root.after(600, self._startup_tasks)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._single_server = None
        try:
            def _show_from_server():
                try:
                    self.q.put(("show_main", None))
                except Exception:
                    pass
            srv = singleinstance.TcpShowServer(_show_from_server)
            if srv.start():
                self._single_server = srv
        except Exception:
            self._single_server = None

    # ---------- helpers ----------
    def _log(self, msg):
        self.q.put(("log", str(msg)))

    def _run_bg(self, name, fn):
        def worker():
            try:
                val = fn(self._log)
                self.q.put(("result", name, val))
            except Exception:
                self.q.put(("error", name, traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._append_log(item[1])
                    try:
                        if getattr(self, "_simple_probe_running", False):
                            self._simple_probe_live_set(item[1])
                    except Exception:
                        pass
                elif kind == "diag":
                    self._set_diag_text(item[1])
                    self._append_log("Диагностика завершена")
                elif kind == "simple_progress":
                    try:
                        self._simple_set_status("Проверяю способы: %s (%s/%s)" % (item[3], item[1] + 1, item[2]))
                        self._simple_progress_set(item[1], item[2], item[3])
                    except Exception:
                        pass
                elif kind == "show_main":
                    try:
                        self.root.deiconify()
                        self.root.lift()
                        self.root.focus_force()
                    except Exception:
                        pass
                elif kind == "result":
                    self._on_result(item[1], item[2])
                elif kind == "error":
                    self._append_log("ОШИБКА [%s]:\n%s" % (item[1], item[2]))
                    self._on_error(item[1], item[2])
        except queue.Empty:
            pass
        self.root.after(150, self._poll)

    def _append_log(self, msg):
        self.logtxt.configure(state="normal")
        self.logtxt.insert("end", msg + chr(10))
        self.logtxt.see("end")
        self.logtxt.configure(state="disabled")

    def _save_settings(self):
        try:
            self.s["strategy"] = self.strategy_var.get()
            self.s["game_filter_mode"] = self.game_mode_var.get()
            self.s["game_tcp_range"] = self.game_tcp_var.get().strip() or "1024-65535"
            self.s["game_udp_range"] = self.game_udp_var.get().strip() or "1024-65535"
            self.s["youtube_ws_mode"] = self.yt_ws_var.get()
            self.s["check_updates"] = bool(self.check_upd_var.get())
            settings_mod.save(self.s)
        except Exception:
            pass

    # ---------- Самостоятельный (простой) режим ----------
    def _simple_resolved_for(self, zapret, ws_key):
        return {"zapret": zapret, "ws_dpi": dict(warp.DPI_PRESETS.get(ws_key or "off", {})), "ws_key": ws_key or "off"}

    def _simple_readout(self):
        """(zapret, ws_key, kind) сохранённого выбора простого режима.

        Источник правды — настройки (simple_last_*), а не память процесса:
        после «Проверить способы» лучший способ пишется туда в
        _simple_probe_apply, и повторное ВКЛ читает его оттуда же.
        Если сохранённого нет — фолбэк на текущие ручные настройки
        (стратегия вкладки Zapret + ws_dpi_preset), чтобы ВКЛ никогда
        не было пустым (zapret="", ws_key="off" без DPI).
        """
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
        """Сохраняет выбранный способ в настройки (главный поток)."""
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

    def _simple_set_status(self, text):
        try:
            self.simple_status_var.set(text)
        except Exception:
            pass

    def _simple_paint(self):
        """Перерисовка тумблера по simple_state: off/busy/on/error."""
        try:
            state = getattr(self, "simple_state", "off")
            if state == "on":
                knob = (128, 10, 184, 78)
                fill = "#22D3EE"
                label, btn_text = "ВКЛ", "ВЫКЛ"
            elif state == "busy":
                knob = (68, 10, 124, 78)
                fill = "#FFC857"
                label, btn_text = "…", "…"
            elif state == "error":
                knob = (12, 10, 68, 78)
                fill = "#F87171"
                label, btn_text = "ОШИБКА", "ВКЛ"
            else:
                knob = (12, 10, 68, 78)
                fill = "#7DD3FC"
                label, btn_text = "ВЫКЛ", "ВКЛ"
            try:
                if hasattr(self, "_knob"):
                    self._track.coords(self._knob, *knob)
                    self._track.itemconfigure(self._knob, fill=fill)
            except Exception:
                pass
            try:
                self.simple_label_var.set(label)
            except Exception:
                pass
            try:
                self.simple_power_btn.configure(text=btn_text, state="disabled" if state == "busy" else "normal")
            except Exception:
                pass
            # Кнопка «Проверить способы»: доступна ТОЛЬКО когда VPN точно
            # выключен И ничего не выполняется (off/error, не busy, нет
            # фактического подключения WireSock/zapret, поднятого вручную).
            # Единая точка блокировки здесь (_simple_paint вызывается после
            # КАЖДОГО перехода состояния), а не разбросанные try-configure.
            self._simple_probe_refresh()
        except Exception:
            pass

    def _simple_probe_refresh(self):
        """Доступность «Проверить способы» по фактическому состоянию.

        Вызывается из _simple_paint (каждый переход on/off/busy/error) и
        из шапки статуса (header_status приходит каждые 5 с и после ручных
        операций) — поэтому кнопка не остаётся включённой после probe,
        ошибки или ручного запуска VPN на вкладках.
        """
        try:
            if not hasattr(self, "btn_simple_probe"):
                return
            state = getattr(self, "simple_state", "off")
            busy = bool(getattr(self, "simple_busy", False)) or state == "busy"
            vpn_on = state == "on" or bool(getattr(self, "_header_ws_connected", False)) or bool(getattr(self, "_header_z_running", False))
            enabled = (not busy) and (not vpn_on) and state in ("off", "error")
            self.btn_simple_probe.configure(state="normal" if enabled else "disabled")
        except Exception:
            pass

    def _toggle_power(self):
        if getattr(self, "simple_busy", False):
            return
        if getattr(self, "simple_state", "off") == "on":
            self._simple_stop()
        else:
            self._simple_start()

    def _simple_bootstrap_in_task(self, log):
        """Самоподготовка на пустом ПК внутри фоновой задачи. Возвращает профиль.

        Внимание: вызывается только из task() — Tk-переменных здесь нет,
        профиль/настройки берутся из self.s (мутация self.s из потока —
        как в остальных task()). Приведение UI (комбобокс) — уже на главном
        потоке по результату (см. _on_result simple_*).
        """
        bootstrap.ensure_wiresock_services(log=log)
        prof = bootstrap.ensure_profile(self.s, log=log, ensure_imported=self._ensure_profile_imported)
        if prof and prof != (self.s.get("warp_profile_name") or ""):
            self.s["warp_profile_name"] = prof
        return prof

    def _simple_start(self):
        if self.simple_busy:
            return
        ui = self._capture_ui_state()
        zapret, ws_key, kind = self._simple_readout()
        # Профиль НЕ требуем заранее: bootstrap в фоне найдёт/создаст его
        # (пустой ПК). ui-профиль — лишь запасной, если уже выбран вручную.
        ui_prof = (ui.get("ws_profile") or "").strip()
        if ui_prof:
            self.s["warp_profile_name"] = ui_prof
        resolved = self._simple_resolved_for(zapret, ws_key)
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_arm_watchdog()
        self._simple_paint()
        self._simple_set_status("Готовлю WireSock и включаю обход: %s…" % combined.describe_resolved(resolved))
        def task(log):
            prof = self._simple_bootstrap_in_task(log)
            log("Самостоятельный режим: профиль для запуска: %s" % prof)
            m_start, m_stop, m_run = self._combined_callbacks()
            if kind == "zapret":
                # Zapret-only способ: WireSock не подключаем вообще.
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

    def _simple_probe_live_set(self, text):
        try:
            if not hasattr(self, "simple_probe_live_var"):
                return
            s = " ".join(str(text or "").replace(chr(13), " ").replace(chr(10), " ").split())
            if len(s) > 118:
                s = s[:115] + "..."
            self.simple_probe_live_var.set(s)
        except Exception:
            pass

    def _simple_probe_live_clear(self):
        try:
            if hasattr(self, "simple_probe_live_var"):
                self.simple_probe_live_var.set("")
        except Exception:
            pass

    def _simple_progress_set(self, done, total, label=None):
        """Шкала прогресса проверки способов: done из total (0-based done)."""
        try:
            total = int(total or 0)
            done = int(done or 0)
        except Exception:
            return
        try:
            if total > 0:
                shown = max(0, min(done, total))
                self.simple_progress.configure(maximum=total, value=shown)
                pct = int(100.0 * shown / total) if total else 0
                self.simple_progress_label.set("Проверено %d из %d (%d%%)" % (shown, total, pct))
            else:
                self.simple_progress.configure(maximum=100, value=0)
                self.simple_progress_label.set("")
        except Exception:
            pass

    def _simple_progress_reset(self):
        try:
            self.simple_progress.configure(maximum=100, value=0)
        except Exception:
            pass
        try:
            self.simple_progress_label.set("")
        except Exception:
            pass

    def _simple_probe_start(self):
        if self.simple_busy:
            return
        # Программная защита в дополнение к disabled-состоянию кнопки:
        # проверку нельзя запустить, пока VPN включён фактически (тумблер
        # on / шапка видит подключение WireSock или zapret, поднятые вручную)
        # — иначе probe будет рвать рабочее соединение и мерять/применять
        # поверх включённого обхода.
        if getattr(self, "simple_state", "off") == "on" or getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False):
            self._simple_set_status("VPN включён — сначала выключите его (тумблер или вкладки), затем можно проверять способы")
            return
        ui = self._capture_ui_state()
        ui_prof = (ui.get("ws_profile") or "").strip()
        if ui_prof:
            self.s["warp_profile_name"] = ui_prof
        # Профиль НЕ требуем заранее: bootstrap в фоне найдёт/создаст его
        # (пустой ПК), как в _simple_start.
        level = (self.s.get("simple_test_level") or "quick")
        try:
            if hasattr(self, "simple_level_var"):
                level = "full" if "Полн" in self.simple_level_var.get() else "quick"
        except Exception:
            pass
        self.s["simple_test_level"] = level
        if not messagebox.askyesno(__app_name__, "Проверить способы обхода (%s)?\n\nПо очереди будут подняты Zapret/WireSock, замерено число откликов и выбран лучший. Исходный DPI профиля не изменится (probe на клоне), в конце лучший способ будет применён.%s Продолжить?" % ("полные тесты — все стратегии, дольше" if level == "full" else "простые тесты — быстрый набор", "\nЕсли простые ничего не дадут, автоматически запустятся полные." if level == "quick" else "")):
            return
        self._save_settings()
        self.simple_stop.clear()
        self._simple_probe_running = True
        self.simple_busy = True
        self.simple_state = "busy"
        self._simple_arm_watchdog()
        self._simple_paint()
        try:
            self.btn_simple_probe.configure(text="Проверяю…", state="disabled")
        except Exception:
            pass
        try:
            self.btn_simple_probe_stop.configure(state="normal")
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
                self.q.put(("simple_progress", done, total, label))
            results = combined.probe_matrix(log, self.s, prof, cands, checklist_name=checklist, timeout=timeout, manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported, stop_check=lambda: self.simple_stop.is_set(), zapret_mode="manual", on_progress=_prog)
            tried = list(cands)
            best_label, best = combined.best_candidate(results)
            if not best_label and level == "quick" and not self.simple_stop.is_set():
                # Простые ничего не дали — автоматически расширяем обхват:
                # все стратегии (вкл. ALT11 и др.) без повторения уже проверенных.
                log("Самостоятельный режим: простые тесты дали 0 — автоматически запускаю ПОЛНЫЕ тесты (все стратегии)")
                extra = combined.missing_candidates(combined.full_candidates(self.s), tried)
                log("Самостоятельный режим: дополнительно способов: %d" % len(extra))
                if extra:
                    def _prog2(done, total, label):
                        self.q.put(("simple_progress", len(tried) + done, len(tried) + total, label))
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
        # Zapret-only победитель: WireSock не трогаем вообще (ws_key="" —
        # start_combined не применяет DPI и не подключает туннель).
        applied = {"zapret": zapret, "ws_dpi": dict(best.get("ws_dpi") or {}), "ws_key": ws_key, "label": best_label}
        # Сохраняем НАМЕРЕНИЕ и после успешного применения (ниже). Запись
        # здесь — чтобы выбор пережил рестарт приложения даже если
        # применение частично упадёт; повторная запись после старта —
        # уже с подтверждением.
        self._simple_save_choice(zapret, ws_key, kind, best_label=best_label, score=best.get("score"), total=best.get("total"))
        log("Самостоятельный режим: применяю лучший способ: %s (kind=%s)" % (best_label, kind))
        m_start, m_stop, m_run = self._combined_callbacks()
        if kind == "zapret":
            # Только Zapret: остановить туннель и запустить стратегию вручную.
            combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            m_start(zapret)
            log("Самостоятельный режим: Zapret запущен вручную: %s (WireSock отключён)" % zapret)
        else:
            combined.start_combined(log, self.s, applied, ws_profile=prof, ws_opts=(val or {}).get("ui_opts"), zapret_mode="manual", manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)

    def _build_simple(self, parent):
        # Родитель собирает App._build (простой режим) — НЕ scrollable-вкладка.
        col = ttk.Frame(parent)
        col.pack(fill="both", expand=True, padx=18, pady=14)
        try:
            col.columnconfigure(0, weight=1)
        except Exception:
            pass
        self.simple_label_var = tk.StringVar(value="ВЫКЛ")
        self.simple_status_var = tk.StringVar(value=self._simple_best_text())
        ttk.Label(col, textvariable=self.simple_label_var, font=("Segoe UI", 20, "bold")).grid(row=0, column=0, pady=(30, 2))
        ttk.Label(col, text="Самостоятельный режим", font=("Segoe UI", 11)).grid(row=1, column=0, pady=(0, 16))
        wrap = ttk.Frame(col)
        wrap.grid(row=2, column=0, pady=4)
        self._track = tk.Canvas(wrap, width=196, height=88, highlightthickness=0, bg="#0A0F16")
        self._track.pack(side="left")
        self._track.create_oval(4, 4, 84, 84, outlines="", fill="#16283C")
        self._track.create_oval(22, 4, 102, 84, outlines="", fill="#16283C")
        self._track.create_oval(94, 4, 174, 84, outlines="", fill="#16283C")
        self._track.create_rectangle(44, 4, 134, 84, outlines="", fill="#16283C")
        self._knob = self._track.create_oval(12, 10, 68, 66, outlines="", fill="#7DD3FC")
        self.simple_power_btn = ttk.Button(wrap, text="ВКЛ", command=self._toggle_power)
        self._track.bind("<Button-1>", lambda e: self._toggle_power())
        self.simple_power_btn.pack(side="left", padx=(10, 0))
        ttk.Label(col, textvariable=self.simple_status_var, wraplength=520, justify="center").grid(row=3, column=0, pady=(14, 2))
        self.simple_progress = ttk.Progressbar(col, mode="determinate", maximum=100, value=0)
        self.simple_progress.grid(row=4, column=0, sticky="ew", padx=40, pady=(2, 0))
        self.simple_progress_label = tk.StringVar(value="")
        ttk.Label(col, textvariable=self.simple_progress_label).grid(row=5, column=0, pady=(1, 2))
        self.simple_probe_live_var = tk.StringVar(value="")
        ttk.Label(col, textvariable=self.simple_probe_live_var).grid(row=6, column=0, pady=(0, 2))
        lvl = ttk.Frame(col)
        lvl.grid(row=7, column=0, pady=(2, 0))
        ttk.Label(lvl, text="Тесты:").pack(side="left", padx=(0, 3))
        self.simple_level_var = tk.StringVar(value="Полные тесты" if (self.s.get("simple_test_level") or "quick") == "full" else "Простые тесты")
        ttk.Combobox(lvl, textvariable=self.simple_level_var, values=["Простые тесты", "Полные тесты"], width=16, state="readonly").pack(side="left")
        self.btn_simple_probe = ttk.Button(col, text="Проверить способы", command=self._simple_probe_start)
        self.btn_simple_probe.grid(row=8, column=0, pady=4)
        self.btn_simple_probe_stop = ttk.Button(col, text="Стоп проверки", command=lambda: self.simple_stop.set(), state="disabled")
        self.btn_simple_probe_stop.grid(row=9, column=0, pady=2)
        ttk.Label(col, text="Тумблер включает лучший найденный способ обхода (или текущий, если проверка ещё не запускалась). Простые тесты — быстрый набор; если они ничего не дали, автоматически запустятся полные (все стратегии Zapret). Детали — кнопка «Ручной режим» сверху.", wraplength=600, justify="center").grid(row=10, column=0, pady=(14, 0))

    def _build_modebar(self, parent):
        bar = ttk.Frame(parent, padding=(10, 6))
        bar.pack(fill="x")
        self.mode_var = tk.StringVar(value=("Ручной режим" if (self.s.get("ui_mode") or "simple") == "manual" else "Самостоятельный режим"))
        self.btn_mode_simple = ttk.Button(bar, text="Самостоятельный режим", command=self._show_simple)
        self.btn_mode_simple.pack(side="left", padx=3)
        self.btn_mode_manual = ttk.Button(bar, text="Ручной режим", command=self._show_manual)
        self.btn_mode_manual.pack(side="left", padx=3)
        self.modebar_label = ttk.Label(bar, textvariable=self.mode_var)
        self.modebar_label.pack(side="left", padx=(10, 0))

    def _refresh_modebar(self):
        try:
            manual = (self.s.get("ui_mode") or "simple") == "manual"
            self.mode_var.set("Ручной режим" if manual else "Самостоятельный режим")
            self.btn_mode_simple.configure(state="disabled" if not manual else "normal")
            self.btn_mode_manual.configure(state="normal" if not manual else "disabled")
        except Exception:
            pass

    def _show_simple(self):
        self.s["ui_mode"] = "simple"
        settings_mod.save(self.s)
        try:
            self.simple_frame.pack_forget()
        except Exception:
            pass
        try:
            self.manual_frame.pack_forget()
        except Exception:
            pass
        try:
            self.simple_frame.pack(fill="both", expand=True)
        except Exception:
            pass
        try:
            self.root.geometry("860x620")
        except Exception:
            pass
        self._refresh_modebar()
        self._simple_paint()

    def _show_manual(self):
        self.s["ui_mode"] = "manual"
        settings_mod.save(self.s)
        try:
            self.simple_frame.pack_forget()
        except Exception:
            pass
        try:
            self.manual_frame.pack_forget()
        except Exception:
            pass
        try:
            self.manual_frame.pack(fill="both", expand=True)
        except Exception:
            pass
        try:
            self.root.geometry("1020x760")
        except Exception:
            pass
        self._refresh_modebar()

    def _scrollable_tab(self, title):
        outer = ttk.Frame(self.nb)
        self.nb.add(outer, text=title)
        canvas = tk.Canvas(outer, bg="#0A0F16", highlightthickness=0)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        inner = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        def _fit(_=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfig(win, width=canvas.winfo_width())
        inner.bind("<Configure>", _fit)
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win, width=e.width))
        return inner

    def _wheel_canvas(self, widget):
        """Canvas вкладки под курсором (по дереву от widget), иначе выбранной вкладки."""
        w = widget
        while w is not None:
            try:
                if w.winfo_class() == "Canvas":
                    return w
            except Exception:
                pass
            try:
                w = w.master
            except Exception:
                w = None
        try:
            frame = self.nb.nametowidget(self.nb.select())
            for c in frame.winfo_children():
                if c.winfo_class() == "Canvas":
                    return c
        except Exception:
            pass
        return None

    def _on_mousewheel(self, e):
        # Один глобальный обработчик на всё окно. Раньше bind_all звали из
        # _scrollable_tab на каждую вкладку, и каждый вызов перезаписывал
        # предыдущий: в итоге крутился только canvas последней вкладки
        # (Диагностика), а видимые вкладки не прокручивались.
        canvas = self._wheel_canvas(e.widget)
        if canvas is None:
            return
        try:
            delta = int(e.delta)
        except Exception:
            delta = 0
        if delta == 0:
            return
        # Windows: delta кратен 120 за щелчок; шаг — 3 строки на щелчок.
        notches = max(1, abs(delta) // 120) if abs(delta) >= 120 else 1
        steps = 3 * notches * (-1 if delta > 0 else 1)
        try:
            canvas.yview_scroll(steps, "units")
        except Exception:
            pass

    # ---------- layout ----------
    def _build(self):
        self.root.title("%s v%s" % (__app_name__, __version__))
        try:
            _icon_png = paths.assets_dir() / "pineapple.png"
            if _icon_png.exists():
                self._icon_img = tk.PhotoImage(file=str(_icon_png))
                self.root.iconphoto(True, self._icon_img)
        except Exception:
            pass
        self._initial_manual = (self.s.get("ui_mode") or "simple") == "manual"
        self.root.geometry("1020x760" if self._initial_manual else "860x620")
        self.root.configure(bg="#0A0F16")
        self.root.minsize(860, 620)
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        # liquid glass: спокойное глубокое стекло, приглушённые циановые кромки, воздух в панелях
        st.configure(".", background="#0A0F16", foreground="#E8F1F8", fieldbackground="#101B29", font=("Segoe UI", 9))
        st.configure("TFrame", background="#0A0F16")
        st.configure("TLabelframe", background="#0A0F16", foreground="#7DD3FC", bordercolor="#26415E", lightcolor="#3E6D99", darkcolor="#0F1D2E", padding=(10, 7))
        st.configure("TLabelframe.Label", background="#0A0F16", foreground="#7DD3FC", font=("Segoe UI", 8, "bold"))
        st.configure("TLabel", background="#0A0F16", foreground="#E8F1F8")
        st.configure("TButton", background="#16283C", foreground="#E8F1F8", padding=(11, 5), borderwidth=1, relief="flat", bordercolor="#355273")
        st.map("TButton", background=[("active", "#1B4F6E"), ("disabled", "#0C1622")], foreground=[("disabled", "#5E748C")], bordercolor=[("active", "#3E6D99")])
        st.configure("TNotebook", background="#0A0F16", borderwidth=0)
        st.configure("TNotebook.Tab", background="#122840", foreground="#A5C8E8", padding=(16, 8), borderwidth=0, font=("Segoe UI", 9, "bold"))
        st.map("TNotebook.Tab", background=[("selected", "#155E75")], foreground=[("selected", "#ffffff")])
        st.configure("TEntry", fieldbackground="#101B29", foreground="#E8F1F8", bordercolor="#26415E", lightcolor="#3E6D99", darkcolor="#0F1D2E", padding=(5, 4))
        st.configure("TCombobox", fieldbackground="#101B29", foreground="#E8F1F8", bordercolor="#26415E", lightcolor="#3E6D99", darkcolor="#0F1D2E", padding=(5, 4))
        st.map("TCombobox", fieldbackground=[("readonly", "#101B29"), ("active", "#18344D"), ("disabled", "#0C1622")], foreground=[("readonly", "#E8F1F8"), ("disabled", "#5E748C")])
        st.configure("TSpinbox", fieldbackground="#101B29", foreground="#E8F1F8", bordercolor="#26415E", lightcolor="#3E6D99", darkcolor="#0F1D2E", padding=(5, 4))
        st.map("TSpinbox", fieldbackground=[("readonly", "#101B29"), ("active", "#18344D")])
        st.map("TEntry", fieldbackground=[("readonly", "#101B29")])
        st.configure("TCheckbutton", background="#0A0F16", foreground="#C7D8E8")
        st.configure("TProgressbar", background="#22D3EE", troughcolor="#101B29", borderwidth=0)
        st.configure("TScrollbar", background="#16283C", troughcolor="#0A0F16", borderwidth=0, arrowcolor="#7DD3FC")
        # Liquid-glass акцент: градиентная полоса сверху окна (canvas, без картинки).
        _glass = tk.Canvas(self.root, height=7, highlightthickness=0, bg="#0A0F16")
        _glass.pack(fill="x")
        def _glass_paint(_ev=None):
            _glass.delete("all")
            _w = max(1, _glass.winfo_width())
            for _x in range(0, _w, 2):
                _r = int(18 + 90 * (_x / max(1, _w)))
                _gch = int(150 + 75 * (_x / max(1, _w)))
                _glass.create_line(_x, 0, _x + 2, 7, fill="#%02x%02x%02x" % (_r, _gch, 255))
        _glass.bind("<Configure>", _glass_paint)
        top = ttk.Frame(self.root, padding=(14, 10))
        top.pack(fill="x")
        self.status_var = tk.StringVar(value="...")
        _hdr_font = ("Segoe UI", 12, "bold")
        _hdr_frame = ttk.Frame(top)
        _hdr_frame.pack(side="left")
        self._hdr_dot_z = ttk.Label(_hdr_frame, text="●", font=("Segoe UI", 16, "bold"), foreground="#f87171")
        self._hdr_dot_z.pack(side="left")
        self._hdr_mid1_var = tk.StringVar(value="...")
        ttk.Label(_hdr_frame, textvariable=self._hdr_mid1_var, font=_hdr_font).pack(side="left")
        self._hdr_dot_w = ttk.Label(_hdr_frame, text="●", font=("Segoe UI", 16, "bold"), foreground="#f87171")
        self._hdr_dot_w.pack(side="left")
        self._hdr_mid2_var = tk.StringVar(value="")
        ttk.Label(_hdr_frame, textvariable=self._hdr_mid2_var, font=_hdr_font).pack(side="left")
        self.admin_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.admin_var, foreground="#ffc857").pack(side="right")
        if is_admin():
            self.admin_var.set("Администратор")
        else:
            self.admin_var.set("Без прав администратора: служба/предредит. запуск winws2 могут не работать")
            ttk.Button(top, text="Запуск от администратора", command=self._elevate).pack(side="right", padx=(0, 6))
        self._build_modebar(self.root)
        self.simple_frame = ttk.Frame(self.root)
        self._build_simple(self.simple_frame)
        self.manual_frame = ttk.Frame(self.root)
        self.combined_status_var = tk.StringVar(value="Общий статус: ...")
        comb = ttk.LabelFrame(self.manual_frame, text="Общий статус")
        comb.pack(fill="x", padx=8, pady=(0, 4))
        ttk.Label(comb, textvariable=self.combined_status_var).pack(side="left", padx=6, pady=4)
        ttk.Button(comb, text="Обновить общий статус", command=self._refresh_combined_status).pack(side="right", padx=6, pady=4)
        nb = ttk.Notebook(self.manual_frame)
        nb.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.nb = nb
        self._build_zapret(nb)
        self._build_goodcheck(nb)
        self._build_wiresock(nb)
        self._build_combined(nb)
        self._build_diag(nb)
        # Единый обработчик колёсика для всех scrollable-вкладок (см. _on_mousewheel).
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)
        logf = ttk.LabelFrame(self.manual_frame, text="Лог")
        logf.pack(fill="both", expand=False, padx=8, pady=(0, 8))
        self.logtxt = tk.Text(logf, height=9, wrap="word", state="disabled", bg="#0D1622", fg="#d9efff", insertbackground="#d9efff", selectbackground="#155E75", selectforeground="#ffffff", relief="flat", font=("Consolas", 9))
        sb = ttk.Scrollbar(logf, command=self.logtxt.yview)
        self.logtxt.configure(yscrollcommand=sb.set)
        self.logtxt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        bf = ttk.Frame(logf)
        bf.pack(side="bottom", fill="x")
        ttk.Button(bf, text="Очистить лог", command=self._clear_log).pack(side="left", padx=4, pady=3)
        ttk.Button(bf, text="Сохранить лог", command=self._save_log).pack(side="left", padx=4, pady=3)
        ttk.Button(bf, text="Открыть папку данных", command=lambda: open_path(paths.work_dir())).pack(side="left", padx=4, pady=3)
        if self._initial_manual:
            self.manual_frame.pack(fill="both", expand=True)
        else:
            self.simple_frame.pack(fill="both", expand=True)
        self._refresh_modebar()
        try:
            self._simple_paint()
        except Exception:
            pass

    def _clear_log(self):
        self.logtxt.configure(state="normal")
        self.logtxt.delete("1.0", "end")
        self.logtxt.configure(state="disabled")

    def _save_log(self):
        try:
            p = paths.logs_dir() / "app-log.txt"
            p.write_text(self.logtxt.get("1.0", "end"), encoding="utf-8")
            self._log("Лог сохранён: " + str(p))
        except Exception as exc:
            messagebox.showerror(__app_name__, str(exc))

    def _startup_tasks(self):
        if self.s.get("check_app_updates", True):
            def app_task(log):
                try:
                    res = appupdate.check_latest(timeout=20)
                    latest = str(res.get("latest") or "").strip()
                    url = str(res.get("url") or appupdate.RELEASES_URL).strip()
                    if latest and appupdate.is_newer(latest, __version__):
                        log("Доступна новая версия KizilBypass %s (установлена v%s). Релиз: %s" % (latest, __version__, url))
                        return {"latest": latest, "url": url, "newer": True}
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
                        log("zapret Flowseal актуален: %s" % (local or "?"))
                except Exception as exc:
                    log("Проверка обновлений zapret пропущена: %s" % exc)
            self._run_bg("updates", task)

    def _on_close(self):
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
            if getattr(self, "_single_server", None) is not None:
                self._single_server.stop()
        except Exception:
            pass
        self.root.destroy()

    def _elevate(self):
        # SW_HIDE (0): перезапуск без мелькания консоли; виден только UAC-диалог.
        try:
            exe = sys.executable
            ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, None, None, 0)
            self._on_close()
        except Exception as exc:
            messagebox.showerror(__app_name__, str(exc))

    # ---------- Zapret tab ----------
    def _build_zapret(self, nb):
        f = self._scrollable_tab("Zapret (Flowseal)")
        strata = zapret_mgr.list_strategies()
        self.strategy_var = tk.StringVar(value=self.s.get("strategy") or (strata[0] if strata else ""))
        r1 = ttk.LabelFrame(f, text="Стратегия winws2")
        r1.pack(fill="x", pady=(0, 8))
        ttk.Combobox(r1, textvariable=self.strategy_var, values=strata, width=44, state="readonly").pack(side="left", padx=6, pady=6)
        ttk.Button(r1, text="Запустить вручную", command=self._zapret_start).pack(side="left", padx=3, pady=6)
        self.btn_stop = ttk.Button(r1, text="Остановить", command=self._zapret_stop)
        self.btn_stop.pack(side="left", padx=3, pady=6)
        ttk.Label(r1, text="Ручной запуск = winws2 в фоне (лог ниже). Для автозагрузки — служба.").pack(side="left", padx=6)
        r2 = ttk.LabelFrame(f, text="Служба Windows (zapret)")
        r2.pack(fill="x", pady=(0, 8))
        ttk.Button(r2, text="Установить/переустановить службу", command=self._zapret_install).pack(side="left", padx=6, pady=6)
        ttk.Button(r2, text="Удалить службы", command=self._zapret_remove).pack(side="left", padx=3, pady=6)
        ttk.Button(r2, text="Обновить статус", command=self._refresh_status).pack(side="left", padx=3, pady=6)
        ttk.Button(r2, text="Открыть service.bat", command=self._open_service_bat).pack(side="left", padx=3, pady=6)
        r3 = ttk.LabelFrame(f, text="Настройки стратегии")
        r3.pack(fill="x", pady=(0, 8))
        ttk.Label(r3, text="Game Filter:").grid(row=0, column=0, sticky="w", padx=6, pady=3)
        self.game_mode_var = tk.StringVar(value=self.s.get("game_filter_mode") or "disabled")
        ttk.Combobox(r3, textvariable=self.game_mode_var, values=list(zapret_mgr.GAME_FILTER_MODES), width=14, state="readonly").grid(row=0, column=1, sticky="w", padx=3, pady=3)
        ttk.Label(r3, text="TCP ports:").grid(row=0, column=2, sticky="w", padx=(12, 3), pady=3)
        self.game_tcp_var = tk.StringVar(value=self.s.get("game_tcp_range") or "1024-65535")
        ttk.Entry(r3, textvariable=self.game_tcp_var, width=18).grid(row=0, column=3, sticky="w", padx=3, pady=3)
        ttk.Label(r3, text="UDP ports:").grid(row=0, column=4, sticky="w", padx=(12, 3), pady=3)
        self.game_udp_var = tk.StringVar(value=self.s.get("game_udp_range") or "1024-65535")
        ttk.Entry(r3, textvariable=self.game_udp_var, width=18).grid(row=0, column=5, sticky="w", padx=3, pady=3)
        ttk.Label(r3, text="YouTube WS:").grid(row=1, column=0, sticky="w", padx=6, pady=3)
        self.yt_ws_var = tk.StringVar(value=self.s.get("youtube_ws_mode") or "ws-disorder")
        ttk.Combobox(r3, textvariable=self.yt_ws_var, values=list(zapret_mgr.YOUTUBE_WS_MODES), width=14, state="readonly").grid(row=1, column=1, sticky="w", padx=3, pady=3)
        self.check_upd_var = tk.BooleanVar(value=bool(self.s.get("check_updates", True)))
        ttk.Checkbutton(r3, text="Проверять обновления zapret при старте", variable=self.check_upd_var).grid(row=1, column=2, columnspan=4, sticky="w", padx=3, pady=3)
        ttk.Button(r3, text="Сохранить настройки", command=lambda: (self._save_settings(), self._log("Настройки zapret сохранены"))).grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Label(r3, text="Настройки применяются при (пере)запуске стратегии/службы.").grid(row=2, column=1, columnspan=5, sticky="w", padx=3)
        r4 = ttk.LabelFrame(f, text="Списки и файлы")
        r4.pack(fill="x", pady=(0, 8))
        self.ipset_label = tk.StringVar(value="IPSet: ...")
        ttk.Label(r4, textvariable=self.ipset_label).pack(side="left", padx=6, pady=6)
        ttk.Button(r4, text="Переключить IPSet (loaded/none/any)", command=self._ipset_cycle).pack(side="left", padx=3, pady=6)
        ttk.Button(r4, text="Обновить ipset-all.txt", command=self._ipset_update).pack(side="left", padx=3, pady=6)
        ttk.Button(r4, text="Проверить hosts", command=self._hosts_check).pack(side="left", padx=3, pady=6)
        r5 = ttk.LabelFrame(f, text="Фейковые пакеты (Replace Active Fakes)")
        r5.pack(fill="both", expand=True)
        ttk.Label(r5, text="Текущие: Discord / Game").pack(anchor="w", padx=6, pady=(6, 2))
        self.fake_cur_var = tk.StringVar(value="...")
        ttk.Label(r5, textvariable=self.fake_cur_var).pack(anchor="w", padx=6)
        fr = ttk.Frame(r5)
        fr.pack(fill="x", padx=6, pady=6)
        ttk.Label(fr, text="Файл фейка (.bin):").pack(side="left")
        self.fake_var = tk.StringVar()
        self.fake_combo = ttk.Combobox(fr, textvariable=self.fake_var, width=40, state="readonly")
        self.fake_combo.pack(side="left", padx=4)
        ttk.Button(fr, text="Для Discord", command=lambda: self._fake_apply("discord")).pack(side="left", padx=2)
        ttk.Button(fr, text="Для Game", command=lambda: self._fake_apply("game")).pack(side="left", padx=2)
        ttk.Button(fr, text="Обновить список", command=self._fake_refresh).pack(side="left", padx=2)
        ttk.Label(fr, text="После замены перезапустите стратегию/службу.").pack(side="left", padx=8)
        r6 = ttk.LabelFrame(f, text="Совместный режим Zapret + WireSock")
        r6.pack(fill="x", pady=(8, 0))
        self.mode_together_var = tk.BooleanVar(value=bool(self.s.get("mode_together")))
        ttk.Checkbutton(r6, text="Работать вместе", variable=self.mode_together_var, command=self._mode_collect).pack(side="left", padx=6, pady=6)
        ttk.Label(r6, text="Приоритет:").pack(side="left", padx=(8, 2))
        self.mode_prefer_var = tk.StringVar(value=self.s.get("mode_prefer") or "auto")
        ttk.Combobox(r6, textvariable=self.mode_prefer_var, values=["auto", "zapret", "wiresock"], width=10, state="readonly").pack(side="left", padx=2)
        self.mode_restore_var = tk.BooleanVar(value=bool(self.s.get("mode_restore_after_gc", True)))
        ttk.Checkbutton(r6, text="Восстанавливать после GoodCheck", variable=self.mode_restore_var, command=self._mode_collect).pack(side="left", padx=6)
        r6b = ttk.Frame(r6)
        r6b.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(r6b, text="Вместе: старт", command=self._mode_start_all).pack(side="left", padx=3)
        ttk.Button(r6b, text="Вместе: стоп", command=self._mode_stop_all).pack(side="left", padx=3)
        ttk.Button(r6b, text="Статус всех", command=self._refresh_combined_status).pack(side="left", padx=3)
        r6c = ttk.Frame(r6)
        r6c.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(r6c, text="GoodCheck восстанавливает Zapret/WireSock после проверки.", wraplength=700, justify="left").pack(anchor="w")
        self._fake_refresh()

    def _ws_dpi_preset_name(self, dpi):
        """Имя пресета WireSock-DPI по фактическому словарю ключей профиля."""
        if not dpi:
            return "без DPI"
        keys = frozenset((dpi or {}).keys())
        for name, preset in warp.DPI_PRESETS.items():
            if frozenset(preset.keys()) == keys:
                return name
        return "свой (%s)" % (", ".join(sorted(keys)) or "пустой")

    def _dpi_status_parts(self, st):
        """(zdpi, wdpi, ws, z_on, ws_on) для шапки; ● вместо эмодзи (Tk/Qt их клиппят)."""
        if not isinstance(st, dict):
            return ("—", "—", "—", False, False)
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
        return (zdpi, wdpi, ws, z_on, ws_on)

    def _format_dpi_status(self, st):
        """Заголовок слева сверху (plain-text вариант для логов/тултипов)."""
        if not isinstance(st, dict):
            return "● DPI: — | WireSock: —"
        zdpi, wdpi, ws, z_on, ws_on = self._dpi_status_parts(st)
        return "● DPI Zapret: %s | DPI WireSock: %s | ● WireSock: %s" % (zdpi, wdpi, ws)

    def _set_header_status(self, st):
        """Шапка: цветные точки ● отдельными Label (Tk не умеет rich в одном виджете)."""
        try:
            zdpi, wdpi, ws, z_on, ws_on = self._dpi_status_parts(st if isinstance(st, dict) else {})
            self._hdr_dot_z.configure(foreground="#34d399" if z_on else "#f87171")
            self._hdr_mid1_var.set("DPI Zapret: %s | DPI WireSock: %s | " % (zdpi, wdpi))
            self._hdr_dot_w.configure(foreground="#34d399" if ws_on else "#f87171")
            self._hdr_mid2_var.set("WireSock: %s" % ws)
            # plain fallback var держим в синхроне для остального кода
            self.status_var.set("● DPI Zapret: %s | DPI WireSock: %s | ● WireSock: %s" % (zdpi, wdpi, ws))
        except Exception:
            pass

    def _gather_status_deep(self, log=lambda m: None):
        """Глубокий снимок для шапки: zapret + wiresock + фактический WS-DPI.

        Внимание: внутри task() — только log/клики/файлы, Tk-переменных тут
        нет (профиль берём из self.s, а не из StringVar)."""
        ui_prof = (self.s.get("warp_profile_name") or "").strip()
        st = self._gather_status(ws_profile=ui_prof)
        active = st.get("ws_active_profile") or ""
        target = active or ui_prof
        if not target:
            # Пустой ПК без сохранённого профиля: показываем ближайший
            # существующий (только поиск, без генерации/импорта).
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
            self.ipset_label.set("IPSet фильтр: " + zapret_mgr.ipset_status())
        except Exception:
            pass

    # ---------- общий статус / совместный режим ----------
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
        return "Zapret: %s   |   WireSock: %s   |   GoodCheck: %s%s" % (z, w, gc, mode)

    def _refresh_combined_status(self):
        ui = self._capture_ui_state()
        def task(log):
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("combined_status", task)

    def _mode_collect(self):
        try:
            if hasattr(self, "mode_together_var"):
                self.s["mode_together"] = bool(self.mode_together_var.get())
            if hasattr(self, "mode_prefer_var"):
                self.s["mode_prefer"] = self.mode_prefer_var.get().strip() or "auto"
            if hasattr(self, "mode_restore_var"):
                self.s["mode_restore_after_gc"] = bool(self.mode_restore_var.get())
            settings_mod.save(self.s)
        except Exception:
            pass

    def _capture_ui_state(self):
        ui = {"strategy": self.s.get("strategy") or "", "ws_profile": self.s.get("warp_profile_name") or "", "ws_opts": {}}
        try:
            if hasattr(self, "strategy_var"):
                ui["strategy"] = self.strategy_var.get()
            if hasattr(self, "ws_profile_var"):
                ui["ws_profile"] = self.ws_profile_var.get().strip()
            if hasattr(self, "ws_log_var"):
                ui["ws_opts"]["log_level"] = self.ws_log_var.get() or None
            if hasattr(self, "ws_lac_var"):
                ui["ws_opts"]["lac"] = bool(self.ws_lac_var.get())
            if hasattr(self, "ws_lock_var"):
                ui["ws_opts"]["network_lock"] = self.ws_lock_var.get().strip() or None
        except Exception:
            pass
        return ui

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
        self.proc.start(name, self.s, on_line=lambda line: self.q.put(("log", "[winws2] " + line)))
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

    def _mode_start_all(self):
        self._mode_collect()
        self._save_settings()
        # Объединённый путь: WireSock DPI+connect -> endpoint в исключения -> Zapret.
        # Старый prefer (zapret/wiresock) превращается в zapret_mode/resolved.
        prefer = (self.s.get("mode_prefer") or "auto").strip().lower()
        key = "auto"
        zapret_mode = "auto"
        if prefer == "zapret":
            key = "zapret_only"
            zapret_mode = "auto"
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
        if not messagebox.askyesno(__app_name__, "Остановить Zapret и отключить WireSock? Службы не удаляются."):
            return
        ui = self._capture_ui_state()
        def task(log):
            m_start, m_stop, m_run = self._combined_callbacks()
            combined.stop_combined(log, manual_stop=m_stop, manual_running=m_run)
            return self._gather_status(ui["strategy"], ui["ws_profile"])
        self._run_bg("mode_stop", task)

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
                    self.proc.start(name, self.s, on_line=lambda line: self.q.put(("log", "[winws2] " + line)))
                    log("zapret: winws2 перезапущен вручную: " + str(name))
            except Exception as exc:
                log("zapret восстановление: %s" % exc)
        if snap.get("ws_connected"):
            try:
                self._ensure_wiresock_up(log, snap.get("ws_profile") or None, (ui or {}).get("ws_opts"))
            except Exception as exc:
                log("WireSock восстановление: %s" % exc)

    def _open_service_bat(self):
        p = zapret_mgr.zapret_root() / "service.bat"
        if p.exists():
            open_path(p)
        else:
            messagebox.showwarning(__app_name__, "service.bat не найден: " + str(p))

    def _zapret_start(self):
        self._save_settings()
        name = self.strategy_var.get()
        def task(log):
            if zapret_mgr.service_installed():
                log("ВНИМАНИЕ: служба zapret установлена. Ручной запуск может конфликтовать — остановите службу или удалите её.")
            self.proc.start(name, self.s, on_line=lambda line: self.q.put(("log", "[winws2] " + line)))
            log("winws2 запущен: " + name)
            return name
        self._run_bg("zapret_start", task)

    def _zapret_stop(self):
        self.proc.stop()
        self._log("winws2 остановлен")
        self.root.after(400, self._refresh_status)

    def _zapret_install(self):
        self._save_settings()
        name = self.strategy_var.get()
        if not is_admin():
            if messagebox.askyesno(__app_name__, "Нужны права администратора. Перезапустить от администратора?"):
                self._elevate()
            return
        def task(log):
            msg = zapret_mgr.install_service(name, self.s)
            log(msg)
            return msg
        self._run_bg("zapret_install", task)

    def _zapret_remove(self):
        if not is_admin():
            if messagebox.askyesno(__app_name__, "Нужны права администратора. Перезапустить от администратора?"):
                self._elevate()
            return
        if not messagebox.askyesno(__app_name__, "Удалить службы zapret/WinDivert и остановить winws2?"):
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
        self.fake_combo.configure(values=fakes)
        if fakes and not self.fake_var.get():
            self.fake_var.set(fakes[0])
        self.fake_cur_var.set("Discord UDP: %s | Game UDP: %s" % (current.get("discord", "?"), current.get("game", "?")))

    def _fake_apply(self, kind):
        fn = self.fake_var.get().strip()
        if not fn:
            messagebox.showwarning(__app_name__, "Выберите файл фейка (.bin)")
            return
        def task(log):
            diag.replace_active_fake(kind, fn)
            log("Активный фейк (%s) заменён на %s" % (kind, fn))
            return True
        self._run_bg("fake_" + kind, task)


    # ---------- GoodCheck tab ----------
    def _build_goodcheck(self, nb):
        f = self._scrollable_tab("GoodCheck")
        self.gc_engine_var = tk.StringVar(value=self.s.get("gc_engine") or "zapret2")
        self.gc_file_var = tk.StringVar(value=self.s.get("gc_strategy_file") or "")
        self.gc_check_var = tk.StringVar(value=self.s.get("gc_checklist") or "default - all.txt")
        self.gc_passes_var = tk.IntVar(value=int(self.s.get("gc_passes") or 1))
        self.gc_timeout_var = tk.IntVar(value=int(self.s.get("gc_timeout") or 2))
        self.gc_doh_var = tk.BooleanVar(value=bool(self.s.get("gc_doh", True)))
        self.gc_tls12_var = tk.BooleanVar(value=bool(self.s.get("gc_tls12_test")))
        self.gc_skipgcs_var = tk.BooleanVar(value=bool(self.s.get("gc_skip_gcs")))
        self.gc_keep_var = tk.BooleanVar(value=bool(self.s.get("gc_keep_wiresock", True)))
        r = ttk.LabelFrame(f, text="Параметры проверки DPI-стратегий")
        r.pack(fill="x", pady=(0, 8))
        ttk.Label(r, text="Движок:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        eng = ttk.Combobox(r, textvariable=self.gc_engine_var, values=["zapret2", "winws1", "gdpi", "byedpi"], width=16, state="readonly")
        eng.grid(row=0, column=1, sticky="w", padx=3, pady=4)
        eng.bind("<<ComboboxSelected>>", lambda e: self._gc_refresh_files())
        ttk.Label(r, text="Файл стратегий:").grid(row=0, column=2, sticky="w", padx=(12, 3), pady=4)
        self.gc_file_combo = ttk.Combobox(r, textvariable=self.gc_file_var, width=42, state="readonly")
        self.gc_file_combo.grid(row=0, column=3, sticky="w", padx=3, pady=4)
        ttk.Label(r, text="Чеклист:").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(r, textvariable=self.gc_check_var, values=goodcheck.list_checklists(), width=36, state="readonly").grid(row=1, column=1, columnspan=2, sticky="w", padx=3, pady=4)
        ttk.Label(r, text="Проходов:").grid(row=1, column=3, sticky="w", padx=(12, 3), pady=4)
        ttk.Spinbox(r, from_=1, to=9, textvariable=self.gc_passes_var, width=5).grid(row=1, column=4, sticky="w", padx=3, pady=4)
        ttk.Label(r, text="Таймаут curl (сек):").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Spinbox(r, from_=1, to=30, textvariable=self.gc_timeout_var, width=5).grid(row=2, column=1, sticky="w", padx=3, pady=4)
        ch = ttk.Frame(r)
        ch.grid(row=2, column=2, columnspan=3, sticky="w", padx=6, pady=4)
        ttk.Checkbutton(ch, text="DoH", variable=self.gc_doh_var).pack(side="left", padx=4)
        ttk.Checkbutton(ch, text="Тест TLS 1.2", variable=self.gc_tls12_var).pack(side="left", padx=4)
        ttk.Checkbutton(ch, text="Пропустить GCS провайдера", variable=self.gc_skipgcs_var).pack(side="left", padx=4)
        ttk.Label(r, text="Доп. ключи curl:").grid(row=3, column=0, sticky="w", padx=6, pady=4)
        self.gc_extra_var = tk.StringVar(value=self.s.get("gc_curl_extra") or "")
        ttk.Entry(r, textvariable=self.gc_extra_var, width=70).grid(row=3, column=1, columnspan=4, sticky="we", padx=3, pady=4)
        ttk.Checkbutton(r, text="Не отключать WireSock", variable=self.gc_keep_var).grid(row=4, column=1, columnspan=4, sticky="w", padx=3, pady=2)
        self.gc_progress = ttk.Progressbar(f, mode="determinate", maximum=100)
        self.gc_progress.pack(fill="x", pady=(2, 4))
        self.gc_status_var = tk.StringVar(value="Готово к проверке")
        ttk.Label(f, textvariable=self.gc_status_var).pack(anchor="w")
        br = ttk.Frame(f)
        br.pack(fill="x", pady=6)
        self.btn_gc_run = ttk.Button(br, text="Запустить проверку", command=self._gc_run)
        self.btn_gc_run.pack(side="left", padx=3)
        self.btn_gc_stop = ttk.Button(br, text="Остановить", command=self._gc_stop, state="disabled")
        self.btn_gc_stop.pack(side="left", padx=3)
        ttk.Button(br, text="Применить лучшую (zapret2)", command=self._gc_apply_best).pack(side="left", padx=3)
        ttk.Label(f, text="Проверка останавливает другие обходчики (purge) и гоняет стратегии по очереди. Для zapret2 пустой файл = все general*.bat.").pack(anchor="w")
        self._gc_best = []
        self._gc_refresh_files()

    def _gc_refresh_files(self):
        engine = self.gc_engine_var.get().strip() or "zapret2"
        try:
            files = goodcheck.list_strategy_files(engine)
        except Exception:
            files = []
        self.gc_file_combo.configure(values=files)
        cur = self.gc_file_var.get().strip()
        if engine == "zapret2":
            self.gc_file_var.set(cur if cur in files else "")
        elif cur not in files:
            self.gc_file_var.set(files[0] if files else "")

    def _gc_collect_settings(self):
        self.s["gc_engine"] = self.gc_engine_var.get()
        self.s["gc_strategy_file"] = self.gc_file_var.get().strip()
        self.s["gc_checklist"] = self.gc_check_var.get()
        try:
            self.s["gc_passes"] = max(1, int(self.gc_passes_var.get()))
        except Exception:
            self.s["gc_passes"] = 1
        try:
            self.s["gc_timeout"] = max(1, int(self.gc_timeout_var.get()))
        except Exception:
            self.s["gc_timeout"] = 2
        self.s["gc_doh"] = bool(self.gc_doh_var.get())
        self.s["gc_tls12_test"] = bool(self.gc_tls12_var.get())
        self.s["gc_skip_gcs"] = bool(self.gc_skipgcs_var.get())
        self.s["gc_keep_wiresock"] = bool(self.gc_keep_var.get())
        self.s["gc_curl_extra"] = self.gc_extra_var.get()
        settings_mod.save(self.s)

    def _gc_on_progress(self, done, total, text):
        def upd():
            if total:
                self.gc_progress["maximum"] = total
                self.gc_progress["value"] = done
            self.gc_status_var.set("%s (%s/%s)" % (text or "", done, total))
        self.root.after(0, upd)

    def _gc_run(self):
        self._gc_collect_settings()
        engine = self.gc_engine_var.get().strip()
        sfile = self.gc_file_var.get().strip()
        checklist = self.gc_check_var.get().strip()
        if engine != "zapret2" and not sfile:
            messagebox.showwarning(__app_name__, "Выберите файл стратегий для движка " + engine)
            return
        if not messagebox.askyesno(__app_name__, "Запустить GoodCheck? Другие обходчики и службы WinDivert/GoodbyeDPI будут остановлены."):
            return
        self.btn_gc_run.configure(state="disabled")
        self.btn_gc_stop.configure(state="normal")
        self.gc_progress["value"] = 0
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
            messagebox.showwarning(__app_name__, "Сначала запустите проверку GoodCheck для zapret2")
            return
        name = best[0]
        # runner returns labels like "zapret2: general (ALT2).bat"
        if name.startswith("zapret2:"):
            name = name.split(":", 1)[1].strip()
        if not name.endswith(".bat"):
            messagebox.showwarning(__app_name__, "Лучший результат не является general*.bat: " + name)
            return
        self.strategy_var.set(name)
        self.s["strategy"] = name
        self._save_settings()
        self._log("Применена лучшая стратегия zapret2: " + name)
        messagebox.showinfo(__app_name__, "Выбрана стратегия: " + name + "\nПерезапустите winws2 или переустановите службу.")



    # ---------- Объединённый режим Zapret + WireSock ----------
    def _combined_callbacks(self):
        def _start(strategy):
            self.proc.start(strategy, self.s, on_line=lambda line: self.q.put(("log", "[winws2] " + line)))
        def _stop():
            self.proc.stop()
        def _running():
            return self.proc.is_running()
        return _start, _stop, _running

    def _combined_collect(self):
        try:
            if hasattr(self, "combined_preset_var"):
                self.s["combined_preset"] = combined.preset_key_by_label(self.combined_preset_var.get())
            if hasattr(self, "combined_zapret_mode_var"):
                self.s["combined_zapret_mode"] = self.combined_zapret_mode_var.get().strip() or "auto"
            if hasattr(self, "combined_checklist_var"):
                self.s["combined_checklist"] = self.combined_checklist_var.get().strip()
            if hasattr(self, "combined_timeout_var"):
                try:
                    self.s["combined_probe_timeout"] = max(1, int(self.combined_timeout_var.get()))
                except Exception:
                    pass
            settings_mod.save(self.s)
        except Exception:
            pass

    def _combined_resolved(self):
        key = combined.preset_key_by_label(self.combined_preset_var.get()) if hasattr(self, "combined_preset_var") else self.s.get("combined_preset") or "auto"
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
            self.combined_preview_var.set(txt)
        except Exception:
            pass
        return txt

    def _build_combined(self, nb):
        f = self._scrollable_tab("Zapret + WireSock")
        r1 = ttk.LabelFrame(f, text="Объединённый DPI-режим (единый запуск)")
        r1.pack(fill="x", pady=(0, 8))
        row0 = ttk.Frame(r1)
        row0.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(row0, text="Пресет:").pack(side="left", padx=(0, 4))
        self.combined_preset_var = tk.StringVar(value=combined.PRESET_LABELS.get(self.s.get("combined_preset") or "auto", combined.PRESET_LABELS["auto"]))
        combo = ttk.Combobox(row0, textvariable=self.combined_preset_var, values=[combined.PRESET_LABELS[k] for k in combined.PRESET_ORDER], width=44, state="readonly")
        combo.pack(side="left", padx=2)
        combo.bind("<<ComboboxSelected>>", lambda e: self._combined_preview())
        ttk.Label(row0, text="Zapret:").pack(side="left", padx=(10, 3))
        self.combined_zapret_mode_var = tk.StringVar(value=self.s.get("combined_zapret_mode") or "auto")
        ttk.Combobox(row0, textvariable=self.combined_zapret_mode_var, values=["auto", "manual", "service"], width=10, state="readonly").pack(side="left", padx=2)
        self.combined_preview_var = tk.StringVar(value="...")
        ttk.Label(r1, textvariable=self.combined_preview_var, wraplength=900, justify="left").pack(anchor="w", padx=6, pady=2)
        row1 = ttk.Frame(r1)
        row1.pack(fill="x", padx=6, pady=(0, 2))
        ttk.Button(row1, text="Старт объединённого режима", command=self._combined_start).pack(side="left", padx=3)
        ttk.Button(row1, text="Стоп объединённого режима", command=self._combined_stop).pack(side="left", padx=3)
        ttk.Button(row1, text="Проверить конфликты", command=self._combined_check).pack(side="left", padx=3)
        ttk.Label(r1, text="Порядок запуска: WireSock (DPI + подключение) → endpoint туннеля в исключения Zapret → Zapret. Профиль и сборку DPI берите на вкладке WireSock.", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(2, 6))
        r2 = ttk.LabelFrame(f, text="Совместное прощупывание (probe на клоне)")
        r2.pack(fill="x", pady=(0, 8))
        row2 = ttk.Frame(r2)
        row2.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(row2, text="Ось перебора:").pack(side="left", padx=(0, 4))
        self.combined_axis_var = tk.StringVar(value="ws")
        ttk.Combobox(row2, textvariable=self.combined_axis_var, values=["ws", "zapret"], width=10, state="readonly").pack(side="left", padx=2)
        ttk.Label(row2, text="Чеклист:").pack(side="left", padx=(10, 3))
        self.combined_checklist_var = tk.StringVar(value=self.s.get("combined_checklist") or "default - youtube telegram.txt")
        ttk.Combobox(row2, textvariable=self.combined_checklist_var, values=goodcheck.list_checklists(), width=36, state="readonly").pack(side="left", padx=2)
        ttk.Label(row2, text="Таймаут:").pack(side="left", padx=(10, 3))
        self.combined_timeout_var = tk.IntVar(value=int(self.s.get("combined_probe_timeout") or 4))
        ttk.Spinbox(row2, textvariable=self.combined_timeout_var, from_=1, to=20, width=5).pack(side="left", padx=2)
        row3 = ttk.Frame(r2)
        row3.pack(fill="x", padx=6, pady=(0, 2))
        ttk.Button(row3, text="Probe: WS-DPI × текущая Zapret-стратегия", command=lambda: self._combined_probe("ws")).pack(side="left", padx=3)
        ttk.Button(row3, text="Probe: Zapret-стратегии × текущая WS-DPI", command=lambda: self._combined_probe("zapret")).pack(side="left", padx=3)
        self.btn_combined_probe_stop = ttk.Button(row3, text="Стоп probe", command=lambda: self.combined_probe_stop.set(), state="disabled")
        self.btn_combined_probe_stop.pack(side="left", padx=3)
        self.combined_status_var = tk.StringVar(value="")
        ttk.Label(r2, textvariable=self.combined_status_var).pack(anchor="w", padx=6, pady=(0, 2))
        ttk.Label(r2, text="Probe ставит Zapret+WireSock по очереди на КЛОНЕ профиля (исходный DPI не меняется), в конце удаляет клон и восстанавливает исходное состояние обоих.", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(0, 6))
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
        if not messagebox.askyesno(__app_name__, "Запустить объединённый режим?\n\n" + combined.describe_resolved(resolved) + "\n\nБудут применены WireSock DPI + подключение, затем Zapret. Продолжить?"):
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
        if not messagebox.askyesno(__app_name__, "Остановить Zapret и отключить WireSock (объединённый стоп)?"):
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
        prof = self.ws_profile_var.get().strip() if hasattr(self, "ws_profile_var") else ""
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock на вкладке WireSock")
            return
        axis = axis or (self.combined_axis_var.get().strip() if hasattr(self, "combined_axis_var") else "ws")
        if not messagebox.askyesno(__app_name__, "Запустить совместное прощупывание?\n\nОсь: %s\nПрофиль-образец: %s\n\nProbe работает на клоне профиля; исходные Zapret/WireSock будут восстановлены. Продолжить?" % (axis, prof)):
            return
        self.combined_probe_stop.clear()
        try:
            self.btn_combined_probe_stop.configure(state="normal")
        except Exception:
            pass
        try:
            self.combined_status_var.set("Выполняется совместное прощупывание...")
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
                combined.start_combined(log, self.s, applied, ws_profile=prof, ws_opts=ui2["ws_opts"], zapret_mode="manual", manual_start=m_start, manual_stop=m_stop, manual_running=m_run, ensure_imported=self._ensure_profile_imported)
            return {"best": best_label, "results": results}
        self._run_bg("combined_probe", task)


 # ---------- WireSock + WARP tab ----------
    def _build_wiresock(self, nb):
        f = self._scrollable_tab("WireSock + WARP")
        top = ttk.LabelFrame(f, text="WireSock (встроен в KizilBypass)")
        top.pack(fill="x", pady=(0, 8))
        row1 = ttk.Frame(top)
        row1.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(row1, text="Профиль:").pack(side="left", padx=3)
        self.ws_profile_var = tk.StringVar(value=self.s.get("warp_profile_name") or "")
        self.ws_combo = ttk.Combobox(row1, textvariable=self.ws_profile_var, width=36)
        self.ws_combo.pack(side="left", padx=3)
        ttk.Button(row1, text="Обновить список", command=self._ws_refresh).pack(side="left", padx=3)
        ttk.Button(row1, text="Подключить", command=self._ws_connect).pack(side="left", padx=3)
        ttk.Button(row1, text="Отключить", command=self._ws_disconnect).pack(side="left", padx=3)
        ttk.Button(row1, text="Статус", command=self._ws_status).pack(side="left", padx=3)
        row2 = ttk.Frame(top)
        row2.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(row2, text="log-level:").pack(side="left")
        self.ws_log_var = tk.StringVar(value=self.s.get("ws_log_level") or "info")
        ttk.Combobox(row2, textvariable=self.ws_log_var, values=list(wiresock.LOG_LEVELS), width=10, state="readonly").pack(side="left", padx=3)
        self.ws_lac_var = tk.BooleanVar(value=bool(self.s.get("ws_lac")))
        ttk.Checkbutton(row2, text="LAC (-lac)", variable=self.ws_lac_var).pack(side="left", padx=4)
        ttk.Label(row2, text="network-lock:").pack(side="left", padx=(10, 3))
        self.ws_lock_var = tk.StringVar(value=self.s.get("ws_network_lock") or "")
        ttk.Combobox(row2, textvariable=self.ws_lock_var, values=["", "enabled", "disabled"], width=10, state="readonly").pack(side="left", padx=3)
        ttk.Button(row2, text="Сброс network-lock", command=self._ws_reset_lock).pack(side="left", padx=4)
        row3 = ttk.Frame(top)
        row3.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(row3, text="Импорт .conf", command=self._ws_import).pack(side="left", padx=3)
        ttk.Button(row3, text="Экспорт профиля", command=self._ws_export).pack(side="left", padx=3)
        ttk.Button(row3, text="Удалить профиль", command=self._ws_delete).pack(side="left", padx=3)
        row4 = ttk.Frame(top)
        row4.pack(fill="x", padx=6, pady=(0, 2))
        self.ws_emb_var = tk.StringVar(value="")
        ttk.Label(row4, textvariable=self.ws_emb_var).pack(side="left", padx=3)
        row5 = ttk.Frame(top)
        row5.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(row5, text="Установить службы WireSock", command=self._ws_install).pack(side="left", padx=3)
        ttk.Button(row5, text="Удалить свои службы", command=self._ws_uninstall).pack(side="left", padx=3)
        ttk.Button(row5, text="Проверить встроенный WireSock", command=self._ws_check_emb).pack(side="left", padx=3)
        ttk.Button(row5, text="Использовать внешние службы", command=self._ws_use_external).pack(side="left", padx=3)
        # --- DPI / адаптер / LAN / служба ---
        dpi_box = ttk.LabelFrame(f, text="WireSock: DPI, виртуальный адаптер, локальный трафик")
        dpi_box.pack(fill="x", pady=(0, 8))
        self._build_ws_dpi(dpi_box)
        mask_box = ttk.LabelFrame(f, text="Маскировка протокола")
        mask_box.pack(fill="x", pady=(0, 8))
        self._build_ws_mask(mask_box)
        warp_box = ttk.LabelFrame(f, text="Генератор WARP для WireSock (.conf)")
        warp_box.pack(fill="x", pady=(0, 8))
        wr = ttk.Frame(warp_box)
        wr.pack(fill="x", padx=6, pady=6)
        ttk.Label(wr, text="Имя конфига:").pack(side="left")
        self.warp_name_var = tk.StringVar(value="warp")
        ttk.Entry(wr, textvariable=self.warp_name_var, width=24).pack(side="left", padx=4)
        ttk.Button(wr, text="Сгенерировать WARP .conf", command=self._warp_generate).pack(side="left", padx=3)
        ttk.Button(wr, text="Импортировать в WireSock", command=self._warp_import).pack(side="left", padx=3)
        ttk.Button(wr, text="Подключить сгенерированный", command=self._warp_connect).pack(side="left", padx=3)
        # --- параметры генератора (только WireSock .conf) ---
        opt = ttk.Frame(warp_box)
        opt.pack(fill="x", padx=6, pady=(0, 2))
        self.warp_dns_preset_var = tk.StringVar(value=self.s.get("warp_dns_preset") or "cloudflare")
        self.warp_dns_custom_var = tk.StringVar(value=self.s.get("warp_dns_custom") or "")
        self.warp_ipv6_var = tk.BooleanVar(value=bool(self.s.get("warp_ipv6", True)))
        self.warp_mtu_var = tk.StringVar(value=str(self.s.get("warp_mtu") or 1280))
        self.warp_routing_var = tk.StringVar(value=self.s.get("warp_routing") or "all")
        self.warp_allowed_var = tk.StringVar(value=self.s.get("warp_allowed_ips_custom") or "")
        self.warp_endpoint_var = tk.StringVar(value=self.s.get("warp_endpoint") or "")
        self.warp_ka_on_var = tk.BooleanVar(value=bool(self.s.get("warp_keepalive_enabled", True)))
        self.warp_ka_var = tk.StringVar(value=str(self.s.get("warp_keepalive") or 25))
        self.warp_psk_var = tk.StringVar(value=self.s.get("warp_preshared_key") or "")
        ttk.Label(opt, text="DNS:").grid(row=0, column=0, sticky="w", padx=(0, 3), pady=2)
        dns_labels = [warp.DNS_PRESET_LABELS[k] for k in ("cloudflare", "cloudflare_v4", "google", "quad9", "adguard", "yandex", "yandex_safe", "yandex_family", "geohide_eu", "geohide_us", "custom", "none")]
        self.warp_dns_combo = ttk.Combobox(opt, values=dns_labels, width=18, state="readonly")
        lbl = warp.DNS_PRESET_LABELS.get(self.warp_dns_preset_var.get(), warp.DNS_PRESET_LABELS["cloudflare"])
        self.warp_dns_combo.set(lbl)
        self.warp_dns_combo.grid(row=0, column=1, sticky="w", padx=3, pady=2)
        self.warp_dns_combo.bind("<<ComboboxSelected>>", lambda e: self._warp_dns_toggled())
        self.warp_dns_entry = ttk.Entry(opt, textvariable=self.warp_dns_custom_var, width=22)
        self.warp_dns_entry.grid(row=0, column=2, sticky="we", padx=3, pady=2)
        ttk.Checkbutton(opt, text="IPv6", variable=self.warp_ipv6_var).grid(row=0, column=3, sticky="w", padx=6, pady=2)
        ttk.Label(opt, text="MTU:").grid(row=0, column=4, sticky="w", padx=(8, 3), pady=2)
        ttk.Entry(opt, textvariable=self.warp_mtu_var, width=7).grid(row=0, column=5, sticky="w", padx=3, pady=2)
        ttk.Label(opt, text="Маршруты:").grid(row=1, column=0, sticky="w", padx=(0, 3), pady=2)
        rout_labels = [warp.ROUTING_LABELS[k] for k in warp.ROUTING_PRESETS]
        self.warp_rout_combo = ttk.Combobox(opt, values=rout_labels, width=26, state="readonly")
        self.warp_rout_combo.set(warp.ROUTING_LABELS.get(self.warp_routing_var.get(), warp.ROUTING_LABELS["all"]))
        self.warp_rout_combo.grid(row=1, column=1, columnspan=2, sticky="we", padx=3, pady=2)
        self.warp_rout_combo.bind("<<ComboboxSelected>>", lambda e: self._warp_routing_toggled())
        ttk.Label(opt, text="Свой AllowedIPs:").grid(row=1, column=3, sticky="e", padx=(6, 3), pady=2)
        self.warp_allowed_entry = ttk.Entry(opt, textvariable=self.warp_allowed_var, width=22)
        self.warp_allowed_entry.grid(row=1, column=4, columnspan=2, sticky="we", padx=3, pady=2)
        ttk.Label(opt, text="Endpoint:").grid(row=2, column=0, sticky="w", padx=(0, 3), pady=2)
        ep_combo = ttk.Combobox(opt, textvariable=self.warp_endpoint_var, values=warp.ENDPOINT_PRESETS, width=24)
        ep_combo.grid(row=2, column=1, columnspan=2, sticky="we", padx=3, pady=2)
        ttk.Label(opt, text="(пусто = engage.cloudflareclient.com:2408)").grid(row=2, column=3, columnspan=3, sticky="w", pady=2)
        ttk.Checkbutton(opt, text="PersistentKeepalive", variable=self.warp_ka_on_var).grid(row=3, column=0, sticky="w", padx=(0, 3), pady=2)
        ttk.Entry(opt, textvariable=self.warp_ka_var, width=7).grid(row=3, column=1, sticky="w", padx=3, pady=2)
        ttk.Label(opt, text="PresharedKey:").grid(row=3, column=2, sticky="e", padx=(6, 3), pady=2)
        ttk.Entry(opt, textvariable=self.warp_psk_var, width=22, show="*").grid(row=3, column=3, columnspan=3, sticky="we", padx=3, pady=2)
        ttk.Label(opt, text="DPI:").grid(row=4, column=0, sticky="w", padx=(0, 3), pady=2)
        self.warp_dpi_var = tk.StringVar(value=self.s.get("warp_dpi_preset") or "off")
        dpi_combo = ttk.Combobox(opt, textvariable=self.warp_dpi_var, values=[warp.DPI_PRESET_LABELS[k] for k in ("off", "basic", "masque", "full", "light", "yandex_quic", "yandex_dns", "max_stun", "max_ru_stun", "vkvideo")], width=20, state="readonly")
        dpi_combo.set(warp.DPI_PRESET_LABELS.get(self.warp_dpi_var.get(), warp.DPI_PRESET_LABELS["off"]))
        dpi_combo.grid(row=4, column=1, columnspan=2, sticky="we", padx=3, pady=2)
        ttk.Label(opt, text="маски S/J/H/Id в [Interface]").grid(row=4, column=3, columnspan=3, sticky="w", pady=2)
        self._warp_dns_toggled()
        self._warp_routing_toggled()
        wr2 = ttk.Frame(warp_box)
        wr2.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(wr2, text="Файл:").pack(side="left")
        self.warp_file_var = tk.StringVar(value=self.s.get("warp_last_file") or "")
        ttk.Entry(wr2, textvariable=self.warp_file_var, width=72).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(wr2, text="Обзор...", command=self._warp_browse).pack(side="left", padx=3)
        ttk.Label(warp_box, text="Только WireSock (.conf): регистрация устройства в Cloudflare (wgcf) + .conf и .json рядом. Имя профиля WireSock = имя файла без расширения.").pack(anchor="w", padx=6, pady=(0, 6))
        self._ws_refresh(silent=True)
        self._ws_emb_refresh()

    # ---------- WireSock DPI / служба ----------
    def _build_ws_dpi(self, parent):
        self.ws_dpi_vars = {}

        # пресет + кнопки в один ряд
        preset_row = ttk.Frame(parent)
        preset_row.grid(sticky="w", padx=2, pady=2)
        ttk.Label(preset_row, text="DPI-пресет:").pack(side="left", padx=(0, 3))
        self.ws_dpi_preset_var = tk.StringVar(value=self.s.get("ws_dpi_preset") or "full")
        combo = ttk.Combobox(preset_row, textvariable=self.ws_dpi_preset_var,
                             values=[warp.DPI_PRESET_LABELS[k] for k in ("off", "basic", "masque", "full", "light", "yandex_quic", "yandex_dns", "max_stun", "max_ru_stun", "vkvideo")],
                             width=26, state="readonly")
        combo.pack(side="left", padx=2)
        combo.set(warp.DPI_PRESET_LABELS.get(self.ws_dpi_preset_var.get(), warp.DPI_PRESET_LABELS["full"]))
        ttk.Button(preset_row, text="Применить к профилю", command=self._ws_dpi_apply).pack(side="left", padx=2)
        ttk.Button(preset_row, text="Прочитать DPI профиля", command=self._ws_dpi_read).pack(side="left", padx=2)
        self.ws_probe_status_var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.ws_probe_status_var).grid(sticky="w", padx=2, pady=1)

        def dpi_group(title, keys, w=8):
            fr = ttk.Frame(parent)
            fr.grid(sticky="w", padx=2, pady=1)
            ttk.Label(fr, text=title + ":").pack(side="left", padx=(0, 4))
            for k in keys:
                var = tk.StringVar(value=str(self.s.get("ws_dpi_" + k.lower()) or ""))
                ttk.Label(fr, text=k + ":").pack(side="left", padx=(6, 1))
                ttk.Entry(fr, textvariable=var, width=w).pack(side="left")
                self.ws_dpi_vars[k] = var

        dpi_group("S", ("S1", "S2", "S3", "S4"))
        dpi_group("J", ("Jc", "Jd", "Jmin", "Jmax"))
        dpi_group("H", ("H1", "H2", "H3", "H4"))
        timer_row = ttk.Frame(parent)
        timer_row.grid(sticky="w", padx=2, pady=1)
        ttk.Label(timer_row, text="Таймеры (Key = value):").pack(side="left", padx=(0, 3))
        self.ws_dpi_timers_var = tk.StringVar(value=self.s.get("ws_dpi_timers") or "")
        ttk.Entry(timer_row, textvariable=self.ws_dpi_timers_var, width=48).pack(side="left")
        # адаптер / LAN / служба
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
        bool_frame = ttk.Frame(parent)
        bool_frame.grid(sticky="w", padx=2, pady=(4, 1))
        for idx, (key, label) in enumerate(svc_bool):
            var = tk.BooleanVar(value=bool(self.s.get(key, False)))
            self.ws_svc_vars[key] = var
            ttk.Checkbutton(bool_frame, text=label, variable=var).grid(row=idx // 3, column=idx % 3, sticky="w", padx=(0, 12), pady=1)
        svc_short_items = (("ws_jc", "Jc", 6), ("ws_jd", "Jd", 6), ("ws_jmin", "Jmin", 6),
                           ("ws_jmax", "Jmax", 6), ("ws_connection_timeout", "Таймаут", 6))
        svc_short = ttk.Frame(parent)
        svc_short.grid(sticky="w", padx=2, pady=1)
        for _i, (key, label, w) in enumerate(svc_short_items):
            var = tk.StringVar(value=str(self.s.get(key) if self.s.get(key) is not None else ""))
            self.ws_svc_vars[key] = var
            ttk.Label(svc_short, text=label + ":").pack(side="left", padx=(4, 1))
            ttk.Entry(svc_short, textvariable=var, width=w).pack(side="left")
        ep_row = ttk.Frame(parent)
        ep_row.grid(sticky="w", padx=2, pady=1)
        var = tk.StringVar(value=str(self.s.get("ws_endpoint_address") if self.s.get("ws_endpoint_address") is not None else ""))
        self.ws_svc_vars["ws_endpoint_address"] = var
        ttk.Label(ep_row, text="Endpoint override:").pack(side="left", padx=(0, 3))
        ttk.Entry(ep_row, textvariable=var, width=32).pack(side="left")
        for key, label in (("ws_allowed_ips", "AllowedIPs (служба)"),
                           ("ws_disallowed_ips", "DisallowedIPs"),
                           ("ws_allowed_apps", "AllowedApps"),
                           ("ws_disallowed_apps", "DisallowedApps")):
            row_f = ttk.Frame(parent)
            row_f.grid(sticky="w", padx=2, pady=1)
            var = tk.StringVar(value=self.s.get(key) or "")
            self.ws_svc_vars[key] = var
            ttk.Label(row_f, text=label + ":").pack(side="left", padx=(0, 3))
            ttk.Entry(row_f, textvariable=var, width=52).pack(side="left")
        bb = ttk.Frame(parent)
        bb.grid(sticky="w", padx=2, pady=4)
        ttk.Button(bb, text="Прочитать настройки службы", command=self._ws_svc_read).pack(side="left", padx=2)
        ttk.Button(bb, text="Записать + перезапуск служб", command=self._ws_svc_write).pack(side="left", padx=2)
        ttk.Button(bb, text="Прощупать DPI (перебор пресетов)", command=self._ws_probe).pack(side="left", padx=2)
        self.btn_probe_stop = ttk.Button(bb, text="Стоп", command=lambda: self.ws_probe_stop.set(), state="disabled")
        self.btn_probe_stop.pack(side="left", padx=2)
        ttk.Label(parent, text="Прощупывание: пресеты full→masque→basic→light→off по очереди, проверка чеклиста curl'ом. Нужен админ при смене профиля.", wraplength=880, justify="left").grid(sticky="w", padx=2, pady=2)


    # ---------- WireSock: маскировка протокола (Id/Ip/Ib) ----------
    MASK_DOMAINS = ("vk.ru", "vkvideo.ru", "max.ru", "web.max.ru", "lenta.ru", "ya.ru", "yandex.ru", "mail.ru", "ok.ru", "google.com", "microsoft.com", "apple.com", "common.dot.dns.yandex.net")
    MASK_PROTOCOLS = ("quic", "dns", "stun", "sip")
    MASK_BROWSERS = ("curl", "random", "chrome", "firefox")

    def _build_ws_mask(self, parent):
        ttk.Label(parent, text="Маскировка протокола скрывает VPN-трафик под обычный UDP-трафик, похожий на браузер (Chrome/Firefox) при использовании QUIC или DNS.", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(6, 2))
        grid = ttk.Frame(parent)
        grid.pack(anchor="w", padx=6, pady=2)
        saved_id = self.s.get("ws_dpi_id") or self.s.get("ws_junk_id") or "vk.ru"
        saved_ip = self.s.get("ws_dpi_ip") or self.s.get("ws_junk_ip") or "stun"
        saved_ib = self.s.get("ws_dpi_ib") or self.s.get("ws_junk_ib") or "random"
        self.mask_id_var = tk.StringVar(value=saved_id)
        self.mask_ip_var = tk.StringVar(value=saved_ip)
        self.mask_ib_var = tk.StringVar(value=saved_ib)
        for row, (label, var, values) in enumerate((
            ("Id — домен маскировки:", self.mask_id_var, self.MASK_DOMAINS),
            ("Ip — протокол маскировки:", self.mask_ip_var, self.MASK_PROTOCOLS),
            ("Ib — браузер для маскировки:", self.mask_ib_var, self.MASK_BROWSERS),
        )):
            ttk.Label(grid, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=2)
            ttk.Combobox(grid, textvariable=var, values=list(values), width=16).grid(row=row, column=1, sticky="w", padx=2, pady=2)
        btns = ttk.Frame(parent)
        btns.pack(anchor="w", padx=6, pady=(2, 6))
        ttk.Button(btns, text="Применить к профилю", command=self._ws_mask_apply_profile).pack(side="left", padx=3)
        ttk.Button(btns, text="Применить к службе", command=self._ws_mask_apply_service).pack(side="left", padx=3)
        ttk.Button(btns, text="Прочитать из профиля", command=self._ws_mask_read).pack(side="left", padx=3)
        ttk.Label(parent, text="Значения также пишутся в настройки службы (Id/Ip/Ib) при записи через «Записать + перезапуск служб».", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(0, 4))

    def _ws_mask_collect(self):
        vals = {
            "Id": self.mask_id_var.get().strip(),
            "Ip": self.mask_ip_var.get().strip(),
            "Ib": self.mask_ib_var.get().strip(),
        }
        if vals["Ip"].lower() != "quic":
            vals["Ib"] = ""
            self.mask_ib_var.set("")
        for kk, vv in vals.items():
            self.s["ws_dpi_" + kk.lower()] = vv
            self.s["ws_junk_" + kk.lower()] = vv
            if kk in self.ws_dpi_vars:
                self.ws_dpi_vars[kk].set(vv)
            if "ws_junk_" + kk.lower() in self.ws_svc_vars:
                self.ws_svc_vars["ws_junk_" + kk.lower()].set(vv)
        settings_mod.save(self.s)
        return vals


    def _ensure_profile_imported(self, prof, log):
        """Автоимпорт сгенерированного .conf, если профиля ещё нет в WireSock.

        После «Сгенерировать WARP .conf» ws_profile_var уже выставлен в имя файла,
        но сам профиль в WireSock появляется только после явного импорта. Без этого
        export внутри get/set_profile_dpi падает с «Профиль ... не найден».
        """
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
            wf = (self.warp_file_var.get() or "").strip()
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

    def _ws_mask_read(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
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
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        vals = self._ws_mask_collect()
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
                return None
            wiresock.set_profile_dpi(prof, vals)
            log("Маскировка применена к профилю %s: %s" % (prof, vals))
            return vals
        self._run_bg("ws_mask_profile", task)

    def _ws_mask_apply_service(self):
        vals = self._ws_mask_collect()
        if not messagebox.askyesno(__app_name__, "Применить маскировку к службе WireSock и перезапустить службы?\n%s" % vals):
            return
        def task(log):
            changed = wiresock.write_service_settings({"Id": vals["Id"], "Ip": vals["Ip"], "Ib": vals["Ib"]}, log=log)
            log("Маскировка записана в службу, файлов: %s" % changed)
            wiresock.restart_services(log=log)
            wiresock.close_external_gui(log=log)
            return changed
        self._run_bg("ws_mask_service", task)

    def _ws_dpi_preset_key(self):
        label = self.ws_dpi_preset_var.get()
        for k, v in warp.DPI_PRESET_LABELS.items():
            if v == label:
                return k
        return "full"

    def _ws_dpi_collect(self):
        dpi = {}
        for k, var in self.ws_dpi_vars.items():
            v = var.get().strip()
            if v != "":
                dpi[k] = v
        timers = self.ws_dpi_timers_var.get().strip()
        if timers:
            for part in re.split(r"[;\n]", timers):
                part = part.strip().strip(",")
                if "=" in part:
                    kk, _, vv = part.partition("=")
                    dpi[kk.strip()] = vv.strip()
        for kk, _vn in (("Id", "mask_id_var"), ("Ip", "mask_ip_var"), ("Ib", "mask_ib_var")):
            _v = ""
            if hasattr(self, _vn):
                try:
                    _v = getattr(self, _vn).get().strip()
                except Exception:
                    _v = ""
            if not _v:
                _v = str(self.s.get("ws_dpi_" + kk.lower()) or "").strip()
            if _v:
                dpi.setdefault(kk, _v)
        if str(dpi.get("Ip") or "").strip().lower() != "quic":
            dpi.pop("Ib", None)
        return dpi

    def _ws_dpi_fill(self, dpi):
        for k, var in self.ws_dpi_vars.items():
            var.set(str(dpi.get(k, "")))
        extra = []
        for k in ("ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime",
                  "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers", "DisableCookies"):
            if k in dpi and str(dpi[k]).strip() != "":
                extra.append("%s=%s" % (k, dpi[k]))
        self.ws_dpi_timers_var.set("; ".join(extra))

    def _ws_dpi_read(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
                return None
            dpi = wiresock.get_profile_dpi(prof)
            log("DPI профиля %s: %s" % (prof, dpi))
            for k, v in dpi.items():
                self.s["ws_dpi_" + k.lower()] = v
            settings_mod.save(self.s)
            return dpi
        self._run_bg("ws_dpi_read", task)

    def _ws_dpi_apply(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        preset_key = self._ws_dpi_preset_key()
        dpi = dict(warp.DPI_PRESETS.get(preset_key, {}))
        dpi.update(self._ws_dpi_collect())
        self.s["ws_dpi_preset"] = preset_key
        for k, v in dpi.items():
            self.s["ws_dpi_" + k.lower()] = v
        self.s["ws_dpi_timers"] = self.ws_dpi_timers_var.get().strip()
        settings_mod.save(self.s)
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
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
        for key, var in self.ws_svc_vars.items():
            try:
                v = var.get()
            except Exception:
                v = ""
            out[key] = v
            self.s[key] = v
        for kk, _vn in (("Id", "mask_id_var"), ("Ip", "mask_ip_var"), ("Ib", "mask_ib_var")):
            _v = ""
            if hasattr(self, _vn):
                try:
                    _v = getattr(self, _vn).get().strip()
                except Exception:
                    _v = ""
            if not _v:
                _v = str(self.s.get("ws_junk_" + kk.lower()) or self.s.get("ws_dpi_" + kk.lower()) or "").strip()
            if _v:
                out["ws_junk_" + kk.lower()] = _v
                self.s["ws_junk_" + kk.lower()] = _v
                self.s["ws_dpi_" + kk.lower()] = _v
        _ip = str(out.get("ws_junk_ip") or self.s.get("ws_junk_ip") or "").strip().lower()
        if _ip != "quic":
            out["ws_junk_ib"] = ""
            self.s["ws_junk_ib"] = ""
            self.s["ws_dpi_ib"] = ""
        settings_mod.save(self.s)
        return out

    def _ws_svc_write(self):
        vals = self._ws_svc_collect()
        def task(log):
            changed = wiresock.write_service_settings(vals, log=log)
            log("Записано файлов настроек службы: %s" % changed)
            wiresock.restart_services(log=log)
            return changed
        self._run_bg("ws_svc_write", task)

    def _ws_probe(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        if not messagebox.askyesno(__app_name__, "Прощупать DPI? По очереди применятся пресеты full→masque→basic→light→off, профиль будет подключаться/отключаться. Продолжить?"):
            return
        self.ws_probe_stop.clear()
        try:
            self.btn_probe_stop.configure(state="normal")
        except Exception:
            pass
        def task(log):
            results = wiresock.probe_dpi(prof, checklist_name=self.s.get("ws_probe_checklist") or "default - youtube telegram.txt",
                                         timeout=int(self.s.get("ws_probe_timeout") or 4), log=log)
            scored = []
            for name, res in results.items():
                ok = sum(1 for c in (res or {}).values() if c != "000")
                scored.append((ok, name))
            scored.sort(reverse=True)
            best = scored[0][1] if scored and scored[0][0] == len(next(iter(results.values())) or {}) else (scored[0][1] if scored else "off")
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

    def _ws_save_opts(self):
        self.s["ws_log_level"] = self.ws_log_var.get()
        self.s["ws_lac"] = bool(self.ws_lac_var.get())
        self.s["ws_network_lock"] = self.ws_lock_var.get().strip()
        self.s["warp_last_file"] = self.warp_file_var.get().strip()
        self.s["warp_profile_name"] = self.ws_profile_var.get().strip()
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
                    ext_running, ext_states, ext_cli = wiresock.external_status()
                except Exception:
                    ext_running, ext_states, ext_cli = False, {}, None
                if ext_running:
                    txt = "Внешние службы WireSock: RUNNING — работаем через них (GUI закроется перед операциями)"
                elif any(states.values()) or any(ext_states.values()):
                    txt = "Службы WireSock установлены, но не запущены"
                else:
                    txt = "Службы WireSock не установлены"
            self.ws_emb_var.set(txt)
        except Exception as exc:
            self.ws_emb_var.set("WireSock: " + str(exc))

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
        def task(log):
            wiresock.guard(log=log)
            msg = wiresock.ensure_embedded(log=log)
            log(msg)
            return msg
        if not is_admin():
            if messagebox.askyesno(__app_name__, "Нужны права администратора для установки служб WireSock. Перезапустить KizilBypass от администратора?"):
                if relaunch_admin():
                    self.root.destroy()
                else:
                    messagebox.showerror(__app_name__, "Не удалось перезапустить с повышением")
            return
        self._run_bg("ws_install", task)

    def _ws_uninstall(self):
        if not is_admin():
            messagebox.showwarning(__app_name__, "Нужны права администратора")
            return
        if not messagebox.askyesno(__app_name__, "Удалить ВСТРОЕННЫЕ службы WireSock KizilBypass? Внешняя установка не трогается."):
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
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль WireSock")
            return
        self._ws_save_opts()
        _opts = self._capture_ui_state()["ws_opts"]
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
                return None
            log("WireSock connect: " + prof)
            out = wiresock.connect(prof, log_level=_opts.get("log_level"),
                                     lac=bool(_opts.get("lac")),
                                     network_lock=_opts.get("network_lock"))
            if out:
                log(out)
            log(wiresock.status_text())
            return prof
        self._run_bg("ws_connect", task)

    def _ws_disconnect(self):
        def task(log):
            out = wiresock.disconnect()
            if out:
                log(out)
            log(wiresock.status_text())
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
        p = filedialog.askopenfilename(title="WireSock .conf", filetypes=[("WireGuard conf", "*.conf"), ("All", "*.*")])
        if not p:
            return
        def task(log):
            out = wiresock.import_profile(p)
            if out:
                log(out)
            profs = wiresock.list_profiles()
            log("Профиль импортирован: " + wiresock.profile_name_from_file(p))
            return profs
        self._run_bg("ws_import", task)

    def _ws_export(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль")
            return
        p = filedialog.asksaveasfilename(title="Экспорт профиля", defaultextension=".conf", filetypes=[("WireGuard conf", "*.conf")])
        if not p:
            return
        def task(log):
            if not self._ensure_profile_imported(prof, log):
                log("Профиль " + prof + " не найден в WireSock и автоимпорт не удался. Нажмите \u00abИмпортировать в WireSock\u00bb или \u00abОбновить список\u00bb.")
                return None
            out = wiresock.export_profile(prof, p)
            if out:
                log(out)
            log("Экспортировано: " + p)
            return True
        self._run_bg("ws_export", task)

    def _ws_delete(self):
        prof = self.ws_profile_var.get().strip()
        if not prof:
            messagebox.showwarning(__app_name__, "Выберите профиль")
            return
        if not messagebox.askyesno(__app_name__, "Удалить профиль WireSock: " + prof + "?"):
            return
        def task(log):
            out = wiresock.delete_profile(prof)
            if out:
                log(out)
            return wiresock.list_profiles()
        self._run_bg("ws_delete", task)

    def _warp_browse(self):
        p = filedialog.askopenfilename(title="WARP conf", filetypes=[("WireGuard conf", "*.conf"), ("All", "*.*")])
        if p:
            self.warp_file_var.set(p)
            self.s["warp_last_file"] = p
            settings_mod.save(self.s)

    def _warp_dns_key(self):
        label = self.warp_dns_combo.get()
        for k, v in warp.DNS_PRESET_LABELS.items():
            if v == label:
                return k
        return "cloudflare"

    def _warp_routing_key(self):
        label = self.warp_rout_combo.get()
        for k, v in warp.ROUTING_LABELS.items():
            if v == label:
                return k
        return "all"

    def _warp_dns_toggled(self):
        self.warp_dns_entry.configure(state="normal" if self._warp_dns_key() == "custom" else "disabled")
        if self._warp_dns_key() == "cloudflare_v4" or self._warp_dns_key().startswith("geohide_"):
            self.warp_ipv6_var.set(False)

    def _warp_routing_toggled(self):
        self.warp_allowed_entry.configure(state="normal" if self._warp_routing_key() == "custom" else "disabled")

    def _warp_collect_options(self):
        try:
            mtu = int((self.warp_mtu_var.get() or "1280").strip())
        except Exception:
            mtu = 1280
        try:
            ka = int((self.warp_ka_var.get() or "25").strip())
        except Exception:
            ka = 25
        opts = {
            "dns_preset": self._warp_dns_key(),
            "dns_custom": self.warp_dns_custom_var.get().strip(),
            "ipv6": bool(self.warp_ipv6_var.get()),
            "mtu": mtu,
            "routing": self._warp_routing_key(),
            "allowed_ips_custom": self.warp_allowed_var.get().strip(),
            "endpoint": self.warp_endpoint_var.get().strip(),
            "keepalive_enabled": bool(self.warp_ka_on_var.get()),
            "keepalive": ka,
            "preshared_key": self.warp_psk_var.get().strip(),
            "dpi_preset": self._warp_dpi_key(),
        }
        # persist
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
        label = self.warp_dpi_var.get()
        for k, v in warp.DPI_PRESET_LABELS.items():
            if v == label:
                return k
        return "off"

    def _warp_generate(self):
        name = (self.warp_name_var.get().strip() or "warp").replace(" ", "_")
        out = paths.warp_dir() / (name + ".conf")
        try:
            opts = self._warp_collect_options()
            warp.normalize_options(opts)
        except warp.WarpError as exc:
            messagebox.showwarning(__app_name__, str(exc))
            return
        except Exception as exc:
            messagebox.showwarning(__app_name__, str(exc))
            return
        def task(log):
            meta = warp.generate(out, log=log, opts=opts)
            return meta
        self._run_bg("warp_generate", task)

    def _warp_import(self):
        p = self.warp_file_var.get().strip()
        if not p or not Path(p).exists():
            messagebox.showwarning(__app_name__, "Сначала сгенерируйте или выберите .conf")
            return
        def task(log):
            out = wiresock.import_profile(p)
            if out:
                log(out)
            return wiresock.list_profiles()
        self._run_bg("ws_import", task)

    def _warp_connect(self):
        p = self.warp_file_var.get().strip()
        if not p or not Path(p).exists():
            messagebox.showwarning(__app_name__, "Сначала сгенерируйте или выберите .conf")
            return
        prof = wiresock.profile_name_from_file(p)
        self.ws_profile_var.set(prof)
        self._ws_save_opts()
        _opts = self._capture_ui_state()["ws_opts"]
        def task(log):
            profs = wiresock.list_profiles()
            if prof not in profs:
                log("Профиль отсутствует — импортирую " + p)
                out = wiresock.import_profile(p)
                if out:
                    log(out)
            log("WireSock connect: " + prof)
            out = wiresock.connect(prof, log_level=_opts.get("log_level"),
                                     lac=bool(_opts.get("lac")),
                                     network_lock=_opts.get("network_lock"))
            if out:
                log(out)
            log(wiresock.status_text())
            return prof
        self._run_bg("ws_connect", task)


    # ---------- Diagnostics tab ----------
    def _build_diag(self, nb):
        f = self._scrollable_tab("Диагностика")
        br = ttk.Frame(f)
        br.pack(fill="x", pady=(0, 6))
        ttk.Button(br, text="Запустить диагностику", command=lambda: self._diag_run(False)).pack(side="left", padx=3)
        ttk.Button(br, text="Диагностика + исправления", command=lambda: self._diag_run(True)).pack(side="left", padx=3)
        ttk.Button(br, text="Очистить кэш Discord", command=self._diag_clear_discord).pack(side="left", padx=3)
        ttk.Button(br, text="Открыть папку логов", command=lambda: open_path(paths.logs_dir())).pack(side="left", padx=3)
        self.diagtxt = tk.Text(f, wrap="word", state="disabled", bg="#0D1622", fg="#d9efff", insertbackground="#d9efff", selectbackground="#155E75", selectforeground="#ffffff", relief="flat", font=("Consolas", 9))
        sb = ttk.Scrollbar(f, command=self.diagtxt.yview)
        self.diagtxt.configure(yscrollcommand=sb.set)
        self.diagtxt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        ttk.Label(f, text="Исправления: TCP timestamps, удаление зависшего WinDivert и конфликтующих служб обхода.").pack(anchor="w")

    def _diag_run(self, fix):
        def task(log):
            res = diag.run_diagnostics(fix=fix)
            report = diag.format_report(res)
            self.q.put(("diag", report))
            return report
        self._run_bg("diag_fix" if fix else "diag", task)

    def _diag_clear_discord(self):
        def task(log):
            for m in diag.clear_discord_cache():
                log(m)
            return True
        self._run_bg("discord_cache", task)

    def _set_diag_text(self, text):
        self.diagtxt.configure(state="normal")
        self.diagtxt.delete("1.0", "end")
        self.diagtxt.insert("1.0", text)
        self.diagtxt.configure(state="disabled")

    # ---------- result routing ----------
    def _sync_from_settings(self):
        try:
            self.gc_engine_var.set(self.s.get("gc_engine") or "zapret2")
        except Exception:
            pass

    def _on_result(self, name, val):
        if name == "app_update":
            try:
                res = val if isinstance(val, dict) else {}
                latest = str(res.get("latest") or "").strip()
                url = str(res.get("url") or appupdate.RELEASES_URL).strip()
                if latest and res.get("newer"):
                    self.s["app_update_last_seen"] = latest
                    skip = str(self.s.get("app_update_skip_version") or "").strip()
                    if skip and not appupdate.is_newer(latest, skip):
                        self._log("KizilBypass %s уже доступен, но вы выбрали «Пропустить эту версию». Ссылка: %s" % (latest, url))
                        return
                    choice = messagebox.askyesno(
                        "Доступно обновление KizilBypass",
                        "Доступна новая версия KizilBypass %s. Установлена v%s." % (latest, __version__),
                    )
                    if choice:
                        try:
                            webbrowser.open(url)
                        except Exception as exc:
                            self._log("Не удалось открыть релиз автоматически: %s. Ссылка: %s" % (exc, url))
                    else:
                        if messagebox.askyesno("Пропустить эту версию?", "Больше не предлагать версию %s?" % latest):
                            self.s["app_update_skip_version"] = latest
                            settings_mod.save(self.s)
                            self._log("Проверка обновлений: версия %s пропущена пользователем." % latest)
                            return
                    self.s["app_update_last_seen"] = latest
                    settings_mod.save(self.s)
            except Exception as exc:
                try:
                    self._log("Проверка обновлений: не удалось показать диалог: %s" % str(exc)[:300])
                except Exception:
                    pass
            return
        if name in ("zapret_start", "zapret_install", "zapret_remove"):
            self._refresh_status()
        elif name in ("ipset_cycle", "ipset_update"):
            try:
                self.ipset_label.set("IPSet фильтр: " + str(val))
            except Exception:
                pass
        elif name in ("ws_list", "ws_import", "ws_delete"):
            try:
                profs = val if isinstance(val, list) else []
                self.ws_combo.configure(values=profs)
                cur = self.ws_profile_var.get().strip()
                if cur not in profs and profs:
                    self.ws_profile_var.set(profs[0])
            except Exception:
                pass
        elif name == "ws_connect":
            try:
                if val:
                    self.ws_profile_var.set(str(val))
            except Exception:
                pass
        elif name == "warp_generate":
            try:
                fpath = val.get("file") if isinstance(val, dict) else ""
                if fpath:
                    self.warp_file_var.set(fpath)
                    self.s["warp_last_file"] = fpath
                    self.s["warp_profile_name"] = Path(fpath).stem
                    settings_mod.save(self.s)
                    self.ws_profile_var.set(Path(fpath).stem)
                self._log("WARP готов: профиль ещё не импортирован. Кнопки работы с профилем импортируют его автоматически, либо нажмите \u00abИмпортировать в WireSock\u00bb.")
            except Exception:
                pass
        elif name == "goodcheck":
            try:
                self.btn_gc_run.configure(state="normal")
                self.btn_gc_stop.configure(state="disabled")
                self.gc_status_var.set("Проверка завершена")
                self._gc_best = (val.get("best") or []) if isinstance(val, dict) else []
                if val.get("log_path"):
                    self._log("GoodCheck лог: " + str(val["log_path"]))
            except Exception:
                pass
        elif name == "fake_discord" or name == "fake_game":
            self._fake_refresh()
        elif name in ("ws_install", "ws_uninstall", "ws_check", "ws_external"):
            self._ws_emb_refresh()
        elif name in ("ws_dpi_read", "ws_mask_read"):
            try:
                if isinstance(val, dict):
                    self._ws_dpi_fill(val)
                    for kk, var in (("Id", "mask_id_var"), ("Ip", "mask_ip_var"), ("Ib", "mask_ib_var")):
                        if val.get(kk) and hasattr(self, var):
                            getattr(self, var).set(str(val[kk]))
            except Exception:
                pass
        elif name == "ws_svc_read":
            try:
                if isinstance(val, dict):
                    m = {
                        "VirtualAdapterMode": "ws_virtual_adapter",
                        "BypassLanTraffic": "ws_bypass_lan",
                        "EnableKillSwitch": "ws_killswitch",
                        "KillSwitchPreserveLock": "ws_killswitch_preserve",
                        "EnableSplitTunnelingGlobally": "ws_split_global",
                        "OverrideSplitTunnelingSettings": "ws_split_override",
                        "OverrideJunkPacketsSettings": "ws_junk_override",
                        "EnableJunkPackets": "ws_enable_junk",
                        "TCPSocketTermination": "ws_tcp_termination",
                        "Reconnect": "ws_reconnect",
                        "AutoConnect": "ws_autoconnect",
                        "GracefulShutdownVPN": "ws_graceful_shutdown",
                    }
                    for sk, lk in m.items():
                        if lk in self.ws_svc_vars and sk in val:
                            self.ws_svc_vars[lk].set(str(val[sk]).strip().lower() == "true")
                    for lk in ("ws_jc", "ws_jd", "ws_jmin", "ws_jmax", "ws_junk_id", "ws_junk_ip", "ws_junk_ib", "ws_allowed_ips", "ws_disallowed_ips", "ws_allowed_apps", "ws_disallowed_apps", "ws_endpoint_address", "ws_connection_timeout"):
                        sk = lk.replace("ws_", "")
                        mp = {"jc": "Jc", "jd": "Jd", "jmin": "Jmin", "jmax": "Jmax", "junk_id": "Id", "junk_ip": "Ip", "junk_ib": "Ib", "allowed_ips": "AllowedIPs", "disallowed_ips": "DisallowedIPs", "allowed_apps": "AllowedApps", "disallowed_apps": "DisallowedApps", "endpoint_address": "EndpointAddress", "connection_timeout": "ConnectionTimeout"}
                        key = mp.get(lk[3:], lk)
                        if lk in self.ws_svc_vars and key in val:
                            self.ws_svc_vars[lk].set(str(val[key]))
                    for kk, _vn in (("Id", "mask_id_var"), ("Ip", "mask_ip_var"), ("Ib", "mask_ib_var")):
                        if val.get(kk) and hasattr(self, _vn):
                            getattr(self, _vn).set(str(val[kk]))
            except Exception:
                pass
        elif name == "combined_probe":
            try:
                self.btn_combined_probe_stop.configure(state="disabled")
                self.combined_status_var.set("Совместное прощупывание завершено")
            except Exception:
                pass
            self._refresh_status()
        elif name == "ws_probe":
            try:
                self.btn_probe_stop.configure(state="disabled")
                self.ws_probe_status_var.set("Прощупывание DPI завершено")
            except Exception:
                pass
        elif name in ("simple_start", "simple_stop"):
            try:
                self.simple_busy = False
                self._simple_probe_running = False
                self._simple_probe_live_clear()
                self._simple_busy_since = 0.0
                # Bootstrap мог выбрать/создать профиль в фоне — синхронизируем
                # комбобокс/настройки на главном потоке.
                _prof = (val or {}).get("prof") or ""
                if _prof:
                    try:
                        self.s["warp_profile_name"] = _prof
                    except Exception:
                        pass
                    try:
                        if hasattr(self, "ws_profile_var"):
                            self.ws_profile_var.set(_prof)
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
                        # Подтверждаем выбор только после успешного старта:
                        # повторное ВКЛ прочитает ровно этот способ.
                        self._simple_save_choice(_z, _k if _k is not None else "", _kind)
                    self._simple_set_status("Обход включён: %s" % combined.describe_resolved(self._simple_resolved_for(_z or "", _k or "")))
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
                        if hasattr(self, "ws_profile_var"):
                            self.ws_profile_var.set(_prof)
                        settings_mod.save(self.s)
                    except Exception:
                        pass
                self.simple_busy = False
                self._simple_probe_running = False
                self._simple_probe_live_clear()
                self._simple_busy_since = 0.0
                try:
                    self.btn_simple_probe.configure(text="Проверить способы")
                except Exception:
                    pass
                try:
                    self.btn_simple_probe_stop.configure(state="disabled")
                except Exception:
                    pass
                if isinstance(val, dict) and val.get("best_label"):
                    self.simple_state = "on"
                    self._simple_set_status(self._simple_best_text())
                    _res = val.get("results") or {}
                    _tot = len(_res)
                    if _tot:
                        self._simple_progress_set(_tot, _tot)
                else:
                    self.simple_state = "off"
                    self._simple_set_status("Проверка не дала результата — см. лог")
                self._simple_paint()
            except Exception:
                pass
            self._refresh_status()
        elif name in ("combined_status", "mode_start", "mode_stop", "combined_start", "combined_stop", "combined_check"):
            try:
                self.combined_status_var.set(self._format_combined(val))
            except Exception:
                pass
            if name != "combined_status":
                self._refresh_status()
        elif name == "header_status":
            try:
                if isinstance(val, dict):
                    self._set_header_status(val)
                    try:
                        self.combined_status_var.set(self._format_combined(val))
                    except Exception:
                        pass
                    # Фактическое состояние VPN для блокировки «Проверить способы»:
                    # WireSock подключён или zapret работает (служба/вручную).
                    self._header_ws_connected = bool(val.get("ws_connected"))
                    self._header_z_running = bool(val.get("z_manual") or val.get("z_proc") or (val.get("z_installed") and val.get("z_state") == "RUNNING"))
                    # Пассивная синхронизация тумблера/статуса с фактом:
                    # VPN мог подняться/упасть вручную или извне — простой
                    # режим не должен врать, что всё выключено.
                    self._simple_sync_passive()
                    self._simple_probe_refresh()
            except Exception:
                pass

    def _simple_arm_watchdog(self):
        """Взводит сторожевой таймер busy-состояния (выкл/вкл/проверка).

        Если фоновая задача не вернулась за 90 с (или вернулась криво),
        _simple_sync_passive снимет зависание по факту из шапки. Без
        сторожа зависший disconnect оставлял тумблер в «выключении...»
        навсегда, потому что passive-sync busy не трогает.
        """
        import time as _t
        self._simple_busy_since = _t.time()
        try:
            self.root.after(90000, self._simple_watchdog_fire)
        except Exception:
            pass

    def _simple_watchdog_fire(self):
        try:
            if not getattr(self, "simple_busy", False) and getattr(self, "simple_state", "off") != "busy":
                return
            import time as _t
            since = getattr(self, "_simple_busy_since", 0) or 0
            if since and (_t.time() - since) < 85:
                return
            actual_on = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False))
            self._log("Самостоятельный режим: операция не завершилась за 90 с — снимаю busy по фактическому состоянию шапки")
            self.simple_busy = False
            self._simple_probe_running = False
            self._simple_probe_live_clear()
            self._simple_busy_since = 0.0
            self.simple_state = "on" if actual_on else "off"
            self._simple_set_status("VPN включён" if actual_on else "VPN выключен")
            self._simple_paint()
        except Exception:
            pass

    def _simple_sync_passive(self):
        """Пассивно приводит простой режим к фактическому состоянию VPN.

        Вызывается из header_status (каждые 5 с + после ручных операций).
        Не трогает busy-состояния (идёт своя операция, сторожевой таймер
        снимет её через 90 с), пока операция идёт < 90 с. Если факт
        расходится с simple_state — перекрашиваем тумблер и обновляем
        статус под факт.
        """
        try:
            if getattr(self, "_simple_probe_running", False):
                return
            if getattr(self, "simple_busy", False) or getattr(self, "simple_state", "off") == "busy":
                import time as _t
                since = getattr(self, "_simple_busy_since", 0) or 0
                if since and (_t.time() - since) >= 90:
                    actual_on = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False))
                    self._log("Самостоятельный режим: busy дольше 90 с — привожу к факту (VPN %s)" % ("включён" if actual_on else "выключен"))
                    self.simple_busy = False
                    self._simple_probe_running = False
                    self._simple_probe_live_clear()
                    self._simple_busy_since = 0.0
                    self.simple_state = "on" if actual_on else "off"
                    self._simple_set_status("VPN включён" if actual_on else "VPN выключен")
                    self._simple_paint()
                return
            actual_on = bool(getattr(self, "_header_ws_connected", False) or getattr(self, "_header_z_running", False))
            shown_on = getattr(self, "simple_state", "off") == "on"
            if actual_on and not shown_on:
                self.simple_state = "on"
                self._simple_paint()
                zapret, ws_key, kind = self._simple_readout()
                self._simple_set_status("VPN включён: %s" % combined.describe_resolved(self._simple_resolved_for(zapret, ws_key)))
            elif shown_on and not actual_on:
                self.simple_state = "off"
                self._simple_paint()
                self._simple_set_status("VPN выключён")
        except Exception:
            pass

    def _header_tick(self):
        # Периодическое обновление шапки: DPI Zapret/WireSock + WireSock.
        # Безопасно в обоих режимах (simple/manual) — шапка видна всегда.
        try:
            self._refresh_status()
        except Exception:
            pass
        try:
            self.root.after(5000, self._header_tick)
        except Exception:
            pass

    def _on_error(self, name, tb):
        if name == "goodcheck":
            try:
                self.btn_gc_run.configure(state="normal")
                self.btn_gc_stop.configure(state="disabled")
            except Exception:
                pass
        if name.startswith("diag"):
            try:
                self._set_diag_text("Ошибка диагностики:\n" + tb)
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
                    self.btn_simple_probe.configure(text="Проверить способы")
                except Exception:
                    pass
                self._simple_paint()
                self.btn_simple_probe_stop.configure(state="disabled")
            except Exception:
                pass
        if name == "combined_probe":
            try:
                self.btn_combined_probe_stop.configure(state="disabled")
                self.combined_status_var.set("Ошибка совместного прощупывания")
            except Exception:
                pass
        if name == "ws_probe":
            try:
                self.btn_probe_stop.configure(state="disabled")
                self.ws_probe_status_var.set("Ошибка прощупывания DPI")
            except Exception:
                pass

    def _handle_diag_queue(self, report):
        self._set_diag_text(report)


def main():
    try:
        _probe = singleinstance.TcpShowServer(lambda: None)
        if singleinstance.notify_existing_tcp(_probe.port, timeout=1.2):
            return
    except Exception:
        pass
    root = tk.Tk()
    app = App(root) # noqa: F841
    root.mainloop()


if __name__ == "__main__":
    main()




