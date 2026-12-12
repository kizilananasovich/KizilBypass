# -*- coding: utf-8 -*-
"""Единые исключения KizilBypass: URL/сайты слева, процессы справа.

Смысл записи: исключение означает, что указанный сайт или процесс не
вовлекается в обход. Практически это три разных механизма:

- Zapret: домены пишутся в `list-exclude-user.txt`, IP и подсети в
  `ipset-exclude-user.txt`. winws2 читает эти списки при старте, поэтому
  запись применяется со следующего запуска Zapret.
- WireSock: процессы пишутся в сервисную настройку `DisallowedApps`.
  Значение сервиса читается при старте служб, поэтому применение
  требует записи конфига и перезапуска служб WireSock. До перезапуска
  список хранится в настройках приложения и подмешивается при старте.
- sing-box (гео-выход): SOCKS режим исключения не меняет, потому что
  прокси используют только приложения, которым его задали вручную.
  TUN режим получает правила `domain_suffix -> direct` для URL и
  `process_name -> direct` для процессов. Прямой выход для исключённых
  целей в TUN нужен специально: это и есть исключение из туннеля.

Модуль не перезапускает службы и не отключает живое соединение сам.
Применение к WireSock делается вызывающим кодом отдельной задачей
в фоне, чтобы окно настроек не вешало интерфейс.
"""

import ipaddress
import re
import socket
from urllib.parse import urlparse

from . import paths, wiresock, zapret_mgr

_URL_SPLIT = re.compile(r"[\s,;]+")
_APP_SPLIT = re.compile(r"[\r\n;]+")
_MARK_START = "# --- KizilBypass exclusions (managed) ---"
_MARK_END = "# --- end KizilBypass exclusions ---"


def split_urls(value) -> list:
    """Сырой текст в чистый список целей для URL поля."""
    out = []
    seen = set()
    for part in _URL_SPLIT.split(str(value or "")):
        item = normalize_url(part)
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def split_apps(value) -> list:
    """Сырой текст в список процессов. Запятые внутри путей не режем зря:

    WireSock сам разделяет DisallowedApps запятыми, поэтому путь с запятой
    в этой настройке не поддержан источником. Для UI каждая строка -
    один процесс: имя exe или полный путь.
    """
    out = []
    seen = set()
    for part in _APP_SPLIT.split(str(value or "")):
        item = normalize_app(part)
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out


def join_urls(items) -> str:
    return "\n".join(split_urls("\n".join(str(x) for x in (items or []))))


def join_apps(items) -> str:
    return "\n".join(split_apps("\n".join(str(x) for x in (items or []))))


def normalize_url(raw: str) -> str:
    """URL, домен, IP или подсеть -> одна строка для списков.

    `https://example.com/path?q=1` -> `example.com`
    `*.example.com` -> `example.com` (Zapret и sing-box suffix правила
    и так матчат поддомены, отдельная звёздочка в списке только мешает).
    IP остаётся как есть, CIDR остаётся как есть.
    """
    s = str(raw or "").strip().strip(",;\"'[](){}<>")
    if not s or s.startswith("#"):
        return ""
    if "://" in s:
        try:
            host = urlparse(s).hostname or ""
        except Exception:
            host = ""
        s = host.strip()
    else:
        # голый текст с путём без схемы: example.com/foo
        # CIDR вида 1.2.3.0/24 слэшем не режем: это маска подсети, не путь.
        if "/" in s:
            left, right = s.split("/", 1)
            try:
                ipaddress.ip_network(s, strict=False)
                pass
            except Exception:
                s = left.strip()
    s = s.lstrip("*.").strip().rstrip(".")
    if ":" in s and not _is_ipv6(s):
        s = s.split(":", 1)[0].strip()
    if not s:
        return ""
    low = s.lower()
    if low in ("localhost",):
        return low
    return s


def _is_ipv6(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return ":" in value
    except Exception:
        return False


def normalize_app(raw: str) -> str:
    """Процесс: имя exe или путь. Кавычки UI снимаем, пустые строки режем."""
    s = str(raw or "").strip().strip(",;\"")
    s = s.strip()
    if not s or s.startswith("#"):
        return ""
    return s


def url_kind(item: str) -> str:
    """"ip" для IP и CIDR, "domain" для доменов."""
    try:
        ipaddress.ip_network(item, strict=False)
        return "ip"
    except Exception:
        return "domain"


def _as_url_list(items) -> list:
    if items is None:
        return []
    if isinstance(items, str):
        return split_urls(items)
    return split_urls(chr(10).join(str(i) for i in items))


def domains(items) -> list:
    return [x for x in _as_url_list(items) if url_kind(x) == "domain"]

def ips(items) -> list:
    return [x for x in _as_url_list(items) if url_kind(x) == "ip"]
    return [x for x in split_urls("\n".join(str(i) for i in (items or []))) if url_kind(x) == "ip"]


def _read_lines(path):
    try:
        if path.exists():
            return path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        pass
    return []


def _managed_block(values) -> list:
    lines = [_MARK_START]
    for value in values:
        lines.append(str(value))
    lines.append(_MARK_END)
    return lines


def _upsert_managed(path, values, log=lambda m: None) -> bool:
    """Перезаписывает только управляемый блок KizilBypass в файле списка.

    Чужие строки файла не трогаем: endpoint WireSock и ручные правки
    пользователя в тех же списках сохраняются.
    """
    existed = path.exists()
    lines = _read_lines(path)
    out = []
    kept = []
    inside = False
    found = False
    for line in lines:
        if line.strip() == _MARK_START:
            inside = True
            found = True
            continue
        if inside:
            if line.strip() == _MARK_END:
                inside = False
            continue
        kept.append(line)
    block = _managed_block(values) if values else []
    if block:
        # блок в конец файла: так безопаснее для ручной правки чужих строк
        out = kept + block
    else:
        out = kept
    if existed and out == lines and found:
        return False
    if not out and existed:
        text = ""
    else:
        text = "\n".join(out).rstrip() + ("\n" if out else "")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except Exception as exc:
        log("Исключения: запись %s не удалась: %s" % (path, str(exc)[:200]))
        return False
    return True


def apply_to_zapret(settings, log=lambda m: None) -> dict:
    """Применяет URL исключения в Zapret user списки. Возвращает итог."""
    s = settings or {}
    doms = domains(s.get("excl_urls") or "")
    ip_items = ips(s.get("excl_urls") or "")
    # ipset в zapret хочет CIDR: голый IPv4 без маски приводим к /32
    ip_lines = []
    for item in ip_items:
        try:
            net = ipaddress.ip_network(item, strict=False)
            ip_lines.append(str(net) if "/" in item else ("%s/32" % item if net.version == 4 else item))
        except Exception:
            ip_lines.append(item)
    zapret_mgr.ensure_user_lists()
    lists = zapret_mgr.zapret_root() / "lists"
    dom_path = lists / "list-exclude-user.txt"
    ip_path = lists / "ipset-exclude-user.txt"
    ch1 = _upsert_managed(dom_path, doms, log=log)
    ch2 = _upsert_managed(ip_path, ip_lines, log=log)
    if doms or ip_lines:
        log("Исключения Zapret: доменов %d, IP %d (%s)" % (len(doms), len(ip_lines), "списки обновлены" if (ch1 or ch2) else "без изменений"))
    return {"domains": doms, "ips": ip_lines, "changed": bool(ch1 or ch2)}


def resolve_host_ips(items, log=lambda m: None) -> list:
    """Домены из исключений -> IP/32 для ipset, если получится зарезолвить.

    Zapret ipset матчит по IP, домен в ipset сам по себе может не сработать
    без ipcache. Домен при этом остаётся в hostlist исключений.
    """
    out = []
    for host in domains(items):
        try:
            infos = socket.getaddrinfo(host, None)
        except Exception:
            continue
        for info in infos:
            ip = info[4][0]
            cand = ip if ":" in ip else ip + "/32"
            if cand not in out:
                out.append(cand)
    return out


def merge_apps(existing_value: str, app_items: list) -> str:
    """Сетевой DisallowedApps сервиса + пользовательские процессы.

    Ручное значение из вкладки WireSock не затираем: объединяем оба списка.
    Возвращаем строку через запятую, как ждёт WireSock.
    """
    merged = []
    seen = set()
    sources = [existing_value or ""]
    sources.append(",".join(split_apps("\n".join(str(x) for x in (app_items or [])))))
    for src in sources:
        for part in str(src).replace(";", ",").split(","):
            item = normalize_app(part)
            if item and item.lower() not in seen:
                seen.add(item.lower())
                merged.append(item)
    return ",".join(merged)


def installed_services_snapshot() -> dict:
    """Снимок уже установленных Zapret и WireSock на этой машине.

    Только чтение. Папки берутся по binPath служб Windows, =========================================================================
    стратегии Zapret - из найденных корней, настройки WireSock -
    из его сервисных конфигов активного источника. Ошибки чтения
    одной части не валят весь снимок: поля остаются пустыми.
    """
    snap = {"zapret": {}, "wiresock": {}}
    try:
        roots = zapret_mgr.installed_roots()
    except Exception:
        roots = []
    z = snap["zapret"]
    z["roots"] = [str(p) for p in roots]
    z["service_root"] = str(zapret_mgr.service_install_root()) if _safe(lambda: zapret_mgr.service_install_root()) else ""
    z["service_state"] = _safe(lambda: __import__("kizilbypass.util", fromlist=["service_state"]).service_state(zapret_mgr.SERVICE_NAME)) or ""
    z["registry_strategy"] = _safe(lambda: zapret_mgr.current_strategy_from_registry()) or ""
    z["strategies"] = []
    seen_strat = set()
    for root in roots:
        try:
            for name in sorted([p.name for p in root.glob("general*.bat") if not p.name.lower().startswith("service")]):
                if name not in seen_strat:
                    seen_strat.add(name)
                    z["strategies"].append(name)
        except Exception:
            pass
    z["user_exclusions"] = []
    for root in roots:
        try:
            item = zapret_mgr.read_user_exclusions_from(root)
        except Exception:
            item = {"root": str(root), "domains": [], "ips": []}
        if item.get("domains") or item.get("ips"):
            z["user_exclusions"].append(item)
    try:
        vf = zapret_mgr.zapret_root() / ".service" / "version.txt"
        z["version"] = vf.read_text(encoding="utf-8", errors="ignore").strip() if vf.exists() else ""
    except Exception:
        z["version"] = ""
    try:
        healthy, which, states = wiresock.services_healthy()
    except Exception:
        healthy, which, states = False, "", {}
    w = snap["wiresock"]
    w["healthy"] = bool(healthy)
    w["which"] = which or ""
    w["states"] = states or {}
    try:
        w["install_roots"] = [str(p) for p in wiresock.external_install_roots()]
    except Exception:
        w["install_roots"] = []
    try:
        cli = wiresock.external_cli_path()
        w["external_cli"] = str(cli) if cli else ""
    except Exception:
        w["external_cli"] = ""
    try:
        w["bundled_cli"] = str(paths.wiresock_cli())
    except Exception:
        w["bundled_cli"] = ""
    try:
        w["config_paths"] = [str(p) for p in wiresock._svc_config_paths()]
    except Exception:
        w["config_paths"] = []
    try:
        vals = wiresock.read_service_settings() or {}
    except Exception:
        vals = {}
    w["settings"] = {k: vals.get(k, "") for k in ("AllowedApps", "DisallowedApps", "AllowedIPs", "DisallowedIPs", "EnableSplitTunnelingGlobally", "OverrideSplitTunnelingSettings", "VirtualAdapterMode")}
    w["disallowed_apps"] = split_apps((vals.get("DisallowedApps") or "").replace(",", "\n"))
    w["allowed_apps"] = split_apps((vals.get("AllowedApps") or "").replace(",", "\n"))
    w["disallowed_ips"] = (vals.get("DisallowedIPs") or "").strip()
    return snap


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


def existing_exclusions(settings=None) -> dict:
    """Что уже исключено в установленных Zapret и WireSock, плюс текущие настройки приложения."""
    snap = installed_services_snapshot()
    urls = []
    seen = set()
    def _add_url(v):
        item = normalize_url(v)
        if item and item not in seen:
            seen.add(item)
            urls.append(item)
    s = settings or {}
    for item in split_urls(s.get("excl_urls") or ""):
        _add_url(item)
    skip_urls = {"203.0.113.113/32", "domain.example.abc", "engage.cloudflareclient.com", "162.159.192.1/32", "162.159.192.5/32"}
    for item in snap.get("zapret", {}).get("user_exclusions", []):
        for v in (item.get("domains") or []) + (item.get("ips") or []):
            # системные заглушки и endpoint WireSock не являются исключением пользователя
            if v in skip_urls:
                continue
            _add_url(v)
    dis_ips = snap.get("wiresock", {}).get("disallowed_ips") or ""
    for v in _URL_SPLIT.split(dis_ips):
        _add_url(v)
    apps = []
    seen_apps = set()
    def _add_app(v):
        item = normalize_app(v)
        if item and item.lower() not in seen_apps:
            seen_apps.add(item.lower())
            apps.append(item)
    for item in split_apps(s.get("excl_apps") or ""):
        _add_app(item)
    for item in snap.get("wiresock", {}).get("disallowed_apps", []):
        _add_app(item)
    return {"urls": urls, "apps": apps, "snapshot": snap}


def tun_selective_rules(settings) -> list:
    """Правила выборочного TUN: только выбранные цели идут в geo-auto.

    Возвращает правила маршрута В порядке применения. Сюда входят:
    исключения наружу первыми, потом выбранные пользователем процессы
    и IP/подсети в туннель. Остальной трафик вызывающий код ведёт
    напрямую, а не в final туннеля.
    """
    s = settings or {}
    rules = []
    rules.extend(singbox_rules(s))
    procs = []
    for item in split_apps(s.get("tun_apps") or ""):
        name = item.replace("\\", "/").rstrip("/").split("/")[-1].strip()
        if name and name not in procs:
            procs.append(name)
    if procs:
        rules.append({"process_name": procs, "outbound": "geo-auto"})
    ip_items = ips(s.get("tun_ips") or "")
    if ip_items:
        rules.append({"ip_cidr": ip_items, "outbound": "geo-auto"})
    dom_items = domains(s.get("tun_ips") or "")
    if dom_items:
        rules.append({"domain_suffix": dom_items, "outbound": "geo-auto"})
    return rules


def singbox_rules(settings) -> list:
    s = settings or {}
    rules = []
    doms = domains(s.get("excl_urls") or "")
    if doms:
        rules.append({"domain_suffix": doms, "outbound": "direct"})
    ip_items = ips(s.get("excl_urls") or "")
    if ip_items:
        rules.append({"ip_cidr": ip_items, "outbound": "direct"})
    procs = []
    for item in split_apps(s.get("excl_apps") or ""):
        name = item.replace("\\", "/").rstrip("/").split("/")[-1].strip()
        if name and name not in procs:
            procs.append(name)
    if procs:
        rules.append({"process_name": procs, "outbound": "direct"})
    return rules
