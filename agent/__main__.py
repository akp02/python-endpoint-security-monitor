"""Command line entry point: python -m agent [--config <file>] [--once]"""

import argparse
import logging
import os
import random
import sys
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from agent import AGENT_VERSION
from agent.api_client import ApiClient, ServerNotTrusted
from agent.config import ConfigError, load_config, load_config_file
from agent.health import HealthCollector, local_ip_address
from agent.identity import IdentityError, read_identity
from agent.runner import Agent, AgentStopped

log = logging.getLogger("agent")

EXIT_OK = 0
EXIT_STOPPED = 1
EXIT_CONFIG = 2
EXIT_INTERRUPTED = 130

LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
LOG_FILE_BYTES = 1024 * 1024
LOG_FILES = 3


def main(argv=None, environ=None, wait=time.sleep):
    parser = argparse.ArgumentParser(prog="python -m agent", description="Endpoint agent")
    parser.add_argument("--once", action="store_true", help="enroll, send one check-in and exit")
    parser.add_argument(
        "--config", metavar="FILE", help="JSON settings file; EAM_AGENT_* variables are then ignored"
    )
    options = parser.parse_args(argv)
    once = options.once
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)

    try:
        if options.config is None:
            config = load_config(os.environ if environ is None else environ)
        else:
            config = load_config_file(options.config)
        log_file = _open_log_file(config.log_file) if config.log_file else None
    except ConfigError as error:
        log.error("Invalid configuration: %s", error)
        return EXIT_CONFIG

    try:
        return _run_interruptibly(lambda: _run(config, once, wait))
    except KeyboardInterrupt:
        log.info("Stopped by Ctrl+C.")
        return EXIT_INTERRUPTED if once else EXIT_OK
    finally:
        if log_file:
            logging.getLogger().removeHandler(log_file)
            log_file.close()


class _LogFile(RotatingFileHandler):
    def doRollover(self):
        try:
            super().doRollover()
        except OSError:
            pass  # Another program has the file open. Keep writing to it and try again later.


def _open_log_file(path):
    try:
        handler = _LogFile(path, maxBytes=LOG_FILE_BYTES, backupCount=LOG_FILES - 1, encoding="utf-8")
    except OSError as error:
        raise ConfigError(f"logFile can't be opened ({type(error).__name__}): {path}") from None
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(handler)
    return handler


def _run(config, once, wait):
    def now():
        return datetime.now(timezone.utc)

    try:
        agent = Agent(
            client=ApiClient(config.server_url, config.api_key, config.ca_file),
            identity=read_identity(),
            collect_health=HealthCollector(now, wait).collect,
            get_ip_address=lambda: local_ip_address(config.server_url),
            now=now,
            wait=wait,
            jitter=random.random,
            interval_seconds=config.interval_seconds,
        )
        log.info("Agent %s started, server %s.", AGENT_VERSION, config.server_url)
        if once:
            agent.run_once()
        else:
            agent.run_forever()
    except (AgentStopped, IdentityError, ServerNotTrusted) as error:
        log.error("Agent stopped: %s", error)
        return EXIT_STOPPED
    except Exception:
        log.exception("Agent stopped by an unexpected error.")
        return EXIT_STOPPED
    return EXIT_OK


def _run_interruptibly(work):
    """Run work in a daemon thread and return its result.

    On Windows, Ctrl+C can't interrupt a socket call, so a slow server would delay the exit until
    the timeout. It does interrupt time.sleep, so the main thread sleeps while the worker works.
    """
    result = []
    worker = threading.Thread(target=lambda: result.append(work()), daemon=True)
    worker.start()
    while worker.is_alive():
        time.sleep(0.1)
    return result[0]


if __name__ == "__main__":
    sys.exit(main())
