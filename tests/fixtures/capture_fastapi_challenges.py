"""Print the unpaid SDK challenge headers from the producer's local test client."""
import json

from kite_x402_fastapi.evaluation import MockNetwork, running
from kite_x402_fastapi.kite import KITE_MAINNET, KITE_TESTNET


def capture(chain):
    with running(network=MockNetwork(chain)) as (client, network):
        response = client.get("/v1/hello?name=Kite")
        if response.status_code != 402 or network.events:
            raise RuntimeError(f"Expected an unpaid challenge on {chain.network}")
        return response.headers["PAYMENT-REQUIRED"]


if __name__ == "__main__":
    print(json.dumps({chain.network: capture(chain) for chain in (KITE_MAINNET, KITE_TESTNET)}, indent=2))
