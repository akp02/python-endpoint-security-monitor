"""Health sample, UTC timestamp and local address for a check-in."""

import ipaddress
import os
import socket
from datetime import timezone
from urllib.parse import urlsplit

import psutil

CPU_SAMPLE_SECONDS = 1


class HealthCollector:
    def __init__(self, now, wait):
        self._now = now
        self._wait = wait
        self._cpu_ready = False

    def collect(self):
        system_drive = os.environ.get("SystemDrive", "C:") + "\\"
        return {
            "cpuPercent": clamp_percent(self._cpu_percent()),
            "memoryPercent": clamp_percent(psutil.virtual_memory().percent),
            "diskPercent": clamp_percent(psutil.disk_usage(system_drive).percent),
            "uptimeSeconds": max(0, int(self._now().timestamp() - psutil.boot_time())),
        }

    def _cpu_percent(self):
        # psutil reports the average since the previous call, and a meaningless 0.0 the first time.
        if not self._cpu_ready:
            psutil.cpu_percent()
            self._wait(CPU_SAMPLE_SECONDS)
            self._cpu_ready = True
        return psutil.cpu_percent()


def clamp_percent(value):
    return round(min(100.0, max(0.0, float(value))), 2)


def utc_timestamp(moment):
    if moment.tzinfo is None:
        raise ValueError("A timezone-aware datetime is required.")
    text = moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def local_ip_address(server_url):
    """The local address used to reach the server, or None if unknown or loopback."""
    parts = urlsplit(server_url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        family, kind, protocol, _, address = socket.getaddrinfo(
            parts.hostname, port, type=socket.SOCK_DGRAM
        )[0]
        with socket.socket(family, kind, protocol) as udp:
            udp.connect(address)  # picks a route; UDP connect sends nothing
            local = udp.getsockname()[0].split("%")[0]  # drop an IPv6 zone
    except (OSError, UnicodeError):
        return None
    parsed = ipaddress.ip_address(local)
    return None if parsed.is_loopback or parsed.is_unspecified else local
