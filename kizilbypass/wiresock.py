"""WireSock для KizilBypass: встроенный бандл + fallback на внешнюю установку.

CLI и службы живут в writable-копии <work>/wiresock (assets/wiresock).
Если на машине уже стоит WireSock Secure Connect (службы
WireSockAppService/WireSockConnectService из Program Files) и встроенные
службы KizilBypass не активны, используется внешний CLI, а GUI WireSock
(WireSockConnect.exe) закрывается перед операциями, чтобы не мешал CLI.
"""

import os
import re
import subprocess
from pathlib import Path

import tempfile
import time
import xml.etree.ElementTree as ET

from . import goodcheck, paths
from .util import is_admin, kill_image, process_running, run_capture, service_binpath, service_state, service_stop_delete

LOG_LEVELS = ("error", "warning", "info", "debug", "all")

APP_SERVICE = "WireSockAppService"
VPN_SERVICE = "WireSockConnectService"
DRIVER_FILTER = "ndiswgc"
DRIVER_ADAPTER = "WireSock"
ALL_SERVICES = (APP_SERVICE, VPN_SERVICE)


class WireSockError(RuntimeError):
    pass


class DotNetRuntimeMissingError(WireSockError):
    """CLI WireSock не запускается: нет нужного .NET runtime на машине.

    Отдельный тип нужен GUI: по нему диалог показывает кнопку установки
    вместо сырого traceback. Автоматической установки в фоне нет.
    """

    def __init__(self, message, required="10.0.0", found=None):
        super().__init__(message)
        self.required = required
        self.found = list(found or [])
        self.download_url = dotnet_download_url(required)


def dotnet_download_url(version: str = "10.0.0") -> str:
    major = str(version or "10.0.0").split(".")[0] or "10"
    return (
        "https://dotnet.microsoft.com/download/dotnet/%s"
        "?os=windows&runtime=desktop&arch=x64" % major
    )


def _parse_version(value) -> tuple:
    parts = []
    for chunk in str(value or "").strip().split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _runtimeconfig_frameworks(cli_file) -> list:
    """[(name, version)] из <cli>.runtimeconfig.json рядом с CLI."""
    try:
        import json as _json
        cfg = Path(str(cli_file)).with_suffix(".runtimeconfig.json")
        if not cfg.exists():
            cfg = Path(str(cli_file) + ".runtimeconfig.json")
        if not cfg.exists():
            return []
        doc = _json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
        opts = doc.get("runtimeOptions") or {}
        out = []
        for fw in opts.get("frameworks") or []:
            name = str(fw.get("name") or "").strip()
            ver = str(fw.get("version") or "").strip()
            if name and ver:
                out.append((name, ver))
        single = opts.get("framework") or {}
        if single.get("name") and single.get("version"):
            out.append((str(single.get("name")), str(single.get("version"))))
        return out
    except Exception:
        return []


def installed_dotnet_runtimes() -> dict:
    """{framework_name: [versions]} из dotnet --list-runtimes и shared папок."""
    out = {}
    rc, stdout, _err = run_capture(["dotnet", "--list-runtimes"], timeout=20)
    if rc == 0 and stdout:
        for line in stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0].endswith(".App"):
                out.setdefault(parts[0], [])
                if parts[1] not in out[parts[0]]:
                    out[parts[0]].append(parts[1])
    bases = []
    roots = [os.environ.get("DOTNET_ROOT") or "", r"C:\Program Files\dotnet"]
    if os.environ.get("ProgramFiles"):
        roots.append(os.path.join(os.environ["ProgramFiles"], "dotnet"))
    for root in roots:
        if not root:
            continue
        shared = Path(root) / "shared"
        if shared.exists():
            bases.append(shared)
    for shared in bases:
        try:
            for fw_dir in shared.iterdir():
                if not fw_dir.is_dir():
                    continue
                bucket = out.setdefault(fw_dir.name, [])
                for ver_dir in fw_dir.iterdir():
                    if ver_dir.is_dir() and ver_dir.name not in bucket:
                        bucket.append(ver_dir.name)
        except Exception:
            pass
    for key in out:
        out[key] = sorted(out[key], key=_parse_version)
    return out


def check_dotnet_runtime(cli_file=None) -> dict:
    """Проверка обязательных фреймворков CLI. Бросает DotNetRuntimeMissingError.

    CLI без runtimeconfig не проверяем: старый внешний CLI может жить
    на своей версии runtime, а здесь нужен именно bundled CLI net10.
    """
    required = _runtimeconfig_frameworks(cli_file) if cli_file else []
    if not required:
        return {"ok": True, "required": [], "found": installed_dotnet_runtimes()}
    found = installed_dotnet_runtimes()
    missing = []
    for name, ver in required:
        have = found.get(name) or []
        if not any(_parse_version(v) >= _parse_version(ver) and _parse_version(v)[0] == _parse_version(ver)[0] for v in have):
            missing.append("%s %s" % (name, ver))
    if missing:
        found_text = "; ".join("%s: %s" % (k, ", ".join(v) or "нет") for k, v in sorted(found.items())) or "dotnet не найден"
        req_text = ", ".join(missing)
        raise DotNetRuntimeMissingError(
            "WireSock CLI не запускается: на этом ПК нет нужного .NET runtime (%s). "
            "Установлено: %s. Установите .NET Desktop Runtime нужной версии с сайта Microsoft, "
            "затем нажмите «Обновить список» ещё раз." % (req_text, found_text),
            required=missing[0].rsplit(" ", 1)[-1],
            found=found.get("Microsoft.NETCore.App") or [],
        )
    return {"ok": True, "required": required, "found": found}


EXTERNAL_CLI_NAMES = ("wiresock-connect-cli.exe", "WireSockConnectCLI.exe")
EXTERNAL_GUI_EXE = "WireSockConnect.exe"


def external_install_roots():
    roots = []
    seen = set()
    bases = [Path(r"C:\Program Files\WireSock Secure Connect"),
             Path(r"C:\Program Files (x86)\WireSock Secure Connect")]
    for n in ALL_SERVICES:
        bp = service_binpath(n)
        if bp:
            bp = str(bp).strip().strip('"')
            # ...\service\wiresock-connect-*-service.exe -> корень установки
            parent = Path(bp).parent
            if parent.name.lower() == "service":
                bases.insert(0, parent.parent)
    for b in bases:
        try:
            k = str(b).resolve().as_posix().lower()
        except Exception:
            k = str(b).lower()
        if k not in seen:
            seen.add(k)
            roots.append(b)
    return roots


def external_cli_path():
    for root in external_install_roots():
        for rel in ("command-line", "cli", "command line", ""):
            for name in EXTERNAL_CLI_NAMES:
                cand = (root / rel / name) if rel else (root / name)
                if cand.exists():
                    return cand
        if root.exists():
            for cand in root.glob("**/wiresock-connect-cli.exe"):
                return cand
    return None


def external_status():
    """(external_running, states, cli) — внешняя установка активна и CLI найден.

    ВАЖНО: «активна» означает ОБЕ службы RUNNING. Одна служба RUNNING +
    вторая отсутствует/остановлена — это полурабочее состояние: CLI
    получит «Соединение с сервисом было потеряно». Раньше тут был any().
    """
    states = {n: service_state(n) for n in ALL_SERVICES}
    cli = external_cli_path()
    running = bool(cli is not None and all(states.get(n) == "RUNNING" for n in ALL_SERVICES))
    return running, states, cli


def services_healthy():
    """(healthy, which, states) — можно ли работать с WireSock прямо сейчас.

    healthy=True только если встроенные ИЛИ внешние службы обе RUNNING.
    which in ("embedded", "external", "broken", "partial", "none").
    broken = обе службы установлены, но пара не RUNNING (лечится bootstrap
    остановкой и повторным стартом).
    partial = установлена ровно одна служба. Такой внешней пары нет:
    bootstrap не должен пробовать старт отсутствующей службы, ему надо
    ставить встроенную пару целиком.
    """
    internal, istates = embedded_status()
    if internal:
        return True, "embedded", istates
    ext_running, estates, _cli = external_status()
    if ext_running:
        return True, "external", estates
    states = {n: service_state(n) for n in ALL_SERVICES}
    installed = [n for n, v in states.items() if v is not None]
    if len(installed) == 1:
        return False, "partial", states
    if len(installed) == len(ALL_SERVICES):
        return False, "broken", states
    if installed:
        return False, "partial", states
    return False, "none", states


def _wait_service_stopped(name, timeout=30):
    deadline = time.time() + max(3, int(timeout or 30))
    while time.time() < deadline:
        if service_state(name) in ("STOPPED", None):
            return True
        time.sleep(1)
    return service_state(name) in ("STOPPED", None)


def stop_services_sc(log=lambda m: None, names=None):
    """Останавливает службы WireSock через sc stop С ДОЖИДАНИЕМ STOPPED.

    Порядок обратный запуску: Connect раньше App (App — зависимость).
    Возвращает {name: конечное состояние}. Без net stop (виснет на
    подтверждении зависимых служб).
    """
    order = list(reversed(names or ALL_SERVICES))
    out_states = {}
    for n in order:
        state = service_state(n)
        if state in ("STOPPED", None):
            out_states[n] = state or "absent"
            continue
        rc, out, err = run_capture(["sc", "stop", n], timeout=25)
        log("WireSock: sc stop %s rc=%s %s" % (n, rc, (out or err).strip()[:160]))
        if _wait_service_stopped(n, timeout=30):
            out_states[n] = "STOPPED"
        else:
            out_states[n] = service_state(n) or "unknown"
            log("WireSock: ВНИМАНИЕ %s не остановилась за 30 с (%s)" % (n, out_states[n]))
    return out_states


def start_services_sc(log=lambda m: None, names=None):
    """Запускает службы WireSock (App раньше Connect) с ожиданием RUNNING."""
    order = list(names or ALL_SERVICES)
    out_states = {}
    for n in order:
        if service_state(n) == "RUNNING":
            out_states[n] = "RUNNING"
            continue
        rc, out, err = run_capture(["sc", "start", n], timeout=30)
        log("WireSock: sc start %s rc=%s %s" % (n, rc, (out or err).strip()[:160]))
        ok, _o = _wait_service_running(n, timeout=60)
        out_states[n] = "RUNNING" if ok else (service_state(n) or "unknown")
    return out_states


def close_external_gui(log=lambda m: None):
    """Закрывает GUI WireSock, если запущен (может держать соединение/блокировать UI)."""
    if process_running(EXTERNAL_GUI_EXE):
        kill_image(EXTERNAL_GUI_EXE)
        for _ in range(10):
            if not process_running(EXTERNAL_GUI_EXE):
                break
            time.sleep(0.3)
        log("WireSock GUI закрыт (WireSockConnect.exe) перед операцией CLI")
        return True
    return False


def cli_path() -> Path:
    internal, states = embedded_status()
    ext_running, _states, ext = external_status()
    # Приоритет у реально запущенных служб. Раньше внутренние бинари
    # выигрывали даже при внешних RUNNING службах: bundled CLI ходил
    # в чужие службы и connect падал External component exception.
    if ext_running and ext is not None:
        return ext
    if internal:
        p = paths.wiresock_cli()
        if p.exists():
            return p
    p = paths.wiresock_cli()
    if not p.exists() and ext is not None:
        return ext
    if not p.exists():
        raise WireSockError(
            "WireSock CLI не найден: ни внутренний (%s), ни внешний. "
            "Установите встроенные службы WireSock или внешнюю установку WireSock Secure Connect." % p
        )
    return p


def _looks_like_missing_dotnet(text: str) -> bool:
    low = str(text or "").lower()
    return (
        "you must install or update .net" in low
        or "framework: 'microsoft.netcore.app'" in low
        or "microsoft.windowsdesktop.app" in low and "version" in low
        or "framework_version" in low and "netcore" in low
    )


def _raise_cli_error(rc, out, err, cli_file=None):
    text = (err or out or "WireSock CLI завершился с кодом %s" % rc).strip()
    if _looks_like_missing_dotnet(text):
        try:
            check_dotnet_runtime(cli_file)
        except DotNetRuntimeMissingError:
            raise
        except Exception:
            pass
        raise DotNetRuntimeMissingError(
            "WireSock CLI не запускается: на этом ПК нет нужного .NET runtime. "
            "Установите .NET Desktop Runtime версии из runtimeconfig CLI с сайта Microsoft, "
            "затем повторите действие. Исходная ошибка CLI: " + text[:600],
            required="10.0.0",
        )
    raise WireSockError(text[:2000])


def _run(args, timeout=60):
    guard()
    cli = cli_path()
    check_dotnet_runtime(cli)
    cmd = [str(cli)] + [str(a) for a in args]
    # CLI — .NET; вывод в cp866/cp1251 в зависимости от консоли.
    # ВАЖНО: connect/disconnect НЕ повторяем при rc!=0. Раньше fallback
    # заново запускал connect ещё на 90 с — задача висела, тумблер оставался
    # в busy, хотя VPN уже поднялся. Для connect пробуем только перечитать
    # вывод в utf-8 из уже полученного ответа нельзя, поэтому просто
    # возвращаем/бросаем как есть; перекодировка нужна лишь для чтения
    # status/list, где повтор дешёвый.
    rc, out, err = run_capture(cmd, timeout=timeout, encoding="cp866")
    if rc != 0:
        if args and str(args[0]).lower() in ("connect", "disconnect"):
            _raise_cli_error(rc, out, err, cli)
        # пробуем utf-8 как fallback (только чтение: status/list/export…)
        rc2, out2, err2 = run_capture(cmd, timeout=timeout, encoding="utf-8")
        if rc2 == 0:
            return out2
        _raise_cli_error(rc2, out2, err2, cli)
    return out


def list_profiles():
    out = _run(["list"], timeout=30)
    profiles = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("-"):
            name = line[1:].strip()
            if name:
                profiles.append(name)
    return profiles


def status_text():
    return _run(["status"], timeout=30).strip()


def is_connected():
    txt = status_text().lower()
    return any(w in txt for w in ("подключено", "connected"))


def is_connecting():
    """True, если WireSock завис в промежуточном состоянии подключения.

    CLI пишет «Устанавливается соединение с использованием профиля ...».
    Такое состояние is_connected() не ловит, disconnect по нему обычный
    путь не зовёт, а следующий connect отвечает «Другое подключение
    уже выполняется» вечно. Probe обязан это состояние видеть и чистить.
    """
    try:
        txt = status_text().lower()
    except Exception:
        return False
    return any(w in txt for w in ("устанавливается соединение", "connecting", "устанавливается"))


def force_disconnect(log=lambda m: None, wait_s=12):
    """Жёсткая очистка туннеля: disconnect без условия is_connected + ожидание чистого статуса.

    Возвращает True, когда статус больше не «подключено» и не
    «устанавливается». Повторяет disconnect, пока CLI не отпустит
    зависшее подключение. Никогда не бросает наружу.
    """
    deadline = time.time() + max(3, int(wait_s or 12))
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            st = status_text()
        except Exception as exc:
            log("force_disconnect: статус не читается (%s), пробую disconnect" % str(exc)[:200])
            st = ""
        low = (st or "").lower()
        busy = any(w in low for w in ("подключено", "connected", "устанавливается соединение", "connecting"))
        if not busy:
            return True
        try:
            out = disconnect()
            if out:
                log("force_disconnect (%d): %s" % (attempt, str(out).replace(chr(13), " ").replace(chr(10), " | ")[:220]))
        except Exception as exc:
            log("force_disconnect (%d): disconnect ошибка: %s" % (attempt, str(exc)[:220]))
        time.sleep(1.5)
        try:
            st2 = status_text().lower()
            if not any(w in st2 for w in ("подключено", "connected", "устанавливается соединение", "connecting")):
                return True
        except Exception:
            pass
    try:
        log("force_disconnect: статус всё ещё занят: %s" % status_text().replace(chr(13), " ").replace(chr(10), " | ")[:300])
    except Exception:
        pass
    return False


def _active_profile_name():
    try:
        txt = status_text() or ""
    except Exception:
        return None
    m = re.search(r"(?:профиля|profile)\s+(.+)", txt, re.IGNORECASE)
    return m.group(1).strip() if m else None


def _connect_refused(text):
    """Явный отказ connect (не прогрев): «Не удалось подключиться» и т.п."""
    t = (text or "").lower()
    return any(w in t for w in ("не удалось подключиться", "failed to connect", "unable to connect", "ошибка подключения"))


def _connect_busy(text):
    """connect отклонён, потому что предыдущее подключение ещё висит."""
    t = (text or "").lower()
    return "другое подключение уже выполняется" in t or "another connection" in t


def diagnose_connect_failure(profile, log=lambda m: None):
    """Диагностика отказа connect: профиль, endpoint, свежие строки журнала.

    Никогда не бросает. Секреты (PrivateKey/токены) не печатаются:
    показываем только наличие профиля, endpoint, AllowedIPs и хвост
    логов служб WireSock (ProgramData) за последние строки.
    """
    try:
        profs = list_profiles()
        log("Диагностика connect: профиль %r в списке WireSock: %s" % (profile, profile in profs))
    except Exception as exc:
        log("Диагностика connect: list профилей не удался: %s" % str(exc)[:300])
    try:
        ep = get_profile_endpoint(profile) if profile else ""
        log("Диагностика connect: endpoint профиля %s: %s" % (profile, ep or "(пустой!)"))
    except Exception as exc:
        log("Диагностика connect: endpoint не прочитан: %s" % str(exc)[:300])
    try:
        st = status_text().replace(chr(13), "").replace(chr(10), " | ")[:300]
        log("Диагностика connect: фактический status CLI сейчас: %s" % st)
    except Exception as exc:
        log("Диагностика connect: status не получен: %s" % str(exc)[:300])
    # Свежие строки из журналов служб (ProgramData) — там живая причина отказа.
    try:
        from pathlib import Path as _P
        roots = [_P(r"C:\ProgramData\WireSock Foundation\WireSock Secure Connect")]
        try:
            roots.append(paths.work_dir() / "wiresock")
        except Exception:
            pass
        shown = 0
        for root in roots:
            if not root.exists():
                continue
            logs = sorted(root.rglob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]
            for lp in logs:
                if shown >= 6:
                    break
                try:
                    lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
                except Exception:
                    continue
                for ln in reversed(lines):
                    low = ln.lower()
                    if any(k in low for k in ("error", "fail", "exception", "connect", "handshake", "endpoint", "timeout")):
                        log("Диагностика connect: журнал %s: %s" % (lp.name, ln.strip()[:300]))
                        shown += 1
                        if shown >= 6:
                            break
    except Exception as exc:
        log("Диагностика connect: журналы не прочитаны: %s" % str(exc)[:200])


def wait_connected(profile=None, timeout=25, log=lambda m: None):
    """Ждёт фактического подключения (status), с повторными connect.

    Свежеустановленным службам WireSock нужно время на прогрев gRPC:
    первый connect сразу после их старта молча не поднимает туннель
    (rc=0, но status пуст). Пробуем connect, ждём 3 с, повторяем.

    Но если CLI честно отвечает «Не удалось подключиться» — это НЕ
    прогрев, а отказ (битый/мертвый endpoint, конфликт адаптера и т.п.):
    долбить connect 7 раз бессмысленно. После 2 явных отказов подряд
    выходим сразу и печатаем диагностику (профиль/endpoint/журналы),
    чтобы причина была видна в логе, а не «воздух».
    """
    deadline = time.time() + max(5, int(timeout or 25))
    last = ""
    refusals = 0
    busy_clears = 0
    while time.time() < deadline:
        try:
            if profile and is_connected():
                cur = _active_profile_name() or ""
                if cur == profile:
                    return True
                if cur:
                    log("wait_connected: уже подключён профиль %s, переключаю на %s" % (cur, profile))
                    try:
                        disconnect()
                    except Exception as exc:
                        log("wait_connected: disconnect перед переключением: %s" % str(exc)[:200])
                    time.sleep(1)
        except Exception:
            pass
        try:
            last = connect(profile, log_level="error") if profile else ""
            if last:
                log("wait_connected: %s" % str(last)[:200])
        except Exception as exc:
            last = str(exc)
            log("wait_connected: connect: %s" % str(exc)[:300])
        if _connect_busy(last):
            busy_clears += 1
            if busy_clears >= 3:
                log("wait_connected: зависшее подключение к %s не отпускает после %d очисток — прекращаю кандидата" % (profile, busy_clears))
                return False
            log("wait_connected: WireSock занят предыдущим подключением — жёсткая очистка (%d/3)" % busy_clears)
            if not force_disconnect(log=log, wait_s=12):
                log("wait_connected: очистка не удалась, кандидат %s помечаю непроверенным" % profile)
                return False
            continue
        if _connect_refused(last):
            refusals += 1
            if refusals >= 2:
                log("wait_connected: WireSock дважды отказал в подключении к %s — прекращаю попытки и диагностирую" % profile)
                diagnose_connect_failure(profile, log=log)
                return False
        if is_connecting():
            busy_clears += 1
            if busy_clears >= 3:
                log("wait_connected: статус всё ещё «устанавливается соединение» после %d очисток — прекращаю кандидата" % busy_clears)
                return False
            log("wait_connected: статус «устанавливается соединение» — жёсткая очистка (%d/3)" % busy_clears)
            if not force_disconnect(log=log, wait_s=12):
                return False
            continue
        time.sleep(3)
        try:
            if is_connected():
                cur = _active_profile_name() or ""
                if profile is None or not cur or cur == profile:
                    return True
        except Exception:
            pass
    try:
        log("wait_connected: статус после ожидания: %s" % status_text().replace(chr(13), "").replace(chr(10), " | ")[:300])
    except Exception:
        pass
    if refusals:
        diagnose_connect_failure(profile, log=log)
    return False


def connect(profile, log_level=None, lac=False, network_lock=None, exit_after=False, profile_file=None):
    # WireSock CLI при активном соединении на connect просто печатает
    # «Другое подключение уже выполняется» (rc=0) и ничего не переключает.
    # Поэтому сначала отключаем текущее соединение, если оно есть.
    try:
        if is_connected():
            cur = _active_profile_name()
            if cur and cur != profile:
                disconnect()
            elif cur == profile:
                return "Уже подключено: " + str(profile)
        elif is_connecting():
            force_disconnect(wait_s=12)
    except Exception:
        pass
    args = ["connect", profile]
    if log_level and log_level != "info":
        args += ["-log-level", log_level]
    if lac:
        args.append("-lac")
    if network_lock:
        args += ["-network-lock", network_lock]
    if exit_after:
        args.append("-exit")
    if profile_file:
        args += ["-profile-file", str(profile_file)] # на всякий случай: новые сборки CLI
    return _run(args, timeout=90).strip()


def disconnect():
    # CLI возвращает rc=2 и при успешном отключении («Соединение завершено»),
    # и когда соединения нет («Активное соединение не найдено»). Успех проверяем
    # по фактическому статусу, а не по коду возврата — иначе GUI показывает
    # ложную ошибку ОШИБКА при рабочем отключении.
    try:
        return _run(["disconnect"], timeout=60).strip()
    except WireSockError:
        try:
            if not is_connected():
                return "Соединение отключено"
        except Exception:
            pass
        raise


def import_profile(file_path):
    return _run(["import", str(file_path)], timeout=60).strip()


def export_profile(profile, file_path):
    return _run(["export", profile, str(file_path)], timeout=60).strip()


def delete_profile(profile):
    return _run(["delete", profile], timeout=60).strip()


def reset_network_lock():
    return _run(["reset-network-lock"], timeout=60).strip()


def profile_name_from_file(file_path) -> str:
    """WireSock именует профиль по имени файла без расширения (проверено на живом CLI)."""
    return Path(file_path).stem


# ---------- внутренние службы/драйверы ----------
def _wait_service_running(name, timeout=60):
    """Ждёт RUNNING, полля service_state: sc start возвращает START_PENDING,
    и одноразовая проверка сразу после него ложно падает (чекпоинт 0x7d0 у
    WireSockAppService живёт секунды). При STOPPED пробуем sc start ещё раз."""
    deadline = time.time() + max(5, int(timeout or 60))
    restarts = 0
    last_out = ""
    while time.time() < deadline:
        state = service_state(name)
        if state == "RUNNING":
            return True, last_out
        if state == "STOPPED" and restarts < 2:
            restarts += 1
            rc, out, err = run_capture(["sc", "start", name], timeout=30)
            last_out = (out or err or "").strip()
        time.sleep(2)
    return False, (last_out or ("последнее состояние: %s" % service_state(name)))


def _svc_create(name, exe, display, depend="", log=lambda m: None):
    service_stop_delete(name)
    args = ["sc", "create", name, "binPath=", chr(34) + str(exe) + chr(34),
            "DisplayName=", display, "start=", "auto"]
    if depend:
        args += ["depend=", depend]
    rc, out, err = run_capture(args, timeout=25)
    if rc != 0:
        raise WireSockError("sc create %s: %s" % (name, (err or out).strip()[:800]))
    rc, out, err = run_capture(["sc", "start", name], timeout=30)
    last_out = (err or out).strip()
    ok, wait_out = _wait_service_running(name, timeout=60)
    if not ok:
        raise WireSockError("Служба %s не запустилась за 60 с (sc start rc=%s): %s | ожидание: %s" % (name, rc, last_out[:500], str(wait_out)[:500]))
    log("Служба %s запущена (RUNNING)" % name)


def _is_internal(name):
    bp = service_binpath(name)
    if not bp:
        return False
    try:
        return Path(bp).resolve().is_relative_to(paths.work_dir().resolve())
    except Exception:
        return str(bp).lower().startswith(str(paths.work_dir()).lower())


def embedded_status():
    """(internal_running, states) — обе службы из внутренней копии и RUNNING."""
    states = {n: service_state(n) for n in ALL_SERVICES}
    internal = all(states.get(n) == "RUNNING" and _is_internal(n) for n in ALL_SERVICES)
    return internal, states


def ensure_embedded(log=lambda m: None):
    """Устанавливает внутренние службы WireSock из своей копии (нужен админ)."""
    if not is_admin():
        raise WireSockError(
            "Для установки внутренних служб WireSock нужны права администратора. "
            "Запустите KizilBypass от администратора.")
    root = paths.wiresock_work_dir()
    svc_dir = root / "service"
    app_exe = svc_dir / "wiresock-connect-app-service.exe"
    vpn_exe = svc_dir / "wiresock-connect-service.exe"
    for exe in (app_exe, vpn_exe, cli_path()):
        if not exe.exists():
            raise WireSockError("Не найден внутренний бинарь: %s" % exe)
    drv = root / "drivers" / "win10" / "ndiswgc_lwf.inf"
    if drv.exists():
        rc, out, err = run_capture(["pnputil", "/add-driver", str(drv), "/install"], timeout=60)
        log("pnputil ndiswgc: rc=%s %s" % (rc, (out or err).strip()[:300]))
    adp = root / "wiresock-adapter" / "win10" / "wiresock.inf"
    if adp.exists():
        rc, out, err = run_capture(["pnputil", "/add-driver", str(adp), "/install"], timeout=60)
        log("pnputil adapter: rc=%s %s" % (rc, (out or err).strip()[:300]))
    cert = root / "certificates" / "rootac.cer"
    if cert.exists():
        rc, out, err = run_capture(["certutil", "-addstore", "-f", "Root", str(cert)], timeout=30)
        log("certutil rootac: rc=%s" % rc)
    _svc_create(APP_SERVICE, app_exe, "KizilBypass WireSock App Service", log=log)
    log("Внутренняя служба установлена: " + APP_SERVICE)
    _svc_create(VPN_SERVICE, vpn_exe, "KizilBypass WireSock VPN Service", depend=APP_SERVICE, log=log)
    log("Внутренняя служба установлена: " + VPN_SERVICE)
    # _svc_create уже дождался RUNNING; финальная проверка — с коротким
    # дожиданием на случай START_PENDING второй службы.
    ok_all, wait_out = _wait_service_running(APP_SERVICE, timeout=10)
    if ok_all:
        _wait_service_running(VPN_SERVICE, timeout=60)
    internal, states = embedded_status()
    if not internal:
        raise WireSockError("Службы установлены, но не RUNNING/не внутренние: %s (%s)" % (states, str(wait_out)[:300]))
    return "Внутренний WireSock работает (%s)" % ", ".join("%s=%s" % kv for kv in states.items())


def remove_embedded(log=lambda m: None):
    """Удаляет только внутренние службы (внешние не трогает)."""
    for n in (VPN_SERVICE, APP_SERVICE):
        if service_state(n) is not None and _is_internal(n):
            service_stop_delete(n)
            log("Удалена внутренняя служба: " + n)
        elif service_state(n) is not None:
            log("Пропущена внешняя служба: %s" % n)


def guard(log=lambda m: None):
    """Перед CLI-операциями: выбрать источник (встроенный/внешний), закрыть GUI WireSock."""
    healthy, which, states = services_healthy()
    if healthy and which == "embedded":
        return True
    if healthy and which == "external":
        _r, _s, ext_cli = external_status()
        close_external_gui(log=log)
        log("WireSock: используются ВНЕШНИЕ службы (%s, CLI %s)" % (states, ext_cli))
        return True
    if which == "broken":
        log("ВНИМАНИЕ: службы WireSock в полурабочем состоянии (%s) — "
            "CLI получит «Соединение с сервисом было потеряно». "
            "Bootstrap остановит/чинит их перед работой." % states)
    elif which == "partial":
        log("ВНИМАНИЕ: установлена только часть служб WireSock (%s). "
            "Bootstrap поставит встроенную пару, отсутствующую внешнюю службу стартовать нельзя." % states)
    else:
        log("ВНИМАНИЕ: службы WireSock не активны (%s). "
            "Нажмите «Установить службы WireSock» или «Использовать внешние службы»." % states)
    return False


# ---------- DPI: профиль ([Interface] AWG-маски) ----------
DPI_KEYS = ("S1", "S2", "S3", "S4", "Jc", "Jd", "Jmin", "Jmax", "H1", "H2", "H3", "H4",
            "Id", "Ip", "Ib", "ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout",
            "RejectAfterTime", "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers",
            "DisableCookies")


def parse_conf(text):
    """{section: {key: value}} для WireGuard/WireSock .conf (комментарии '#')."""
    out = {}
    cur = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"\[([^\]]+)\]", line)
        if m:
            cur = m.group(1).strip()
            out.setdefault(cur, {})
            continue
        if "=" in line and cur:
            k, _, v = line.partition("=")
            out[cur][k.strip()] = v.strip()
    return out


def render_dpi_block(dpi):
    lines = []
    for k in DPI_KEYS:
        v = (dpi or {}).get(k)
        if v is not None and str(v).strip() != "":
            lines.append("%s = %s" % (k, str(v).strip()))
    return lines


def apply_dpi_to_text(text, dpi):
    """Вставляет/обновляет DPI-ключи в [Interface], остальные строки не трогает."""
    wanted = {}
    for k in DPI_KEYS:
        v = (dpi or {}).get(k)
        if v is not None and str(v).strip() != "":
            wanted[k] = str(v).strip()
    lines = (text or "").splitlines()
    out = []
    section = None
    seen = set()
    iface_idx = None
    for ln in lines:
        s = ln.strip()
        m = re.match(r"\[([^\]]+)\]", s)
        if m:
            section = m.group(1).strip()
            if section.lower() == "interface" and iface_idx is None:
                iface_idx = len(out)
            out.append(ln)
            continue
        km = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", ln)
        key = km.group(1) if km else None
        if section and section.lower() == "interface" and key in DPI_KEYS:
            if key in wanted and key not in seen:
                out.append("%s = %s" % (key, wanted[key]))
                seen.add(key)
            continue
        out.append(ln)
    # недостающие DPI-ключи — в конец [Interface] (перед [Peer] или в конец файла)
    missing = [k for k in DPI_KEYS if k in wanted and k not in seen]
    if missing:
        block = ["%s = %s" % (k, wanted[k]) for k in missing]
        if iface_idx is not None:
            # ищем конец секции Interface
            end = len(out)
            for i in range(iface_idx + 1, len(out)):
                if re.match(r"\s*\[", out[i]):
                    end = i
                    break
            out[end:end] = block
        else:
            out = ["[Interface]"] + block + out
    return "\n".join(out).rstrip() + "\n"


def get_profile_dpi(profile):
    """DPI-ключи активного профиля WireSock (экспорт во временный файл)."""
    guard()
    with tempfile.TemporaryDirectory(prefix="kizil_ws_") as td:
        tmp = Path(td) / "prof.conf"
        export_profile(profile, tmp)
        conf = parse_conf(tmp.read_text(encoding="utf-8", errors="replace"))
    iface = conf.get("Interface", {})
    return {k: iface[k] for k in DPI_KEYS if k in iface}


def get_profile_endpoint(profile):
    """Endpoint профиля WireSock из [Peer] (секретные поля не читаются)."""
    guard()
    with tempfile.TemporaryDirectory(prefix="kizil_ws_ep_") as td:
        tmp = Path(td) / "prof.conf"
        export_profile(profile, tmp)
        conf = parse_conf(tmp.read_text(encoding="utf-8", errors="replace"))
    peer = conf.get("Peer", {})
    return (peer.get("Endpoint") or "").strip()


def set_profile_dpi(profile, dpi, replace=False):
    """Применяет DPI-маску к профилю: экспорт -> правка -> delete+import.

    По умолчанию (replace=False) переданные непустые ключи накладываются
    поверх существующих в профиле, остальные DPI-ключи профиля сохраняются
    (важно для отдельной маскировки Id/Ip/Ib). replace=True — полная замена
    DPI-блока переданным словарём (пресеты при прощупывании).
    """
    guard()
    with tempfile.TemporaryDirectory(prefix="kizil_ws_") as td:
        src = Path(td) / "prof.conf"
        export_profile(profile, src)
        text = src.read_text(encoding="utf-8", errors="replace")
        if replace:
            effective = dict(dpi or {})
        else:
            existing = parse_conf(text).get("Interface", {})
            effective = {k: existing[k] for k in DPI_KEYS if k in existing}
            for k, v in (dpi or {}).items():
                if k in DPI_KEYS and v is not None and str(v).strip() != "":
                    effective[k] = str(v).strip()
        new_text = apply_dpi_to_text(text, effective)
        out = Path(td) / (profile + ".conf")
        out.write_text(new_text, encoding="utf-8")
        delete_profile(profile)
        try:
            import_profile(out)
        except Exception:
            import_profile(out)  # повторная попытка после settle
    return profile


# ---------- Настройки службы (wiresock.config / dll.config) ----------
SERVICE_SETTINGS = (
    "VirtualAdapterMode", "BypassLanTraffic", "EnableKillSwitch", "KillSwitchPreserveLock",
    "EnableSplitTunnelingGlobally", "OverrideSplitTunnelingSettings", "OverrideJunkPacketsSettings",
    "EnableJunkPackets", "TCPSocketTermination", "Reconnect", "AutoConnect", "GracefulShutdownVPN",
    "Jc", "Jd", "Jmin", "Jmax", "Id", "Ip", "Ib", "AllowedIPs", "DisallowedIPs",
    "AllowedApps", "DisallowedApps", "EndpointAddress", "ConnectionTimeout",
)


def _svc_config_paths():
    """Конфиги служб активного источника.

    Службы из внутренней копии KizilBypass: dll.config внутренней копии
    (+ ProgramData как fallback). Внешние службы RUNNING: ProgramData-конфиг
    + dll.config именно той установки, откуда стартуют службы (по binPath).
    Ничего не запущено: все кандидаты. Возвращаются только существующие файлы.
    """
    out = []
    seen = set()

    def _add(q):
        k = str(q).lower()
        if k not in seen:
            seen.add(k)
            out.append(q)

    def _active_roots():
        roots = []
        seen_roots = set()
        for n in ALL_SERVICES:
            bp = service_binpath(n)
            if bp:
                parent = Path(str(bp).strip().strip('"')).parent
                if parent.name.lower() == "service":
                    r = parent.parent
                    kk = str(r).lower()
                    if kk not in seen_roots:
                        seen_roots.add(kk)
                        roots.append(r)
        return roots

    progdata = Path(r"C:\ProgramData\WireSock Foundation\WireSock Secure Connect\wiresock.config")
    internal, _states = embedded_status()
    if internal:
        _add(paths.wiresock_service_dir() / "wiresock-connect-service.dll.config")
        _add(paths.wiresock_service_dir() / "wiresock-connect-app-service.dll.config")
        _add(progdata)
        return [q for q in out if q.exists()]
    ext_running, _es, _ec = external_status()
    if ext_running:
        _add(progdata)
        for r in _active_roots():
            _add(r / "service" / "wiresock-connect-service.dll.config")
            _add(r / "service" / "wiresock-connect-app-service.dll.config")
        return [q for q in out if q.exists()]
    _add(progdata)
    for r in _active_roots():
        _add(r / "service" / "wiresock-connect-service.dll.config")
        _add(r / "service" / "wiresock-connect-app-service.dll.config")
    _add(paths.wiresock_service_dir() / "wiresock-connect-service.dll.config")
    _add(paths.wiresock_service_dir() / "wiresock-connect-app-service.dll.config")
    return [q for q in out if q.exists()]


def _xml_bool(v):
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def read_service_settings():
    """Читает wiresock.config (Roaming) и dll.config (userSettings) -> {key: value}."""
    out = {}
    for p in _svc_config_paths():
        if not p.exists():
            continue
        try:
            tree = ET.parse(str(p))
        except Exception:
            continue
        root = tree.getroot()
        for el in root.iter():
            tag = el.tag.split("}")[-1] if "}" in el.tag else el.tag
            if tag == "setting":
                name = el.get("name")
                val_el = el.find("value")
                if name and val_el is not None and el.text is not None:
                    out.setdefault(name, (val_el.text or "").strip())
                elif name:
                    out.setdefault(name, "")
            elif tag in SERVICE_SETTINGS and el.text is not None:
                out.setdefault(tag, (el.text or "").strip())
    return out


def write_service_settings(values, log=lambda m: None):
    """Пишет настройки в wiresock.config и dll.config обоих сервисов.

    True/False -> 'True'/'False', числа — как есть, строки — как есть.
    Возвращает список изменённых файлов. После записи нужна перезагрузка служб.
    """
    _KEY_MAP = {
        "ws_virtual_adapter": "VirtualAdapterMode",
        "ws_bypass_lan": "BypassLanTraffic",
        "ws_killswitch": "EnableKillSwitch",
        "ws_killswitch_preserve": "KillSwitchPreserveLock",
        "ws_split_global": "EnableSplitTunnelingGlobally",
        "ws_split_override": "OverrideSplitTunnelingSettings",
        "ws_junk_override": "OverrideJunkPacketsSettings",
        "ws_enable_junk": "EnableJunkPackets",
        "ws_tcp_termination": "TCPSocketTermination",
        "ws_reconnect": "Reconnect",
        "ws_autoconnect": "AutoConnect",
        "ws_graceful_shutdown": "GracefulShutdownVPN",
        "ws_jc": "Jc", "ws_jd": "Jd", "ws_jmin": "Jmin", "ws_jmax": "Jmax",
        "ws_junk_id": "Id", "ws_junk_ip": "Ip", "ws_junk_ib": "Ib",
        "ws_allowed_ips": "AllowedIPs", "ws_disallowed_ips": "DisallowedIPs",
        "ws_allowed_apps": "AllowedApps", "ws_disallowed_apps": "DisallowedApps",
        "ws_endpoint_address": "EndpointAddress",
        "ws_connection_timeout": "ConnectionTimeout",
    }
    vals = {}
    for k, v in (values or {}).items():
        nk = _KEY_MAP.get(k, k)
        if isinstance(v, bool):
            vals[nk] = "True" if v else "False"
        elif v is None:
            vals[nk] = ""
        else:
            vals[nk] = str(v)
    changed = []
    for p in _svc_config_paths():
        if not p.exists():
            continue
        try:
            tree = ET.parse(str(p))
        except Exception as exc:
            log("wiresock config parse fail %s: %s" % (p, exc))
            continue
        root = tree.getroot()
        hit = False
        for el in root.iter():
            tag = el.tag.split("}")[-1] if "}" in el.tag else el.tag
            if tag == "setting":
                name = el.get("name")
                if name in vals:
                    val_el = el.find("value")
                    if val_el is None:
                        val_el = ET.SubElement(el, "value")
                    val_el.text = vals[name]
                    hit = True
            elif tag in vals:
                el.text = vals[tag]
                hit = True
        if hit:
            try:
                tree.write(str(p), encoding="utf-8", xml_declaration=True)
                changed.append(str(p))
            except Exception as exc:
                log("wiresock config write fail %s: %s" % (p, exc))
    return changed


def restart_services(log=lambda m: None):
    """Перезапуск служб WireSock после правки конфига с переподключением профиля.

    Зависимости (проверено на живых службах): WireSockConnectService зависит
    от WireSockAppService, поэтому останавливать надо наоборот — сначала
    Connect, потом App (иначе sc stop App даёт 1051). net stop не используем:
    при служащих зависимостях он ждёт подтверждения и вешался.
    """
    try:
        was = is_connected()
    except Exception:
        was = False
    prof = None
    if was:
        try:
            m = re.search(r"(?:профиля|profile)\s+(.+)", status_text() or "", re.IGNORECASE)
            if m:
                prof = m.group(1).strip()
        except Exception:
            prof = None
        try:
            disconnect()
        except Exception as exc:
            log("restart: disconnect перед остановкой служб: %s" % exc)
        time.sleep(2)
    stop_order = list(reversed(ALL_SERVICES))
    for n in stop_order:
        if service_state(n) == "STOPPED":
            continue
        run_capture(["sc", "stop", n], timeout=25)
    deadline = time.time() + 30
    while time.time() < deadline:
        if all(service_state(n) == "STOPPED" for n in ALL_SERVICES):
            break
        time.sleep(2)
    for n in ALL_SERVICES:
        rc, out, err = run_capture(["sc", "start", n], timeout=30)
        log("sc start %s: rc=%s %s" % (n, rc, (out or err).strip()[:200]))
    deadline = time.time() + 30
    while time.time() < deadline:
        if all(service_state(n) == "RUNNING" for n in ALL_SERVICES):
            break
        time.sleep(2)
    states = {n: service_state(n) for n in ALL_SERVICES}
    log("Службы перезапущены: %s; было подключено: %s" % (states, was))
    if was and prof:
        for _attempt in range(3):
            try:
                if prof in status_text() and is_connected():
                    break
                connect(prof, log_level="error")
            except Exception as exc:
                log("restart: connect %s: %s" % (prof, exc))
            time.sleep(3)
        try:
            log("restart: статус после переподключения: %s" % status_text().replace(chr(13), "").replace(chr(10), " | "))
        except Exception:
            pass
    return was


# ---------- Изоляция теста: виртуальный адаптер + per-app split ----------
# Смысл: probe «Проверить способы» не должен ломать работу ПК (туннель
# на весь трафик) и не должен мерять «воздух». Работает на любой машине
# и в прозрачном режиме перехвата, и через WireSock Virtual Adapter:
# изоляция делается одним механизмом — per-app split внутри WireSock
# (AllowedApps = только тестовый curl), а VirtualAdapterMode лишь
# запрашивается в дополнение, если адаптер реально присутствует.
# ВАЖНО (проверено живьём): --interface по имени/IP НЕ изолирует
# прозрачный перехват LWF — curl всё равно идёт в туннель. Поэтому
# --interface в тест не добавляем никогда, только AllowedApps.
TEST_ISOLATION_KEYS = ("VirtualAdapterMode", "EnableSplitTunnelingGlobally",
                       "OverrideSplitTunnelingSettings", "AllowedApps", "DisallowedApps")


def _split_apps(value):
    out = []
    for part in str(value or "").replace(";", ",").split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def _join_apps(items):
    return ",".join(items or [])


def virtual_adapter_present():
    """True, если в системе есть интерфейс WireSock Virtual Adapter."""
    try:
        rc, out, _err = run_capture(["netsh", "interface", "show", "interface"], timeout=15)
        return rc == 0 and "WireSock Virtual Adapter" in (out or "")
    except Exception:
        return False


def test_isolation_snapshot():
    """Снимок сервисных настроек, которые трогает изоляция теста."""
    try:
        cur = read_service_settings()
    except Exception:
        cur = {}
    return {k: cur.get(k, "") for k in TEST_ISOLATION_KEYS}


def apply_test_isolation(test_apps, log=lambda m: None):
    """Включает per-app изоляцию теста. Возвращает снимок для отката.

    AllowedApps = test_apps (имена/пути тест-процессов, напр. curl.exe,
    путь к бандльному curl); DisallowedApps не трогаем (пути игр в нём
    остаются). EnableSplitTunnelingGlobally/OverrideSplit — True, иначе
    AllowedApps может игнорироваться профилем. VirtualAdapterMode
    включаем только если адаптер реально есть в системе.
    Перезапуск служб — только если конфиг реально изменился; при
    ошибке записи откатываем снимок сами.
    """
    snap = test_isolation_snapshot()
    apps = _split_apps(_join_apps(test_apps))
    wanted = {
        "EnableSplitTunnelingGlobally": "True",
        "OverrideSplitTunnelingSettings": "True",
        "AllowedApps": _join_apps(apps),
    }
    if virtual_adapter_present():
        wanted["VirtualAdapterMode"] = "True"
    changed_vals = {k: v for k, v in wanted.items() if str(snap.get(k, "")).strip().lower() != str(v).strip().lower()}
    if not changed_vals:
        log("Изоляция теста: WireSock уже настроен на AllowedApps=%s" % wanted.get("AllowedApps"))
        return snap
    from .util import is_admin as _is_admin
    if not _is_admin():
        # Внешние/embedded конфиги служб без админа доступны только на
        # чтение (Program Files / ProgramData защищены ACL). Поднимать
        # UAC из-под probe нельзя и неправильно: честно сообщаем вызывающему
        # (probe_matrix продолжит без изоляции с явным предупреждением в лог),
        # а не долбимся в Permission denied и не падаем молча.
        log("Изоляция теста: нет прав администратора для записи конфигов WireSock — изоляция недоступна в этом запуске")
        raise WireSockError("Изоляция теста требует прав администратора для записи конфигов WireSock")
    try:
        changed = write_service_settings(changed_vals, log=log)
    except Exception as exc:
        log("Изоляция теста: запись конфига не удалась (%s) — откатываю" % exc)
        try:
            write_service_settings(snap, log=log)
        except Exception:
            pass
        raise
    if not changed:
        log("Изоляция теста: конфиги WireSock не найдены/не изменились — изоляция недоступна, откатываю")
        raise WireSockError("Не удалось записать настройки изоляции WireSock (конфиги недоступны)")
    log("Изоляция теста: применены настройки %s, перезапуск служб…" % changed_vals)
    restart_services(log=log)
    return snap


def restore_test_isolation(snap, log=lambda m: None):
    """Откат настроек изоляции из снимка + перезапуск служб при изменениях."""
    if not isinstance(snap, dict) or not snap:
        return
    try:
        cur = test_isolation_snapshot()
    except Exception:
        cur = {}
    diff = {k: snap.get(k, "") for k in TEST_ISOLATION_KEYS if str(cur.get(k, "")).strip().lower() != str(snap.get(k, "")).strip().lower()}
    if not diff:
        return
    try:
        write_service_settings(diff, log=log)
        log("Изоляция теста: настройки возвращены, перезапуск служб…")
        restart_services(log=log)
    except Exception as exc:
        log("Изоляция теста: откат не удался: %s" % exc)


def probe_external_ip(curl_path, timeout=8):
    """Внешний IP, видимый тестовому curl-процессу. ("", err) при ошибке."""
    try:
        rc, out, err = run_capture([str(curl_path), "-s", "--max-time", str(int(timeout or 8)), "https://api.ipify.org?format=text"], timeout=int(timeout or 8) + 5)
        ip = (out or "").strip()
        return (ip, "") if rc == 0 and ip else ("", (err or out or "rc=%s" % rc).strip()[:300])
    except Exception as exc:
        return "", str(exc)[:300]


# ---------- Прощупывание DPI (перебор пресетов + GoodCheck Checker) ----------
def probe_dpi(profile, checklist_name="default - youtube telegram.txt",
                timeout=4, presets=None, log=lambda m: None, url_limit=40):
    """Перебирает DPI-пресеты: применяет -> connect -> curl-проверка -> disconnect.

    Возвращает {preset: {url: code}}, лучший пресет последним не применяется
    автоматически — вызывающий решает (применяет через set_profile_dpi).
    """
    from . import warp as _warp
    gc = goodcheck.gc_root()
    cl = gc / "CheckLists" / checklist_name if checklist_name else None
    urls = goodcheck.parse_checklist(cl) if cl and cl.exists() else []
    if not urls:
        urls = ["https://telegram.org", "https://web.telegram.org", "https://t.me",
                "https://www.youtube.com", "https://discord.com", "https://www.google.com",
                "https://youtu.be", "https://www.cloudflare.com"]
    urls = urls[:max(1, int(url_limit or 40))]
    order = list(presets) if presets else list(_warp.DPI_PROBE_ORDER)
    try:
        was_connected = is_connected()
    except Exception:
        was_connected = False
    if was_connected or is_connecting():
        if not force_disconnect(log=log, wait_s=15):
            log("probe: WireSock не очистился перед пробой — продолжаю, connect может дать «Другое подключение уже выполняется»")
    results = {}
    try:
        for name in order:
            dpi = _warp.DPI_PRESETS.get(name, {})
            log("Пробуем DPI-пресет: %s (%s)" % (name, _warp.DPI_PRESET_LABELS.get(name, name)))
            try:
                set_profile_dpi(profile, dpi, replace=True)
            except Exception as exc:
                log("  preset %s: set failed: %s" % (name, exc))
                results[name] = {}
                continue
            try:
                connect(profile, log_level="error")
            except Exception as exc:
                log("  preset %s: connect failed: %s" % (name, exc))
                results[name] = {}
                continue
            time.sleep(2)
            try:
                conn = is_connected()
            except Exception:
                conn = False
            if not conn:
                log("  preset %s: нет соединения" % name)
                results[name] = {}
                force_disconnect(log=log, wait_s=12)
                continue
            res = goodcheck.Checker(urls, [], timeout=max(1, int(timeout or 4))).run()
            ok = sum(1 for c in res.values() if c != "000")
            log("  preset %s: %d/%d" % (name, ok, len(urls)))
            results[name] = res
            force_disconnect(log=log, wait_s=12)
    finally:
        if was_connected:
            try:
                connect(profile, log_level="error")
            except Exception:
                pass
    return results
