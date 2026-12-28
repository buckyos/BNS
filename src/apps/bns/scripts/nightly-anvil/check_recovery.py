#!/usr/bin/env python3
"""Exercise crash recovery on a disposable chain using the deployed binary."""

import argparse
import gzip
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("checkpoint_runner", HERE / "run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def wait_for(check, timeout=15):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, ValueError) as error:
            last = error
        time.sleep(0.05)
    raise AssertionError(f"Timed out: {last}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix="anvil-atomic-recovery-"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    state = root / "state.json"
    node_args = ["--host", "127.0.0.1", "--port", str(port), "--accounts", "0",
                 "--chain-id", "31339", "--hardfork", "prague", "--quiet"]
    log = (root / "test.log").open("ab")
    process = None
    checks = {}

    def rpc(method, params=[]):
        return runner.rpc(url, method, params)

    def ready():
        assert process.poll() is None, (root, process.returncode)
        return rpc("eth_chainId") == "0x7a6b"

    def launch():
        return subprocess.Popen(
            [sys.executable, str(HERE / "run.py"), "--binary", args.binary,
             "--state", str(state), "--rpc", url, "--interval", "0.5", "--", *node_args],
            stdout=log, stderr=log, start_new_session=True,
        )

    def saved_height():
        return runner.validate_state(state)

    def check_chain(receipt, code, storage, balance, logs):
        address = receipt["contractAddress"]
        assert rpc("eth_getCode", [address, "latest"]) == code
        assert rpc("eth_getStorageAt", [address, "0x0", "latest"]) == storage
        assert int(rpc("eth_call", [{"to": address, "data": "0x"}, "latest"]), 16) == 42
        assert rpc("eth_getBalance", [sender, "latest"]) == balance
        assert rpc("eth_getTransactionReceipt", [receipt["transactionHash"]]) == receipt
        assert rpc("eth_getBlockByNumber", [receipt["blockNumber"], False])["hash"] == receipt["blockHash"]
        assert rpc("eth_getLogs", [{"address": address, "fromBlock": "0x0", "toBlock": "latest"}]) == logs

    try:
        process = subprocess.Popen([args.binary, *node_args], stdout=log, stderr=log,
                                   start_new_session=True)
        wait_for(ready)
        sender = "0x0000000000000000000000000000000000001234"
        rpc("anvil_setBalance", [sender, "0x3635c9adc5dea00000"])
        rpc("anvil_impersonateAccount", [sender])
        tx = rpc("eth_sendTransaction", [{"from": sender, "gas": "0x2dc6c0",
                 "data": "0x602a60005560006000a0600b6016600039600b6000f360005460005260206000f3"}])
        receipt = wait_for(lambda: rpc("eth_getTransactionReceipt", [tx]))
        assert receipt["status"] == "0x1"
        address = receipt["contractAddress"]
        code = rpc("eth_getCode", [address, "latest"])
        storage = rpc("eth_getStorageAt", [address, "0x0", "latest"])
        balance = rpc("eth_getBalance", [sender, "latest"])
        logs = rpc("eth_getLogs", [{"address": address, "fromBlock": "0x0", "toBlock": "latest"}])
        assert len(logs) == 1 and int(storage, 16) == 42
        runner.checkpoint(url, state)
        process.send_signal(signal.SIGINT)
        process.wait(timeout=10)

        process = launch()
        wait_for(ready)
        check_chain(receipt, code, storage, balance, logs)
        rpc("evm_mine", [])
        height = int(rpc("eth_blockNumber"), 16)
        wait_for(lambda: saved_height() == height)
        checks["periodic_checkpoint"] = True

        # Kill both supervisor and node, as in a host/process-group crash.
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
        process = launch()
        wait_for(ready)
        assert int(rpc("eth_blockNumber"), 16) == height
        check_chain(receipt, code, storage, balance, logs)
        checks["whole_service_sigkill_recovery"] = True

        # A child failure must make the supervisor fail for systemd to restart.
        children = Path(f"/proc/{process.pid}/task/{process.pid}/children")
        child_pid = int(children.read_text().split()[0])
        os.kill(child_pid, signal.SIGKILL)
        assert process.wait(timeout=10) != 0
        process = launch()
        wait_for(ready)
        check_chain(receipt, code, storage, balance, logs)
        checks["child_failure_propagates_and_recovers"] = True

        # Check final state even before the periodic deadline is reached.
        rpc("evm_mine", [])
        final_height = int(rpc("eth_blockNumber"), 16)
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 0
        assert saved_height() == final_height
        process = launch()
        wait_for(ready)
        assert int(rpc("eth_blockNumber"), 16) == final_height
        check_chain(receipt, code, storage, balance, logs)
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 0
        checks["graceful_final_checkpoint_recovery"] = True

        # Force a checkpoint writer to pause while its temporary file is
        # incomplete, then SIGKILL it. The committed state must be untouched.
        old = state.read_bytes()
        marker = root / "writer-paused"
        snippet = '''
import gzip, importlib.util, io, json, pathlib, sys, time
module_path, state_path, marker_path = sys.argv[1:]
spec = importlib.util.spec_from_file_location("runner", module_path)
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
state = pathlib.Path(state_path)
payload = gzip.compress(state.read_bytes())
module.rpc = lambda *args: "0x" + payload.hex()
real = gzip.GzipFile
class InterruptedReader:
    def __init__(self, **kwargs): self.stream = real(**kwargs); self.first = True
    def __enter__(self): return self
    def __exit__(self, *args): self.stream.close()
    def read(self, count):
        if self.first:
            self.first = False
            return self.stream.read(32)
        pathlib.Path(marker_path).touch()
        time.sleep(60)
module.gzip.GzipFile = InterruptedReader
module.checkpoint("unused", state)
'''
        process = subprocess.Popen([sys.executable, "-c", snippet, str(HERE / "run.py"),
                                    str(state), str(marker)], stdout=log, stderr=log,
                                   start_new_session=True)
        wait_for(marker.exists)
        process.kill()
        process.wait(timeout=10)
        assert state.read_bytes() == old
        process = launch()
        wait_for(ready)
        check_chain(receipt, code, storage, balance, logs)
        checks["sigkill_during_checkpoint_keeps_previous_state"] = True
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 0
        print(json.dumps({"checks": checks, "test_directory": str(root)}))
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
        log.close()


if __name__ == "__main__":
    main()
