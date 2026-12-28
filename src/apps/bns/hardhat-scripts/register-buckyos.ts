import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { getAddress, toUtf8Bytes, sha256, ZeroAddress, ZeroHash } from "ethers";
import hre from "hardhat";

const scriptDirectory = path.dirname(fileURLToPath(import.meta.url));

function deploymentSlug(networkName: string): string {
  return networkName
    .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
    .replace(/[^a-zA-Z0-9._-]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^[._-]+|[._-]+$/g, "")
    .toLowerCase();
}

function parseContractAddress(): string | undefined {
  const addressFlagIndex = process.argv.findIndex((arg) => arg === "--address");
  if (addressFlagIndex >= 0 && process.argv.length > addressFlagIndex + 1) {
    return process.argv[addressFlagIndex + 1];
  }
  return process.env.BNS_CONTRACT_ADDRESS || process.env.CONTRACT_ADDRESS;
}

async function resolveContractAddress(networkName: string): Promise<string> {
  const explicitAddress = parseContractAddress();
  if (explicitAddress) {
    return getAddress(explicitAddress);
  }

  const slug = deploymentSlug(networkName);
  const deploymentPath = path.join(scriptDirectory, "..", "deployments", `${slug}.json`);
  const deploymentJson = await readFile(deploymentPath, "utf8").catch(() => {
    throw new Error(
      `Unable to determine the deployed BNS contract address for network '${networkName}'. ` +
        `Provide it with --address <address> or BNS_CONTRACT_ADDRESS=...`,
    );
  });

  const deployment = JSON.parse(deploymentJson) as { proxyAddress?: string };
  if (!deployment.proxyAddress) {
    throw new Error(`Deployment record ${deploymentPath} does not contain proxyAddress`);
  }
  return getAddress(deployment.proxyAddress);
}

async function main(): Promise<void> {
  const connection = await hre.network.create();
  const { ethers } = connection;

  const [signer] = await ethers.getSigners();
  if (signer === undefined) {
    throw new Error("No signer is available for Hardhat network");
  }

  const deployer = getAddress(await signer.getAddress());
  const contractAddress = await resolveContractAddress(connection.networkName);

  console.log(`Using signer: ${deployer}`);
  console.log(`BNS proxy address: ${contractAddress}`);

  const bns = await ethers.getContractAt("IBns", contractAddress, signer);
  const name = "buckyos";
  const currentState = await bns.queryNameState(name);
  const status = Number(currentState.status);
  if (status === 1) {
    throw new Error(`BNS name '${name}' is already active on contract ${contractAddress}`);
  }

  const unsetPrincipal = { kind: 0, value: "0x" };
  const registerOptions = {
    duration: 365n * 24n * 60n * 60n,
    gracePeriod: 30n * 24n * 60n * 60n,
    renewable: true,
    transferable: true,
    initialSemanticOwner: unsetPrincipal,
    allowDelegatedSubnames: false,
    initialPaymentTarget: ZeroAddress,
    initialPaymentPolicyHash: ZeroHash,
    initialNamespacePolicyHash: ZeroHash,
  };
  const authority = {
    role: 0,
    actor: unsetPrincipal,
    kid: ZeroHash,
  };
  const guard = { expectedNameSeq: 0, expectedParentNameSeq: 0 };

  const tx = await bns.registerName(
    name,
    deployer,
    registerOptions,
    [],
    unsetPrincipal,
    [],
    ZeroHash,
    [],
    authority,
    guard,
  );

  console.log(`registerName transaction submitted: ${tx.hash}`);
  const receipt = await tx.wait();
  if (receipt === null || receipt.status !== 1) {
    throw new Error(`registerName transaction reverted: ${tx.hash}`);
  }

  console.log(`BNS name '${name}' registered successfully on ${contractAddress}`);
}

await main();
