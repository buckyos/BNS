# BNS

BuckyOS Name Service includes the [EVM contracts](src/apps/bns/README.md),
the Rust client, indexer and HTTP server, and the [WebUI](src/apps/bns-webui/README.md).
See the [BNS API](doc/BNS/BNS-API.md) and [release notes](doc/BNS/BNS-release-notes.md).
The initial source snapshot comes from buckyos/cyfs-gateway at
`076e0cb907285405b1d2b098ea26f536f21d24d1`. Older design notes refer to that layout.

## Local checks

Use stable Rust, Node.js 22.13+ and pnpm 10. Run from the repository root.

```sh
(cd src && cargo test --workspace --locked -- --test-threads=1)
(cd src/apps/bns && npm ci && npm run compile && npm run abi:check && npm test)
(cd src/apps/bns-webui && pnpm install --frozen-lockfile && pnpm test && pnpm run build)
python3 -m unittest discover -s src/apps/bns/scripts/nightly-anvil
```

For local EVM integration, install Anvil and run the contract checks first.
Then run `cargo test --locked -p bns-client --test e2e_anvil -- --ignored --test-threads=1`
from `src/`. The SN seed and Relay integration tests live in cyfs-gateway under
`tests/bns/`. Use sibling checkouts or set `BNS_ROOT` to this repository.

## Delivery

Keep the project version in `src/bucky_project.yaml` and `src/Cargo.toml` in sync.
The manual backend workflow builds only `bns_dv-{version}-linux-amd64`.
The WebUI workflow emits `bns-webui-{version}`. Gateway handles TLS, reverse proxying
and static files and is built and deployed independently. The backend listens on
the configured HTTP endpoint and runs with `bns_dv serve --cluster` in SN CD.

Use the Hardhat configuration variables documented in the contracts README.
Do not stage local signer overrides, deployment records, OpenZeppelin manifests
or chain state. Keep separate backups of keys and upgrade metadata.
