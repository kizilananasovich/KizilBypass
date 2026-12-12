"""Общие утилиты: запуск команд, службы Windows, проверка админа."""

import ctypes
import os
import re
import subprocess

# Все внешние процессы запускаются БЕЗ окна консоли (иначе мелькают cmd-окна).
CREATE_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
_STARTUPINFO = None


def hidden_kwargs(extra=None):
    """kwargs для subprocess: без окна консоли (CREATE_NO_WINDOW + STARTUPINFO SW_HIDE)."""
    global _STARTUPINFO
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = CREATE_NO_WINDOW
        if _STARTUPINFO is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_SHOW: новое окно обязано быть видимым
            _STARTUPINFO = si
        kw["startupinfo"] = _STARTUPINFO
    if extra:
        kw.update(extra)
    return kw


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_admin() -> bool:
    """Перезапуск текущего процесса от администратора (UAC)."""
    import sys
    try:
        exe = sys.executable
        params = " ".join('"%s"' % a for a in sys.argv[1:])
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params or None, None, 5)  # SW_SHOW  # SW_SHOW: новое окно обязано быть видимым
        return int(rc) > 32
    except Exception:
        return False


def service_binpath(name: str):
    """Путь бинаря службы из sc qc (без кавычек)."""
    rc, out, _ = run_capture(["sc", "qc", name], timeout=10)
    if rc != 0:
        return None
    m = re.search(r"BINARY_PATH_NAME\s*:\s*(.+)", out)
    if not m:
        m = re.search(r"двоичного_файла\s*:\s*(.+)", out, re.I)
    if not m:
        return None
    return m.group(1).strip().strip('"')


def run_capture(cmd, timeout=30, cwd=None, encoding="cp866", env=None):
    """Запуск с захватом вывода. Возвращает (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            **hidden_kwargs(),
        )
        out = (proc.stdout or b"").decode(encoding, errors="replace")
        err = (proc.stderr or b"").decode(encoding, errors="replace")
        return proc.returncode, out, err
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode(encoding, errors="replace") if exc.stdout else ""
        return -1, out, "TIMEOUT"
    except Exception as exc:  # noqa: BLE001
        return -1, "", str(exc)


def kill_image(image_name: str) -> None:
    subprocess.run(
        ["taskkill", "/F", "/IM", image_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
        **hidden_kwargs(),
    )


def process_running(image_name: str) -> bool:
    rc, out, _ = run_capture(["tasklist", "/FI", f"IMAGENAME eq {image_name}"], timeout=10)
    return rc == 0 and image_name.lower() in out.lower()


def service_state(name: str):
    """Возвращает 'RUNNING' / 'STOPPED' / None если службы нет."""
    rc, out, _ = run_capture(["sc", "query", name], timeout=10)
    if rc != 0 or "1060" in out:  # ERROR_SERVICE_DOES_NOT_EXIST
        return None
    m = re.search(r"STATE\s*:\s*\d+\s+(\w+)", out)
    if not m:
        # Русская локаль sc.exe: «Состояние : 4  RUNNING»
        m = re.search(r":\s*\d+\s+(RUNNING|STOPPED|START_PENDING|STOP_PENDING|PAUSED|CONTINUE_PENDING|PAUSE_PENDING)", out)
    return m.group(1).upper() if m else None


def service_stop_delete(name: str) -> None:
    subprocess.run(["net", "stop", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, **hidden_kwargs())
    subprocess.run(["sc", "delete", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, **hidden_kwargs())


def purge_windivert() -> None:
    for svc in ("WinDivert", "WinDivert14"):
        service_stop_delete(svc)


def enable_tcp_timestamps() -> bool:
    """service.bat :tcp_enable — нужно для корректной работы autottl/fake."""
    rc, out, _ = run_capture(
        ["netsh", "interface", "tcp", "show", "global"], timeout=10
    )
    if rc == 0 and "timestamps" in out.lower() and "enabled" in out.lower():
        return True
    rc, _, _ = run_capture(
        ["netsh", "interface", "tcp", "set", "global", "timestamps=enabled"], timeout=10
    )
    return rc == 0


def open_path(path) -> None:
    os.startfile(str(path))  # noqa: S606 - локальный запуск проводника/файла


def windows_split(s: str):
    """Разбиение строки аргументов с учётом кавычек (пути с пробелами)."""
    import shlex

    try:
        tokens = shlex.split(s, posix=True)
    except ValueError:
        tokens = s.split()
    return [t for t in tokens if t.strip() != ""]


_VIRTUAL_IFACE_MARKERS = (
    "wiresock", "wireguard", "tap-windows", "tap-win32", "tunnelbear",
    "radmin", "hamachi", "zerotier", "tailscale", "openvpn", "sstap",
)


def physical_default_ipv4():
    """IPv4 физического интерфейса по маршруту 0.0.0.0/0 (мимо VPN/виртуальных адаптеров).

    Нужен, чтобы curl в GoodCheck шёл напрямую, не отключая WireSock:
    --interface <физ. IP> честно выводит сокет мимо туннеля при живом соединении.
    Возвращает строку IP или None, если физический маршрут не найден.
    """
    import ipaddress

    rc, out, _ = run_capture(["route", "print", "-4"], timeout=15)
    if rc != 0 or not out:
        return None
    best = None  # (metric, ifaddr)
    for raw in out.splitlines():
        s = raw.strip()
        if not s.startswith("0.0.0.0"):
            continue
        parts = s.split()
        if len(parts) < 5:
            continue
        try:
            metric = int(parts[-1])
        except Exception:
            continue
        ifaddr = parts[3]
        try:
            ip = ipaddress.ip_address(ifaddr)
        except Exception:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        # Имя интерфейса по этой строке route print напрямую не выводится;
        # виртуальные адаптеры дополнительно отсекаем по подсети адреса:
        # туннельные адреса WireSock лежат в 172.16.0.2, Radmin — 26.x.
        if ifaddr.startswith("172.16.0.") or ifaddr.startswith("26."):
            continue
        if best is None or metric < best[0]:
            best = (metric, ifaddr)
    if not best:
        return None
    return best[1]
