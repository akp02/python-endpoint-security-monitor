"""Who this PC is: the identifiers and versions sent when enrolling."""

import ctypes
import platform
import sys
import uuid
import winreg
from ctypes import wintypes
from dataclasses import dataclass

from agent import AGENT_VERSION

COMPUTER_NAME_DNS_FULLY_QUALIFIED = 3
ERROR_MORE_DATA = 234
VER_NT_WORKSTATION = 1
FIRST_WINDOWS_11_BUILD = 22000

EDITION_NAMES = {
    "Core": "Home",
    "Professional": "Pro",
    "ProfessionalWorkstation": "Pro for Workstations",
}


class IdentityError(Exception):
    """This PC's identity could not be read."""


@dataclass(frozen=True)
class Identity:
    machine_guid: str
    dns_host_name: str
    os_version: str

    def enroll_body(self):
        # directoryGuid is left out for now; the server falls back to dnsHostName.
        return {
            "dnsHostName": self.dns_host_name,
            "machineGuid": self.machine_guid,
            "osVersion": self.os_version,
            "agentVersion": AGENT_VERSION,
        }


def read_identity():
    return Identity(read_machine_guid(), read_dns_host_name(), read_os_version())


def read_machine_guid():
    try:
        value = _read_registry(r"SOFTWARE\Microsoft\Cryptography", "MachineGuid")
        return str(uuid.UUID(value))
    except (OSError, ValueError, AttributeError, TypeError):
        raise IdentityError("Could not read a valid MachineGuid from the registry.") from None


def read_dns_host_name():
    """The fully qualified name, or only the host name when there is no domain."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_name = kernel32.GetComputerNameExW
    get_name.argtypes = [ctypes.c_int, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    get_name.restype = wintypes.BOOL

    size = wintypes.DWORD(0)
    get_name(COMPUTER_NAME_DNS_FULLY_QUALIFIED, None, ctypes.byref(size))
    if ctypes.get_last_error() != ERROR_MORE_DATA:
        raise IdentityError("Could not read the DNS host name of this PC.")
    buffer = ctypes.create_unicode_buffer(size.value)
    if not get_name(COMPUTER_NAME_DNS_FULLY_QUALIFIED, buffer, ctypes.byref(size)) or not buffer.value:
        raise IdentityError("Could not read the DNS host name of this PC.")
    return buffer.value


def read_os_version():
    version = sys.getwindowsversion()
    number = f"{version.major}.{version.minor}.{version.build}"
    if version.product_type == VER_NT_WORKSTATION:
        return client_os_version(number, version.build, platform.win32_edition())
    try:
        name = _read_registry(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName")
    except OSError:
        name = "Windows Server"
    return f"{name} {number}"


def client_os_version(number, build, edition):
    # ProductName can still say "Windows 10" on Windows 11, so go by the build number.
    name = "Windows 11" if build >= FIRST_WINDOWS_11_BUILD else "Windows 10"
    return " ".join(filter(None, [name, EDITION_NAMES.get(edition, edition), number]))


def _read_registry(path, name):
    access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as key:
        return winreg.QueryValueEx(key, name)[0]
