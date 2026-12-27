"""Command line entry point: python -m collector"""

import logging
import os
import ssl
import sys
import threading
from datetime import datetime, timezone

from collector.app import create_app
from collector.config import ConfigError, load_config
from collector.relay import Relay
from collector.server import CollectorServer, tls_context
from collector.store import Store, StoreError

log = logging.getLogger("collector")

EXIT_OK = 0
EXIT_STOPPED = 1
EXIT_CONFIG = 2
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60


def main(environ=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config(os.environ if environ is None else environ)
        context = tls_context(config.cert_file, config.key_file)
    except ConfigError as error:
        log.error("Invalid configuration: %s", error)
        return EXIT_CONFIG
    except (OSError, ssl.SSLError):
        log.error("Invalid configuration: the certificate and its key can't be loaded.")
        return EXIT_CONFIG

    if config.agent_key_digest is None:
        log.error(
            "EAM_COLLECTOR_AGENT_KEY_SHA256 is unset or not 64 hex characters: every request will "
            "get 401, and agents that get it stop."
        )
    try:
        store = Store(config.db_file, utc_now)
    except StoreError as error:
        log.error("Collector stopped: %s", error)
        return EXIT_STOPPED
    try:
        try:
            server = build_server(config, store, context)
        except (OSError, SystemExit):  # Werkzeug exits when it can't bind
            log.error("Collector stopped: can't listen on %s port %d.", config.host, config.port)
            return EXIT_STOPPED
        stop = threading.Event()
        threading.Thread(
            target=run_cleanup, args=(store, config.retention_days, stop.wait), daemon=True
        ).start()
        log.info("Listening on https://%s:%d, relaying to %s.", config.host, server.port, config.java_url)
        server.serve_forever()  # returns on Ctrl+C
        stop.set()
        log.info("Stopped by Ctrl+C.")
        return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_OK
    finally:
        store.close()


def utc_now():
    return datetime.now(timezone.utc)


def build_server(config, store, context, now=utc_now):
    relay = Relay(config.java_url, config.java_api_key)
    app = create_app(config.agent_key_digest, store, relay, now)
    return CollectorServer(config.host, config.port, app, context)


def run_cleanup(store, retention_days, wait):
    """Delete old telemetry now and once a day, until wait returns True."""
    while True:
        try:
            log.info("Deleted %d old telemetry samples.", store.delete_old_telemetry(retention_days))
        except Exception as error:
            log.error("Deleting old telemetry failed: %s: %s", type(error).__name__, error)
        if wait(CLEANUP_INTERVAL_SECONDS):
            return


if __name__ == "__main__":
    sys.exit(main())
