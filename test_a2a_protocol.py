import json, unittest
from pathlib import Path
from fastapi.testclient import TestClient
from api import app


class TestA2AProtocol(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.spec = json.loads((Path(__file__).parent / "fixtures" / "petstore_openapi.json").read_text(encoding="utf-8"))

    def test_get_task_returns_32001(self):
        r = self.client.get("/tasks/does-not-exist")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"]["code"], -32001)

    def test_message_send_convert(self):
        r = self.client.post("/message:send", json={"message": {"role": "ROLE_USER", "parts": [{"data": {"skill": "convert-openapi-to-mcp", "spec": self.spec}}]}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["message"]["role"], "ROLE_AGENT")
        self.assertTrue(len(r.json()["message"]["parts"][1]["data"]["tools"]) > 0)


if __name__ == "__main__":
    unittest.main()
