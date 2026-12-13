# -*- coding: utf-8 -*-
"""Объединённый DPI-режим Zapret + WireSock.

Единая точка входа для совместного запуска: пресеты связывают
стратегию Zapret (winws2) и DPI-профиль WireSock, порядок запуска
фиксирован (сначала WireSock: DPI-маска + connect; потом Zapret:
endpoint туннеля заранее добавляется в ipset-exclude-user, чтобы
winws2 не пытался «чинить» сам туннельный UDP-трафик), а probe
работает на клоне профиля и в finally восстанавливает исходное
состояние (подключение WireSock и Zapret). Модуль не зависит от
Tkinter: запуск winws2/UI-колбэки передаются вызывающим (gui.py).
"""

import socket
import tempfile
import time
from pathlib import Path

from . import exclusions, goodcheck, warp, wiresock, zapret_mgr
from .util import is_admin, process_running, run_capture

# zapret: "" = не трогать, "off" = остановить, "__strategy__" = из настроек,
# иначе имя файла general*.bat. ws_key: "" = не трогать,
# "__current__" = пресет из настроек ws_dpi_preset (+переопределения сбора UI).
_PRESET_DEFS = {
    "auto": {"label": "Как сейчас: Zapret из вкладки + текущий WS-DPI", "zapret": "", "ws_key": "__current__"},
    "off": {"label": "Выкл: Zapret стоп, WS-DPI пустой", "zapret": "off", "ws_key": "off"},
    "zapret_only": {"label": "Только Zapret (WireSock не трогать)", "zapret": "__strategy__", "ws_key": ""},
    "wiresock_only": {"label": "Только WireSock (Zapret стоп)", "zapret": "off", "ws_key": "__current__"},
    "both_general_masque": {"label": "Вместе: general.bat + WS masque", "zapret": "general.bat", "ws_key": "masque"},
    "both_general_full": {"label": "Вместе: general.bat + WS full", "zapret": "general.bat", "ws_key": "full"},
    "both_general_plain": {"label": "Вместе: general.bat, WS без DPI", "zapret": "general.bat", "ws_key": "off"},
    "both_alt_masque": {"label": "Вместе: general (ALT) + WS masque", "zapret": "general (ALT).bat", "ws_key": "masque"},
    "both_yandex": {"label": "Вместе: general.bat + WS yandex_quic", "zapret": "general.bat", "ws_key": "yandex_quic"},
    "both_max": {"label": "Вместе: general.bat + WS MAX STUN", "zapret": "general.bat", "ws_key": "max_stun"},
    "both_vkvideo": {"label": "Вместе: general.bat + WS VK Video QUIC", "zapret": "general.bat", "ws_key": "vkvideo"},
    "max_only": {"label": "Только WireSock: MAX STUN (Zapret стоп)", "zapret": "off", "ws_key": "max_stun"},
    "vkvideo_only": {"label": "Только WireSock: VK Video QUIC (Zapret стоп)", "zapret": "off", "ws_key": "vkvideo"},
}
PRESET_ORDER = tuple(_PRESET_DEFS.keys())
PRESET_LABELS = {k: v["label"] for k, v in _PRESET_DEFS.items()}


def preset_key_by_label(label):
    for k, v in PRESET_LABELS.items():
        if v == label:
            return k
    return "auto"


def resolve_preset(preset_key, settings=None, ws_dpi_override=None):
    """({key,label,zapret,ws_dpi,ws_key}) по ключу пресета и настройкам."""
    s = settings or {}
    key = preset_key if preset_key in _PRESET_DEFS else "auto"
    defn = _PRESET_DEFS[key]
    zap = defn["zapret"]
    if zap == "__strategy__":
        zap = s.get("strategy") or "general.bat"
    ws_key = defn["ws_key"]
    ws_dpi = None
    ws_key_resolved = ws_key
    if ws_key == "__current__":
        ws_key_resolved = s.get("ws_dpi_preset") or "full"
        ws_dpi = dict(warp.DPI_PRESETS.get(ws_key_resolved, {}))
        if ws_dpi_override:
            ws_dpi.update(ws_dpi_override)
    elif ws_key == "":
        ws_dpi = None
    else:
        ws_dpi = dict(warp.DPI_PRESETS.get(ws_key, {}))
    zap_on = zap not in (None, "", "off")
    if zap_on and ws_dpi is not None:
        # Полная взаимозаменяемость DPI: включённый Zapret полностью
        # заменяет DPI механизм WireSock. В профиль пишется пустой DPI,
        # чтобы S/J/H/Id и служебные таймеры туннеля не дублировали работу winws2.
        ws_dpi = {}
        ws_key_resolved = "off"
    return {"key": key, "label": defn["label"], "zapret": zap,
            "ws_dpi": ws_dpi, "ws_key": ws_key_resolved}


def describe_resolved(resolved):
    if not isinstance(resolved, dict):
        return "(пустой пресет)"
    zap = resolved.get("zapret")
    zap_txt = {"": "не трогать", "off": "стоп", None: "не трогать"}.get(zap, zap)
    ws_dpi = resolved.get("ws_dpi")
    if ws_dpi is None:
        ws_txt = "не трогать"
    elif not ws_dpi:
        ws_txt = "пустой (без DPI)"
    else:
        ws_txt = "%s (%s)" % (resolved.get("ws_key") or "?", ", ".join(sorted(ws_dpi.keys())))
    return "Пресет: %s | Zapret: %s | WireSock DPI: %s" % (
        resolved.get("label") or resolved.get("key") or "?", zap_txt, ws_txt)


def _endpoint_host(endpoint):
    ep = str(endpoint or "").strip()
    if not ep:
        return ""
    if ep.startswith("["):
        m = ep.split("]", 1)
        return m[0].strip("[") if m else ep
    return ep.rsplit(":", 1)[0] if ":" in ep else ep


def check_conflicts(settings, resolved, ws_profile="", endpoint=None,
                      zapret_manual_running=False):
    """Предупреждения о конфликтах совместного запуска (только чтение)."""
    s = settings or {}
    out = []
    zap = (resolved or {}).get("zapret")
    ws_dpi = (resolved or {}).get("ws_dpi")
    zap_on = zap not in ("", "off", None)
    ws_on = ws_dpi is not None
    if zap_on and ws_dpi is not None and not ws_dpi:
        out.append("WireSock DPI пустой: маскировку целиком делает Zapret, туннель идёт обычным WireGuard.")
    if not zap_on and (ws_dpi is None or not ws_dpi) and zap == "off":
        out.append("Zapret останавливается, а WireSock DPI пустой/не трогается: DPI-обхода может не остаться.")
    try:
        installed = zapret_mgr.service_installed()
    except Exception:
        installed = False
    if installed and zapret_manual_running:
        out.append("Установлена служба zapret И запущен ручной winws2: два драйвера WinDivert конфликтуют.")
    if installed and zap_on:
        try:
            reg = zapret_mgr.current_strategy_from_registry()
        except Exception:
            reg = None
        if reg and Path(str(zap)).stem.lower() != str(reg).strip().lower():
            out.append("Служба zapret сейчас со стратегией %s, а пресет хочет %s: служба будет переустановлена (нужен админ)." % (reg, zap))
    if zap_on and installed and not is_admin():
        out.append("Права администратора не получены: переустановка службы zapret недоступна, будет использован текущий режим запуска.")
    host = _endpoint_host(endpoint)
    if zap_on and host and ws_on:
        try:
            if not zapret_mgr.endpoint_excluded(host):
                out.append("Endpoint WireSock %s ещё не в ipset-exclude-user: перед запуском Zapret он будет добавлен автоматически." % host)
        except Exception:
            pass
    if ws_on and ws_profile:
        try:
            if wiresock.is_connected():
                cur = wiresock._active_profile_name()
                if cur and cur != ws_profile:
                    out.append("Сейчас подключён другой профиль WireSock (%s): совместный запуск переключит на %s." % (cur, ws_profile))
        except Exception:
            pass
    return out


def _zapret_is_running(manual_running=None):
    try:
        if manual_running is not None and bool(manual_running()):
            return True
    except Exception:
        pass
    try:
        if process_running("winws2.exe"):
            return True
    except Exception:
        pass
    try:
        return zapret_mgr.service_installed() and zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) == "RUNNING"
    except Exception:
        return False


def _working_base(log, manual_running=None):
    """Что уже работает на машине прямо сейчас, без остановки.

    Возвращает (zapret_on, ws_connected, ws_active). Это база для
    взаимной проверки: работающий Zapret остаётся базой для WireSock,
    работающий WireSock остаётся базой для Zapret.
    """
    zap_on = _zapret_is_running(manual_running)
    ws_conn = False
    ws_active = None
    try:
        ws_conn = bool(wiresock.is_connected())
    except Exception:
        ws_conn = False
    if ws_conn:
        try:
            ws_active = wiresock._active_profile_name()
        except Exception:
            ws_active = None
    return zap_on, ws_conn, ws_active


def _ws_busy():
    try:
        return bool(wiresock.is_connected() or wiresock.is_connecting())
    except Exception:
        return False


def _ws_force_clean(log, quiet=False):
    """Жёстко очистить туннель клона перед кандидатом.

    Обычный путь «if is_connected: disconnect» не видит зависший статус
    «Устанавливается соединение»: is_connected()=False, disconnect не
    зовётся, следующий connect вечно отвечает «Другое подключение уже
    выполняется». Здесь disconnect зовётся безусловно через
    wiresock.force_disconnect, пока статус не станет чистым.
    """
    try:
        if not _ws_busy():
            return True
    except Exception:
        return True
    if not quiet:
        log("probe: WireSock занят (подключён/устанавливается) — жёсткая очистка перед кандидатом")
    try:
        return bool(wiresock.force_disconnect(log=log, wait_s=15))
    except Exception as exc:
        if not quiet:
            log("probe: жёсткая очистка WireSock не удалась: %s" % str(exc)[:220])
        return False


WHITELIST_PROBE_URLS = [
    "https://max.ru",
    "https://web.max.ru",
    "https://vk.ru",
    "https://ya.ru",
    "https://mail.ru",
]


def _prestart_stop_all(log, manual_stop=None, manual_running=None, quiet=False, keep_zapret=False, keep_wiresock=False):
    """Предстартовая зачистка перед включением VPN и перед probe.

    По умолчанию останавливается всё живое: ручной winws2, служба
    Zapret и текущий туннель WireSock. Если вызывающий явно просит
    keep_zapret или keep_wiresock, уже работающая часть не трогается
    и используется как база для проверки второй части.
    Службы Windows при этом не останавливаются и не переустанавливаются.
    """
    moved = False
    if keep_zapret:
        try:
            if _zapret_is_running(manual_running) and not quiet:
                log("Предстарт: Zapret уже работает — использую его как базу, не останавливаю")
        except Exception:
            pass
    else:
        try:
            if _stop_zapret(log, manual_stop, manual_running, quiet=quiet):
                moved = True
                if not quiet:
                    log("Предстарт: Zapret остановлен (ручной процесс и служба)")
        except Exception as exc:
            log("Предстарт: остановка Zapret: %s" % str(exc)[:220])
    if keep_wiresock:
        try:
            if wiresock.is_connected() and not quiet:
                log("Предстарт: WireSock уже подключён — использую его как базу, не отключаю")
        except Exception:
            pass
        return moved
    # Чистим и зависшее «устанавливается соединение»: по одному
    # is_connected() такое состояние не видно, а connect после него
    # вечно отвечает «Другое подключение уже выполняется».
    try:
        if _ws_busy():
            if wiresock.force_disconnect(log=log, wait_s=15):
                moved = True
                if not quiet:
                    log("Предстарт: WireSock отключён (жёсткая очистка)")
            elif not quiet:
                log("Предстарт: WireSock не очистился за 15 с — статус всё ещё занят")
        elif not quiet:
            log("Предстарт: WireSock не подключён, disconnect не нужен")
    except Exception as exc:
        log("Предстарт: проверка WireSock не удалась (%s) — туннель не трогаю" % str(exc)[:220])
    return moved


def _stop_zapret(log, manual_stop=None, manual_running=None, quiet=False):
    moved = False
    try:
        running = bool(manual_running()) if manual_running else False
    except Exception:
        running = False
    if running and manual_stop is not None:
        try:
            manual_stop()
            if not quiet:
                log("Объединённый режим: ручной winws2 остановлен")
            moved = True
        except Exception as exc:
            log("Объединённый режим: не удалось остановить ручной winws2: %s" % exc)
    try:
        if zapret_mgr.service_installed() and zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) == "RUNNING":
            zapret_mgr.stop_service_sc(log=log)
            moved = True
    except Exception as exc:
        log("Объединённый режим: остановка службы zapret: %s" % exc)
    return moved


def _start_zapret(log, strategy, zapret_mode="auto", manual_start=None,
                    manual_stop=None, manual_running=None):
    """Запускает Zapret выбранным способом. Возвращает короткую метку режима."""
    if strategy in (None, ""):
        log("Объединённый режим: Zapret не трогаю")
        return "untouched"
    if strategy == "off":
        _stop_zapret(log, manual_stop, manual_running)
        log("Объединённый режим: Zapret остановлен")
        return "off"
    mode = (zapret_mode or "auto").lower()
    if mode == "manual":
        try:
            if zapret_mgr.service_installed() and zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) == "RUNNING":
                log("Объединённый режим: режим manual — останавливаю службу zapret")
                zapret_mgr.stop_service_sc(log=log)
        except Exception as exc:
            log("Объединённый режим: служба zapret перед manual: %s" % exc)
        if manual_start is None:
            raise RuntimeError("manual_start callback не передан (GUI запускает winws2)")
        manual_start(strategy)
        log("Объединённый режим: Zapret запущен вручную: %s" % strategy)
        return "manual"
    if mode == "service":
        if not is_admin():
            log("Объединённый режим: режим service, но нет прав администратора — fallback на ручной запуск")
            if manual_start is None:
                raise RuntimeError("Нет админа и не передан manual_start")
            manual_start(strategy)
            return "manual-fallback"
        log(zapret_mgr.install_service(strategy, _SETTINGS_HOLDER.get("settings") or {}))
        return "service"
    # auto: служба (если установлена), иначе ручной процесс
    if zapret_mgr.service_installed():
        reg = zapret_mgr.current_strategy_from_registry()
        if reg and Path(str(strategy)).stem.lower() != str(reg).strip().lower():
            if is_admin():
                log(zapret_mgr.install_service(strategy, _SETTINGS_HOLDER.get("settings") or {}))
                return "service(reinstalled)"
            log("Объединённый режим: ВНИМАНИЕ служба zapret со стратегией %s, пресет хочет %s; без админа не переустановить — запускаю службу как есть" % (reg, strategy))
        if zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) != "RUNNING":
            rc, out, err = run_capture(["sc", "start", zapret_mgr.SERVICE_NAME], timeout=30)
            log("Объединённый режим: sc start zapret rc=%s %s" % (rc, (out or err).strip()[:200]))
        else:
            log("Объединённый режим: служба zapret уже запущена")
        return "service"
    if manual_running is not None:
        try:
            if manual_running():
                log("Объединённый режим: winws2 уже запущен вручную")
                return "already"
        except Exception:
            pass
    if manual_start is None:
        raise RuntimeError("manual_start callback не передан (GUI запускает winws2)")
    manual_start(strategy)
    log("Объединённый режим: Zapret запущен вручную: %s" % strategy)
    return "manual"


_SETTINGS_HOLDER = {}


def _start_wiresock(log, profile, ws_dpi, ws_opts=None, ensure_imported=None):
    if ws_dpi is None:
        log("Объединённый режим: WireSock (DPI и подключение) не трогаю")
        return "untouched"
    prof = (profile or "").strip()
    if not prof:
        log("Объединённый режим: профиль WireSock не выбран — пропуск WireSock")
        return "no-profile"
    if ensure_imported is not None:
        try:
            ok = ensure_imported(prof, log)
        except Exception as exc:
            log("Объединённый режим: проверка/импорт профиля %s: %s" % (prof, exc))
            ok = False
        if not ok:
            log("Объединённый режим: профиль %s не найден в WireSock, автоимпорт не удался" % prof)
            return "no-import"
    wiresock.guard(log=log)
    try:
        if wiresock.is_connected() and wiresock._active_profile_name() == prof:
            log("Объединённый режим: отключаю %s перед сменой DPI (переподключу после)" % prof)
            wiresock.disconnect()
            time.sleep(1)
    except Exception as exc:
        log("Объединённый режим: отключение перед DPI: %s" % exc)
    wiresock.set_profile_dpi(prof, dict(ws_dpi or {}), replace=True)
    log("Объединённый режим: WireSock DPI применён к профилю %s: %s" % (prof, sorted((ws_dpi or {}).keys()) or "(пусто)"))
    kw = {}
    if ws_opts:
        if ws_opts.get("log_level"):
            kw["log_level"] = ws_opts["log_level"]
        kw["lac"] = bool(ws_opts.get("lac"))
        if ws_opts.get("network_lock"):
            kw["network_lock"] = ws_opts["network_lock"]
    log("Объединённый режим: подключаю WireSock %s…" % prof)
    out = wiresock.connect(prof, **kw)
    if out:
        log(out)
        try:
            
            log("Объединённый режим: WireSock статус: %s" % wiresock.status_text().replace(chr(13), "").replace(chr(10), " | "))
        except Exception as exc:
            log("Объединённый режим: статус WireSock не получен: %s" % exc)
        return "connected"
    log("Объединённый режим: WireSock connect вернул пустой ответ (CLI молчит)")
    return "connected?"


def start_combined(log, settings, resolved, ws_profile="", ws_opts=None,
                     zapret_mode="auto", manual_start=None, manual_stop=None,
                     manual_running=None, ensure_imported=None):
    """Порядок: 1) WireSock DPI+connect 2) endpoint в exclude 3) Zapret."""
    _SETTINGS_HOLDER["settings"] = dict(settings or {})
    resolved = resolved or {}
    endpoint = None
    prof = (ws_profile or "").strip()
    manual_now = False
    try:
        manual_now = bool(manual_running()) if manual_running else False
    except Exception:
        manual_now = False
    conflicts = []
    try:
        conflicts = check_conflicts(settings or {}, resolved, prof, endpoint=None,
                                      zapret_manual_running=manual_now)
    except Exception as exc:
        log("Объединённый режим: проверка конфликтов: %s" % exc)
    for w in conflicts:
        log("ВНИМАНИЕ (объединённый режим): " + w)
    result = {"conflicts": conflicts}
    log("Объединённый запуск: %s (Zapret mode=%s)" % (describe_resolved(resolved), zapret_mode or "auto"))
    zap_was_on, ws_was_on, _ws_active = _working_base(log, manual_running=manual_running)
    result["base_zapret_on"] = bool(zap_was_on)
    result["base_ws_on"] = bool(ws_was_on)
    strat_for_base = resolved.get("zapret")
    zap_on = strat_for_base not in (None, "", "off")
    if zap_on:
        # Zapret включён в пресете: он и есть DPI механизм. WireSock DPI
        # принудительно пустой независимо от того, что было в пресете.
        resolved = dict(resolved)
        resolved["ws_dpi"] = {}
        resolved["ws_key"] = "off"
        result["ws_dpi_replaced_by_zapret"] = True
        log("Объединённый режим: Zapret включён — DPI WireSock полностью заменён механизмом Zapret (WS-DPI пустой)")
    keep_zapret = bool(zap_was_on and zap_on)
    keep_wiresock = bool(ws_was_on and resolved.get("ws_dpi") is not None and not zap_on)
    _prestart_stop_all(log, manual_stop=manual_stop, manual_running=manual_running, keep_zapret=keep_zapret, keep_wiresock=keep_wiresock)
    try:
        excl = exclusions.apply_to_zapret(settings or {}, log=log)
        result["exclusions"] = excl
    except Exception as exc:
        log("Объединённый режим: исключения Zapret: %s" % exc)
        result["exclusions"] = {"error": str(exc)[:200]}
    # 1) WireSock
    try:
        result["ws"] = _start_wiresock(log, prof, resolved.get("ws_dpi"),
                                       ws_opts=ws_opts, ensure_imported=ensure_imported)
    except Exception as exc:
        log("Объединённый режим: WireSock ошибка: %s" % exc)
        result["ws"] = "error: %s" % exc
    if result.get("ws") in ("connected", "connected?") and prof:
        try:
            log("Объединённый режим: читаю endpoint профиля %s для исключения Zapret…" % prof)
            endpoint = wiresock.get_profile_endpoint(prof)
        except Exception:
            endpoint = None
    result["endpoint"] = endpoint
    # 2) Zapret (endpoint туннеля — в исключении ДО старта winws2)
    strat = resolved.get("zapret")
    if strat not in (None, "", "off") and endpoint:
        try:
            added = zapret_mgr.ensure_endpoint_excluded(endpoint, log=log)
            if added:
                log("Объединённый режим: endpoint WireSock добавлен в исключения Zapret: %s" % added)
        except Exception as exc:
            log("Объединённый режим: исключение endpoint %s: %s" % (endpoint, exc))
    try:
        result["zapret"] = _start_zapret(log, strat, zapret_mode=zapret_mode,
                                         manual_start=manual_start, manual_stop=manual_stop,
                                         manual_running=manual_running)
    except Exception as exc:
        log("Объединённый режим: Zapret ошибка: %s" % exc)
        result["zapret"] = "error: %s" % exc
        if not is_admin():
            log("Подсказка: запуск winws2/службы требует прав администратора (WinError 740 без админа).")
    log("Объединённый запуск завершён: Zapret=%s WireSock=%s" % (result.get("zapret"), result.get("ws")))
    return result


def stop_combined(log, manual_stop=None, manual_running=None):
    """Обратный порядок: сначала Zapret, потом туннель WireSock.

    WireSock disconnect зовём ТОЛЬКО при фактическом подключении:
    на машине только с zapret (подключённого туннеля нет) CLI-вызов
    disconnect висит/таймаутится, и простой режим навсегда остаётся
    в «выключении...». Проверка is_connected() с обработкой ошибок:
    недоступность WireSock ≠ повод висеть.
    """
    result = {}
    try:
        _stop_zapret(log, manual_stop, manual_running)
        result["zapret"] = "stopped"
    except Exception as exc:
        log("Объединённый стоп: Zapret: %s" % exc)
        result["zapret"] = "error: %s" % exc
    try:
        busy = _ws_busy()
        if busy:
            ok = wiresock.force_disconnect(log=log, wait_s=15)
            result["ws"] = "disconnected" if ok else "still-busy"
            if not ok:
                log("Объединённый стоп: WireSock не очистился за 15 с")
        else:
            log("Объединённый стоп: WireSock не подключён — disconnect не нужен")
            result["ws"] = "already-off"
    except Exception as exc:
        log("Объединённый стоп: WireSock: %s" % exc)
        result["ws"] = "error: %s" % exc
    return result


def snapshot_state(settings, ws_profile="", manual_running=None):
    snap = {"settings_strategy": (settings or {}).get("strategy") or ""}
    try:
        snap["z_installed"] = zapret_mgr.service_installed()
        snap["z_state"] = zapret_mgr.service_state(zapret_mgr.SERVICE_NAME)
    except Exception:
        snap["z_installed"] = False
        snap["z_state"] = None
    try:
        snap["z_manual"] = bool(manual_running()) if manual_running else False
    except Exception:
        snap["z_manual"] = False
    try:
        snap["z_proc"] = process_running("winws2.exe")
    except Exception:
        snap["z_proc"] = False
    snap["z_was"] = bool(snap.get("z_state") == "RUNNING" or snap.get("z_manual") or snap.get("z_proc"))
    snap["z_service_running"] = snap.get("z_state") == "RUNNING"
    reg = None
    try:
        reg = zapret_mgr.current_strategy_from_registry()
    except Exception:
        reg = None
    snap["z_registry"] = reg
    fname = ""
    if reg:
        for name in zapret_mgr.list_strategies():
            if Path(name).stem.lower() == str(reg).strip().lower():
                fname = name
                break
    snap["z_strategy_file"] = fname or snap["settings_strategy"]
    try:
        snap["ws_connected"] = wiresock.is_connected()
    except Exception:
        snap["ws_connected"] = False
    try:
        snap["ws_active"] = wiresock._active_profile_name()
    except Exception:
        snap["ws_active"] = None
    snap["ws_target"] = (ws_profile or "").strip()
    snap["ws_endpoint"] = None
    if snap["ws_target"]:
        try:
            snap["ws_endpoint"] = wiresock.get_profile_endpoint(snap["ws_target"])
        except Exception:
            snap["ws_endpoint"] = None
    return snap


def restore_snapshot(snap, log, manual_start=None, manual_stop=None, manual_running=None):
    if not isinstance(snap, dict):
        return
    # WireSock: вернуть исходное подключение (connect сам переключает профиль)
    try:
        if snap.get("ws_connected"):
            target = snap.get("ws_active") or snap.get("ws_target")
            if target:
                wiresock.guard(log=log)
                out = wiresock.connect(target, log_level="error")
                if out:
                    log("Восстановление: " + out)
                log("Восстановление WireSock: %s" % wiresock.status_text().replace(chr(13), "").replace(chr(10), " | "))
    except Exception as exc:
        log("Восстановление WireSock: %s" % exc)
    # Zapret
    try:
        if snap.get("z_service_running") and snap.get("z_installed"):
            if zapret_mgr.service_state(zapret_mgr.SERVICE_NAME) != "RUNNING":
                rc, out, err = run_capture(["sc", "start", zapret_mgr.SERVICE_NAME], timeout=30)
                log("Восстановление: sc start zapret rc=%s %s" % (rc, (out or err).strip()[:160]))
            else:
                log("Восстановление: служба zapret уже запущена")
        elif snap.get("z_was"):
            strat = snap.get("z_strategy_file") or ""
            already = False
            try:
                already = bool(manual_running()) if manual_running else False
            except Exception:
                already = False
            if not already and strat and manual_start is not None:
                manual_start(strat)
                log("Восстановление: Zapret запущен вручную: %s" % strat)
        else:
            _stop_zapret(log, manual_stop, manual_running, quiet=True)
            log("Восстановление: Zapret возвращён в выключенное состояние")
    except Exception as exc:
        log("Восстановление Zapret: %s" % exc)


def candidates_ws_axis(zapret_strategy, ws_keys=None):
    keys = list(ws_keys) if ws_keys else list(warp.DPI_PROBE_ORDER)
    out = []
    for k in keys:
        out.append({"label": "WS-DPI %s + Zapret %s" % (k, zapret_strategy or "off"),
                    "zapret": zapret_strategy or "off",
                    "ws_dpi": dict(warp.DPI_PRESETS.get(k, {})),
                    "ws_key": k})
    return out


# --- Самостоятельный (простой) режим: кураторский список способов обхода ---
# Каждый кандидат: {label, zapret, ws_dpi, ws_key, kind}.
#   kind="ws"     — только WireSock DPI (Zapret стоп)
#   kind="both"   — WireSock DPI + Zapret-стратегия
#   kind="direct" — без WireSock DPI (zapret="off", ws_dpi={}) — замер
#                   «прямого» соединения для сравнения
# Полный перебор 24 стратегии x 7 пресетов занял бы часы (каждый кандидат
# поднимает туннель на клоне и гоняет чеклист), поэтому стратегии отобраны
# представителями семейств Flowseal: general, ALT, EXP, FAKE TLS AUTO,
# SIMPLE FAKE. Пользователь может расширить список в ручном режиме.
SIMPLE_WS_KEYS = ("full", "masque", "basic", "off")
SIMPLE_ZAPRET_STRATEGIES = (
    "general.bat",
    "general (ALT).bat",
    "general (ALT11).bat",
    "general (EXP).bat",
    "general (FAKE TLS AUTO).bat",
    "general (SIMPLE FAKE).bat",
)


def simple_candidates(settings=None):
    """Кандидаты простого режима [{label,zapret,ws_dpi,ws_key,kind}]."""
    s = settings or {}
    cur_key = s.get("ws_dpi_preset") or "full"
    strat_cur = s.get("strategy") or "general.bat"
    out = []
    seen = set()

    def _add(label, zapret, ws_dpi, ws_key, kind):
        key = (zapret, ws_key, kind)
        if key in seen:
            return
        seen.add(key)
        out.append({"label": label, "zapret": zapret,
                    "ws_dpi": dict(ws_dpi or {}), "ws_key": ws_key, "kind": kind})

    for k in SIMPLE_WS_KEYS:
        _add("WireSock: %s" % k, "off", warp.DPI_PRESETS.get(k, {}), k, "ws")
    # Zapret-only: WireSock не трогаем вообще (ws_key="" — DPI не применяется,
    # connect не делается). Нужен машинам, где туннель WireSock мёртв, а
    # Zapret сам по себе работает (напр. general (ALT11).bat вручную).
    for name in SIMPLE_ZAPRET_STRATEGIES:
        _add("Zapret only: %s" % name, name, {}, "", "zapret")
    for name in SIMPLE_ZAPRET_STRATEGIES:
        _add("Zapret+WS masque: %s" % name, name, warp.DPI_PRESETS.get("masque", {}), "masque", "both")
    _add("Текущий способ (Zapret %s + WS %s)" % (strat_cur, cur_key), strat_cur,
         warp.DPI_PRESETS.get(cur_key, {}), cur_key, "both")
    _add("Прямое соединение (без обхода)", "off", {}, "off", "direct")
    return out


def full_candidates(settings=None):
    """Полный перебор: ВСЕ стратегии Zapret x WS-DPI пресеты + zapret-only
    по всем стратегиям + WireSock-only пресеты + прямое соединение.

    Долго (десятки минут): каждый кандидат поднимает туннель/стратегию
    и гоняет чеклист. Предназначен как второй уровень, когда простые
    тесты ничего не нашли. Дедупликация с простыми кандидатами — на
    стороне вызывающего (probe_matrix получает уже готовый список;
    GUI при авто-переходе передаёт только недостающие).
    """
    s = settings or {}
    out = []
    seen = set()

    def _add(label, zapret, ws_dpi, ws_key, kind):
        key = (zapret, ws_key, kind)
        if key in seen:
            return
        seen.add(key)
        out.append({"label": label, "zapret": zapret,
                    "ws_dpi": dict(ws_dpi or {}), "ws_key": ws_key, "kind": kind})

    strats = []
    try:
        strats = list(zapret_mgr.list_strategies())
    except Exception:
        strats = list(SIMPLE_ZAPRET_STRATEGIES)
    for name in strats:
        _add("Zapret only: %s" % name, name, {}, "", "zapret")
    for k in warp.DPI_PROBE_ORDER:
        _add("WireSock: %s" % k, "off", warp.DPI_PRESETS.get(k, {}), k, "ws")
    for name in strats:
        for k in ("masque", "full", "off"):
            _add("Zapret+WS %s: %s" % (k, name), name, warp.DPI_PRESETS.get(k, {}), k, "both")
    _add("Прямое соединение (без обхода)", "off", {}, "off", "direct")
    return out


def missing_candidates(full, already_tried):
    """Кандидаты из full, которых ещё не было в уже выполненном прогоне."""
    tried = set()
    for c in already_tried or []:
        if isinstance(c, dict):
            tried.add((c.get("zapret"), c.get("ws_key"), c.get("kind")))
    return [c for c in full if (c.get("zapret"), c.get("ws_key"), c.get("kind")) not in tried]


def best_candidate(results):
    """(label, result) лучшего кандидата по score; ("", {}) если пусто.

    Если все score == 0 (например, WireSock-сервис недоступен и каждый
    кандидат упал с ошибкой соединения) — возвращаем ("", лучший-нулевой
    результат), чтобы вызывающий НЕ применял первый попавшийся способ
    как «лучший» с 0 откликов.
    """
    best_label, best = "", {}
    for label, res in (results or {}).items():
        if not isinstance(res, dict):
            continue
        if res.get("score") is None:
            continue
        if not best or (res.get("score", 0) > best.get("score", 0)):
            best_label, best = label, res
    if best and int(best.get("score") or 0) <= 0:
        return "", best
    return best_label, best


def candidates_zapret_axis(ws_dpi_fixed, ws_key_label="current"):
    out = []
    for name in zapret_mgr.list_strategies():
        out.append({"label": "Zapret %s + WS-DPI %s" % (name, ws_key_label),
                    "zapret": name,
                    "ws_dpi": dict(ws_dpi_fixed or {}),
                    "ws_key": ws_key_label})
    return out


def _make_clone(profile, log):
    wiresock.guard(log=log)
    with tempfile.TemporaryDirectory(prefix="kizil_clone_") as td:
        src = Path(td) / "orig.conf"
        wiresock.export_profile(profile, src)
        text = src.read_text(encoding="utf-8", errors="replace")
        base = "KizilProbeClone"
        existing = []
        try:
            existing = wiresock.list_profiles()
        except Exception:
            existing = []
        clone = base
        n = 2
        while clone in existing:
            clone = "%s%d" % (base, n)
            n += 1
        cpath = Path(td) / (clone + ".conf")
        cpath.write_text(text, encoding="utf-8")
        wiresock.import_profile(str(cpath))
        if clone not in wiresock.list_profiles():
            raise RuntimeError("клон %s не появился в списке профилей" % clone)
        log("Объединённый probe: создан клон профиля %s (исходный не изменяется)" % clone)
        return clone


def probe_matrix(log, settings, ws_profile, candidates,
                 checklist_name="default - youtube telegram.txt",
                 timeout=4, url_limit=40, manual_start=None, manual_stop=None,
                 manual_running=None, ensure_imported=None, stop_check=None,
                 zapret_mode="manual", on_progress=None):
    """Перебор кандидатов {:label,:zapret,:ws_dpi,:ws_key} на КЛОНЕ профиля.

    В finally: клон удаляется, исходные Zapret/WireSock восстанавливаются.
    Возвращает {label: {score,total,codes,zapret,ws_dpi,ws_key}}.
    """
    prof = (ws_profile or "").strip()
    if not prof:
        raise RuntimeError("Объединённый probe: профиль WireSock не выбран")
    if ensure_imported is not None and not ensure_imported(prof, log):
        raise RuntimeError("Профиль %s не найден в WireSock и автоимпорт не удался" % prof)
    gc = goodcheck.gc_root()
    cl = gc / "CheckLists" / checklist_name if checklist_name else None
    urls = goodcheck.parse_checklist(cl) if cl and cl.exists() else []
    if not urls:
        urls = ["https://telegram.org", "https://web.telegram.org", "https://t.me",
                "https://www.youtube.com", "https://discord.com", "https://www.google.com",
                "https://youtu.be", "https://www.cloudflare.com"]
    _lim = url_limit
    try:
        _lim = int((settings or {}).get("probe_url_limit") or _lim or 40)
    except Exception:
        _lim = 40
    urls = urls[:max(1, int(_lim or 40))]
    snap = snapshot_state(settings or {}, prof, manual_running=manual_running)
    log("Объединённый probe: снимок состояния: %s" % {k: snap.get(k) for k in ("z_was", "z_service_running", "ws_connected", "ws_active", "ws_target")})
    base_zapret_on = bool(snap.get("z_was"))
    base_ws_on = bool(snap.get("ws_connected"))
    if base_zapret_on:
        log("Объединённый probe: база Zapret уже работает (%s) — проверяю WireSock на ней, рабочий Zapret не останавливаю" % (snap.get("z_strategy_file") or snap.get("z_registry") or "winws2"))
    if base_ws_on:
        log("Объединённый probe: база WireSock уже подключена (%s) — проверяю Zapret на ней" % (snap.get("ws_active") or snap.get("ws_target") or ""))
    clone = None
    results = {}
    iso_snap = None
    # Префлайт белого списка: если даже прямые RU-хосты не отвечают, сеть
    # сейчас в whitelist-режиме. Дальше перебирать всё бессмысленно:
    # Zapret не открывает IP, WireSock endpoint тоже может резаться по IP.
    # Кандидатам ставим score=None (не протестированы), а не 0.
    try:
        _wl_res = goodcheck.Checker(WHITELIST_PROBE_URLS, [], timeout=max(2, int(timeout or 4))).run()
        _wl_ok = [u for u, c in _wl_res.items() if c != "000"]
        log("Объединённый probe: префлайт белого списка: %d/%d (%s)" % (len(_wl_ok), len(WHITELIST_PROBE_URLS), ", ".join(_wl_ok) or "нет ответов"))
        if not _wl_ok and not base_ws_on and not base_zapret_on:
            log("Объединённый probe: сеть выглядит как «белый список»: прямые RU-хосты молчат, внешние кандидаты неприменимы. "
                "Помечаю всех кандидатов непроверенными (score=None) и выхожу без перебора.")
            skipped = {}
            for _c in (candidates or []):
                _lab = (_c or {}).get("label") or "?"
                skipped[_lab] = {"score": None, "total": len(urls), "codes": {},
                                 "zapret": (_c or {}).get("zapret"), "ws_dpi": dict((_c or {}).get("ws_dpi") or {}),
                                 "ws_key": (_c or {}).get("ws_key"), "skipped": "whitelist"}
            return skipped
    except Exception as _exc:
        log("Объединённый probe: префлайт белого списка пропущен: %s" % str(_exc)[:220])
    try:
        _prestart_stop_all(log, manual_stop=manual_stop, manual_running=manual_running, keep_zapret=base_zapret_on, keep_wiresock=base_ws_on)
        # Изоляция через виртуальный адаптер + per-app split: туннель
        # теста не перехватывает весь ПК, а только тестовый curl.
        # Работает везде (прозрачный LWF и Virtual Adapter) — один
        # механизм AllowedApps внутри WireSock. Откат — в finally ниже,
        # ДО восстановления исходного подключения.
        try:
            _curl = goodcheck.curl_exe()
            _test_apps = ["curl.exe", _curl] if _curl and "\\" not in str(_curl) or "/" not in str(_curl) else [_curl]
            # Имя при наличии пути: AllowedApps матчит и путь, и имя.
            from pathlib import Path as _P
            if _curl:
                _bn = _P(str(_curl)).name
                if _bn and _bn not in _test_apps:
                    _test_apps.append(_bn)
            iso_snap = wiresock.apply_test_isolation(_test_apps, log=log)
            log("Объединённый probe: изоляция включена (AllowedApps=%s, VirtualAdapterMode req=%s)" % (
                _test_apps, wiresock.virtual_adapter_present()))
        except Exception as exc:
            iso_snap = None
            log("Объединённый probe: ВНИМАНИЕ изоляция теста недоступна (%s) — продолжаю без неё, весь трафик может идти через туннель теста" % exc)
        clone = _make_clone(prof, log)
        endpoint = snap.get("ws_endpoint")
        _ws_dead_streak = 0
        _ws_axis_dead = False
        for _ci, cand in enumerate(candidates or []):
            if stop_check is not None:
                try:
                    if stop_check():
                        log("Объединённый probe: остановлен пользователем")
                        break
                except Exception:
                    pass
            label = cand.get("label") or "?"
            if on_progress is not None:
                try:
                    on_progress(_ci, len(candidates or []), label)
                except Exception:
                    pass
            log("Объединённый probe: %s" % label)
            try:
                kind = cand.get("kind") or ("zapret" if (cand.get("ws_key") == "") else "ws")
                cand_zap_on = cand.get("zapret") not in (None, "", "off")
                if not (base_zapret_on and kind == "zapret" and cand.get("zapret") == snap.get("z_strategy_file")):
                    _stop_zapret(log, manual_stop, manual_running, quiet=True)
                if kind in ("zapret", "direct"):
                    # Без WireSock вообще: не подключаем клон и не трогаем DPI.
                    # Иначе мёртвый туннель WireSock хоронит оценку рабочей
                    # стратегии Zapret (диагноз с живой машины: ALT11 вручную
                    # работает, а все WS-кандидаты падали в connect).
                    _ws_force_clean(log, quiet=True)
                    if kind == "zapret" and cand.get("zapret") not in (None, "", "off"):
                        if endpoint:
                            try:
                                zapret_mgr.ensure_endpoint_excluded(endpoint, log=log)
                            except Exception as exc:
                                log(" кандидат %s: исключение endpoint: %s" % (label, exc))
                        try:
                            _start_zapret(log, cand.get("zapret"), zapret_mode=zapret_mode,
                                          manual_start=manual_start, manual_stop=manual_stop,
                                          manual_running=manual_running)
                            time.sleep(1)
                        except Exception as exc:
                            log(" кандидат %s: Zapret недоступен (%s)" % (label, exc))
                    res = goodcheck.Checker(urls, [], timeout=max(1, int(timeout or 4))).run()
                    ok = sum(1 for c in res.values() if c != "000")
                    log(" кандидат %s: %d/%d (без WireSock)" % (label, ok, len(urls)))
                    results[label] = {"score": ok, "total": len(urls), "codes": res,
                                        "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                        "ws_key": cand.get("ws_key")}
                    continue
                if _ws_axis_dead:
                    results[label] = {"score": None, "total": len(urls), "codes": {},
                                      "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                      "ws_key": cand.get("ws_key"), "skipped": "ws-axis-dead"}
                    continue
                if not _ws_force_clean(log):
                    _ws_dead_streak += 1
                    log(" кандидат %s: WireSock не очистился перед connect (%d/3) — кандидат не протестирован" % (label, _ws_dead_streak))
                    results[label] = {"score": None, "total": len(urls), "codes": {},
                                      "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                      "ws_key": cand.get("ws_key"), "skipped": "ws-busy-before-connect"}
                    if _ws_dead_streak >= 3:
                        _ws_axis_dead = True
                        log("Объединённый probe: WireSock-ось мертва после 3 зависших подключений подряд — остальные WS-кандидаты помечаю непроверенными без попыток connect")
                    continue
                eff_ws_dpi = {} if cand_zap_on else dict(cand.get("ws_dpi") or {})
                if cand_zap_on and cand.get("ws_key") not in ("", "off", None):
                    log(" кандидат %s: Zapret включён — DPI WireSock заменён пустым, механизм полностью у Zapret" % label)
                wiresock.set_profile_dpi(clone, eff_ws_dpi, replace=True)
                # Свежим службам нужен прогрев: ждём фактического подключения
                # с повторами connect, а не верим одному connect+sleep(2).
                _wok = wiresock.wait_connected(clone, timeout=25, log=log)
                if not _wok or not wiresock.is_connected():
                    _stuck = False
                    try:
                        _stuck = bool(wiresock.is_connecting())
                    except Exception:
                        _stuck = False
                    if _stuck:
                        _ws_dead_streak += 1
                        _ws_force_clean(log, quiet=True)
                        log(" кандидат %s: зависшее «устанавливается соединение» (%d/3) — кандидат не протестирован" % (label, _ws_dead_streak))
                        results[label] = {"score": None, "total": len(urls), "codes": {},
                                            "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                            "ws_key": cand.get("ws_key"), "skipped": "ws-stuck-connecting"}
                        if _ws_dead_streak >= 3:
                            _ws_axis_dead = True
                            log("Объединённый probe: WireSock-ось мертва после 3 зависших подключений подряд — остальные WS-кандидаты помечаю непроверенными без попыток connect")
                    else:
                        _ws_dead_streak = 0
                        log(" кандидат %s: нет соединения" % label)
                        results[label] = {"score": 0, "total": len(urls), "codes": {},
                                            "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                            "ws_key": cand.get("ws_key")}
                    continue
                _ws_dead_streak = 0
                strat = cand.get("zapret")
                if strat not in (None, "", "off"):
                    if endpoint:
                        try:
                            zapret_mgr.ensure_endpoint_excluded(endpoint, log=log)
                        except Exception as exc:
                            log(" кандидат %s: исключение endpoint: %s" % (label, exc))
                    try:
                        _start_zapret(log, strat, zapret_mode=zapret_mode,
                                      manual_start=manual_start, manual_stop=manual_stop,
                                      manual_running=manual_running)
                        time.sleep(1)
                    except Exception as exc:
                        log(" кандидат %s: Zapret недоступен (%s) — замеряю только WireSock" % (label, exc))
                # Проверка факта: тестовый curl реально идёт через туннель
                # клона, а не «воздух» напрямую/мимо. Только для первого
                # кандидата с соединением (дальше механизм уже проверен).
                if _ci == 0:
                    _ip, _err = wiresock.probe_external_ip(goodcheck.curl_exe())
                    if _ip:
                        log(" кандидат %s: внешний IP тестового curl: %s" % (label, _ip))
                    else:
                        log(" кандидат %s: ВНИМАНИЕ не удалось определить внешний IP теста (%s)" % (label, _err))
                res = goodcheck.Checker(urls, [], timeout=max(1, int(timeout or 4))).run()
                ok = sum(1 for c in res.values() if c != "000")
                log(" кандидат %s: %d/%d" % (label, ok, len(urls)))
                results[label] = {"score": ok, "total": len(urls), "codes": res,
                                    "zapret": cand.get("zapret"), "ws_dpi": dict(eff_ws_dpi),
                                    "ws_key": ("off" if cand_zap_on else cand.get("ws_key"))}
            except Exception as exc:
                log(" кандидат %s: ошибка: %s" % (label, exc))
                results[label] = {"score": 0, "total": len(urls), "codes": {},
                                    "zapret": cand.get("zapret"), "ws_dpi": dict(cand.get("ws_dpi") or {}),
                                    "ws_key": cand.get("ws_key")}
            finally:
                try:
                    _stop_zapret(log, manual_stop, manual_running, quiet=True)
                except Exception:
                    pass
                _ws_force_clean(log, quiet=True)
                time.sleep(1)
    finally:
        try:
            _stop_zapret(log, manual_stop, manual_running, quiet=True)
        except Exception:
            pass
        _ws_force_clean(log, quiet=True)
        if clone:
            try:
                wiresock.delete_profile(clone)
                log("Объединённый probe: клон %s удалён" % clone)
            except Exception as exc:
                log("Объединённый probe: не удалось удалить клон %s: %s" % (clone, exc))
        if iso_snap is not None:
            try:
                wiresock.restore_test_isolation(iso_snap, log=log)
                log("Объединённый probe: изоляция теста снята, настройки WireSock возвращены")
            except Exception as exc:
                log("Объединённый probe: ВНИМАНИЕ откат изоляции не удался: %s" % exc)
        try:
            restore_snapshot(snap, log, manual_start=manual_start,
                               manual_stop=manual_stop, manual_running=manual_running)
        except Exception as exc:
            log("Объединённый probe: восстановление: %s" % exc)
    return results
