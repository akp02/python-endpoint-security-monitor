"""Checks that the agent package contains no private key and no agent key.

    .venv\\Scripts\\python.exe scripts\\check_package.py <package folder> <agent key file>

Used by build-agent.ps1. It also looks inside the exe and the zip files, where the modules are
compressed. Only file names are printed, never content.
"""

import json
import re
import sys
import zipfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

KEY_FILE_NAMES = re.compile(r".*(\.key|\.pfx|\.p12|\.private(\.env)?\.json)", re.IGNORECASE)
PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")


def find_problems(package, agent_key):
    """Returns one line per problem."""
    problems = []
    for path in sorted(package.rglob("*")):
        if path.is_dir():
            continue
        name = path.relative_to(package)
        if KEY_FILE_NAMES.fullmatch(path.name):
            problems.append(f"{name} is a key file")
        for part, content in _contents(path):
            where = f"{name} ({part})" if part else str(name)
            if PRIVATE_KEY.search(content):
                problems.append(f"{where} contains a private key")
            if agent_key.encode() in content or agent_key.encode("utf-16-le") in content:
                problems.append(f"{where} contains the agent key")
    return problems


def _contents(path):
    """The file's bytes and, for archives, the uncompressed bytes of every part."""
    yield "", path.read_bytes()
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                yield name, archive.read(name)
    elif path.name == "EndpointAgent.exe":
        archive = CArchiveReader(str(path))
        for name, entry in archive.toc.items():
            if entry[-1] != "z":
                yield name, archive.extract(name)
                continue
            modules = archive.open_embedded_archive(name)
            for module in modules.toc:
                yield module, modules.extract(module, raw=True) or b""  # None: namespace package


def main(package, key_file):
    # No parser message: it could quote the file's content.
    try:
        agent_key = json.loads(Path(key_file).read_text("utf-8-sig"))["dev"]["apiKey"]
        valid = isinstance(agent_key, str) and len(agent_key) >= 16
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        print(f"{key_file} has no usable dev.apiKey, so the package can't be checked.", file=sys.stderr)
        return 1
    problems = find_problems(Path(package), agent_key)
    for problem in problems:
        print(f"Not allowed in the package: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
