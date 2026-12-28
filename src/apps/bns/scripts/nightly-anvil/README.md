# nightly-anvil persistence

The testnet needs restart recovery from a recent complete checkpoint. It does
not need an archive of historical account states. `run.py` supervises the installed
Anvil 1.7.1 binary and commits a checkpoint every 30 seconds. It uses Python's
standard library and does not change the Anvil binary.

Anvil starts with `--load-state`, without its in-place `--state`/`--dump-state`
writer. The supervisor calls `anvil_dumpState(false)`, retaining latest account
state, blocks, transactions, receipts and logs. It streams gzip decompression to a
temporary JSON file on the same filesystem, validates the file, fsyncs it, atomically
replaces `state.json`, then fsyncs the directory. Historical account-state
snapshots are excluded. RPC responses are limited to 32 MiB and uncompressed
checkpoints to 128 MiB; exceeding either limit logs a checkpoint failure and leaves
the committed checkpoint intact. Reassess these bounds if normal chain data grows.

The supervisor requires an existing valid checkpoint and fails instead of starting
an empty chain. It supports instant mining only. On graceful shutdown it disables
automining, commits a final checkpoint, then stops Anvil. `KillMode=mixed` lets the
supervisor finish this sequence before systemd forcibly terminates remaining
processes at the stop timeout. If Anvil exits unexpectedly, the supervisor exits
with an error and systemd restarts it from the latest checkpoint. Startup failures
are rate limited to avoid a tight restart loop on corrupt input.

SIGKILL or power loss can lose changes since the last completed checkpoint
(30 seconds plus checkpoint time under healthy operation). This is not a
transaction journal or a zero-data-loss guarantee. Pending transactions are not
durable. A partial temporary checkpoint is never selected on startup.

## Deployment

Install `run.py` as `/opt/bns-anvil/run.py`, owned by root and readable by the
`bns-anvil` service account. Install `bns-anvil.service` in
`/etc/systemd/system/`. Before switching, disable the full-backup timer and stop
its service, pause automining, capture a validated `anvil_dumpState(false)` into
a separate file, and record chain identity/head, proxy code, balances, receipts
and logs. Gracefully stop the old service, retain its configuration and final
state for rollback, then atomically promote the new snapshot and start the new
unit. Resume instant mining on rollback if the old process is still running.

Do not simply remove `--preserve-historical-states` and reload the old file:
Anvil loads historical states already embedded in that file.

Full backups are disabled. The three newest existing files under
`/var/lib/bns-anvil/backups/state-*.json.gz` are retained for optional manual
rollback. Keep `bns-anvil-backup.timer` disabled; do not reenable its old full-history
Python exporter. A manual test rollback must also account for indexer state.

## Checks

```bash
python3 -m unittest discover -s src/apps/bns/scripts/nightly-anvil -p 'test_*.py' -v
python3 src/apps/bns/scripts/nightly-anvil/check_recovery.py /path/to/anvil
ssh bucky@nightly-anvil.local 'systemctl status bns-anvil --no-pager'
ssh bucky@nightly-anvil.local 'sudo journalctl -u bns-anvil -n 20 --no-pager'
```

Before deployment, use the installed binary on an isolated temporary chain to
verify periodic commits, graceful shutdown, child/process-group SIGKILL recovery,
interrupted checkpoint writes, and retained block hashes, contract storage,
receipts and logs. On the live testnet verify the before/after records and the
existing `bns_dv` service, then observe at least two real 30-second commits.

Anvil serializes transactions in an order that can change after loading, and a
restart can add an unused empty genesis-block record. Compare transaction records
without relying on array order, require every original block to remain present,
and verify canonical block hashes through RPC. Account state must remain identical
when no new transactions have been mined.
