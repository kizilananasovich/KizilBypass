# -*- coding: utf-8 -*-
"""Diag: port of service.bat :service_diagnostics (checks only, no UI hooks)."""
import hashlib
import os
import re
import shutil
from pathlib import Path

from . import zapret_mgr
from .util import (enable_tcp_timestamps, is_admin, kill_image,
                   process_running, run_capture, service_state,
                   service_stop_delete)

OK = "ok"
WARN = "warn"
ERR = "err"


def _check(name, ok, warn_msg=None, err_msg=None):
    if ok:
        return (name, OK, "")
    if warn_msg is not None:
        return (name, WARN, warn_msg)
    return (name, ERR, err_msg or "")


def _sc_all():
    rc, out, _ = run_capture(["sc", "query"], timeout=20)
    return out if rc == 0 else ""


def is_cyrillic_path(p):
    return re.search("\u0400-\u04FF", str(p)) is not None


def run_diagnostics(fix=False):
    res = []
    zp = zapret_mgr.zapret_root()
    rc, out, _ = run_capture(["sc", "query", "BFE"], timeout=10)
    res.append(_check("Base Filtering Engine", "RUNNING" in out.upper(),
                      err_msg="BFE ne zapushen — nuzhen dlya zapret"))
    rc, out, _ = run_capture(["reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings", "/v", "ProxyEnable"], timeout=10)
    if re.search(r"ProxyEnable\s+REG_DWORD\s+0x1", out, re.I):
        rc2, out2, _ = run_capture(["reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings", "/v", "ProxyServer"], timeout=10)
        m2 = re.search(r"ProxyServer\s+REG_SZ\s+(.+)", out2)
        res.append(("System proxy", WARN, "Vklyuchen: " + (m2.group(1).strip() if m2 else "?")))
    else:
        res.append(("System proxy", OK, ""))
    rc, out, _ = run_capture(["netsh", "interface", "tcp", "show", "global"], timeout=10)
    ts_ok = ("timestamps" in out.lower() and "enabled" in out.lower())
    if ts_ok:
        res.append(("TCP timestamps", OK, "enabled"))
    elif fix:
        res.append(("TCP timestamps", OK if enable_tcp_timestamps() else ERR, "fix"))
    else:
        res.append(("TCP timestamps", WARN, "otklyucheny"))
    res.append(_check("Adguard", not process_running("AdguardSvc.exe"),
                      err_msg="AdguardSvc.exe zapushen (issue #417)"))
    allsc = _sc_all()
    res.append(_check("Killer", not re.search(r"Killer", allsc, re.I), err_msg="Killer nayden"))
    intel = bool(re.search(r"Intel", allsc, re.I) and re.search(r"Connectivity", allsc, re.I))
    res.append(_check("Intel Connectivity", not intel, err_msg="Intel Connectivity nayden"))
    cp = bool(re.search(r"TracSrvWrapper", allsc, re.I) or re.search(r"EPWD", allsc))
    res.append(_check("Check Point", not cp, err_msg="Check Point nayden"))
    res.append(_check("SmartByte", not re.search(r"SmartByte", allsc, re.I), err_msg="SmartByte nayden"))
    if is_cyrillic_path(zp):
        res.append(("Cyrillic path", WARN, str(zp)))
    else:
        res.append(("Cyrillic path", OK, str(zp)))
    od = os.environ.get("OneDrive", "")
    if od and str(zp).lower().startswith(od.lower()):
        res.append(("OneDrive", ERR, "Zapret v OneDrive"))
    else:
        res.append(("OneDrive", OK, ""))
    has_sys = any((zp / "bin").glob("*.sys")) if (zp / "bin").exists() else False
    res.append(_check("WinDivert64.sys", has_sys, err_msg="ne nayden v bin"))
    vpn_names = []
    for mm in re.finditer(r"SERVICE_NAME:\s*(.+)", allsc):
        nm = mm.group(1).strip()
        if re.search(r"VPN|HappService", nm, re.I):
            vpn_names.append(nm)
    res.append(("VPN services", WARN if vpn_names else OK, ", ".join(sorted(set(vpn_names)))))
    rc, out, _ = run_capture(["powershell", "-NoProfile", "-Command", "Get-ChildItem -Recurse -Path 'HKLM:System\\CurrentControlSet\\Services\\Dnscache\\InterfaceSpecificParameters\\' | Get-ItemProperty | Where-Object { $_.DohFlags -gt 0 } | Measure-Object | Select-Object -ExpandProperty Count"], timeout=25)
    doh = False
    try:
        doh = int((out or "0").strip().splitlines()[-1]) > 0
    except Exception:
        doh = False
    res.append(("Secure DNS (DoH)", OK if doh else WARN, "" if doh else "DoH v Windows ne nayden"))
    hosts = Path(r"C:\Windows\System32\drivers\etc\hosts")
    yt = False
    if hosts.exists():
        txt = hosts.read_text(encoding="utf-8", errors="ignore").lower()
        yt = ("youtube.com" in txt) or ("youtu.be" in txt)
    res.append(_check("Hosts youtube", not yt, warn_msg="V hosts est youtube"))
    winws_run = process_running("winws2.exe")
    wd = service_state("WinDivert")
    if (not winws_run) and wd in ("RUNNING", "STOP_PENDING"):
        if fix:
            service_stop_delete("WinDivert")
            if service_state("GoodbyeDPI") is not None:
                service_stop_delete("GoodbyeDPI")
                service_stop_delete("WinDivert")
            res.append(("WinDivert conflict", OK if service_state("WinDivert") is None else ERR, "fix"))
        else:
            res.append(("WinDivert conflict", WARN, "winws2 ne zapushen, WinDivert=%s" % wd))
    else:
        res.append(("WinDivert", OK, ""))
    conflicts = [s for s in ("GoodbyeDPI", "discordfix_zapret", "winws1", "winws2") if service_state(s) is not None]
    if conflicts:
        if fix:
            for s in conflicts:
                service_stop_delete(s)
            service_stop_delete("WinDivert")
            service_stop_delete("WinDivert14")
            res.append(("Conflicting bypasses", OK, ", ".join(conflicts)))
        else:
            res.append(("Conflicting bypasses", ERR, ", ".join(conflicts)))
    else:
        res.append(("Conflicting bypasses", OK, ""))
    res.append(_check("Admin rights", is_admin(), warn_msg="Zapusk bez administratora"))
    return res


def format_report(results):
    lines = []
    for name, status, msg in results:
        tag = {OK: "[ OK ]", WARN: "[WARN]", ERR: "[ERR ]"}.get(status, "[ ?  ]")
        lines.append(tag + " " + name + ((" — " + msg) if msg else ""))
    return chr(10).join(lines)


def clear_discord_cache():
    appdata = os.environ.get("APPDATA", "")
    targets = [
        ("Discord.exe", "Discord", Path(appdata) / "discord"),
        ("DiscordPTB.exe", "Discord PTB", Path(appdata) / "discordptb"),
        ("DiscordCanary.exe", "Discord Canary", Path(appdata) / "discordcanary"),
        ("DiscordDevelopment.exe", "Discord Dev", Path(appdata) / "discorddevelopment"),
    ]
    msgs = []
    found = False
    for exe, name, cache in targets:
        if not cache.exists():
            continue
        found = True
        if process_running(exe):
            kill_image(exe)
            msgs.append(name + " zakryt")
        for sub in ("Cache", "Code Cache", "GPUCache"):
            d = cache / sub
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
                msgs.append(name + ": " + sub + (" udalen" if not d.exists() else " NE udalos"))
    if not found:
        msgs.append("Ustanovki Discord ne naydeny")
    return msgs


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def list_fake_files():
    bin_dir = zapret_mgr.zapret_root() / "bin"
    if not bin_dir.exists():
        return [], {}, {}
    hashes = {}
    for p in sorted(bin_dir.glob("*.bin")):
        try:
            hashes[p.name] = _sha256(p)
        except Exception:
            hashes[p.name] = ""
    fakes = [p.name for p in sorted(bin_dir.glob("*.bin")) if not p.name.startswith("ACTIVE_")]
    current = {}
    for active, label in (("ACTIVE_DISCORD_UDP.bin", "discord"), ("ACTIVE_GAME_UDP.bin", "game")):
        cur = "(not found)"
        ah = hashes.get(active, "")
        if ah:
            for name, hh in hashes.items():
                if name != active and hh == ah:
                    cur = name
                    break
        current[label] = cur
    return fakes, current, hashes


def replace_active_fake(kind, fake_name):
    bin_dir = zapret_mgr.zapret_root() / "bin"
    active = bin_dir / ("ACTIVE_DISCORD_UDP.bin" if kind == "discord" else "ACTIVE_GAME_UDP.bin")
    src = bin_dir / fake_name
    if not src.exists():
        raise RuntimeError("Fake ne nayden: " + fake_name)
    shutil.copy2(src, active)
    return active
