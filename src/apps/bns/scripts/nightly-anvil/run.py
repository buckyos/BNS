#!/usr/bin/env python3
"""Run Anvil with bounded, atomic checkpoints instead of in-place state dumps."""

import argparse
import gzip
import io
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request


LOG = logging.getLogger("anvil-checkpoint")
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_STATE_BYTES = 128 * 1024 * 1024


def rpc(url, method, params):
    request = urllib.request.Request(
        url,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("RPC response exceeds checkpoint size limit")
    result = json.loads(body)
    if "error" in result:
        raise ValueError(f"{method}: {result['error']}")
    if result.get("id") != 1 or "result" not in result:
        raise ValueError("Invalid RPC response")
    return result["result"]


def validate_state(path):
    if path.stat().st_size > MAX_STATE_BYTES:
        raise ValueError("State exceeds checkpoint size limit")
    with path.open("rb") as stream:
        state = json.load(stream)
    if not isinstance(state, dict):
        raise ValueError("State must be an object")
    for key, expected in (("block", dict), ("accounts", dict), ("blocks", list),
                          ("transactions", list)):
        if not isinstance(state.get(key), expected):
            raise ValueError(f"Missing or invalid state field: {key}")
    height = state.get("best_block_number")
    if type(height) is not int or height < 0:
        raise ValueError("Missing or invalid checkpoint height")
    if state.get("historical_states"):
        raise ValueError("Historical state snapshots must not be included")
    if not state["blocks"]:
        raise ValueError("Refusing a checkpoint without blocks")
    return height


def checkpoint(url, target):
    # False retains current accounts, blocks, transactions and receipts, without
    # the historical account-state snapshots responsible for the old OOMs.
    result = rpc(url, "anvil_dumpState", [False])
    if not isinstance(result, str) or not result.startswith("0x"):
        raise ValueError("Invalid state encoding")
    payload = bytes.fromhex(result[2:])
    if not payload.startswith(b"\x1f\x8b"):
        raise ValueError("Expected a gzip state dump from Anvil 1.7.1")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=f".{target.name}.tmp-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o640)
            size = 0
            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as decoded:
                while chunk := decoded.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_STATE_BYTES:
                        raise ValueError("Uncompressed state exceeds checkpoint size limit")
                    stream.write(chunk)
            stream.flush()
            height = validate_state(temporary)
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        LOG.info("Checkpoint committed: block=%s bytes=%s", height, size)
        return height
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(args):
    state = args.state.resolve()
    validate_state(state)  # Never silently start a new empty chain after corruption.
    forbidden = ("--state", "--load-state", "--dump-state", "--state-interval",
                 "--preserve-historical-states", "--block-time", "--mixed-mining",
                 "--no-mining", "-b", "-s", "--blockTime", "--no-mine")
    extra = args.anvil_args
    if extra[:1] == ["--"]:
        extra = extra[1:]
    if any(option.split("=", 1)[0] in forbidden for option in extra):
        raise ValueError("Wrapper controls persistence and requires instant mining")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    child = subprocess.Popen([args.binary, "--load-state", str(state), *extra])
    try:
        ready_deadline = time.monotonic() + 60
        while not stop.is_set() and child.poll() is None:
            try:
                rpc(args.rpc, "eth_chainId", [])
                break
            except Exception:
                if time.monotonic() >= ready_deadline:
                    raise RuntimeError("Anvil startup RPC timed out")
                stop.wait(0.2)
        if child.poll() is not None:
            raise RuntimeError(f"Anvil exited during startup: {child.returncode}")
        LOG.info("Anvil ready: child=%s checkpoint_interval=%ss", child.pid, args.interval)
        deadline = time.monotonic() + args.interval
        while not stop.is_set() and child.poll() is None:
            if time.monotonic() >= deadline:
                try:
                    checkpoint(args.rpc, state)
                except Exception:
                    LOG.exception("Checkpoint failed; no partial state is promoted")
                deadline = time.monotonic() + args.interval
            stop.wait(min(0.2, max(0, deadline - time.monotonic())))
        if not stop.is_set():
            raise RuntimeError(f"Anvil exited unexpectedly: {child.returncode}")
        if child.poll() is None:
            # Stop instant mining before the final checkpoint so a confirmed
            # transaction cannot slip between the dump and process shutdown.
            rpc(args.rpc, "anvil_setAutomine", [False])
            checkpoint(args.rpc, state)
    finally:
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--rpc", required=True)
    parser.add_argument("--interval", type=float, default=30)
    parser.add_argument("anvil_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(args)


if __name__ == "__main__":
    main()
