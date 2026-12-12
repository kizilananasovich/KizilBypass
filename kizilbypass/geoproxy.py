# -*- coding: utf-8 -*-
"""Автономный гео-выход поверх текущего стека (вариант 2, без VPS).

Смысл: WARP через любой endpoint даёт SEEN AS = страну исходного адреса
(проверено warpscout напрямую: FRA и ARN приземляются, loc всё равно RU).
Страну выхода меняет только внешний прокси-узел. Этот модуль поднимает
bundled sing-box с публичной подпиской по странам (Au1rxx/free-vpn-
subscriptions, подписки уже содержат готовые sing-box outbounds),
выбирает узел страны, проверяет факт через
https://www.cloudflare.com/cdn-cgi/trace полем loc и оставляет локальный
прокси: SOCKS5 127.0.0.1:2080 и HTTP 127.0.0.1:2081.

WireSock и Zapret модуль не трогает вообще. Остановка гасит только
свой sing-box процесс. Сканирование узлов страны идёт по одному
(без параллельных туннелей), ноды перебираются до первого выхода
с нужным loc, чтобы не ломать живую сеть пользователя.
"""

import copy
import json
import threading
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from . import paths
from .util import hidden_kwargs, run_capture

SUB_BASE = (
    "https://raw.githubusercontent.com/Au1rxx/free-vpn-subscriptions/"
    "main/output/by-country/singbox-%s.json"
)
SUB_ALL = "https://raw.githubusercontent.com/Au1rxx/free-vpn-subscriptions/main/output/singbox.json"
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
DEFAULT_COUNTRIES = ("DE", "NL", "PL", "FR", "GB", "US", "JP", "SG", "FI", "SE", "ES", "IT", "CA", "AU")
COUNTRY_LABELS = {
    "DE": "Германия (DE)", "NL": "Нидерланды (NL)", "PL": "Польша (PL)",
    "FR": "Франция (FR)", "GB": "Великобритания (GB)", "US": "США (US)",
    "JP": "Япония (JP)", "SG": "Сингапур (SG)", "FI": "Финляндия (FI)",
    "SE": "Швеция (SE)", "ES": "Испания (ES)", "IT": "Италия (IT)",
    "CA": "Канада (CA)", "AU": "Австралия (AU)", "CH": "Швейцария (CH)",
    "AT": "Австрия (AT)", "NO": "Норвегия (NO)", "EE": "Эстония (EE)",
    "LV": "Латвия (LV)", "LT": "Литва (LT)", "CZ": "Чехия (CZ)",
    "KR": "Корея (KR)", "IN": "Индия (IN)", "TR": "Турция (TR)",
}


def singbox_exe() -> Path:
    """bundled sing-box.exe: assets/singbox, fallback на рабочую копию."""
    p = paths.assets_dir() / "singbox" / "sing-box.exe"
    if p.exists():
        return p
    return paths.work_dir() / "singbox" / "sing-box.exe"


def geo_dir() -> Path:
    p = paths.work_dir() / "geoexit"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _free_port(preferred: int) -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", preferred))
        return preferred
    except OSError:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "KizilBypass geoexit"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_subscription(country: str, log=lambda m: None) -> list:
    """Скачать sing-box подписку страны, вернуть список outbounds.

    Фолбэк: общая подписка, если пострановой файл недоступен. Ошибки сети
    пробрасываются вызывающему: без узлов запускать нечего.
    """
    code = (country or "").strip().upper()
    last = None
    for url in (SUB_BASE % code, SUB_ALL):
        try:
            log("Гео-выход: скачиваю подписку %s" % url)
            data = _http_get(url)
            doc = json.loads(data.decode("utf-8", errors="replace"))
            outs = doc.get("outbounds") or []
            outs = [o for o in outs if isinstance(o, dict) and o.get("server") and o.get("type")]
            if outs:
                log("Гео-выход: подписка %s дала %d узлов" % (code or "all", len(outs)))
                return outs
            log("Гео-выход: подписка %s пустая, пробую следующую" % url)
        except Exception as exc:
            last = exc
            log("Гео-выход: подписка не скачалась (%s): %s" % (url, str(exc)[:200]))
    raise RuntimeError("Подписка недоступна: %s" % str(last)[:300] if last else "пустые подписки")


def _clean_outbounds(outbounds) -> list:
    out = []
    seen = set()
    for src in outbounds or []:
        if not isinstance(src, dict) or not src.get("server") or not src.get("type"):
            continue
        ob = copy.deepcopy(src)
        tag = str(ob.get("tag") or "geo-out")
        if tag in seen:
            tag = "%s-%d" % (tag, len(out) + 1)
            ob["tag"] = tag
        seen.add(tag)
        out.append(ob)
    return out


def build_config(outbound: dict, socks_port: int, http_port: int, tun: bool = False, tun_interface: str = "KizilTun", extra_outbounds=None, excl_rules=None) -> dict:
    """SOCKS конфиг или безопасный TUN конфиг.

    tun=False: один outbound + локальные SOCKS5 и HTTP inbound.
    tun=True: экспериментальный выборочный TUN. Группа urltest из
    нескольких проверенных узлов страны принимает только трафик
    выбранных пользователем процессов, IP, подсетей и доменов из
    excl_rules/tun_selective правил. Остальной трафик идёт напрямую
    и не нагружает бесплатный туннель. Watchdog в GeoProxyProcess
    ловит потерю группы и останавливает sing-box.
    """
    obs = _clean_outbounds([outbound] + list(extra_outbounds or []))
    if not obs:
        obs = [copy.deepcopy(outbound)]
        obs[0].setdefault("tag", "geo-out")
    inbounds = [
        {"type": "socks", "tag": "geo-socks", "listen": "127.0.0.1", "listen_port": int(socks_port)},
        {"type": "http", "tag": "geo-http", "listen": "127.0.0.1", "listen_port": int(http_port)},
    ]
    if not tun:
        ob = obs[0]
        return {
            "log": {"level": "error"},
            "inbounds": inbounds,
            "outbounds": [ob],
            "route": {"final": ob.get("tag") or "geo-out"},
        }
    tags = [str(o.get("tag")) for o in obs]
    group = {
        "type": "urltest",
        "tag": "geo-auto",
        "outbounds": tags,
        "url": "https://www.gstatic.com/generate_204",
        "interval": "30s",
        "tolerance": 50,
        "idle_timeout": "5m",
        "interrupt_exist_connections": True,
    }
    inbounds.append({
        "type": "tun",
        "tag": "geo-tun",
        "interface_name": tun_interface or "KizilTun",
        "address": ["172.18.0.1/30", "fdfe:dcba:9876::1/126"],
        "auto_route": True,
        "strict_route": False,
        "stack": "mixed",
    })
    direct = {"type": "direct", "tag": "direct"}
    rules = []
    # Порядок важен: сначала sniff для process/domain правил, потом
    # исключения наружу, потом выборочные цели в туннель. Всё, что не
    # попало ни в одно правило, уходит напрямую через final=direct и
    # не нагружает бесплатный узел.
    rules.append({"inbound": ["geo-tun"], "action": "sniff"})
    for rule in (excl_rules or []):
        if isinstance(rule, dict) and rule.get("outbound") in ("direct", "geo-auto"):
            rules.append(copy.deepcopy(rule))
    rules.append({"ip_is_private": True, "outbound": "direct"})
    return {
        "log": {"level": "error"},
        "inbounds": inbounds,
        "outbounds": obs + [group, direct],
        "route": {
            "auto_detect_interface": True,
            "final": "direct",
            "rules": rules,
        },
    }


def tun_adapter_present(interface_name: str = "KizilTun") -> bool:
    """Есть ли в системе TUN адаптер. Только чтение: route print и ipconfig."""
    name = (interface_name or "KizilTun").lower()
    try:
        rc, out, _err = run_capture(["route", "print"], timeout=15)
        if rc == 0 and name in (out or "").lower():
            return True
    except Exception:
        pass
    try:
        rc, out, _err = run_capture(["ipconfig", "/all"], timeout=15)
        if rc == 0 and name in (out or "").lower():
            return True
    except Exception:
        pass
    return False


def check_config(cfg_path: Path) -> bool:
    exe = singbox_exe()
    if not exe.exists():
        return False
    rc, _out, _err = run_capture([str(exe), "check", "-c", str(cfg_path)], timeout=25)
    return rc == 0


def trace_via_proxy(socks_port: int, timeout: int = 15) -> dict:
    """Фактическая страна выхода через локальный SOCKS: loc/colo/ip из trace."""
    curl = None
    try:
        from .goodcheck import curl_exe
        curl = curl_exe()
    except Exception:
        curl = "curl.exe"
    rc, out, _err = run_capture(
        [curl, "-s", "--max-time", str(timeout), "-x", "socks5h://127.0.0.1:%d" % int(socks_port), TRACE_URL],
        timeout=timeout + 8,
    )
    res = {}
    for line in (out or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            res[k.strip()] = v.strip()
    return res


class GeoProxyProcess:
    """sing-box процесс гео-выхода. start/stop не касаются WireSock/Zapret."""

    def __init__(self):
        self.proc = None
        self.cfg_path = None
        self.socks_port = 2080
        self.http_port = 2081
        self.country = ""
        self.tag = ""
        self.loc = ""
        self.mode = "socks"
        self.tun_interface = "KizilTun"
        self._watch_stop = threading.Event()
        self._watch_thread = None
        self._log_fh = None
        self._log_path = None

    def is_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def stop(self, log=lambda m: None) -> None:
        self._stop_watchdog()
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=6)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
            log("Гео-выход: sing-box остановлен")
        self._close_log()

    def _open_log(self):
        self._close_log()
        try:
            p = geo_dir() / "sing-box.log"
            self._log_path = p
            self._log_fh = open(p, "ab", buffering=0)
            return self._log_fh
        except Exception:
            return subprocess.DEVNULL

    def _close_log(self):
        try:
            if self._log_fh is not None:
                self._log_fh.close()
        except Exception:
            pass
        self._log_fh = None

    def read_log_tail(self, max_chars: int = 3000) -> str:
        try:
            p = self._log_path or (geo_dir() / "sing-box.log")
            if p.exists():
                data = p.read_bytes()[-8000:].decode("utf-8", errors="replace")
                return data[-max_chars:].strip()
        except Exception:
            pass
        return ""

    def _start_watchdog(self, log):
        self._stop_watchdog()
        if self.mode != "tun":
            return
        self._watch_stop.clear()
        def _run():
            fails = 0
            while not self._watch_stop.is_set():
                if self._watch_stop.wait(15):
                    break
                if not self.is_running():
                    break
                adapter = tun_adapter_present(self.tun_interface)
                tr = {}
                try:
                    tr = trace_via_proxy(self.socks_port, timeout=12)
                except Exception:
                    tr = {}
                loc = (tr.get("loc") or "").upper()
                want = (self.loc or self.country or "").upper()
                if adapter and loc and (not want or loc == want):
                    fails = 0
                    continue
                if adapter and not loc:
                    # SOCKS таймаут при живом адаптере не равен смерти TUN.
                    # sing-box лог показывает живой TUN трафик даже когда
                    # один узел группы отваливается по dial timeout.
                    try:
                        log("Гео-выход TUN watchdog: SOCKS trace недоступен, адаптер жив, TUN не останавливаю loc=%s" % (loc or "-"))
                    except Exception:
                        pass
                    continue
                fails += 1
                try:
                    log("Гео-выход TUN watchdog: проверка %d/3 провалена loc=%s adapter=%s" % (fails, loc or "-", adapter))
                except Exception:
                    pass
                if fails >= 3:
                    try:
                        log("Гео-выход TUN watchdog: останавливаю sing-box, маршруты вернутся обычному соединению")
                    except Exception:
                        pass
                    self.stop(log=log)
                    break
        th = threading.Thread(target=_run, name="geo-tun-watchdog", daemon=True)
        self._watch_thread = th
        th.start()

    def _stop_watchdog(self):
        try:
            self._watch_stop.set()
        except Exception:
            pass
        th = getattr(self, "_watch_thread", None)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            try:
                th.join(timeout=2)
            except Exception:
                pass
        self._watch_thread = None

    def _spawn(self, outbound: dict, country: str, socks_port: int, http_port: int, log, tun: bool = False, tun_interface: str = "KizilTun", extra_outbounds=None, excl_rules=None):
        exe = singbox_exe()
        if not exe.exists():
            raise RuntimeError("sing-box.exe не найден: %s" % exe)
        cfg = build_config(outbound, socks_port, http_port, tun=tun, tun_interface=tun_interface, extra_outbounds=extra_outbounds, excl_rules=excl_rules if tun else None)
        if tun:
            cfg["log"] = {"level": "info", "output": str(geo_dir() / "sing-box.log"), "timestamp": True}
        geo_dir()
        cfg_path = geo_dir() / "active.json"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        if not check_config(cfg_path):
            raise RuntimeError("sing-box отклонил конфиг узла %s" % outbound.get("tag"))
        self.stop(log=log)
        log_fh = self._open_log()
        self.proc = subprocess.Popen(
            [str(exe), "run", "-c", str(cfg_path)],
            stdout=log_fh, stderr=subprocess.STDOUT, **hidden_kwargs(),
        )
        self.cfg_path = cfg_path
        self.socks_port = int(socks_port)
        self.http_port = int(http_port)
        self.country = (country or "").upper()
        self.tag = str(outbound.get("tag") or "")
        self.mode = "tun" if tun else "socks"
        self.tun_interface = tun_interface or "KizilTun"
        time.sleep(1.2)
        return self.proc.poll() is None

    def probe_country(self, country: str, log=lambda m: None, max_nodes: int = 12, want_loc=None, tun: bool = False, tun_interface: str = "KizilTun", settings=None):
        """Найти живые узлы страны.

        socks режим: первый живой узел страны остаётся локальным прокси.
        tun режим: собирает до трёх живых узлов страны через SOCKS,
        потом одним запуском поднимает TUN на urltest группу из них.
        Если TUN не поднялся, бросает ошибку и sing-box не остаётся висеть.
        """
        code = (country or "").strip().upper()
        want = (want_loc or code).upper()
        outs = fetch_subscription(code, log=log)
        socks_port = _free_port(2080)
        http_port = _free_port(2081)
        need = 3 if tun else 1
        limit = max(int(max_nodes or 12), need)
        found = []
        tried = 0
        for ob in outs[:limit]:
            if len(found) >= need:
                break
            tried += 1
            tag = str(ob.get("tag") or "?")
            try:
                if not self._spawn(ob, code, socks_port, http_port, log):
                    log("Гео-выход %s: узел %s сразу завершился" % (code, tag))
                    continue
            except Exception as exc:
                log("Гео-выход %s: узел %s не поднялся: %s" % (code, tag, str(exc)[:200]))
                continue
            tr = trace_via_proxy(socks_port)
            loc = (tr.get("loc") or "").upper()
            log("Гео-выход %s: узел %s -> loc=%s ip=%s colo=%s" % (code, tag, loc or "-", tr.get("ip") or "-", tr.get("colo") or "-"))
            if loc == want:
                found.append((copy.deepcopy(ob), tr))
                self.loc = loc
                if not tun:
                    return {"country": code, "loc": loc, "ip": tr.get("ip") or "", "colo": tr.get("colo") or "",
                            "tag": tag, "socks": "127.0.0.1:%d" % socks_port, "http": "127.0.0.1:%d" % http_port,
                            "socks_port": socks_port, "http_port": http_port, "tried": tried, "mode": "socks", "nodes": 1}
                log("Гео-выход %s TUN: живой узел %d из %d (%s)" % (code, len(found), need, tag))
            self.stop(log=log)
        if not tun:
            self.stop(log=log)
            raise RuntimeError("Гео-выход %s: за %d узлов живой страны %s не нашлось" % (code, tried, want))
        if not found:
            self.stop(log=log)
            raise RuntimeError("Гео-выход %s TUN: за %d узлов живой страны %s не нашлось" % (code, tried, want))
        first_ob, first_tr = found[0]
        extra = [ob for ob, _tr in found[1:]]
        try:
            from . import exclusions as _excl
            excl_rules = _excl.tun_selective_rules(settings or {})
        except Exception:
            excl_rules = []
        if excl_rules:
            log("Гео-выход %s TUN ЭКСПЕРИМЕНТАЛЬНЫЙ выборочный: правил маршрутизации %d" % (code, len(excl_rules)))
        log("Гео-выход %s TUN: запускаю TUN на группе из %d узлов" % (code, len(found)))
        self.stop(log=log)
        tun_ok = False
        last_tail = ""
        for attempt in range(1, 4):
            try:
                ok = self._spawn(first_ob, code, socks_port, http_port, log, tun=True, tun_interface=tun_interface, extra_outbounds=extra, excl_rules=excl_rules)
            except Exception as exc:
                ok = False
                last_tail = str(exc)
                log("Гео-выход %s TUN попытка %d: %s" % (code, attempt, last_tail[:300]))
            if ok:
                time.sleep(1.5)
                if self.is_running() and tun_adapter_present(tun_interface):
                    tun_ok = True
                    break
                if self.is_running():
                    log("Гео-выход %s TUN попытка %d: sing-box жив, но адаптер %s не появился" % (code, attempt, tun_interface))
            tail = self.read_log_tail()
            if tail:
                last_tail = tail
                log("Гео-выход %s TUN попытка %d хвост sing-box.log: %s" % (code, attempt, tail.replace(chr(10), " | ")[:1200]))
            self.stop(log=log)
            time.sleep(1.0)
        if not tun_ok:
            tail = self.read_log_tail() or last_tail
            msg = "Гео-выход %s: sing-box не поднял TUN на группе узлов после 3 попыток" % code
            if tail:
                msg += ". Хвост лога: " + tail.replace(chr(10), " | ")[:1500]
            raise RuntimeError(msg)
        self._start_watchdog(log)
        return {"country": code, "loc": want, "ip": first_tr.get("ip") or "", "colo": first_tr.get("colo") or "",
                "tag": str(first_ob.get("tag") or ""), "socks": "127.0.0.1:%d" % socks_port, "http": "127.0.0.1:%d" % http_port,
                "socks_port": socks_port, "http_port": http_port, "tried": tried, "mode": "tun", "tun_interface": tun_interface or "KizilTun", "nodes": len(found)}
