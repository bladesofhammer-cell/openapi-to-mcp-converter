"""Offline tests for AI-agent discovery endpoints and x402 payment gating."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import app

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "petstore_openapi.json"


class TestDiscoveryAndX402(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.petstore = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_discovery_endpoints_public(self) -> None:
        with patch.dict(os.environ, {"X402_ENABLED": "true", "X402_TEST_TOKEN": "secret-tok"}):
            llms = self.client.get("/llms.txt")
            self.assertEqual(llms.status_code, 200)
            self.assertIn("/v1/convert", llms.text)

            robots = self.client.get("/robots.txt")
            self.assertEqual(robots.status_code, 200)
            self.assertIn("Allow: /", robots.text)

            card = self.client.get("/.well-known/agent.json")
            self.assertEqual(card.status_code, 200)
            data = card.json()
            self.assertEqual(data["authentication"]["schemes"], ["x402"])
            self.assertEqual(len(data["skills"]), 3)

            v1_card = self.client.get("/.well-known/agent-card.json")
            self.assertEqual(v1_card.status_code, 200)
            v1_data = v1_card.json()
            self.assertEqual(v1_data["supportedInterfaces"][0]["protocolVersion"], "1.0")
            self.assertEqual(len(v1_data["skills"]), 3)
            self.assertIn("x402", v1_data["securitySchemes"])

            # Protected route must return 402 without token
            blocked = self.client.post("/v1/convert", json={"spec": self.petstore})
            self.assertEqual(blocked.status_code, 402)
            self.assertEqual(blocked.json()["x402Version"], 1)

            # Protected route succeeds with valid X-PAYMENT token
            allowed = self.client.post(
                "/v1/convert",
                json={"spec": self.petstore},
                headers={"X-PAYMENT": "secret-tok"},
            )
            self.assertEqual(allowed.status_code, 200)

    def test_agent_card_v1_security_schemes_disabled(self) -> None:
        with patch.dict(os.environ, {"X402_ENABLED": "false"}):
            v1_card = self.client.get("/.well-known/agent-card.json")
            self.assertEqual(v1_card.status_code, 200)
            v1_data = v1_card.json()
            self.assertEqual(v1_data["securitySchemes"], {})
            self.assertEqual(v1_data["supportedInterfaces"][0]["protocolVersion"], "1.0")
            self.assertEqual(len(v1_data["skills"]), 3)


if __name__ == "__main__":
    unittest.main()
