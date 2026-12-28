# BNS engineering

Keep Solidity, bns-evm ABI and WebUI bindings consistent. Run the local checks
in README.md for affected components. GitHub dependencies use explicit branch
main. Regenerate lockfiles with the corresponding package manager.

Treat the working copy of hardhat.config.ts as sensitive. Never print local keys,
stage local overrides, or copy the working configuration into an artifact.
Use committed files for packaging. Live writes, upgrades and deployments need
explicit authorization.
