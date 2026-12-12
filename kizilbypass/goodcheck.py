"""GoodCheck внутри KizilBypass — порт логики GoodCheck.cmd (Ori) на Python.

Движки:
- zapret2  : Flowseal zapret, перебор general*.bat (winws2.exe) — аналог "Run Tests -> All configs"
- winws1   : zapret-win-bundle winws.exe + Strategies/Zapret/*.txt (Blockcheck)
- gdpi     : GoodbyeDPI + Strategies/GoodbyeDPI/*.txt
- byedpi   : ByeDPI (ciadpi.exe) + Strategies/ByeDPI/*.txt

Проверка: запуск движка со стратегией -> параллельные curl-запросы к сайтам
из чеклиста (как в оригинале: curl -Z, подсчёт ответов != 000, минимум по проходам).
"""

import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import paths, zapret_mgr
from .util import hidden_kwargs, kill_image, purge_windivert, run_capture, service_stop_delete, windows_split

FAKE_SNI = "www.google.com"
FAKE_HEX = ("1603030135010001310303424143facf5c983ac8ff20b819cfd634cbf5143c"
            "0005b2b8b142a6cd335012c220008969b6b387683dedb4114d466ca90be3212b2bde0c4f56261a9801")
TLS12_URL = "https://tls-v1-2.badssl.com:1012"

DOH_URLS = [
    "https://one.one.one.one/dns-query",
    "https://1.1.1.1/dns-query",
    "https://1.1.1.2/dns-query",
    "https://dns.google/dns-query",
    "https://mozilla.cloudflare-dns.com/dns-query",
    "https://dns10.quad9.net/dns-query",
    "https://dns.controld.com/comss",
    "https://freedns.controld.com/p0",
    "https://dns.comss.one/dns-query",
]

# Таблица расшифровки кодового имени кластера GCS из GoodCheck.cmd
_LETTERS_A = "uzpkfa50vqlgb61wrmhc72xsnid83ytoje94-"
_LETTERS_B = "0123456789abcdefghijklmnopqrstuvwxyz-"

ENGINE_LABELS = {
    "zapret2": "Zapret Flowseal (winws2)",
    "winws1": "Zapret winws1 (Blockcheck)",
    "gdpi": "GoodbyeDPI",
    "byedpi": "ByeDPI",
}
ENGINE_SUBDIRS = {"winws1": "Zapret", "gdpi": "GoodbyeDPI", "byedpi": "ByeDPI"}
ENGINE_IMAGES = ["winws.exe", "winws2.exe", "goodbyedpi.exe", "ciadpi.exe"]
ENGINE_SERVICES = ["GoodbyeDPI", "winws1", "winws2", "ByeDPI"]


class GoodCheckError(RuntimeError):
    pass


def gc_root() -> Path:
    return paths.goodcheck_dir()


def curl_exe() -> str:
    bundled = gc_root() / "Curl" / "x86_64" / "curl.exe"
    if bundled.exists():
        return str(bundled)
    return "curl"


def list_strategy_files(engine: str):
    if engine == "zapret2":
        return zapret_mgr.list_strategies()
    sub = ENGINE_SUBDIRS.get(engine)
    if not sub:
        return []
    folder = gc_root() / "Strategies" / sub
    if not folder.exists():
        return []
    return sorted(p.name for p in folder.glob("*.txt"))


def list_checklists():
    folder = gc_root() / "CheckLists"
    names = []
    if folder.exists():
        names = sorted(p.name for p in folder.glob("*.txt"))
    return names


def parse_strategy_file(path: Path):
    """Формат GoodCheck: строки с '/' — комментарии; первые две не-коммент. — служебные."""
    curl_extra = ""
    strategy_extra = ""
    strategies = []
    seen = 0
    text = path.read_text(encoding="cp1251", errors="replace")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("/"):
            continue
        if seen < 2:
            seen += 1
            if "#" in line:
                key, _, val = line.partition("#")
                if key.strip() == "_strategyCurlExtraKeys":
                    curl_extra = val.strip()
                elif key.strip() == "_strategyExtraKeys":
                    strategy_extra = val.strip()
            continue
        strategies.append(line)
    return curl_extra, strategy_extra, strategies


def substitute(text: str, gc: Path) -> str:
    payload_tls = str(gc / "Payloads" / "tls_earth_google_com.bin")
    payload_quic = str(gc / "Payloads" / "quic_ietf_www_google_com.bin")
    return (text.replace("FAKESNI", FAKE_SNI)
                .replace("FAKEHEXBYTES", "")
                .replace("FAKEHEX", FAKE_HEX)
                .replace("PAYLOADTLS", payload_tls)
                .replace("PAYLOADQUIC", payload_quic))


def engine_exe(engine: str):
    gc = gc_root()
    if engine == "winws1":
        d = gc / "Zapret1" / "zapret-winws"
        exe = d / "winws.exe"
        return (exe, d) if exe.exists() else (None, d)
    if engine == "gdpi":
        d = gc / "GoodbyeDPI" / "x86_64"
        exe = d / "goodbyedpi.exe"
        return (exe, d) if exe.exists() else (None, d)
    if engine == "byedpi":
        d = gc / "ByeDPI"
        exe = d / "ciadpi.exe"
        return (exe, d) if exe.exists() else (None, d)
    if engine == "zapret2":
        root = zapret_mgr.zapret_root()
        return root / "bin" / "winws2.exe", root / "bin"
    return None, None


def purge_engines():
    for img in ENGINE_IMAGES:
        kill_image(img)
    for svc in ENGINE_SERVICES:
        service_stop_delete(svc)
    purge_windivert()
    time.sleep(0.5)


def parse_checklist(path: Path):
    urls = []
    if not path or not Path(path).exists():
        return urls
    for raw in Path(path).read_text(encoding="cp1251", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("/"):
            continue
        host = line.replace("https://", "").replace("http://", "").split("/")[0].strip()
        if host:
            urls.append(f"https://{host}")
    return urls


def doh_args(enabled: bool, timeout: int, iface=None):
    """Как в GoodCheck.cmd: перебирает DoH-резолверы до первого доступного."""
    if not enabled:
        return []
    curl = curl_exe()
    for url in DOH_URLS:
        args = [curl, "-m", str(max(2, timeout)), "-so", "NUL"] + (["-4", "--interface", str(iface)] if iface else []) + [url]
        rc, _, _ = run_capture(args, timeout=timeout + 5)
        return ["--doh-url", url]
    return []


class Checker:
    """Параллельные curl-проверки сайтов (аналог curl -Z в GoodCheck.cmd)."""

    def __init__(self, urls, extra_args, timeout=2, max_parallel=32):
        self.urls = urls
        self.extra = windows_split(extra_args) if isinstance(extra_args, str) else list(extra_args or [])
        self.timeout = timeout
        self.max_parallel = max_parallel
        self.curl = curl_exe()

    def _check_one(self, url):
        args = [self.curl, "-sk", "-m", str(self.timeout), "-o", "NUL",
                "-w", "%{url_effective} %{response_code}", "--connect-timeout", str(min(3, self.timeout))]
        args += self.extra + [url]
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=self.timeout + 10, **hidden_kwargs())
            out = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
        except Exception:
            return url, "000"
        parts = out.rsplit(" ", 1)
        code = parts[-1].strip() if parts else "000"
        return url, (code if len(code) == 3 and code.isdigit() else "000")

    def run(self):
        results = {}
        if not self.urls:
            return results
        with ThreadPoolExecutor(max_workers=min(self.max_parallel, len(self.urls))) as ex:
            for url, code in ex.map(self._check_one, self.urls):
                results[url] = code
        return results


def auto_gcs_url(timeout=2):
    """Кластер GCS провайдера из report_mapping (как :ExtractClusterCodename)."""
    curl = curl_exe()
    for base in ("https://redirector.gvt1.com/report_mapping?di=no",
                 "https://redirector.googlevideo.com/report_mapping?di=no"):
        rc, out, _ = run_capture([curl, "-sm", str(timeout), base], timeout=timeout + 5)
        if rc != 0:
            continue
        tokens = out.split()
        if len(tokens) >= 3:
            code = tokens[2]
            name = "".join(
                _LETTERS_B[_LETTERS_A.index(ch)] if ch in _LETTERS_A else ch for ch in code)
            return f"https://rr1---sn-{name}.googlevideo.com"
    return None


class GoodCheckRunner:
    def __init__(self, settings, log, on_progress=None):
        self.settings = settings
        self.log = log
        self.on_progress = on_progress or (lambda done, total, text: None)
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def _launch(self, engine, strategy_name, strategy_line, settings):
        """Возвращает Popen или None."""
        if engine == "zapret2":
            args = zapret_mgr.build_args(strategy_name, settings)
            exe, cwd = engine_exe("zapret2")
            zapret_mgr.ensure_user_lists()
            return subprocess.Popen([str(exe)] + args, cwd=str(cwd),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    **hidden_kwargs())
        exe, cwd = engine_exe(engine)
        if exe is None:
            raise GoodCheckError(f"Не найден исполняемый файл движка {engine}")
        args = windows_split(substitute(strategy_line, gc_root()))
        return subprocess.Popen([str(exe)] + args, cwd=str(cwd),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                **hidden_kwargs())

    def run(self, engine, strategy_file, checklist_name, passes=None, timeout=None, direct_interface=None):
        gc = gc_root()
        passes = int(passes if passes is not None else self.settings.get("gc_passes", 1) or 1)
        timeout = int(timeout if timeout is not None else self.settings.get("gc_timeout", 2) or 2)
        curl_extra_global = self.settings.get("gc_curl_extra", "") or ""

        targets = self._collect_targets(engine, strategy_file, checklist_name, timeout)
        if not targets:
            raise GoodCheckError("Нечего проверять: пустой список сайтов")

        doh = doh_args(bool(self.settings.get("gc_doh", True)), timeout, iface=direct_interface)
        if doh:
            self.log(f"DoH: {doh[1]}")
            curl_extra_global = (curl_extra_global + " " + " ".join(doh)).strip()

        if direct_interface:
            direct_args = ["-4", "--interface", str(direct_interface)]
            curl_extra_global = (curl_extra_global + " " + " ".join(direct_args)).strip()
            self.log("GoodCheck: curl напрямую через интерфейс %s (WireSock не отключается)" % direct_interface)
        items = self._collect_strategies(engine, strategy_file)
        total = len(items)
        if total == 0:
            raise GoodCheckError("В файле нет стратегий для проверки")
        self.log(f"Движок: {ENGINE_LABELS.get(engine, engine)} | стратегий: {total} | "
                 f"сайтов: {len(targets)} | проходов: {passes}")

        purge_engines()
        results = []  # (score, label, detail)
        for idx, (label, launch_fn, curl_extra) in enumerate(items):
            if self._stop.is_set():
                self.log("Остановлено пользователем")
                break
            self.on_progress(idx, total, label)
            self.log(f"[{idx + 1}/{total}] {label}")
            try:
                proc = launch_fn()
            except Exception as exc:  # noqa: BLE001
                self.log(f"  ОШИБКА запуска: {exc}")
                results.append((0, label, str(exc)))
                continue
            time.sleep(1.0)
            extra = (curl_extra_global + " " + (curl_extra or "")).strip()
            worst = None
            detail = ""
            for p in range(passes):
                if self._stop.is_set():
                    break
                checker = Checker(targets, extra, timeout=timeout)
                res = checker.run()
                ok = sum(1 for c in res.values() if c != "000")
                if worst is None or ok < worst:
                    worst = ok
                detail = ", ".join(f"{u} [{c}]" for u, c in res.items())
                tls12 = (" (возможна поломка TLS 1.2)" if res.get(TLS12_URL) == "000"
                         and self.settings.get("gc_tls12_test") else "")
                self.log(f"  проход {p + 1}: {ok}/{len(targets)}{tls12}")
            score = worst if worst is not None else 0
            results.append((score, label, detail))
            self._kill_proc(proc)
            purge_engines()

        self.on_progress(total, total, "Готово")
        results_sorted = sorted(results, key=lambda r: -r[0])
        best_score = results_sorted[0][0] if results_sorted else 0
        self.log("")
        self.log(f"Итого: лучшая стратегия — {best_score}/{len(targets)}")
        for score, label, _ in results_sorted:
            self.log(f"  {score:>3}/{len(targets)}  {label}")
        log_path = self._write_log(engine, strategy_file, results, len(targets))
        best = [label for score, label, _ in results if score == best_score and best_score > 0]
        return {"results": results, "best_score": best_score, "total_sites": len(targets),
                "best": best, "log_path": log_path, "engine": engine}

    def _collect_targets(self, engine, strategy_file, checklist_name, timeout):
        gc = gc_root()
        urls = []
        if checklist_name and checklist_name != "-":
            pth = gc / "CheckLists" / checklist_name
            if pth.exists():
                urls = parse_checklist(pth)
        if not self.settings.get("gc_skip_gcs", False):
            gcs = auto_gcs_url(timeout)
            if gcs:
                self.log("GCS provaydera: " + gcs)
                if gcs not in urls:
                    urls.append(gcs)
        if self.settings.get("gc_tls12_test"):
            urls.append(TLS12_URL)
        return urls

    def _collect_strategies(self, engine, strategy_file):
        gc = gc_root()
        items = []
        if engine == "zapret2":
            names = [strategy_file] if strategy_file else zapret_mgr.list_strategies()
            for name in names:
                label = "zapret2: " + name
                items.append((label,
                              (lambda n=name: self._launch("zapret2", n, "", self.settings)),
                              self.settings.get("gc_curl_extra", "")))
            return items
        sub = ENGINE_SUBDIRS[engine]
        path = gc / "Strategies" / sub / strategy_file
        curl_file_extra, strategy_extra, lines = parse_strategy_file(path)
        for line in lines:
            full = (strategy_extra + " " + line).strip() if strategy_extra else line
            substituted = substitute(full, gc)
            label = engine + ": " + substituted[:110]
            items.append((label,
                          (lambda s=substituted: self._launch_line(engine, s)),
                          curl_file_extra))
        return items

    def _launch_line(self, engine, substituted_line):
        exe, cwd = engine_exe(engine)
        if exe is None:
            raise GoodCheckError("Ne nayden ispolnyaemyy fayl dvizhka " + engine)
        args = windows_split(substituted_line)
        return subprocess.Popen([str(exe)] + args, cwd=str(cwd),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                **hidden_kwargs())

    @staticmethod
    def _kill_proc(proc):
        try:
            if proc and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _write_log(self, engine, strategy_file, results, total_sites):
        folder = paths.logs_dir()
        stamp = datetime.now().strftime("%d-%m-%Y_%H-%M-%S")
        path = folder / ("Log_GoodCheck_" + stamp + ".txt")
        lines = ["KizilBypass GoodCheck | engine=" + engine + " | file=" + str(strategy_file) +
                 " | sites=" + str(total_sites) + " | " + stamp, ""]
        for score, label, detail in sorted(results, key=lambda r: -r[0]):
            lines.append(str(score) + "/" + str(total_sites) + "  " + label)
            if detail:
                lines.append("    " + detail)
        path.write_text(chr(10).join(lines), encoding="utf-8")
        self.log("Log sokhranyen: " + str(path))
        return path
