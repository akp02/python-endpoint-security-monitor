import uuid
import winreg
from types import SimpleNamespace

import pytest

from agent import identity


def test_real_identity_of_this_pc():
    result = identity.read_identity()
    assert str(uuid.UUID(result.machine_guid)) == result.machine_guid
    assert result.dns_host_name and "\0" not in result.dns_host_name
    assert result.os_version.startswith("Windows ") and len(result.os_version) <= 255


def test_enroll_body_is_exact():
    body = identity.Identity("guid", "pc1.corp.example.test", "Windows 11 Pro 10.0.22631").enroll_body()
    assert body == {
        "dnsHostName": "pc1.corp.example.test",
        "machineGuid": "guid",
        "osVersion": "Windows 11 Pro 10.0.22631",
        "agentVersion": "3.0.0",
    }


def test_machine_guid_uses_the_64_bit_registry_view(monkeypatch):
    seen = []
    real = winreg.OpenKey

    def spy(key, path, reserved, access):
        seen.append((path, access))
        return real(key, path, reserved, access)

    monkeypatch.setattr(identity.winreg, "OpenKey", spy)
    identity.read_machine_guid()
    path, access = seen[0]
    assert path == r"SOFTWARE\Microsoft\Cryptography"
    assert access & winreg.KEY_WOW64_64KEY


@pytest.mark.parametrize("value", ["not-a-guid", None, 5])
def test_invalid_machine_guid(monkeypatch, value):
    monkeypatch.setattr(identity, "_read_registry", lambda path, name: value)
    with pytest.raises(identity.IdentityError, match="MachineGuid"):
        identity.read_machine_guid()


@pytest.mark.parametrize("build, edition, expected", [
    (22631, "Professional", "Windows 11 Pro 10.0.22631"),
    (22000, "Core", "Windows 11 Home 10.0.22000"),
    (21999, "Enterprise", "Windows 10 Enterprise 10.0.21999"),
    (19045, None, "Windows 10 10.0.19045"),
])
def test_client_os_version_goes_by_build(build, edition, expected):
    assert identity.client_os_version(f"10.0.{build}", build, edition) == expected


def test_server_os_version_uses_the_product_name(monkeypatch):
    version = SimpleNamespace(major=10, minor=0, build=26100, product_type=3)
    monkeypatch.setattr(identity.sys, "getwindowsversion", lambda: version)
    monkeypatch.setattr(identity, "_read_registry", lambda path, name: "Windows Server 2025 Standard")
    assert identity.read_os_version() == "Windows Server 2025 Standard 10.0.26100"
