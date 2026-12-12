"""Разрешение путей: bundled-ассеты (read-only) и рабочая папка (writable).

Портативная модель: всё пользовательское живёт рядом с exe в
<KizilBypass-data>/ — настройки, логи, WARP-конфиги, рабочие копии
zapret/wiresock. Банды из PyInstaller (_MEI) read-only, поэтому при
первом запуске они распаковываются в work_dir один раз; дальше —
только если версия бандла изменилась.

Синхронизация бандлов _sync_bundle() спроектирована машинно-независимо:
- версия = стабильный хэш списка файлов (имя+размер), НЕ mtime: PyInstaller
  при каждом запуске пишет файлы в новый _MEI с новым временем, и mtime-
  версия на любой машине давала вечную «пересборку» копии;
- межпроцессный lock-файл + потоковый RLock: гонки между шапкой/ws_list/
  probe и вторым экземпляром приложения не ломают распаковку;
- докачка пофайлово (пропуск одинаковых по размеру, ретраи при занятых
  файлах) вместо rmtree/rename дерева: файлы запущенных служб не сносятся.
"""

import hashlib
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from . import __app_name__


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Корень bundled-ассетов (PyInstaller: _MEIPASS, dev: корень проекта)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def assets_dir() -> Path:
    return app_root() / "assets"


def _exe_dir() -> Path:
    """Папка рядом с exe (frozen) / корень проекта (dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _legacy_work_dir() -> Path:
    """Старая папка данных (LOCALAPPDATA) — только источник миграции."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / __app_name__


def _migrate_legacy(dst: Path) -> None:
    """Переносит существующие данные из LOCALAPPDATA в portable-папку.

    Копируются только пользовательские файлы (settings.json, warp/*.conf,
    warp/*.json, logs/* и маркеры версий). Каталоги zapret/wiresock не
    копируются: они пересоздаются из бандла при необходимости. Если в
    dst уже что-то есть — ничего не трогаем (существующие данные важнее).
    Никогда не бросает исключений наружу: миграция не должна ломать старт.
    """
    try:
        if (dst / "settings.json").exists() or (dst / "warp").exists():
            return
        src = _legacy_work_dir()
        if src == dst or not src.exists():
            return
        if not (src / "settings.json").exists() and not (src / "warp").exists():
            return
        for name in ("settings.json", ".zapret_version", ".wiresock_version"):
            f = src / name
            if f.exists():
                shutil.copy2(f, dst / name)
        for sub in ("warp", "logs"):
            sdir, ddir = src / sub, dst / sub
            if sdir.exists():
                ddir.mkdir(parents=True, exist_ok=True)
                for f in sdir.iterdir():
                    if f.is_file():
                        shutil.copy2(f, ddir / f.name)
    except Exception:
        pass


_WORK_DIR_CACHE = None
_WORK_DIR_LOCK = threading.Lock()


def work_dir() -> Path:
    """Портативная writable-папка РЯДОМ с exe: <exe_dir>/KizilBypass-data.

    Содержит settings.json, warp/ (WARP-конфиги), logs/, zapret/
    (списки winws2), wiresock/ (встроенный CLI/службы). Приложение
    самодостаточно запускается с пустой машины из одной папки.
    KIZILBYPASS_HOME по-прежнему перебивает путь (тесты/отладка).
    Если папка exe недоступна для записи — откат в LOCALAPPDATA.
    Результат кэшируется на процесс: проба записи и миграция legacy
    выполняются один раз, а не на каждый вызов из фоновых задач.
    """
    global _WORK_DIR_CACHE
    if _WORK_DIR_CACHE is not None:
        return _WORK_DIR_CACHE
    with _WORK_DIR_LOCK:
        if _WORK_DIR_CACHE is not None:
            return _WORK_DIR_CACHE
        env = os.environ.get("KIZILBYPASS_HOME")
        if env:
            p = Path(env)
            p.mkdir(parents=True, exist_ok=True)
            _WORK_DIR_CACHE = p
            return p
        p = _exe_dir() / ("zapret-data" if not is_frozen() else __app_name__ + "-data")
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".kizil_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except Exception:
            p = _legacy_work_dir()
            p.mkdir(parents=True, exist_ok=True)
            _WORK_DIR_CACHE = p
            return p
        _migrate_legacy(p)
        _WORK_DIR_CACHE = p
        return p


def zapret_assets_dir() -> Path:
    return assets_dir() / "zapret"


_COPY_LOCK = threading.RLock()
_SYNC_CACHE = {}


def _marker_ok(marker: Path, version: str) -> bool:
    try:
        return marker.exists() and marker.read_text(encoding="utf-8", errors="ignore").strip() == version
    except Exception:
        return False


def _bundle_version(src: Path, hint: str = "") -> str:
    """Стабильная версия бандла: sha256 списка (relpath, size) файлов.

    Ключевое отличие от mtime-версии: PyInstaller при КАЖДОМ запуске
    frozen exe распаковывает ассеты в новый _MEI с текущим временем,
    размер же файлов от запуска к запуску не меняется. Сравнение с
    маркером из предыдущей версии формата (mtime-size) просто никогда
    не совпадёт — мигрируем на хэш без пересборки копии при равенстве
    набора файлов (см. _sync_bundle: дозапись маркера при совпадении
    содержимого).
    """
    if hint:
        return hint
    try:
        h = hashlib.sha256()
        files = sorted((p for p in src.rglob("*") if p.is_file()), key=lambda p: str(p.relative_to(src)).lower())
        for f in files:
            h.update(str(f.relative_to(src)).replace("\\", "/").encode("utf-8", "ignore"))
            h.update(b"\0")
            h.update(str(f.stat().st_size).encode())
            h.update(b"\n")
        return "sha256:" + h.hexdigest()[:32] + ":%d" % len(files)
    except Exception:
        return ""


def _files_match(src: Path, dst: Path) -> bool:
    """True, если в dst все файлы src присутствуют с теми же размерами."""
    try:
        for f in src.rglob("*"):
            if not f.is_file():
                continue
            d = dst / f.relative_to(src)
            if not d.is_file() or d.stat().st_size != f.stat().st_size:
                return False
        return True
    except Exception:
        return False


class _FileLock:
    """Межпроцессный lock через lock-файл (O_EXCL create + retry)."""

    def __init__(self, path: Path, timeout=60):
        self.path = path
        self.timeout = timeout
        self._fd = None

    def __enter__(self):
        deadline = time.time() + max(3, int(self.timeout or 60))
        while time.time() < deadline:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                self._fd = fd
                try:
                    os.write(fd, ("pid=%s\n" % os.getpid()).encode())
                except Exception:
                    pass
                return self
            except FileExistsError:
                # Хозяин мог умереть, не сняв lock: протухший старый lock
                # ломаем сами, иначе все висят до таймаута.
                try:
                    if time.time() - self.path.stat().st_mtime > 120:
                        self.path.unlink(missing_ok=True)
                        continue
                except Exception:
                    pass
                time.sleep(0.3)
            except OSError:
                time.sleep(0.3)
        return self

    def __exit__(self, *exc):
        try:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None
        except Exception:
            pass
        try:
            self.path.unlink(missing_ok=True)
        except Exception:
            pass
        return False


def _sync_bundle(src: Path, dst: Path, marker: Path, version: str) -> Path:
    """Синхронизирует бандл src -> dst. Машинно-независимая, идемпотентная.

    Порядок проверок (дешёвые первыми, без касания ФС при совпадении):
    1) кэш процесса + маркер совпал -> return;
    2) под межпроцессным lock: содержимое совпало (размеры) -> дозаписать
       маркер новой версией и return (миграция со старых mtime-маркеров
       и с чужих машин без полной пересборки);
    3) иначе докачка по файлам: отсутствующие/отличающиеся копируем
       (занятые файлы служб пропускаем с ретраем), лишние НЕ удаляем.
    Никогда не делает rmtree/rename дерева: dst может быть занят
    запущенными службами на любой машине.
    """
    cache_key = (str(src), str(dst))
    if _SYNC_CACHE.get(cache_key) == version and dst.exists():
        return dst
    if dst.exists() and version and _marker_ok(marker, version):
        _SYNC_CACHE[cache_key] = version
        return dst
    lock_path = dst.with_name(".%s.sync-lock" % dst.name)
    with _COPY_LOCK, _FileLock(lock_path, timeout=90):
        if dst.exists() and version and _marker_ok(marker, version):
            _SYNC_CACHE[cache_key] = version
            return dst
        if dst.exists() and src.exists() and _files_match(src, dst):
            try:
                marker.write_text(version, encoding="utf-8")
            except Exception:
                pass
            _SYNC_CACHE[cache_key] = version
            return dst
        # Пофайловая докачка: пропускаем одинаковые по размеру, занятые
        # файлы повторяем, в конце проверяем полноту; маркер — только
        # при полном совпадении.
        dst.mkdir(parents=True, exist_ok=True)
        pending = []
        for f in sorted(src.rglob("*"), key=lambda p: str(p)):
            if f.is_dir():
                (dst / f.relative_to(src)).mkdir(parents=True, exist_ok=True)
            elif f.is_file():
                pending.append(f)
        for f in pending:
            d = dst / f.relative_to(src)
            if d.is_file():
                try:
                    if d.stat().st_size == f.stat().st_size:
                        continue
                except Exception:
                    pass
            d.parent.mkdir(parents=True, exist_ok=True)
            last_exc = None
            for _attempt in range(3):
                try:
                    shutil.copy2(f, d)
                    last_exc = None
                    break
                except OSError as exc:
                    last_exc = exc
                    time.sleep(1)
            if last_exc is not None:
                raise last_exc
        if _files_match(src, dst):
            try:
                marker.write_text(version, encoding="utf-8")
            except Exception:
                pass
            _SYNC_CACHE[cache_key] = version
        return dst


# Совместимое имя (старые вызовы/тесты).
def _copy_tree_once(src: Path, dst: Path, marker: Path, version: str):
    return _sync_bundle(src, dst, marker, version)


def zapret_dir() -> Path:
    """Рабочая копия zapret (нужна запись: user-lists, ipset, .service)."""
    dst = work_dir() / "zapret"
    src = zapret_assets_dir()
    marker = work_dir() / ".zapret_version"
    hint = ""
    vf = src / ".service" / "version.txt"
    if vf.exists():
        hint = "zapret:" + vf.read_text(encoding="utf-8", errors="ignore").strip()
    version = _bundle_version(src, hint) if src.exists() else hint
    if src.exists() and (not dst.exists() or not _marker_ok(marker, version)):
        _sync_bundle(src, dst, marker, version)
    return dst


def goodcheck_dir() -> Path:
    bundled = assets_dir() / "goodcheck"
    if (bundled / "Strategies").exists():
        return bundled
    # БЕЗ хардкода чужой машины (был G:/GoodCheck): если бандл не найден
    # рядом, честно возвращаем путь бандла — вызывающий получит понятную
    # ошибку отсутствующих файлов вместо запуска чужого каталога.
    return bundled


def wiresock_assets_dir() -> Path:
    """Бандл WireSock внутри KizilBypass (read-only в frozen, рядом в dev)."""
    return assets_dir() / "wiresock"


def wiresock_work_dir() -> Path:
    """Writable-копия внутреннего WireSock: <work>/wiresock (службы, CLI, драйверы).

    Версия бандла — стабильный хэш (имя+размер), НЕ mtime: в frozen exe
    ассеты распаковываются в новый _MEI с новым временем на каждом
    запуске, и mtime-версия на ЛЮБОЙ машине вечно считала копию чужой,
    запуская пересборку поверх запущенных служб (WinError 183/13).
    """
    dst = work_dir() / "wiresock"
    src = wiresock_assets_dir()
    marker = work_dir() / ".wiresock_version"
    version = _bundle_version(src) if src.exists() else ""
    if src.exists() and (not dst.exists() or not _marker_ok(marker, version)):
        _sync_bundle(src, dst, marker, version)
    return dst


def wiresock_dir() -> Path:
    """CLI живёт в writable-копии (чтобы не зависеть от внешней установки WireSock)."""
    return wiresock_work_dir()


def wiresock_cli() -> Path:
    return wiresock_dir() / "wiresock-connect-cli.exe"


def wiresock_service_dir() -> Path:
    return wiresock_work_dir() / "service"


def wiresock_drivers_dir() -> Path:
    return wiresock_work_dir() / "drivers"


def wiresock_adapter_dir() -> Path:
    return wiresock_work_dir() / "wiresock-adapter"


def wiresock_gui_exe():
    """GUI в бандл не входит (лицензия) — внутренней копии нет, возвращает None."""
    return None


def warp_dir() -> Path:
    p = work_dir() / "warp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = work_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def singbox_dir() -> Path:
    p = work_dir() / "singbox"
    p.mkdir(parents=True, exist_ok=True)
    return p


def settings_path() -> Path:
    return work_dir() / "settings.json"
