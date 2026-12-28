# Endpoint monitor (V2), endpoint agent and collector (V3)

## Structure
- V1/V2: the modules in the root, `templates/` and `static/`. **Frozen at tag `v2.0.0`: don't change them.** The dashboard and the TXT/JSON reports must keep working.
- `agent/`: V3 agent, run with `python -m agent [--config <file>] [--once]`. `config`, `identity`, `health`, `api_client`, `runner` (run loop), `__main__` (command line).
- `collector/`: V3 Flask HTTPS ingest service, run with `python -m collector`. `config`, `auth`, `validation`, `store` (SQLite), `relay` (to Java), `app` (routes), `server` (TLS and slow clients), `__main__`. No dashboard, detection or Windows service yet.
- `scripts/`: development scripts, `make_lab_cert.py`, and the agent package: `build-agent.ps1`, `check_package.py`, `copy-agent-key.ps1`, `install-agent.ps1` (runs on the VM).
- `deploy/EndpointAgent/`: the built package (git-ignored). `build/` and `dist/` hold V2's executable: don't touch them.
- `tests/`: tests for V3 code (`tests/agent/`, `tests/collector/`, `tests/deploy/`).

## Contract
- `ARCHITECTURE.md` in the Java repo (`enterprise-asset-manager`, read-only from here) defines the agent API. It is frozen; build only the MVP subset in section 1a. If a task contradicts it, stop and ask.
- Final path: agent -> collector -> Java, with the same `/api/agent/**` paths. Only `EAM_AGENT_SERVER_URL` and `EAM_AGENT_CA_FILE` change between Java and the collector.
- The server rejects unknown JSON fields. Timestamps are UTC ending in `Z`, never naive local time.

## Agent rules
- The API key never appears in logs, errors, `repr` or test output. Never print or open the Java repo's `http/http-client.private.env.json`; `scripts/run-agent-dev.ps1` reads it.
- Certificates are always verified: no option to turn it off. Plain http only to loopback. No redirects, no proxies (`trust_env=False`).
- A certificate verification failure stops the agent. Other connection errors are retried.
- Don't save `registrationId`: the agent enrolls on every start. Don't queue old samples.
- Don't import `system_health.py` (it pulls in the report code). Reuse `security_checks.py` and `baseline_manager.py` for detection instead of copying their logic.
- Runtime dependencies: only `requests` and `psutil`, in `requirements-agent.txt`. Test tools go in `requirements-dev.txt`.
- `--config` and the `EAM_AGENT_*` variables are alternatives, never mixed, with the same validation. Config errors never quote the file's content or an unknown key's name.

## Package and installer rules
- Build: `scripts\build-agent.ps1`. Install or upgrade: `install-agent.ps1` from the package, elevated, on the VM. Uninstall: the same with `-Uninstall`. Details are in `README.md`.
- One-folder mode only. The package must never contain a private key or the agent key; `check_package.py` also looks inside the exe and must keep failing the build.
- `install-agent.ps1` must work in Windows PowerShell 5.1, from a network share, without internet. Keep it ASCII (5.1 misreads UTF-8 without a BOM).
- The data folder's owner is checked and its access set before the key is written. The new version is tested before the old one is stopped, and any failure puts the old one back.
- Never run the real installer on the development PC. Tests run a copy with other folders and stand-ins for the task and clipboard cmdlets; never let a test reach the real clipboard. Don't redirect folders with `ProgramFiles`: Windows resets it in new processes.

## Collector rules
- Never print, open or grep `*.private.json` or `certs/server.key`. `data/`, `certs/` and `*.private.json` are git-ignored.
- HTTPS only, on one specific address; no wildcard, plain-http or debug option. Exactly three routes, all POST.
- The key check (key A, by its SHA-256) comes first, before routing errors and before the body is read. Key B goes only to Java, and the two must differ.
- Order: validate, store, relay, record the result. A store failure is logged and never stops the relay or changes Java's answer. Nothing is queued for Java.
- Java gets the original bytes. Anything the two JSON parsers could read differently is 400 in `validation.py`; unknown fields are left to Java.
- Only answers in `relay.SUCCESS` and `relay.CONTRACT_ERRORS` reach the agent; everything else is 503 `UPSTREAM_UNAVAILABLE`. Never pass on a 401 from Java: the agent would stop for good.
- An enrollment changes a known endpoint's identity only after Java accepted it.
- Relay time plus two database waits must stay well under the agent's 15 s read timeout (a test checks this).
- `server.py` relies on Werkzeug internals, so Werkzeug is pinned. Rerun its tests after an upgrade.
- A schema change needs a new `SCHEMA_VERSION` and a migration.
- Runtime dependencies: `requirements-collector.txt`. `cryptography` is for the certificate script and tests only.

## Tests
```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
```
`tests/deploy/` builds the real package once (about 20 s). Use the real stub servers in `tests/agent/conftest.py` and `tests/collector/conftest.py`, not mocked requests. Inject the clock and the wait function; agent tests never really sleep. Test file names must be unique across `tests/`.

## Git
Small commits, each with passing tests. Don't push unless asked.
