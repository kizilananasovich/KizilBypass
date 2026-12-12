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


def build_config(outbound: dict, socks_port: int, http_port: int, tun: bool = False, tun_interface: str = "KizilTun") -> dict:
    """Один outbound + локальные SOCKS5 и HTTP inbound.

    tun=False: только локальный прокси, системный трафик не перехватываем.
    tun=True: дополнительно TUN inbound для всей системы. Подбор узла
    всегда идёт в socks режиме, TUN поднимается только на финальном
    найденном узле, чтобы плохой узел не уронил маршруты.
    """
    ob = copy.deepcopy(outbound)
    ob.setdefault("tag", "geo-out")
    inbounds = [
        {"type": "socks", "tag": "geo-socks", "listen": "127.0.0.1", "listen_port": int(socks_port)},
        {"type": "http", "tag": "geo-http", "listen": "127.0.0.1", "listen_port": int(http_port)},
    ]
    if tun:
        inbounds.append({
            "type": "tun",
            "tag": "geo-tun",
            "interface_name": tun_interface or "KizilTun",
            "address": ["172.18.0.1/30", "fdfe:dcba:9876::1/126"],
            "auto_route": True,
            "strict_route": True,
            "stack": "mixed",
        })
    return {
        "log": {"level": "error"},
        "inbounds": inbounds,
        "outbounds": [ob],
        "route": {"auto_detect_interface": True, "final": ob.get("tag") or "geo-out"} if tun else {"final": ob.get("tag") or "geo-out"},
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
        self._log_fh = None
        self._log_path = None

    def is_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def stop(self, log=lambda m: None) -> None:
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

    def _spawn(self, outbound: dict, country: str, socks_port: int, http_port: int, log, tun: bool = False, tun_interface: str = "KizilTun"):
        exe = singbox_exe()
        if not exe.exists():
            raise RuntimeError("sing-box.exe не найден: %s" % exe)
        cfg = build_config(outbound, socks_port, http_port, tun=tun, tun_interface=tun_interface)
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

    def probe_country(self, country: str, log=lambda m: None, max_nodes: int = 12, want_loc=None, tun: bool = False, tun_interface: str = "KizilTun"):
        """Найти живой узел страны и оставить его поднятым.

        Узлы перебираются по одному: поднял один sing-box, проверил trace,
        не та страна или мёртв - убил только его и взял следующий.
        Возвращает dict результата или бросает RuntimeError.
        """
        code = (country or "").strip().upper()
        want = (want_loc or code).upper()
        outs = fetch_subscription(code, log=log)
        socks_port = _free_port(2080)
        http_port = _free_port(2081)
        tried = 0
        for ob in outs[: int(max_nodes or 12)]:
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
                self.loc = loc
                if tun:
                    log("Гео-выход %s: узел %s живой, перезапускаю его в TUN режиме" % (code, tag))
                    self.stop(log=log)
                    tun_ok = False
                    last_tail = ""
                    for attempt in range(1, 4):
                        if self._spawn(ob, code, socks_port, http_port, log, tun=True, tun_interface=tun_interface):
                            time.sleep(1.5)
                            if self.is_running() and tun_adapter_present(tun_interface):
                                tun_ok = True
                                break
                            if self.is_running():
                                log("Гео-выход %s TUN попытка %d: sing-box жив, но адаптер %s не появился в системе" % (code, attempt, tun_interface))
                        last_tail = self.read_log_tail()
                        if last_tail:
                            log("Гео-выход %s TUN попытка %d хвост sing-box.log: %s" % (code, attempt, last_tail.replace(chr(10), " | ")[:1200]))
                        self.stop(log=log)
                        time.sleep(1.0)
                    if not tun_ok:
                        tail = self.read_log_tail()
                        msg = "Гео-выход %s: sing-box не поднял TUN на узле %s после 3 попыток" % (code, tag)
                        if tail:
                            msg += ". Хвост лога: " + tail.replace(chr(10), " | ")[:1500]
                        raise RuntimeError(msg)
                    return {"country": code, "loc": loc, "ip": tr.get("ip") or "", "colo": tr.get("colo") or "",
                            "tag": tag, "socks": "127.0.0.1:%d" % socks_port, "http": "127.0.0.1:%d" % http_port,
                            "socks_port": socks_port, "http_port": http_port, "tried": tried, "mode": "tun", "tun_interface": tun_interface or "KizilTun"}
                return {"country": code, "loc": loc, "ip": tr.get("ip") or "", "colo": tr.get("colo") or "",
                        "tag": tag, "socks": "127.0.0.1:%d" % socks_port, "http": "127.0.0.1:%d" % http_port,
                        "socks_port": socks_port, "http_port": http_port, "tried": tried, "mode": "socks"}
            self.stop(log=log)
        self.stop(log=log)
        raise RuntimeError("Гео-выход %s: за %d узлов живой страны %s не нашлось" % (code, tried, want))
