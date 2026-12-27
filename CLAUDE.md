# Endpoint monitor (V2) and endpoint agent (V3)

## Structure
- V1/V2: the modules in the root, `templates/` and `static/`. **Frozen at tag `v2.0.0`: don't change them.** The dashboard and the TXT/JSON reports must keep working.
- `agent/`: V3 agent, run with `python -m agent [--once]`. `config`, `identity`, `health`, `api_client`, `runner` (run loop), `__main__` (command line).
- `collector/`: V3 Flask collector (next slice, not there yet).
- `scripts/`: development scripts. `tests/`: tests for V3 code (`tests/agent/`).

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

## Tests
```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
```
Use the real stub server in `tests/agent/conftest.py`, not mocked requests. Inject the clock and the wait function; tests never really sleep.

## Git
Small commits, each with passing tests. Don't push unless asked.
