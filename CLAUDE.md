# Endpoint monitor (V2), endpoint agent and collector (V3)

## Structure
- V1/V2: the modules in the root, `templates/` and `static/`. **Frozen at tag `v2.0.0`: don't change them.** The dashboard and the TXT/JSON reports must keep working.
- `agent/`: V3 agent, run with `python -m agent [--once]`. `config`, `identity`, `health`, `api_client`, `runner` (run loop), `__main__` (command line).
- `collector/`: V3 Flask HTTPS ingest service, run with `python -m collector`. `config`, `auth`, `validation`, `store` (SQLite), `relay` (to Java), `app` (routes), `server` (TLS and slow clients), `__main__`. No dashboard, detection or Windows service yet.
- `scripts/`: development scripts and `make_lab_cert.py`. `tests/`: tests for V3 code (`tests/agent/`, `tests/collector/`).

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
Use the real stub servers in `tests/agent/conftest.py` and `tests/collector/conftest.py`, not mocked requests. Inject the clock and the wait function; agent tests never really sleep. Test file names must be unique across `tests/`.

## Git
Small commits, each with passing tests. Don't push unless asked.
