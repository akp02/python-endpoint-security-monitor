from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from agent import health

NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)


def fake_psutil(monkeypatch, cpu, memory, disk, boot):
    cpu = iter(cpu)
    disk_paths = []
    monkeypatch.setattr(health, "psutil", SimpleNamespace(
        cpu_percent=lambda: next(cpu),
        virtual_memory=lambda: SimpleNamespace(percent=memory),
        disk_usage=lambda path: disk_paths.append(path) or SimpleNamespace(percent=disk),
        boot_time=lambda: boot,
    ))
    return disk_paths


def test_sample_values_and_cpu_warm_up(monkeypatch):
    monkeypatch.setenv("SystemDrive", "D:")
    paths = fake_psutil(monkeypatch, [0.0, 12.346, 20.0], 48.017, 61.2, NOW.timestamp() - 86400.7)
    waits = []
    collector = health.HealthCollector(lambda: NOW, waits.append)
    assert collector.collect() == {
        "cpuPercent": 12.35,
        "memoryPercent": 48.02, "diskPercent": 61.2, "uptimeSeconds": 86400,
    }
    assert collector.collect()["cpuPercent"] == 20.0
    assert waits == [1]  # only before the first sample
    assert paths == ["D:\\", "D:\\"]


def test_out_of_range_values_are_clamped(monkeypatch):
    fake_psutil(monkeypatch, [0.0, 100.4], -1, 250, NOW.timestamp() + 30)
    sample = health.HealthCollector(lambda: NOW, lambda seconds: None).collect()
    assert sample == {"cpuPercent": 100.0, "memoryPercent": 0.0, "diskPercent": 100.0, "uptimeSeconds": 0}


def test_real_sample_is_in_range():
    now = lambda: datetime.now(timezone.utc)
    sample = health.HealthCollector(now, lambda seconds: None).collect()
    assert all(0 <= sample[name] <= 100 for name in ("cpuPercent", "memoryPercent", "diskPercent"))
    assert isinstance(sample["uptimeSeconds"], int) and sample["uptimeSeconds"] > 0


def test_timestamp_is_utc_with_z():
    assert health.utc_timestamp(NOW) == "2026-12-26T12:00:00.000Z"
    local = datetime(2026, 12, 26, 7, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert health.utc_timestamp(local) == "2026-12-26T12:00:00.000Z"


def test_naive_time_is_refused():
    with pytest.raises(ValueError):
        health.utc_timestamp(datetime(2026, 12, 26))


def test_loopback_address_is_omitted():
    assert health.local_ip_address("http://127.0.0.1:8080") is None


class FakeUdp:
    local = "192.168.56.101"
    connected = None

    def __init__(self, *args):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def connect(self, address):
        FakeUdp.connected = address

    def getsockname(self):
        return (self.local, 5555)


@pytest.mark.parametrize("local, expected", [
    ("192.168.56.101", "192.168.56.101"),
    ("fe80::1%12", "fe80::1"),
    ("::1", None),
    ("0.0.0.0", None),
])
def test_address_comes_from_the_route_to_the_server(monkeypatch, local, expected):
    monkeypatch.setattr(FakeUdp, "local", local)
    monkeypatch.setattr(health.socket, "socket", FakeUdp)
    assert health.local_ip_address("http://192.168.56.1:5001") == expected
    assert FakeUdp.connected == ("192.168.56.1", 5001)


def test_unreachable_server_has_no_address(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("no route")

    monkeypatch.setattr(health.socket, "getaddrinfo", fail)
    assert health.local_ip_address("http://collector.test:5001") is None
