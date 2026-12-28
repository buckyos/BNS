import hre from "hardhat";

async function main() {
    let connection = await hre.network.create();

    const { ethers } = connection;

    const signers = await ethers.getSigners();
    for (const signer of signers) {
        let address = await signer.getAddress();

        console.log('signer address:', address);

        let balance = await ethers.provider.getBalance(address);
        console.log('signer balance:', ethers.formatEther(balance));
    }
}

await main()