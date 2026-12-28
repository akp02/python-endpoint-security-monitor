
# Python Endpoint Health & Security Monitor

A Python-based endpoint monitoring and security automation project featuring a command-line monitoring system (V1) and a Flask-powered web dashboard (V2).

The application collects system health metrics, inspects running processes and listening network ports, identifies potential security findings using rule-based checks, compares port activity against a saved baseline, and generates structured TXT and JSON reports.

## Project Versions

### V1 — Command-Line Monitor
The original implementation provides system health checks, process and port inspection, configurable monitoring intervals, event logging, and automated report generation.

### V2 — Web Dashboard
V2 builds on the original monitoring engine with a browser-based interface, live health metric updates, searchable process information, security findings, and one-click TXT/JSON report generation.

The V2 application can also be packaged as a standalone Windows executable using PyInstaller.




## Features

### V1 — Core Monitoring Engine

- CPU, memory, and disk usage monitoring
- Network connectivity and system uptime checks
- Running process enumeration
- Rule-based suspicious process detection
- Listening TCP port inspection
- Port risk analysis
- Persistent listening-port baseline comparison
- Detection of newly opened and removed ports
- Security event logging using JSONL
- TXT and JSON report generation
- Configurable monitoring intervals and thresholds
- Automated recurring scans
- Configuration validation and graceful shutdown handling

### V2 — Web Dashboard

- Flask-powered local web interface
- Dark-themed dashboard with custom CSS
- CPU, memory, and disk health cards
- Periodic health metric updates using a JSON API
- Searchable running-process table
- Suspicious process monitoring summary
- Listening port and security findings tables
- One-click TXT and JSON report generation
- Reusable monitoring data collection
- Windows executable packaging using PyInstaller

<img width="3744" height="1404" alt="vs-dashboard-overview" src="https://github.com/user-attachments/assets/bdee47e7-3323-428c-afd4-ad438e917120" />


## Project Structure

```text
Python-IT-automation/
│
├── dashboard.py               # Flask web application
├── system_health.py           # CPU, memory, disk, network, uptime
├── security_checks.py         # Process and port inspection
├── baseline_manager.py        # Listening-port baseline comparison
├── event_logger.py            # JSONL security event logging
├── report_generator.py        # TXT report generation
├── json_report_generator.py   # JSON report generation
├── scheduler.py               # Automated recurring scans
├── config_manager.py          # Configuration management
├── config.json                # Monitoring settings
├── requirements.txt           # Python dependencies
├── README.md                  # Project documentation
│
├── templates/
│   └── dashboard.html         # Flask dashboard template
│
├── static/
│   └── style.css              # Dashboard styling
│
├── reports/                   # Generated TXT/JSON reports
├── baseline.json              # Runtime port baseline
└── events.jsonl               # Runtime security events
```




## Requirements

- Python 3.11 or later
- Windows 10/11 (tested environment)
- Python dependencies listed in `requirements.txt`

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/akp02/python-endpoint-security-monitor.git
cd python-endpoint-security-monitor
```

### 2. Create a virtual environment

```bash
python -m venv .venv
```

Activate it in Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
python -m pip install -r requirements.txt
```

The application uses `psutil` for system monitoring and Flask for the web dashboard.

PyInstaller is used separately to create a Windows executable.



## Usage

### V2 — Launch the Web Dashboard

Start the Flask application:

```bash
python dashboard.py
```

Open your browser and navigate to:

```text
http://127.0.0.1:5000
```

The dashboard provides:

- CPU, memory, and disk health metrics
- System uptime and network information
- Searchable running-process information
- Suspicious process findings
- Listening ports and port security findings
- Periodically refreshed system health metrics

### Generate Reports

Click the **Generate TXT & JSON Reports** button at the top of the dashboard.

The application collects monitoring data and generates two reports:

- A human-readable `.txt` report
- A structured `.json` report

Generated reports are saved in the application's `reports/` directory.

### V1 — Run a Single Endpoint Scan

Execute:

```bash
python system_health.py
```

This runs the original command-line monitoring workflow.

### V1 — Run Scheduled Monitoring

Execute:

```bash
python scheduler.py
```

The scheduler performs recurring scans based on the interval configured in `config.json`.

Stop the scheduler using `Ctrl+C`.

### V2 — Windows Executable

V2 can also run as a packaged Windows application.

Launch `EndpointMonitorV2.exe` from the PyInstaller distribution folder, then open:

```text
http://127.0.0.1:5000
```

The executable runs the monitoring dashboard locally without requiring a separate Python installation.

Keep the executable and its bundled support files together.


## Configuration

The monitoring engine uses `config.json` to manage settings for automated scans.

Configuration options include:

- CPU, memory, and disk usage thresholds
- Monitoring interval
- Report output paths
- Security event logging paths

The scheduler reads these settings to determine how frequently monitoring scans should execute.

Configuration validation helps detect missing or invalid settings before monitoring begins.

**Note:** The Flask dashboard currently runs locally at `127.0.0.1:5000`. Its health metrics are collected independently of the scheduler's monitoring interval.



## Output and Reports

The application generates timestamped TXT and JSON monitoring reports.

Example filenames:

```text
reports/
├── system_health_20261026-192200.txt
└── system_health_20261026-192200.json
```

Reports contain system health information and security monitoring results, including:

- CPU, memory, and disk metrics
- Network and uptime information
- Running process information
- Suspicious process findings
- Listening network ports
- Port security findings
- Changes detected against the saved port baseline

TXT reports provide a human-readable summary.

JSON reports provide structured data suitable for further analysis, scripting, or integration with other tools.

In V2, reports can be generated directly from the dashboard using the **Generate TXT & JSON Reports** button.



## Security Monitoring

The Endpoint Security Monitor performs rule-based security checks to identify potentially suspicious system activity.




### Process Monitoring
- Enumerates running processes and their process IDs (PIDs).
- Evaluates processes using predefined suspicious-process rules.
- Displays process information in the V2 dashboard.
- Provides a searchable process table for investigation.

- <img width="3750" height="1797" alt="v2-running-processes" src="https://github.com/user-attachments/assets/56b58e06-a9ee-423a-9939-ae1379f99ce8" />


### Network Port Monitoring
- Identifies active listening TCP ports.
- Records associated IP addresses, ports, and process information when available.
- Evaluates listening ports against predefined security review rules.
- Compares current listening ports against a previously saved baseline.
- Identifies newly opened and removed listening ports.

<img width="3747" height="2133" alt="v2-listening-ports" src="https://github.com/user-attachments/assets/00762b19-8721-4642-b344-9a79c2154524" />



### Security Findings
- Displays suspicious-process summaries and port security findings.
- Records security events using structured JSONL logs.
- Includes security inspection results in generated TXT and JSON reports.

  <img width="3774" height="1704" alt="v2-security-findings" src="https://github.com/user-attachments/assets/763cb33e-ed9a-4399-91a3-3a953170d5e7" />


### Detection Limitations
Security findings are heuristic indicators that may require further investigation. A flagged process or port does not necessarily indicate malicious activity.


## V3 — Endpoint Agent (in development)

`agent/` is a separate program that enrolls this PC with the Enterprise Asset Manager server and sends a health check-in (CPU, memory, disk, uptime) at every interval. It doesn't detect security events yet. The V2 dashboard doesn't need it and works as before.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-agent.txt
$env:EAM_AGENT_API_KEY = "<raw agent key>"
.venv\Scripts\python.exe -m agent          # runs until Ctrl+C
.venv\Scripts\python.exe -m agent --once   # one check-in; exit code 0 only if it succeeded
```

| Variable | Default | Notes |
|---|---|---|
| `EAM_AGENT_API_KEY` | required | Raw agent API key. Never logged. |
| `EAM_AGENT_SERVER_URL` | `http://127.0.0.1:8080` | `https` is required for every host except this PC. |
| `EAM_AGENT_CA_FILE` | default trust store | PEM file used to verify the server's certificate. |
| `EAM_AGENT_INTERVAL_SECONDS` | `60` | From 10 to 240. |

With `--config <file>` the agent reads a JSON file instead and ignores all `EAM_AGENT_*` variables. The rules are the same; unknown keys are refused. Only `apiKey` is required. `logFile` adds a log file next to the console output, at most 3 files of 1 MB.

```json
{
  "serverUrl": "https://192.168.56.1:5001",
  "apiKey": "<raw agent key>",
  "caFile": "C:\\ProgramData\\EndpointAgent\\ca.pem",
  "intervalSeconds": 60,
  "logFile": "C:\\ProgramData\\EndpointAgent\\agent.log"
}
```

For development against the local Java app, `scripts\run-agent-dev.ps1 [-Once] [-KeyFile <path>]` reads the key from the Java repository's key file. With `-Collector` it goes through the collector below instead.

Exit codes: `0` success or Ctrl+C, `1` stopped by an error, `2` invalid configuration, `130` Ctrl+C with `--once`.

Run the tests with `pip install -r requirements-dev.txt`, then `python -m pytest`.

### Install the agent on a PC without Python

The package contains Python, so the PC needs neither Python nor internet access. It must reach the collector (see below).

**1. Build**, on the PC with the collector, after the collector's first run:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File scripts\build-agent.ps1
```

This creates `deploy\EndpointAgent\` with `app\`, `install-agent.ps1` and `ca.pem`. The build fails if a private key or the agent key is in it. Copy the folder to the VM or share it, for example as a VirtualBox shared folder.

**2. Copy the key**, on the same PC. This puts the agent key on the clipboard without showing it. The VM needs a shared clipboard (VirtualBox: Devices > Shared Clipboard > Host to Guest).

```powershell
powershell -ExecutionPolicy Bypass -File scripts\copy-agent-key.ps1
```

**3. Install**, on the VM in an elevated Windows PowerShell. The path can also be a local folder:

```powershell
powershell -ExecutionPolicy Bypass -File \\VBOXSVR\<share>\EndpointAgent\install-agent.ps1
```

The installer takes the key from the clipboard and clears it there, sends one test check-in and shows the agent's messages. Only if that works, it registers the scheduled task `EndpointAgent` (as SYSTEM, at startup), starts it and waits for a check-in in the log. If something fails, it goes back to the state before. Then copy something else on the collector's PC, so the key doesn't stay on its clipboard.

| Folder | Content |
|---|---|
| `C:\Program Files\EndpointAgent` | The program. |
| `C:\ProgramData\EndpointAgent` | `config.json` (with the key), `ca.pem` and `agent.log`. Only SYSTEM and Administrators can open it. |

**Upgrade:** build again and run the same install command. Without a key on the clipboard the installed key stays. `ca.pem` always comes from the package, so this is also how to renew the certificate or, with step 2, change the key. Add `-ServerUrl <url>` every time if the collector isn't at `https://192.168.56.1:5001`.

**Uninstall:** the same command with `-Uninstall` removes the task, the program, the settings, the key and the logs. The endpoint's record on the server stays.

**Problems:** read the log in an elevated PowerShell with `Get-Content C:\ProgramData\EndpointAgent\agent.log -Tail 20`. The agent stops for good if the key is rejected or the certificate can't be verified. The task then tries again up to 10 times, one minute apart, if Windows counts the exit as a failure. After fixing the cause: `Start-ScheduledTask EndpointAgent`.

## V3 — Collector (in development)

`collector/` is an HTTPS service between the agents and the Java app. It checks the agents' key, stores every sample in SQLite and relays the request to Java, so the history stays available while Java is down. It has no dashboard yet and uses Flask's built-in server, which is for the lab only.

```
agent --HTTPS + key A--> collector 192.168.56.1:5001 --HTTP + key B--> Java 127.0.0.1:8080
```

First run, with the Java app started by its `scripts\run-with-agent-key.ps1`:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe scripts\make_lab_cert.py
powershell -ExecutionPolicy Bypass -File scripts\run-collector-dev.ps1            # terminal 1
powershell -ExecutionPolicy Bypass -File scripts\run-agent-dev.ps1 -Collector     # terminal 2
```

- `make_lab_cert.py` writes `certs\ca.pem`, `certs\server.pem` and `certs\server.key`, valid for 365 days. Copy only `ca.pem` to other agents and set `EAM_AGENT_CA_FILE` to it. The CA's private key is never saved, so renewing (`--force`) creates a new CA and `ca.pem` must be copied again.
- `run-collector-dev.ps1` creates key A on first use in `collector-agent-key.private.json` and reads key B from the Java repository's key file.

**Firewall:** agents on the lab network need inbound port 5001. Allow only that network, in an elevated PowerShell:

```powershell
New-NetFirewallRule -DisplayName "Endpoint collector (lab)" -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.56.1 -LocalPort 5001 -RemoteAddress 192.168.56.0/24
```

Windows may also ask whether to allow Python when the collector starts. Both answers create rules for `python.exe` that get in the way:

- **Cancel** creates *block* rules. A block rule overrides every allow rule, so the agents can't connect although the rule above exists.
- **Allow** creates rules for every port and every address, much wider than the rule above.

So remove the Python rules afterwards. Find them first, in an elevated PowerShell, and check that the list has only rules you want to remove:

```powershell
$rules = Get-NetFirewallApplicationFilter | Where-Object Program -like '*\python*.exe' | Get-NetFirewallRule | Where-Object Direction -eq 'Inbound'
$rules | Format-Table DisplayName, Action, Profile, Enabled
$rules | Remove-NetFirewallRule
```

Our own rule names no program, so it isn't in that list. If Windows asks again at a later start, repeat this.

| Variable | Default | Notes |
|---|---|---|
| `EAM_COLLECTOR_AGENT_KEY_SHA256` | unset | SHA-256 hex of key A. Unset or malformed: every request gets `401`, and agents that get it stop. |
| `EAM_COLLECTOR_JAVA_API_KEY` | required | Raw key B. Must differ from key A. Never logged. |
| `EAM_COLLECTOR_HOST`, `EAM_COLLECTOR_PORT` | `192.168.56.1`, `5001` | One specific IP address; wildcards are refused. |
| `EAM_COLLECTOR_CERT_FILE`, `EAM_COLLECTOR_KEY_FILE` | `certs\server.pem`, `certs\server.key` | |
| `EAM_COLLECTOR_DB_FILE` | `data\collector.db` | Tables `endpoints`, `telemetry` and `incidents`. |
| `EAM_COLLECTOR_JAVA_URL` | `http://127.0.0.1:8080` | `https` is required for every host except this PC. |
| `EAM_COLLECTOR_RETENTION_DAYS` | `30` | Older telemetry is deleted at startup and daily. From 1 to 3650. |

If Java gives no usable answer, the agent gets `503 UPSTREAM_UNAVAILABLE` and the stored sample is marked `UNAVAILABLE`. That includes Java rejecting key B, which the collector logs as an error. Exit codes: `0` Ctrl+C, `1` stopped by an error, `2` invalid configuration.

## Current Limitations

- The dashboard monitors the local machine rather than remote endpoints.
- Security findings use rule-based checks and do not constitute comprehensive malware detection.
- Dashboard health metrics refresh periodically, while other monitoring sections are populated when the page loads.
- The application is intended for local monitoring, learning, and demonstration rather than production endpoint protection.

## Future Development

Potential improvements for future versions include:

- Historical monitoring data and interactive charts
- Configurable security alerts and notifications
- Persistent monitoring history using SQLite
- Remote endpoint monitoring
- Additional Windows security event analysis
- More advanced security detection rules

## Project Status

**V1:** Completed — Command-line monitoring engine and automated scanning.

**V2:** Implemented and locally tested — Flask dashboard, live health metric updates, TXT/JSON report generation, and Windows executable packaging.


