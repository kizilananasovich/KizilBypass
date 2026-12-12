"""Настройки приложения (JSON в рабочей папке)."""

import json
from pathlib import Path

from . import paths

DEFAULTS = {
    "strategy": "general.bat",
    "game_filter_mode": "disabled",
    "game_tcp_range": "1024-65535",
    "game_udp_range": "1024-65535",
    "youtube_ws_mode": "ws-disorder",
    "check_updates": True,
    "check_app_updates": True,
    "app_update_last_seen": "",
    "app_update_skip_version": "",
    "gc_engine": "zapret2",
    "gc_strategy_file": "",
    "gc_checklist": "default - all.txt",
    "gc_passes": 1,
    "gc_timeout": 2,
    "gc_doh": True,
    "gc_tls12_test": False,
    "gc_skip_gcs": False,
    "gc_curl_extra": "",
 "gc_keep_wiresock": True,
    "mode_together": False,
    "mode_prefer": "auto",
    "mode_restore_after_gc": True,
    "mode_last_check": "",
    "combined_preset": "auto",
    "combined_zapret_mode": "auto",
    "combined_checklist": "default - youtube telegram.txt",
    "combined_probe_timeout": 4,
    "probe_url_limit": 40,
    "combined_last_result": "",
    "ui_mode": "simple",
    "simple_last_zapret": "",
    "simple_last_ws_key": "",
    "simple_best_label": "",
    "simple_best_score": 0,
    "simple_best_total": 0,
    "simple_test_level": "quick",
    "simple_last_kind": "ws",
    "geo_country": "DE",
    "geo_mode": "socks",
    "geo_tun_interface": "KizilTun",
    "geo_socks_enabled": True,
    "geo_max_nodes": 12,
    "geo_last_tag": "",
    "geo_last_loc": "",
    "excl_urls": "",
    "excl_apps": "",
    "tun_apps": "",
    "tun_ips": "",
    "ws_log_level": "info",
    "ws_lac": False,
    "ws_network_lock": "",
    "warp_last_file": "",
    "warp_profile_name": "",
    "warp_dns_preset": "cloudflare",
    "warp_dns_custom": "",
    "warp_ipv6": True,
    "warp_mtu": 1280,
    "warp_routing": "all",
    "warp_allowed_ips_custom": "",
    "warp_endpoint": "",
    "warp_keepalive_enabled": True,
    "warp_keepalive": 25,
    "warp_preshared_key": "",
    "warp_dpi_preset": "off",
    "ws_dpi_preset": "full",
    "ws_dpi_timers": "",
    "ws_dpi_s1": "", "ws_dpi_s2": "", "ws_dpi_s3": "", "ws_dpi_s4": "",
    "ws_dpi_jc": "", "ws_dpi_jd": "", "ws_dpi_jmin": "", "ws_dpi_jmax": "",
    "ws_dpi_h1": "", "ws_dpi_h2": "", "ws_dpi_h3": "", "ws_dpi_h4": "",
    "ws_dpi_id": "vk.ru", "ws_dpi_ip": "stun", "ws_dpi_ib": "random",
    "ws_dpi_contentpaddingaddition": "", "ws_dpi_rekeyaftertime": "",
    "ws_dpi_rekeytimeout": "", "ws_dpi_rejectaftertime": "",
    "ws_dpi_keepalivetimeout": "", "ws_dpi_maxhandshakeattempts": "",
    "ws_dpi_randomtrailers": "", "ws_dpi_disablecookies": "",
    "ws_probe_checklist": "default - youtube telegram.txt",
    "ws_probe_timeout": 4,
    "ws_virtual_adapter": False,
    "ws_bypass_lan": True,
    "ws_killswitch": False,
    "ws_killswitch_preserve": False,
    "ws_split_global": True,
    "ws_split_override": True,
    "ws_junk_override": True,
    "ws_enable_junk": True,
    "ws_tcp_termination": False,
    "ws_reconnect": True,
    "ws_autoconnect": False,
    "ws_graceful_shutdown": True,
    "ws_jc": 5,
    "ws_jd": 0,
    "ws_jmin": 67,
    "ws_jmax": 69,
    "ws_junk_id": "vk.ru",
    "ws_junk_ip": "stun",
    "ws_junk_ib": "random",
    "ws_allowed_ips": "0.0.0.0/0,::/0",
    "ws_disallowed_ips": "",
    "ws_allowed_apps": "",
    "ws_disallowed_apps": "",
    "ws_endpoint_address": "",
    "ws_connection_timeout": 0,
}


_OLD_PROBE_CHECKLIST = "default - googlevideo and youtube.txt"

def load() -> dict:
    p = paths.settings_path()
    data = dict(DEFAULTS)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update(raw)
        except Exception:
            pass
    # Миграция старых сохранённых настроек: probe по умолчанию теперь
    # проверяет YouTube/Google Video + Telegram, а не только YouTube.
    for _key in ("combined_checklist", "ws_probe_checklist"):
        if str(data.get(_key) or "") == _OLD_PROBE_CHECKLIST:
            data[_key] = DEFAULTS.get(_key) or "default - youtube telegram.txt"
    return data


def save(data: dict) -> None:
    p = paths.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
