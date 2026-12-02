import json
import unittest
from pathlib import Path

from kite_watch.terms import decode, price


class FastAPIChallenges(unittest.TestCase):
    def test_decodes_kite_sdk_quotes(self):
        fixtures = Path(__file__).with_name("fixtures") / "fastapi_challenges.json"
        headers = json.loads(fixtures.read_text(encoding="utf-8"))
        cases = [
            ("eip155:2366", "0x7ab6f3ed87c42ef0adb67ed95090f8bf5240149e", "1000", "0.001 USDC.e"),
            ("eip155:2368", "0x38129cf4ce5e183eff248f42a7d345bb1b47621a", "1000000000000000", "0.001 pieUSD"),
        ]
        for network, asset, amount, display in cases:
            with self.subTest(network=network):
                terms = decode(headers[network])
                self.assertEqual(terms, {
                    "network": network, "asset": asset, "amount": amount,
                    "payTo": "0x1111111111111111111111111111111111111111",
                })
                self.assertEqual(price(terms), display)
