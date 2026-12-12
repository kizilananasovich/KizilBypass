# -*- coding: utf-8 -*-
"""Самоподготовка на пустом ПК: найти/создать профиль WireSock и службы.

Приложение должно работать на чистой машине без ручной настройки:
- если WireSock-профиль уже есть (активный подключённый, сохранённый в
  настройках, или любой из списка) — используем его;
- если есть сгенерированный WARP .conf на диске — импортируем;
- если нет ничего — регистрируем новое WARP-устройство (warp.generate)
  и импортируем результат;
- если не активны ни встроенные, ни внешние службы WireSock — ставим
  встроенные службы из бандла (нужен админ; без админа честная ошибка).

Модуль НЕ зависит от Tkinter: UI-колбэки (ensure_imported) и прогресс
передаёт вызывающий. Все долгие операции — синхронные, вызываются из
фонового task() в gui.py. Чужие PrivateKey не логируются и не печатаются.
"""

from pathlib import Path

from . import paths, warp, wiresock
from .util import is_admin

DEFAULT_WARP_NAME = "warp-auto"


def _profile_from_conf(path):
    try:
        p = Path(path)
        return p.stem if p.exists() and p.name.lower().endswith(".conf") else ""
    except Exception:
        return ""


def find_existing_profile(settings, log=lambda m: None):
    """(profile, source) по уже имеющимся данным; ("", "") если ничего нет.

    Порядок: активный подключённый профиль → сохранённый в настройках
    (warp_profile_name) → первая строка warp_last_file → любой профиль
    из WireSock (list) → любой *.conf в warp_dir(). Импорт не выполняется:
    вызывающий решает (ensure_imported), здесь только подбор имени.
    """
    s = settings or {}
    try:
        active = (wiresock._active_profile_name() or "").strip()
    except Exception:
        active = ""
    if active:
        log("Bootstrap: активный профиль WireSock: %s" % active)
        return active, "active"
    saved = (s.get("warp_profile_name") or "").strip()
    if saved:
        log("Bootstrap: сохранённый профиль из настроек: %s" % saved)
        return saved, "settings"
    last = _profile_from_conf(s.get("warp_last_file") or "")
    if last:
        log("Bootstrap: профиль из warp_last_file: %s" % last)
        return last, "last_file"
    try:
        profs = wiresock.list_profiles()
    except Exception as exc:
        log("Bootstrap: список профилей не получен: %s" % exc)
        profs = []
    if profs:
        log("Bootstrap: выбран первый профиль из WireSock: %s" % profs[0])
        return profs[0], "list"
    try:
        confs = sorted(paths.warp_dir().glob("*.conf"))
    except Exception:
        confs = []
    if confs:
        log("Bootstrap: найден WARP .conf на диске: %s" % confs[0].name)
        return confs[0].stem, "conf_file"
    return "", ""


def _repair_external(log):
    """Чинит полурабочие внешние службы: стоп с дожиданием → старт пары.

    Сценарий с живой машины пользователя: WireSockAppService RUNNING,
    WireSockConnectService отсутствует (None) — CLI падает с
    «Соединение с сервисом было потеряно» на каждой операции, а probe
    даёт 0/25 по всем кандидатам. Лечится только полной остановкой
    пары и повторным стартом обоих сервисов.
    """
    log("Bootstrap: чищу полурабочие службы WireSock (полная остановка пары, затем старт)…")
    wiresock.stop_services_sc(log=log)
    states = wiresock.start_services_sc(log=log)
    healthy, which, cur = wiresock.services_healthy()
    log("Bootstrap: после починки внешние службы: %s (healthy=%s)" % (cur, healthy and which == "external"))
    return healthy and which == "external"


def ensure_wiresock_services(log=lambda m: None):
    """Гарантирует активные службы WireSock (встроенные или внешние).

    Проверка существующих служб (защита от интерференции): если чужие/
    внешние службы в полурабочем состоянии (одна RUNNING, вторая нет) —
    останавливаем пару целиком и перезапускаем; если починить не
    удалось — ставим свои встроенные (нужен админ). Здоровые внешние
    службы не трогаем вообще.
    Возвращает True, если CLI готов к работе. На пустой машине без админа
    ставит встроенные службы нельзя — честно бросает WireSockError с
    подсказкой запустить от администратора.
    """
    try:
        wiresock.check_dotnet_runtime(wiresock.cli_path())
    except wiresock.DotNetRuntimeMissingError:
        raise
    except Exception:
        pass
    try:
        wiresock.guard(log=log)
    except Exception as exc:
        log("Bootstrap: guard: %s" % exc)
    try:
        internal, _states = wiresock.embedded_status()
        if internal:
            log("Bootstrap: встроенные службы WireSock уже активны")
            return True
    except Exception:
        pass
    try:
        ext_running, ext_states, _cli = wiresock.external_status()
        if ext_running:
            log("Bootstrap: используются внешние службы WireSock (%s)" % ext_states)
            return True
    except Exception:
        pass
    # Полурабочие/чужие службы: не работаем поверх них — останавливаем и чиним.
    healthy, which, states = wiresock.services_healthy()
    if which == "partial":
        log("Bootstrap: установлена только часть служб WireSock (%s). Внешней пары для починки нет, ставлю встроенную пару целиком…" % states)
        if not is_admin():
            raise wiresock.WireSockError(
                "Установлена только часть служб WireSock (%s), второй службы нет. "
                "Запустите KizilBypass от администратора — встроенные службы "
                "установятся автоматически при нажатии ВКЛ/«Проверить способы»." % states)
        return wiresock.ensure_embedded(log=log)
    if which == "broken":
        log("Bootstrap: обнаружены полурабочие службы WireSock (%s) — останавливаю и чиню…" % states)
        if not is_admin():
            raise wiresock.WireSockError(
                "Службы WireSock в полурабочем состоянии (%s): одна служба работает, "
                "второй нет, CLI падает с «Соединение с сервисом было потеряно». "
                "Запустите KizilBypass от администратора — службы будут остановлены "
                "и починены автоматически." % states)
        try:
            if _repair_external(log):
                return True
        except Exception as exc:
            log("Bootstrap: починка внешних служб не удалась: %s" % exc)
        log("Bootstrap: ставлю свои встроенные службы вместо полурабочих внешних…")
        return wiresock.ensure_embedded(log=log)
    log("Bootstrap: службы WireSock не активны — устанавливаю встроенные из бандла…")
    if not is_admin():
        raise wiresock.WireSockError(
            "Службы WireSock не установлены, а прав администратора нет. "
            "Запустите KizilBypass от администратора — встроенные службы "
            "установятся автоматически при нажатии ВКЛ/«Проверить способы».")
    return wiresock.ensure_embedded(log=log)


def ensure_profile(settings, log=lambda m: None, ensure_imported=None,
                   allow_generate=True, name=DEFAULT_WARP_NAME):
    """Готовит профиль WireSock для простого режима. Возвращает имя профиля.

    Шаги: 1) существующий (find_existing_profile) + импорт при нехватке;
    2) иначе генерация нового WARP-устройства (warp.generate) + импорт.
    ensure_imported(prof, log) -> bool выполняет импорт из .conf, если
    профиля ещё нет в WireSock (передаётся из gui._ensure_profile_imported).
    allow_generate=False — без сети/регистрации (только поиск+импорт).
    """
    prof, source = find_existing_profile(settings or {}, log=log)
    if prof:
        if ensure_imported is not None:
            try:
                ok = bool(ensure_imported(prof, log))
            except Exception as exc:
                log("Bootstrap: импорт профиля %s: %s" % (prof, exc))
                ok = False
            if ok:
                log("Bootstrap: готов профиль %s (источник: %s)" % (prof, source))
                return prof
            log("Bootstrap: профиль %s не импортировался, пробую следующий шаг" % prof)
        else:
            return prof
    if not allow_generate:
        raise wiresock.WireSockError(
            "Подходящий профиль WireSock не найден, а генерация WARP "
            "отключена. Сгенерируйте WARP в ручном режиме.")
    log("Bootstrap: профиля WireSock нет — генерирую новое WARP-устройство…")
    out = paths.warp_dir() / (name + ".conf")
    opts = warp.normalize_options({
        "dns_preset": (settings or {}).get("warp_dns_preset") or "cloudflare",
        "dns_custom": (settings or {}).get("warp_dns_custom") or "",
        "ipv6": bool((settings or {}).get("warp_ipv6", True)),
        "mtu": (settings or {}).get("warp_mtu") or 1280,
        "routing": (settings or {}).get("warp_routing") or "all",
        "allowed_ips_custom": (settings or {}).get("warp_allowed_ips_custom") or "",
        "endpoint": (settings or {}).get("warp_endpoint") or "",
        "keepalive_enabled": bool((settings or {}).get("warp_keepalive_enabled", True)),
        "keepalive": (settings or {}).get("warp_keepalive") or 25,
        "preshared_key": (settings or {}).get("warp_preshared_key") or "",
        "dpi_preset": (settings or {}).get("warp_dpi_preset") or "off",
    })
    meta = warp.generate(out, log=log, opts=opts)
    prof = Path((meta or {}).get("file") or out).stem
    log("Bootstrap: WARP сгенерирован: %s" % prof)
    if ensure_imported is not None:
        try:
            ok = bool(ensure_imported(prof, log))
        except Exception as exc:
            log("Bootstrap: импорт сгенерированного профиля: %s" % exc)
            ok = False
        if not ok:
            # запасной путь: импорт напрямую по файлу
            try:
                wiresock.import_profile(str(out))
                ok = prof in wiresock.list_profiles()
            except Exception as exc:
                log("Bootstrap: прямой импорт %s: %s" % (out, exc))
                ok = False
        if not ok:
            raise wiresock.WireSockError(
                "Сгенерированный профиль %s не удалось импортировать в WireSock" % prof)
    return prof
