import os
import socket
import ssl
import subprocess
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from scripts.make_lab_cert import main


@pytest.fixture
def certs(tmp_path):
    assert main(["--out", str(tmp_path / "certs")]) == 0
    return tmp_path / "certs"


def handshake(certs, host):
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certs / "server.pem", certs / "server.key")
    client_context = ssl.create_default_context(cafile=certs / "ca.pem")
    assert client_context.verify_flags & ssl.VERIFY_X509_STRICT
    left, right = socket.socketpair()
    left.settimeout(5)
    right.settimeout(5)

    def serve():
        try:
            server_context.wrap_socket(left, server_side=True).close()
        except OSError:
            left.close()

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        client_context.wrap_socket(right, server_hostname=host).close()
    finally:
        right.close()
        thread.join()


@pytest.mark.parametrize("host", ["192.168.56.1", "127.0.0.1"])
def test_passes_strict_checks(certs, host):
    handshake(certs, host)


def test_other_hosts_are_not_covered(certs):
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(certs, "192.168.56.2")


def test_ca_private_key_is_not_written(certs):
    assert sorted(path.name for path in certs.iterdir()) == ["ca.pem", "server.key", "server.pem"]
    key = serialization.load_pem_private_key((certs / "server.key").read_bytes(), None).public_key()
    # Booleans only, so a failure never prints the key.
    is_server_key = key == x509.load_pem_x509_certificate((certs / "server.pem").read_bytes()).public_key()
    is_ca_key = key == x509.load_pem_x509_certificate((certs / "ca.pem").read_bytes()).public_key()
    assert is_server_key and not is_ca_key
    has_private = [b"PRIVATE" in (certs / name).read_bytes() for name in ("ca.pem", "server.pem")]
    assert has_private == [False, False]


def test_only_the_current_user_can_read_the_key(certs):
    script = "(Get-Acl -LiteralPath $env:KEY).Access | ForEach-Object { $_.IdentityReference.Translate(" \
             "[Security.Principal.SecurityIdentifier]).Value }; " \
             "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
    lines = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script], env={**os.environ, "KEY": str(certs / "server.key")},
        capture_output=True, text=True, check=True, timeout=60,
    ).stdout.split()
    assert len(lines) == 2 and lines[0] == lines[1]


def test_existing_files_need_force(certs):
    before = (certs / "ca.pem").read_bytes()
    assert main(["--out", str(certs)]) == 1
    assert (certs / "ca.pem").read_bytes() == before
    (certs / "server.key").unlink()
    assert main(["--out", str(certs)]) == 1  # one existing file is enough
    assert not (certs / "server.key").exists()
    assert main(["--out", str(certs), "--force"]) == 0
    assert (certs / "ca.pem").read_bytes() != before
    handshake(certs, "127.0.0.1")
