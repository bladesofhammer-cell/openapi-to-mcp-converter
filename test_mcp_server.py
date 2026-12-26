"""Offline unit tests for the stdio JSON-RPC MCP server wrapper."""

import json
import unittest
from pathlib import Path

from mcp_server import handle_message

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "petstore_openapi.json"


class TestMCPServer(unittest.TestCase):
    def test_initialize_list_and_call(self) -> None:
        petstore = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

        init = handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init)
        self.assertEqual(init["result"]["serverInfo"]["name"], "openapi-to-mcp-converter")

        self.assertIsNone(handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        listed = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in listed["result"]["tools"]]
        self.assertEqual(names, ["convert_openapi_to_mcp", "validate_mcp_tools", "analyze_openapi_spec"])

        call = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "convert_openapi_to_mcp",
                    "arguments": {"spec": petstore, "options": {"compact": True}},
                },
            }
        )
        self.assertFalse(call["result"]["isError"])
        payload = json.loads(call["result"]["content"][0]["text"])
        self.assertEqual(payload["stats"]["tools_returned"], 4)


if __name__ == "__main__":
    unittest.main()
