"""Генератор WARP-конфигов для WireSock (WireGuard .conf).

Регистрация устройства через https://api.cloudflareclient.com/v0a1922 (протокол wgcf).
Ключ X25519 генерируется через cryptography (уже есть в окружении / бандлится).
Формат вывода — только WireSock/WireGuard .conf (без AWG/Clash/Xray/MASQUE).
"""

import base64
import ipaddress
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

API_BASE = "https://api.cloudflareclient.com/v0a1922"
BASE_HEADERS = {
    "User-Agent": "okhttp/3.12.1",
    "CF-Client-Version": "a-6.3-1922",
    "Content-Type": "application/json",
}
DEFAULT_DNS = "1.1.1.1, 1.0.0.1, 2606:4700:4700::1111, 2606:4700:4700::1001"

# --- WireSock/WARP generator options (на уровне warpgenerator.com, формат — только .conf) ---
DNS_PRESETS = {
    "cloudflare": "1.1.1.1, 1.0.0.1, 2606:4700:4700::1111, 2606:4700:4700::1001",
    "cloudflare_v4": "1.1.1.1, 1.0.0.1",
    "google": "8.8.8.8, 8.8.4.4, 2001:4860:4860::8888, 2001:4860:4860::8844",
    "quad9": "9.9.9.9, 149.112.112.112, 2620:fe::fe, 2620:fe::9",
    "adguard": "94.140.14.14, 94.140.15.15, 2a00:5a60::ad1, 2a00:5a60::ad2",
    "yandex": "77.88.8.8, 77.88.8.1, 2a02:6b8::feed:0ff, 2a02:6b8:0:1::feed:0ff",
    "yandex_safe": "77.88.8.88, 77.88.8.2, 2a02:6b8::feed:bad, 2a02:6b8:0:1::feed:bad",
    "yandex_family": "77.88.8.7, 77.88.8.3, 2a02:6b8::feed:a11, 2a02:6b8:0:1::feed:a11",
    # GeoHide: Smart DNS. Для доменов из его списка отдаёт IP SNI-прокси
    # (EU/US), сайт видит страну прокси. Отдельного IPv6 в публичных
    # инструкциях нет, поэтому пресеты только IPv4.
    "geohide_eu": "193.233.112.88, 159.194.200.33",
    "geohide_us": "192.255.159.240, 192.255.159.241",
    "none": "",
}
DNS_PRESET_LABELS = {
    "cloudflare": "Cloudflare (1.1.1.1)",
    "cloudflare_v4": "Cloudflare IPv4 only",
    "google": "Google (8.8.8.8)",
    "quad9": "Quad9 (9.9.9.9)",
    "adguard": "AdGuard (94.140.14.14)",
    "yandex": "Yandex Basic (77.88.8.8)",
    "yandex_safe": "Yandex Safe (77.88.8.88)",
    "yandex_family": "Yandex Family (77.88.8.7)",
    "geohide_eu": "GeoHide EU (Smart DNS)",
    "geohide_us": "GeoHide US (Smart DNS)",
    "custom": "Свой DNS...",
    "none": "Без DNS",
}
ENDPOINT_DEFAULT = "engage.cloudflareclient.com:2408"
ENDPOINT_PRESETS = [
    ENDPOINT_DEFAULT,
    "engage.cloudflareclient.com:500",
    "engage.cloudflareclient.com:1701",
    "engage.cloudflareclient.com:4500",
    "162.159.192.5:2408",
    "162.159.192.5:500",
    "162.159.192.5:4500",
]
ROUTING_PRESETS = ("all", "exclude_lan", "custom")
ROUTING_LABELS = {
    "all": "Все сайты (0.0.0.0/0, ::/0)",
    "exclude_lan": "Все сайты, кроме LAN/приватных сетей",
    "custom": "Свои AllowedIPs...",
}

# --- DPI-маски WireSock/AWG в [Interface]: пресеты из живых профилей + прощупывание ---
DPI_KEYS = ("S1", "S2", "S3", "S4", "Jc", "Jd", "Jmin", "Jmax", "H1", "H2", "H3", "H4",
            "Id", "Ip", "Ib", "ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout",
            "RejectAfterTime", "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers",
            "DisableCookies")
DPI_PRESETS = {
    "off": {},
    "basic": {"S1": "0", "S2": "0", "Jc": "4", "Jmin": "40", "Jmax": "70",
              "H1": "1", "H2": "2", "H3": "3", "H4": "4"},
    "masque": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40",
               "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4",
               "Id": "lenta.ru", "Ip": "quic", "Ib": "curl"},
    "full": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40",
             "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4",
             "Id": "lenta.ru", "Ip": "quic", "Ib": "curl",
             "ContentPaddingAddition": "27-97", "RekeyAfterTime": "116-131",
             "RekeyTimeout": "6-9", "RejectAfterTime": "171-196",
             "KeepaliveTimeout": "9-16", "MaxHandshakeAttempts": "18-26",
             "RandomTrailers": "on", "DisableCookies": "on"},
    "light": {"S1": "0", "S2": "0", "Jc": "3", "Jmin": "50", "Jmax": "1000"},
    "yandex_quic": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40",
    "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4",
    "Id": "ya.ru", "Ip": "quic", "Ib": "curl"},
    "yandex_dns": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40",
    "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4",
    "Id": "common.dot.dns.yandex.net", "Ip": "dns"},
    # MAX/WebRTC: звонки MAX идут через WebRTC, поэтому маскировка под STUN,
    # а не под QUIC-браузер. Домен web.max.ru резолвится и отвечает HTTPS.
    "max_stun": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40", "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4", "Id": "web.max.ru", "Ip": "stun"},
    "max_ru_stun": {"S1": "0", "S2": "0", "S3": "0", "S4": "0", "Jc": "4", "Jmin": "40", "Jmax": "70", "H1": "1", "H2": "2", "H3": "3", "H4": "4", "Id": "max.ru", "Ip": "stun"},
    # VK Video: видео VK идёт по HTTPS (HLS/DASH), отдельный UDP-стриминг не
    # выделен; маскируем handshake под QUIC-браузер к vkvideo.ru.
    "vkvideo": {"S1":"0","S2":"0","S3":"0","S4":"0","Jc":"4","Jmin":"40","Jmax":"70","H1":"1","H2":"2","H3":"3","H4":"4","Id":"vkvideo.ru","Ip":"quic","Ib":"chrome"},
}
DPI_PRESET_LABELS = {
    "off": "Выкл (обычный WireGuard)",
    "basic": "Базовый (S/J/H)",
    "masque": "Маскировка (Id/Ip/Ib)",
    "full": "Полный (все таймеры)",
    "light": "Лёгкий (Junk по умолчанию службы)",
    "yandex_quic": "Яндекс QUIC (ya.ru)",
    "yandex_dns": "Яндекс DNS (common.dot...)",
    "max_stun": "MAX WebRTC (web.max.ru, STUN)",
    "max_ru_stun": "MAX WebRTC (max.ru, STUN)",
    "vkvideo": "VK Video QUIC (vkvideo.ru)",
}
DPI_PROBE_ORDER = ("full", "masque", "yandex_quic", "yandex_dns", "max_stun", "vkvideo", "basic", "light", "off")


def dpi_lines(preset):
    d = DPI_PRESETS.get(preset or "off", {})
    out = []
    for k in DPI_KEYS:
        if k in d and str(d[k]).strip() != "":
            out.append("%s = %s" % (k, d[k]))
    return out

_IPV4_EXCLUDED = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
]
_IPV6_EXCLUDED = [
    "::/128", "::1/128", "64:ff9b::/96", "100::/64", "2001::/32",
    "2001:2::/48", "2001:db8::/32", "2001:10::/28", "2002::/16",
    "fc00::/7", "fe80::/10", "ff00::/8",
]


def _public_ranges(version, excluded):
    """Public unicast ranges = весь диапазон минус excluded (для Exclude LAN)."""
    if version == 4:
        base = ipaddress.ip_network("0.0.0.0/0")
    else:
        base = ipaddress.ip_network("::/0")
    nets = [base]
    for ex in excluded:
        exn = ipaddress.ip_network(ex)
        rest = []
        for n in nets:
            if not n.overlaps(exn):
                rest.append(n)
            elif exn.supernet_of(n) or exn == n:
                continue
            else:
                rest.extend(n.address_exclude(exn))
        nets = rest
    nets = list(ipaddress.collapse_addresses(nets))
    nets.sort(key=lambda n: (int(n.network_address), n.prefixlen))
    return [str(n) for n in nets]


def exclude_lan_allowed_ips(ipv6=True):
    cidrs = _public_ranges(4, _IPV4_EXCLUDED)
    if ipv6:
        cidrs += _public_ranges(6, _IPV6_EXCLUDED)
    return ", ".join(cidrs)


def resolve_dns(preset, custom=""):
    preset = (preset or "cloudflare").strip()
    if preset == "custom":
        return (custom or "").strip()
    return DNS_PRESETS.get(preset, DNS_PRESETS["cloudflare"])


def resolve_allowed_ips(routing, custom="", ipv6=True):
    routing = (routing or "all").strip()
    if routing == "custom":
        val = (custom or "").strip()
        if not val:
            raise WarpError("Для режима «Свои AllowedIPs» укажите CIDR-список")
        # валидируем каждый CIDR
        for part in val.split(","):
            p = part.strip()
            if p:
                try:
                    ipaddress.ip_network(p, strict=False)
                except ValueError as exc:
                    raise WarpError("Некорректный CIDR в AllowedIPs: %s" % p) from exc
        return val
    if routing == "exclude_lan":
        return exclude_lan_allowed_ips(ipv6=ipv6)
    return "0.0.0.0/0, ::/0" if ipv6 else "0.0.0.0/0"


def normalize_options(opts=None):
    """Приводим/валидируем опции генератора (WireSock .conf)."""
    o = dict(opts or {})
    dna = o.get("dpi_preset") or o.get("dpi") or "off"
    dna = dna if dna in DPI_PRESETS else "off"
    dns_preset = (o.get("dns_preset") or o.get("dns") or "cloudflare")
    if dns_preset not in DNS_PRESET_LABELS:
        dns_preset = "cloudflare"
    dns_custom = (o.get("dns_custom") or "").strip()
    dns = resolve_dns(dns_preset, dns_custom)
    if dns_preset == "custom" and not dns:
        raise WarpError("Для «Свой DNS» укажите адреса резолверов")
    ipv6 = bool(o.get("ipv6", True))
    if dns_preset == "cloudflare_v4" or dns_preset.startswith("geohide_"):
        ipv6 = False
    try:
        mtu = int(o.get("mtu", 1280) or 1280)
    except Exception:
        raise WarpError("MTU должен быть числом")
    lo = 1280 if ipv6 else 576
    if not (lo <= mtu <= 9000):
        raise WarpError("MTU вне диапазона %d..9000 (IPv6 %s)" % (lo, "on" if ipv6 else "off"))
    routing = (o.get("routing") or "all").strip()
    if routing not in ROUTING_PRESETS:
        routing = "all"
    allowed = resolve_allowed_ips(routing, o.get("allowed_ips_custom", ""), ipv6=ipv6)
    endpoint = (o.get("endpoint") or "").strip()
    keepalive_on = bool(o.get("keepalive_enabled", True))
    try:
        keepalive = int(o.get("keepalive", 25) or 25)
    except Exception:
        keepalive = 25
    if keepalive_on and not (1 <= keepalive <= 65535):
        raise WarpError("PersistentKeepalive должен быть 1..65535")
    preshared = (o.get("preshared_key") or "").strip()
    return {
        "dns_preset": dns_preset, "dns_custom": dns_custom, "dns": dns,
        "ipv6": ipv6, "mtu": mtu, "routing": routing,
        "allowed_ips_custom": (o.get("allowed_ips_custom") or "").strip(),
        "allowed_ips": allowed, "endpoint": endpoint,
        "keepalive_enabled": keepalive_on,
        "keepalive": keepalive if keepalive_on else 0,
        "preshared_key": preshared,
        "dpi_preset": dna,
    }


class WarpError(RuntimeError):
    pass


def _gen_keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    priv = X25519PrivateKey.generate()
    pr = priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    pu = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(pr).decode(), base64.b64encode(pu).decode()


def _api(endpoint: str, data=None, token=None, timeout=20):
    headers = dict(BASE_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(f"{API_BASE}/{endpoint}", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise WarpError(f"Cloudflare API {endpoint}: HTTP {exc.code} {detail}") from exc
    except Exception as exc:  # noqa: BLE001
        raise WarpError(f"Запрос к Cloudflare API не выполнен: {exc}") from exc


def register_device():
    """Возвращает (private_key_b64, device_id, token, license_key)."""
    private_key, public_key = _gen_keypair()
    result = _api(
        "reg",
        {
            "key": public_key,
            "install_id": "",
            "fcm_token": "",
            "tos": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "type": "Android",
            "model": "PC",
            "locale": "en_US",
        },
    )
    device_id = result.get("id")
    token = result.get("token")
    if not device_id or not token:
        raise WarpError("Cloudflare не вернул id/token устройства")
    license_key = ((result.get("account") or {}).get("license")) or ""
    return private_key, device_id, token, license_key


def fetch_config(device_id: str, token: str):
    cfg = _api(f"reg/{device_id}", token=token)
    iface = cfg["config"]["interface"]
    peer = cfg["config"]["peers"][0]
    return iface, peer


def build_config(private_key: str, iface: dict, peer: dict, endpoint=None, dns=None,
                 allowed_ips=None, mtu=1280, keepalive=25, ipv6=True,
                 preshared_key="", opts=None) -> str:
    """WireSock/WireGuard .conf. opts — нормализованные опции (см. normalize_options)."""
    if opts is None:
        opts = normalize_options({
            "dns": dns if dns is not None else "cloudflare",
            "endpoint": endpoint or "",
            "mtu": mtu, "ipv6": ipv6,
            "allowed_ips_custom": allowed_ips or "",
            "routing": "custom" if allowed_ips else "all",
            "keepalive_enabled": keepalive is not None and int(keepalive or 0) > 0,
            "keepalive": keepalive or 25,
            "preshared_key": preshared_key or "",
        })
    addrs = iface.get("addresses") or {}
    v4 = addrs.get("v4", "172.16.0.2")
    v6 = addrs.get("v6", "2606:4700:110::2")
    host = opts.get("endpoint") or ((peer.get("endpoint") or {}).get("host") or ENDPOINT_DEFAULT)
    addr = "%s/32" % v4
    if opts.get("ipv6", True):
        addr += ", %s/128" % v6
    lines = [
        "[Interface]",
        "PrivateKey = %s" % private_key,
        "Address = %s" % addr,
    ]
    if opts.get("dns"):
        lines.append("DNS = %s" % opts["dns"])
    lines.append("MTU = %s" % opts.get("mtu", 1280))
    lines += dpi_lines(opts.get("dpi_preset"))
    lines += ["", "[Peer]", "PublicKey = %s" % peer.get("public_key", "")]
    if opts.get("preshared_key"):
        lines.append("PresharedKey = %s" % opts["preshared_key"])
    lines.append("AllowedIPs = %s" % opts.get("allowed_ips", "0.0.0.0/0, ::/0"))
    lines.append("Endpoint = %s" % host)
    if opts.get("keepalive_enabled"):
        lines.append("PersistentKeepalive = %s" % opts.get("keepalive", 25))
    lines.append("")
    return "\n".join(lines)


def warp_reg_info(device_id: str, token: str):
    """Проверка аккаунта (GET reg/{id})."""
    return _api(f"reg/{device_id}", token=token)


def generate(out_path: Path, log=lambda msg: None, opts=None) -> dict:
    """Полный цикл: регистрация -> WireSock .conf -> файл. opts — опции генератора."""
    opts_n = normalize_options(opts)
    log("Генерация ключевой пары X25519…")
    private_key, device_id, token, license_key = register_device()
    log("Устройство зарегистрировано: %s" % device_id)
    iface, peer = fetch_config(device_id, token)
    text = build_config(private_key, iface, peer, opts=opts_n)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    meta = {
        "device_id": device_id,
        "token": token,
        "private_key": private_key,
        "license": license_key,
        "iface": iface,
        "peer_public_key": peer.get("public_key", ""),
        "endpoint": opts_n.get("endpoint") or (peer.get("endpoint") or {}).get("host", ""),
        "file": str(out_path),
        "created": datetime.now(timezone.utc).isoformat(),
        "format": "wiresock",
        "options": opts_n,
    }
    meta_path = out_path.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Конфиг сохранён: {out_path} (license: {license_key or '—'})")
    return meta
