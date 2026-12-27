"""Creates the lab certificates for the collector.

    .venv\\Scripts\\python.exe scripts\\make_lab_cert.py [--force]

A one-time CA signs one server certificate for 192.168.56.1 and 127.0.0.1. The CA's private key
exists only in memory, so nobody can issue another certificate with it. To renew, run this again
with --force and copy the new certs\\ca.pem to every agent.
"""

import argparse
import csv
import ipaddress
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ADDRESSES = ("192.168.56.1", "127.0.0.1")
VALID_DAYS = 365
DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1] / "certs"


def create_certificates(now=None):
    """Returns the PEM bytes of the CA certificate, the server certificate and the server key."""
    now = now or datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = _name("Endpoint Monitor Lab CA")
    ca_key_id = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())

    ca = (
        _builder(ca_name, ca_name, ca_key.public_key(), now)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(key_cert_sign=True, crl_sign=True), critical=True)
        .add_extension(ca_key_id, critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    server = (
        _builder(_name("Endpoint Monitor Collector"), ca_name, server_key.public_key(), now)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_key_usage(digital_signature=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(a)) for a in ADDRESSES]),
            critical=False,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_key_id), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    return ca.public_bytes(pem), server.public_bytes(pem), server_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _builder(subject, issuer, public_key, now):
    return (
        x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))  # the VMs' clocks may be a little behind
        .not_valid_after(now + timedelta(days=VALID_DAYS))
    )


def _key_usage(**used):
    names = ("digital_signature", "content_commitment", "key_encipherment", "data_encipherment",
             "key_agreement", "key_cert_sign", "crl_sign", "encipher_only", "decipher_only")
    return x509.KeyUsage(**{name: used.get(name, False) for name in names})


def write_private(path, content):
    """Create a file that only the current user can read. The access is set before the content."""
    path.touch(exist_ok=False)
    try:
        system = Path(os.environ["SystemRoot"]) / "System32"
        user = subprocess.run(
            [system / "whoami.exe", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True
        ).stdout
        sid = next(csv.reader([user.strip()]))[1]
        subprocess.run(
            [system / "icacls.exe", path, "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
            check=True, capture_output=True,
        )
        path.write_bytes(content)
    except BaseException:
        path.unlink()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create the collector's lab certificates")
    parser.add_argument("--force", action="store_true", help="replace existing files")
    parser.add_argument("--out", type=Path, default=DEFAULT_DIRECTORY, help="directory (default: certs)")
    options = parser.parse_args(argv)
    ca_path, cert_path, key_path = (options.out / name for name in ("ca.pem", "server.pem", "server.key"))

    existing = [path for path in (ca_path, cert_path, key_path) if path.exists()]
    if existing and not options.force:
        print(f"Already there: {', '.join(map(str, existing))}. Use --force to replace them.", file=sys.stderr)
        return 1
    ca, certificate, key = create_certificates()
    options.out.mkdir(parents=True, exist_ok=True)
    for path in existing:
        path.unlink()  # a new file, so no old permissions stay behind
    write_private(key_path, key)
    cert_path.write_bytes(certificate)
    ca_path.write_bytes(ca)
    print(f"Created {ca_path}, {cert_path} and {key_path}, valid for {VALID_DAYS} days.")
    print("Copy only ca.pem to the agents.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
