"""Проверка новой версии KizilBypass на GitHub.

Источник истины: latest release репозитория
kizilananasovich/KizilBypass. Сначала пробуем публичный URL
/releases/latest без API (без лимитов GitHub API), затем при неудаче
пробуем API. Ошибки сети никогда не должны ломать запуск: вызывающий
код логирует пропуск проверки и продолжает работу.
"""

import json
import re
import urllib.error
import urllib.request

from . import __app_name__, __version__

REPO = "kizilananasovich/KizilBypass"
REPO_URL = "https://github.com/" + REPO
RELEASES_URL = REPO_URL + "/releases"
LATEST_URL = RELEASES_URL + "/latest"
API_LATEST_URL = "https://api.github.com/repos/" + REPO + "/releases/latest"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+._].*)?$")


def parse_version(value):
    """'v1.6.3' / '1.6.3' -> (1, 6, 3). Непарсимое значение -> None."""
    s = str(value or "").strip()
    m = _VERSION_RE.match(s)
    if not m:
        return None
    parts = []
    for g in m.groups():
        parts.append(int(g) if g is not None else 0)
    while parts and parts[-1] == 0 and len(parts) > 3:
        parts.pop()
    return tuple(parts[:4])


def format_version(parts):
    if not parts:
        return ""
    return ".".join(str(int(x)) for x in parts)


def is_newer(remote, local=None):
    """True, если remote строго новее local (по умолчанию текущей версии приложения)."""
    r = parse_version(remote)
    l = parse_version(__version__ if local is None else local)
    if r is None or l is None:
        return False
    n = max(len(r), len(l))
    rp = r + (0,) * (n - len(r))
    lp = l + (0,) * (n - len(l))
    return rp > lp


def _get_text(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "%s/%s update-check" % (__app_name__, __version__),
            "Accept": "text/html, application/json;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(2000000)
        final_url = resp.geturl() or url
    return final_url, body.decode("utf-8", "replace")


def latest_from_html(final_url="", html=""):
    """Достаёт версию из финального URL /releases/tag/vX.Y.Z или заголовка страницы."""
    for source in (final_url, html or ""):
        m = re.search(r"/releases/tag/v?(\d+\.\d+(?:\.\d+)?(?:\.\d+)?)\b", str(source or ""))
        if m:
            return "v" + m.group(1)
        m = re.search(r"KizilBypass\s+v(\d+\.\d+(?:\.\d+)?(?:\.\d+)?)\b", str(source or ""))
        if m:
            return "v" + m.group(1)
    return ""


def check_latest(timeout=15):
    """Возвращает dict проверки или бросает исключение при сетевой ошибке.

    Успех: {"latest": "v1.6.4", "url": "https://github.com/.../releases/tag/v1.6.4",
            "source": "web"|"api"}
    """
    errors = []
    # 1) Публичный latest URL: редирект на /releases/tag/vX.Y.Z, лимитов API нет.
    try:
        final_url, html = _get_text(LATEST_URL, timeout=timeout)
        latest = latest_from_html(final_url, html)
        if latest:
            tag = latest if latest.startswith("v") else "v" + latest
            return {"latest": tag, "url": RELEASES_URL + "/tag/" + tag, "source": "web"}
        errors.append("web: версия не найдена в ответе %s" % final_url)
    except Exception as exc:
        errors.append("web: %s" % str(exc)[:300])
    # 2) API как запасной путь (может упереться в rate limit без токена).
    try:
        _final, body = _get_text(API_LATEST_URL, timeout=timeout)
        data = json.loads(body)
        tag = str(data.get("tag_name") or "").strip()
        if tag:
            url = str(data.get("html_url") or (RELEASES_URL + "/tag/" + tag)).strip()
            return {"latest": tag, "url": url, "source": "api"}
        errors.append("api: нет tag_name в ответе")
    except Exception as exc:
        errors.append("api: %s" % str(exc)[:300])
    raise RuntimeError("; ".join(errors) if errors else "проверка версии не удалась")
