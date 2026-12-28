import hre from "hardhat";

async function main(): Promise<void> {
    const connection = await hre.network.create();
    const {ethers} = connection;

    console.log('address: ', await (await ethers.getSigners())[0].getAddress());
}

await main()