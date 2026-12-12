"""Управление zapret (Flowseal/zapret-discord-youtube): стратегии, служба, списки.

Логика парсинга/установки службы повторяет service.bat:
- аргументы winws2.exe достаются из general*.bat (после winws2.exe до конца команды),
- переменные %BIN%/%LISTS%/%LUA%/%GameFilter*%/%YoutubeWS*% подставляются из настроек,
- служба создаётся как `sc create zapret binPath= "\\"<bin>\winws2.exe\\" --chdir <args>"`.
"""

import re
import subprocess
import threading
from pathlib import Path

from . import paths
from .util import (
    enable_tcp_timestamps,
    hidden_kwargs,
    is_admin,
    kill_image,
    process_running,
    purge_windivert,
    run_capture,
    service_state,
    service_stop_delete,
    windows_split,
)

SERVICE_NAME = "zapret"
REG_VALUE = "zapret-discord-youtube"

YOUTUBE_WS_MODES = ("disabled", "ws-fake", "ws-disorder", "ws-disorder2")
GAME_FILTER_MODES = ("disabled", "all", "tcp", "udp")


class ZapretError(RuntimeError):
    pass


def zapret_root() -> Path:
    return paths.zapret_dir()


def list_strategies():
    root = zapret_root()
    bats = []
    for f in root.glob("general*.bat"):
        if f.name.lower().startswith("service"):
            continue
        bats.append(f.name)
    bats.sort(key=lambda s: re.sub(r"\d+", lambda m: m.group(0).zfill(8), s.lower()))
    return bats


def service_install_root() -> Path | None:
    """Корень установки Zapret по binPath службы zapret.

    Служба ставится как "<root>/bin/winws2.exe" --chdir ... , поэтому
    родитель bin и есть корень. Если службы нет, возвращаем None и
    вызывающий берёт bundled копию KizilBypass.
    """
    try:
        bp = service_binpath(SERVICE_NAME)
    except Exception:
        bp = None
    if not bp:
        return None
    try:
        exe = Path(str(bp).strip().strip('"'))
        if exe.parent.name.lower() == "bin":
            return exe.parent.parent
        return exe.parent
    except Exception:
        return None


def installed_roots() -> list:
    """Все найденные корни Zapret: служба, bundled рабочая копия, assets.

    Порядок важен для чтения конфигурации пользователя: сначала то,
    что реально установлено и может крутиться как служба, потом
    рабочая копия KizilBypass, потом bundled assets как источник
    стратегий. Дубли по разрешённому пути убираются.
    """
    out = []
    seen = set()
    def _add(p):
        if p is None:
            return
        try:
            q = Path(p)
            key = str(q.resolve()).lower()
        except Exception:
            q = Path(p)
            key = str(q).lower()
        if key not in seen:
            seen.add(key)
            out.append(q)
    _add(service_install_root())
    try:
        _add(zapret_root())
    except Exception:
        pass
    try:
        _add(paths.zapret_assets_dir())
    except Exception:
        pass
    return out


def read_user_exclusions_from(root) -> dict:
    """Исключения из user списков одного корня Zapret.

    Возвращает домены из list-exclude-user.txt и IP/подсети из
    ipset-exclude-user.txt без управляемых маркеров KizilBypass:
    эти строки уже живут в настройках приложения отдельно.
    """
    result = {"root": str(root), "domains": [], "ips": []}
    if root is None:
        return result
    lists = Path(root) / "lists"
    def _clean(path):
        vals = []
        try:
            if not path.exists():
                return vals
            inside = False
            for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = raw.strip()
                if s.startswith("# --- KizilBypass exclusions"):
                    inside = True
                    continue
                if s.startswith("# --- end KizilBypass exclusions"):
                    inside = False
                    continue
                if inside or not s or s.startswith("#"):
                    continue
                vals.append(s)
        except Exception:
            pass
        return vals
    result["domains"] = _clean(lists / "list-exclude-user.txt")
    result["ips"] = _clean(lists / "ipset-exclude-user.txt")
    return result


def ensure_user_lists() -> None:
    lists = zapret_root() / "lists"
    lists.mkdir(parents=True, exist_ok=True)
    f = lists / "ipset-exclude-user.txt"
    if not f.exists():
        f.write_text("203.0.113.113/32\n", encoding="utf-8")
    f = lists / "list-general-user.txt"
    if not f.exists():
        f.write_text("# Never leave this file empty\ndomain.example.abc\n", encoding="utf-8")
    f = lists / "list-exclude-user.txt"
    if not f.exists():
        f.write_text("domain.example.abc\n", encoding="utf-8")


def _game_filter_vars(settings):
    mode = (settings.get("game_filter_mode") or "disabled").lower()
    tcp_range = settings.get("game_tcp_range") or "1024-65535"
    udp_range = settings.get("game_udp_range") or "1024-65535"
    if mode == "all":
        return tcp_range, udp_range
    if mode == "tcp":
        return tcp_range, "12"
    if mode == "udp":
        return "12", udp_range
    return "12", "12"


def _youtube_ws_vars(settings):
    mode = (settings.get("youtube_ws_mode") or "ws-disorder").lower()
    if mode not in YOUTUBE_WS_MODES:
        mode = "ws-disorder"
    if mode == "disabled":
        return "", ""
    actions_map = {
        "ws-fake": '--lua-desync=fake:blob=gz:tcp_seq=-10000:tcp_ack=-66000:ip_id=zero:repeats=5 '
                   '--lua-desync=multidisorder:pos=1,midsld:ip_id=zero',
        "ws-disorder": "--lua-desync=multidisorder:pos=1,midsld-1:ip_id=zero",
        "ws-disorder2": "--lua-desync=multidisorder:pos=1,sld+2,midsld+2,endhost-3:ip_id=zero",
    }
    extra_map = {"ws-fake": '--blob=gz:0x00000000'}
    options = ('--wf-tcp-empty=1 --ipcache-hostname=1 '
               r'--lua-init=@"..\lua\wssize-compensate.lua" '
               r'--lua-init=@"..\lua\wssize-retry.lua"')
    if mode in extra_map:
        options += " " + extra_map[mode]
    profile = ("--name=GooglevideoWS --filter-tcp=443 --hostlist-domains=googlevideo.com --payload=all "
               "--in-range=-s1 --lua-desync=wssize_first_retry --lua-desync=wssize_compensate "
               f"--in-range=x --lua-desync=wssize:wsize=1:scale=1 --payload=tls_client_hello "
               f"{actions_map[mode]} --new")
    return options, profile


def _extract_winws_args(bat_path: Path) -> str:
    """Достаёт хвост команды winws2.exe из .bat (как service.bat :service_install)."""
    text = bat_path.read_text(encoding="cp1251", errors="replace")
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if "winws2.exe" in line and "start" in line.lower():
            tail = line.split("winws2.exe", 1)[1]
            tail = tail.strip().strip(chr(34)).strip()
            parts = [tail]
            j = idx
            cur = tail
            while cur.rstrip().endswith("^") and j + 1 < len(lines):
                j += 1
                nxt = lines[j]
                if nxt.strip() == "":
                    continue
                parts.append(nxt)
                cur = nxt
            cleaned = []
            for part in parts:
                s = part.rstrip()
                if s.endswith("^"):
                    s = s[:-1].rstrip()
                cleaned.append(s)
            args = " ".join(cleaned).strip()
            return args
    raise ZapretError(f"В {bat_path.name} не найдена команда запуска winws2.exe")


def build_args(strategy_name: str, settings) -> list:
    """Собирает argv для winws2.exe из general*.bat + настроек."""
    root = zapret_root()
    bat = root / strategy_name
    if not bat.exists():
        raise ZapretError(f"Стратегия не найдена: {strategy_name}")
    raw = _extract_winws_args(bat)

    bin_dir = str((root / "bin").resolve()) + "\\"
    lists_dir = str((root / "lists").resolve()) + "\\"
    lua_dir = str((root / "lua").resolve()) + "\\"
    gf_tcp, gf_udp = _game_filter_vars(settings)
    yt_opts, yt_profile = _youtube_ws_vars(settings)

    replaced = (
        raw.replace("%BIN%", bin_dir)
        .replace("%LISTS%", lists_dir)
        .replace("%LUA%", lua_dir)
        .replace("%GameFilterTCP%", gf_tcp)
        .replace("%GameFilterUDP%", gf_udp)
        .replace("%GameFilter%", gf_tcp)
        .replace("%YoutubeWSOptions%", yt_opts)
        .replace("%YoutubeWSProfile%", yt_profile)
    )
    tokens = windows_split(replaced)
    return ["--chdir", str((root / "bin").resolve())] + tokens


def _quote_args(args) -> str:
    out = []
    for a in args:
        a = str(a)
        if " " in a or "\t" in a:
            out.append('"' + a.replace('"', '\\"') + '"')
        else:
            out.append(a)
    return " ".join(out)


class ZapretProcess:
    """Долгоживущий процесс winws2.exe (ручной запуск из GUI)."""

    def __init__(self):
        self.proc = None
        self._lock = threading.Lock()
        self._stopping = False

    def is_running(self) -> bool:
        with self._lock:
            return self.proc is not None and self.proc.poll() is None

    def start(self, strategy_name, settings, on_line=None):
        ensure_user_lists()
        args = build_args(strategy_name, settings)
        bin_dir = zapret_root() / "bin"
        exe = bin_dir / "winws2.exe"
        enable_tcp_timestamps()
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                self.stop()
            self._stopping = False
            self.proc = subprocess.Popen(
                [str(exe)] + args,
                cwd=str(bin_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="cp866",
                errors="replace",
                **hidden_kwargs(),
            )

            def _reader():
                proc = self.proc
                try:
                    for line in proc.stdout:  # type: ignore[union-attr]
                        if on_line:
                            on_line(line.rstrip())
                except Exception:
                    pass

            threading.Thread(target=_reader, daemon=True).start()
        return args

    def stop(self):
        with self._lock:
            self._stopping = True
            proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def process_running_winws() -> bool:
    return process_running("winws2.exe") or process_running("winws.exe")


def service_installed() -> bool:
    return service_state(SERVICE_NAME) is not None


def current_strategy_from_registry():
    rc, out, _ = run_capture(
        ["reg", "query", r"HKLM\System\CurrentControlSet\Services\zapret", "/v", REG_VALUE],
        timeout=10,
    )
    if rc == 0:
        m = re.search(r"REG_SZ\s+(.+)", out)
        if m:
            return m.group(1).strip()
    return None


def install_service(strategy_name, settings) -> str:
    if not is_admin():
        raise ZapretError("Требуются права администратора для установки службы")
    ensure_user_lists()
    args = build_args(strategy_name, settings)
    enable_tcp_timestamps()
    bin_path = zapret_root() / "bin"
    exe = bin_path / "winws2.exe"
    quoted = _quote_args(args).replace('"', '\\"')
    binpath = f'"{exe}" {quoted}'

    service_stop_delete(SERVICE_NAME)
    rc, out, err = run_capture(
        ["sc", "create", SERVICE_NAME, "binPath=", binpath,
         "DisplayName=", "KizilBypass (zapret)", "start=", "auto"],
        timeout=20,
    )
    if rc != 0:
        raise ZapretError(f"sc create не выполнен: {(err or out).strip()[:1000]}")
    run_capture(["sc", "description", SERVICE_NAME, "KizilBypass DPI bypass (Flowseal zapret)"])
    run_capture(["sc", "start", SERVICE_NAME], timeout=20)
    run_capture(
        ["reg", "add", r"HKLM\System\CurrentControlSet\Services\zapret",
         "/v", REG_VALUE, "/t", "REG_SZ", "/d", Path(strategy_name).stem, "/f"],
        timeout=10,
    )
    return f"Служба установлена ({strategy_name}), состояние: {service_state(SERVICE_NAME)}"


def remove_services() -> None:
    if not is_admin():
        raise ZapretError("Требуются права администратора")
    service_stop_delete(SERVICE_NAME)
    for svc in ("winws1", "winws2", "GoodbyeDPI", "discordfix_zapret"):
        service_stop_delete(svc)
    purge_windivert()
    kill_image("winws2.exe")
    kill_image("winws.exe")


def stop_service_sc(log=lambda m: None):
    """Останавливает службу zapret через sc stop С ДОЖИДАНИЕМ STOPPED.

    Раньше логировался только вывод sc stop (STOP_PENDING) и функция
    возвращалась, хотя служба ещё останавливалась, — следующий старт
    manual winws2 в probe конфликтовал с ещё живой службой. Теперь ждём
    фактического STOPPED до 30 с; если не дождались — пробуем sc kill не
    используем (может уронить драйвер), а честно возвращаем последнее
    состояние.
    """
    if service_state(SERVICE_NAME) in ("STOPPED", None):
        return "already-stopped" if service_state(SERVICE_NAME) == "STOPPED" else "not-installed"
    rc, out, err = run_capture(["sc", "stop", SERVICE_NAME], timeout=25)
    log("zapret: sc stop rc=%s %s" % (rc, (out or err).strip()[:200]))
    import time as _t
    deadline = _t.time() + 30
    while _t.time() < deadline:
        if service_state(SERVICE_NAME) == "STOPPED":
            log("zapret: служба остановлена (STOPPED)")
            return "STOPPED"
        _t.sleep(1)
    state = service_state(SERVICE_NAME)
    log("zapret: ВНИМАНИЕ служба не остановилась за 30 с (состояние: %s)" % state)
    return state or "unknown"


def endpoint_excluded(host) -> bool:
    """True, если хост/подсеть уже есть в ipset-exclude-user.txt."""
    h = str(host or "").strip()
    if not h:
        return False
    f = zapret_root() / "lists" / "ipset-exclude-user.txt"
    if not f.exists():
        return False
    content = f.read_text(encoding="utf-8", errors="ignore")
    return h in content


def ensure_endpoint_excluded(endpoint, log=lambda m: None):
    """Добавляет endpoint WireSock в ipset-exclude-user.txt (идемпотентно).

    Нужен совместному режиму: winws2 не должен вмешиваться в сам
    туннельный UDP-трафик WireSock. Endpoint может быть доменом
    (engage.cloudflareclient.com:2408) или IP:port — в список пишется
    хост как есть; если это домен, дополнительно пробуем резолв в IP/32.
    Возвращает добавленную строку или "" если уже было/нечего добавлять.
    """
    ep = str(endpoint or "").strip()
    if not ep:
        return ""
    host = ep
    if ep.startswith("["):
        host = ep.split("]", 1)[0].strip("[")
    elif ":" in ep:
        host = ep.rsplit(":", 1)[0]
    host = host.strip()
    if not host:
        return ""
    ensure_user_lists()
    f = zapret_root() / "lists" / "ipset-exclude-user.txt"
    content = f.read_text(encoding="utf-8", errors="ignore") if f.exists() else ""
    lines = [host]
    # если хост — домен, добавим и разрешённый IP (winws2 ipset матчит по IP)
    try:
        import ipaddress as _ip
        _ip.ip_address(host)
    except Exception:
        try:
            import socket as _sock
            for fam_ip in _sock.getaddrinfo(host, None):
                ip = fam_ip[4][0]
                cand = ip if ":" in ip else ip + "/32"
                if cand not in lines:
                    lines.append(cand)
        except Exception:
            pass
    added = []
    for cand in lines:
        if cand not in content:
            added.append(cand)
    if not added:
        return ""
    if content and not content.endswith("\n"):
        content += "\n"
    content += "\n".join(added) + "\n"
    f.write_text(content, encoding="utf-8")
    log("zapret: endpoint WireSock добавлен в ipset-exclude-user.txt: %s" % ", ".join(added))
    return added[0]


def ipset_status() -> str:
    f = zapret_root() / "lists" / "ipset-all.txt"
    if not f.exists():
        return "none"
    raw = f.read_text(encoding="utf-8", errors="ignore")
    if not raw.strip():
        return "any"
    if "203.0.113.113/32" in raw:
        return "none"
    return "loaded"


def ipset_cycle() -> str:
    lists = zapret_root() / "lists"
    list_file = lists / "ipset-all.txt"
    backup = lists / "ipset-all.txt.backup"
    status = ipset_status()
    if status == "loaded":
        if backup.exists():
            backup.unlink()
        if list_file.exists():
            list_file.rename(backup)
        list_file.write_text("203.0.113.113/32\n", encoding="utf-8")
    elif status == "none":
        list_file.write_text("", encoding="utf-8")
    else:
        if backup.exists():
            if list_file.exists():
                list_file.unlink()
            backup.rename(list_file)
        else:
            raise ZapretError("Нет бэкапа ipset-all.txt.backup — сначала обновите список IPSet")
    return ipset_status()


IPSET_URL = "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/.service/ipset-service.txt"
HOSTS_URL = "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/.service/hosts"


def update_ipset_list(log=lambda m: None) -> str:
    import shutil
    import urllib.request

    lists = zapret_root() / "lists"
    list_file = lists / "ipset-all.txt"
    backup = lists / "ipset-all.txt.backup"
    if list_file.exists():
        shutil.copy2(list_file, backup)
    with urllib.request.urlopen(IPSET_URL, timeout=30) as resp:
        data = resp.read().decode("utf-8", errors="replace")
    if not data.strip():
        raise ZapretError("Сервер вернул пустой ipset")
    list_file.write_text(data, encoding="utf-8")
    try:
        marker = zapret_root() / ".service" / "ipset-service.txt"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(data, encoding="utf-8")
    except Exception:
        pass
    log("ipset-all.txt обновлён")
    return ipset_status()


def hosts_status() -> str:
    hosts = Path(r"C:\Windows\System32\drivers\etc\hosts")
    local = zapret_root() / ".service" / "hosts"
    if not local.exists() or not hosts.exists():
        return "unknown"
    lines = [l.strip() for l in local.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
    if not lines:
        return "unknown"
    content = hosts.read_text(encoding="utf-8", errors="ignore")
    first, last = lines[0], lines[-1]
    missing = first not in content or last not in content
    return "needs_update" if missing else "ok"


def check_updates():
    import urllib.request

    vf = zapret_root() / ".service" / "version.txt"
    local = vf.read_text(encoding="utf-8", errors="ignore").strip() if vf.exists() else ""
    url = "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/main/.service/version.txt"
    with urllib.request.urlopen(url, timeout=15) as resp:
        remote = resp.read().decode("utf-8", errors="ignore").strip()
    return local, remote
