# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Serves ONE local model over HTTP. Child process of the gateway (``runtime.py``).

Runs with the MLX dependencies, not the gateway's: imports nothing from the platform.

``mlx_lm.server`` alone accepts any web page (CORS ``*``), has no authentication and loads
whatever repository the request names. Here: loopback, a secret handed over on stdin, one model.

  stdin   JSON line ``{"secret", "name", "model", "idle_s"}``; EOF = the gateway is gone, exit
  stdout  JSON line ``{"port": N}`` when listening
"""

import argparse
import hmac
import json
import os
import sys
import threading
import time

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")

config = json.loads(sys.stdin.readline())
protocol = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)  # nothing else may write into the protocol


def _exit_with_parent() -> None:
    while sys.stdin.read(1024):
        pass
    os._exit(0)


threading.Thread(target=_exit_with_parent, daemon=True).start()

from mlx_lm import server as mlx  # noqa: E402 — after the environment above

MODEL = config["name"]


class Activity:
    """Leaves when idle: that is what gives the memory back."""

    def __init__(self, idle_s: float) -> None:
        self.idle_s, self.active, self.last = idle_s, 0, time.monotonic()
        self.lock = threading.Lock()

    def __enter__(self) -> None:
        with self.lock:
            self.active += 1

    def __exit__(self, *exc: object) -> None:
        with self.lock:
            self.active -= 1
            self.last = time.monotonic()

    def watch(self) -> None:
        while True:
            time.sleep(min(5.0, self.idle_s / 4))
            with self.lock:
                if not self.active and time.monotonic() - self.last > self.idle_s:
                    os._exit(0)


activity = Activity(float(config["idle_s"]))


class Provider(mlx.ModelProvider):
    def load(self, model_path, adapter_path=None, draft_model_path=None):  # noqa: ANN001, ANN201
        if model_path != MODEL or adapter_path:
            raise ValueError("model not available")
        key = (config["model"], None, None)
        if self.model_key != key:
            self._load(*key)
        return self.model, self.tokenizer


class Handler(mlx.APIHandler):
    def _set_cors_headers(self) -> None:
        """No web page talks to this server."""

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        given = (self.headers.get("Authorization") or "").encode("latin-1", "replace")
        if hmac.compare_digest(given, f"Bearer {config['secret']}".encode()):
            return True
        self.send_error(401)
        return False

    def do_GET(self) -> None:
        if self.path != "/status":
            self.send_error(404)
            return
        body = json.dumps({"active": activity.active}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        with activity:
            super().do_POST()

    def log_message(self, *args: object) -> None:
        """Requests are already recorded by the gateway."""


class Server(mlx.ThreadingHTTPServer):
    daemon_threads = True

    def server_activate(self) -> None:
        super().server_activate()
        print(json.dumps({"port": self.server_address[1]}), file=protocol, flush=True)


def _server_defaults() -> argparse.Namespace:
    """The options of ``mlx_lm.server``: its parser only exists inside ``main()``."""

    class Parsed(Exception):
        pass

    options = [
        "--host", "127.0.0.1", "--port", "0", "--allowed-origins", "none", "--log-level", "WARNING",
        "--max-tokens", "8192", "--prompt-cache-size", "4",
    ]
    real, found = argparse.ArgumentParser.parse_args, []

    def capture(self, *_a, **_k):  # noqa: ANN001, ANN002, ANN003, ANN202
        found.append(real(self, options))
        raise Parsed

    argparse.ArgumentParser.parse_args = capture
    try:
        mlx.main()
    except Parsed:
        pass
    finally:
        argparse.ArgumentParser.parse_args = real
    return found[0]


args = _server_defaults()
threading.Thread(target=activity.watch, daemon=True).start()
mlx._run_http_server(
    "127.0.0.1",
    0,
    mlx.ResponseGenerator(Provider(args), mlx.LRUPromptCache(args.prompt_cache_size)),
    server_class=Server,
    handler_class=Handler,
)
