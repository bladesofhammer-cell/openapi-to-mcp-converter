"""Offline API tests for FastAPI endpoints in api.py."""

import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from api import app

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "petstore_openapi.json"


class TestAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.petstore = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_health_endpoints(self) -> None:
        for path in ("/health", "/v1/health"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["status"], "ok")

    def test_convert_endpoint(self) -> None:
        resp = self.client.post(
            "/v1/convert",
            json={"spec": self.petstore, "options": {"compact": True, "tags": ["pets"]}},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["stats"]["tools_returned"], 3)
        self.assertGreater(data["stats"]["token_savings_pct"], 0)

    def test_convert_rejects_bad_spec(self) -> None:
        resp = self.client.post("/v1/convert", json={"spec": {"hello": "world"}})
        self.assertEqual(resp.status_code, 400)

    def test_validate_and_analyze_and_metrics(self) -> None:
        conv = self.client.post("/v1/convert", json={"spec": self.petstore}).json()
        val_resp = self.client.post("/v1/validate", json={"tools": conv["tools"]})
        self.assertEqual(val_resp.status_code, 200)
        self.assertTrue(val_resp.json()["valid"])

        ana_resp = self.client.post("/v1/analyze", json={"spec": self.petstore})
        self.assertEqual(ana_resp.status_code, 200)
        self.assertEqual(ana_resp.json()["operation_count"], 4)

        metrics = self.client.get("/v1/metrics").json()
        self.assertGreaterEqual(metrics["conversions"], 1)
        self.assertGreaterEqual(metrics["validations"], 1)
        self.assertGreaterEqual(metrics["analyses"], 1)


if __name__ == "__main__":
    unittest.main()
