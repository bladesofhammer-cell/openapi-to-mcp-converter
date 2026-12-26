"""Offline unit tests for converter.py."""

import json
import unittest
from pathlib import Path

from converter import analyze_openapi_spec, convert_openapi_to_mcp, validate_mcp_tools

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "petstore_openapi.json"


class TestConverter(unittest.TestCase):
    def setUp(self) -> None:
        self.petstore = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_converts_petstore_with_refs_allof_and_nullable(self) -> None:
        result = convert_openapi_to_mcp(self.petstore)
        self.assertEqual(result["spec_version"], "3.0.3")
        self.assertEqual(result["base_url"], "https://api.petstore.example/v1")
        self.assertEqual(len(result["auth_schemes"]), 2)
        self.assertEqual(result["stats"]["tools_returned"], 4)

        by_name = {t["name"]: t for t in result["tools"]}
        self.assertIn("createPet", by_name)
        create_pet = by_name["createPet"]
        props = create_pet["inputSchema"]["properties"]
        # allOf merged BaseEntity.id + Pet.name
        self.assertIn("id", props)
        self.assertIn("name", props)
        self.assertEqual(props["tag"]["type"], ["string", "null"])
        self.assertIn("id", create_pet["inputSchema"]["required"])
        self.assertIn("name", create_pet["inputSchema"]["required"])
        self.assertEqual(create_pet["x-mcp-binding"]["parameters"]["name"], {"in": "body", "name": "name"})

        # Path-level parameter merged into operation
        get_pet = by_name["getPetById"]
        self.assertIn("petId", get_pet["inputSchema"]["properties"])
        self.assertIn("petId", get_pet["inputSchema"]["required"])
        self.assertEqual(get_pet["x-mcp-binding"]["parameters"]["petId"], {"in": "path", "name": "petId"})

        # Generated tools must pass strict validation
        val = validate_mcp_tools(result["tools"])
        self.assertTrue(val["valid"], msg=str(val["errors"]))
        self.assertEqual(val["score"], 100)

    def test_compact_mode_reduces_tokens(self) -> None:
        result = convert_openapi_to_mcp(
            self.petstore,
            options={"compact": True, "max_description_chars": 40, "include_bindings": False},
        )
        self.assertGreater(result["stats"]["estimated_tokens_before"], result["stats"]["estimated_tokens_after"])
        self.assertGreater(result["stats"]["token_savings_pct"], 0)
        for tool in result["tools"]:
            self.assertNotIn("x-mcp-binding", tool)
            self.assertLessEqual(len(tool["description"]), 40)

    def test_filters_and_token_budget_cap(self) -> None:
        only_admin = convert_openapi_to_mcp(self.petstore, options={"tags": ["admin"]})
        self.assertEqual(only_admin["stats"]["tools_returned"], 2)

        only_get = convert_openapi_to_mcp(self.petstore, options={"methods": ["get"]})
        self.assertEqual(only_get["stats"]["tools_returned"], 2)

        capped_tools = convert_openapi_to_mcp(self.petstore, options={"max_tools": 1})
        self.assertEqual(capped_tools["stats"]["tools_returned"], 1)
        self.assertEqual(capped_tools["stats"]["tools_pruned"], 3)

        capped_tokens = convert_openapi_to_mcp(self.petstore, options={"max_total_tokens": 220})
        self.assertLess(capped_tokens["stats"]["estimated_tokens_after"], 221)
        self.assertGreater(capped_tokens["stats"]["tools_pruned"], 0)

    def test_yaml_and_swagger_2_support(self) -> None:
        yaml_spec = """
swagger: "2.0"
info:
  title: Legacy Math API
  version: "1.0"
host: math.example.com
basePath: /api
schemes: [https]
paths:
  /add:
    get:
      summary: Add two numbers
      parameters:
        - name: a
          in: query
          required: true
          type: integer
        - name: b
          in: query
          required: true
          type: integer
      responses:
        "200":
          description: Sum
"""
        result = convert_openapi_to_mcp(yaml_spec, fmt="yaml")
        self.assertEqual(result["spec_version"], "swagger-2.0")
        self.assertEqual(result["base_url"], "https://math.example.com/api")
        self.assertEqual(result["tools"][0]["inputSchema"]["required"], ["a", "b"])

    def test_circular_ref_and_external_ref_handled_safely(self) -> None:
        spec = {
            "openapi": "3.0.0",
            "info": {"title": "Cycle Test", "version": "1.0"},
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "string"},
                            "next": {"$ref": "#/components/schemas/Node"},
                        },
                    }
                }
            },
            "paths": {
                "/nodes": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Node"}
                                }
                            }
                        }
                    }
                },
                "/ext": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "https://evil.example/schema.json"}
                                }
                            }
                        }
                    }
                },
            },
        }
        result = convert_openapi_to_mcp(spec)
        self.assertTrue(any("Circular" in w or "circular" in w for w in result["warnings"]))
        self.assertTrue(any("external $ref" in w for w in result["warnings"]))
        self.assertTrue(validate_mcp_tools(result["tools"])["valid"])

    def test_duplicate_operation_ids_are_deduplicated(self) -> None:
        spec = {
            "openapi": "3.0.0",
            "info": {"title": "Dup Test", "version": "1.0"},
            "paths": {
                "/a": {"get": {"operationId": "sameOp"}},
                "/b": {"get": {"operationId": "sameOp"}},
            },
        }
        result = convert_openapi_to_mcp(spec)
        names = [t["name"] for t in result["tools"]]
        self.assertEqual(len(set(names)), 2)

    def test_validator_flags_broken_tools(self) -> None:
        broken = [
            {
                "name": "bad name!",
                "inputSchema": {
                    "type": "object",
                    "properties": {"a": {"type": "string"}},
                    "required": ["missing_key"],
                    "extra": {"$ref": "#/components/schemas/Ghost"},
                },
            }
        ]
        report = validate_mcp_tools(broken)
        self.assertFalse(report["valid"])
        self.assertGreaterEqual(report["stats"]["error_count"], 3)
        self.assertGreaterEqual(report["stats"]["warning_count"], 1)

    def test_analyze_reports_token_savings(self) -> None:
        report = analyze_openapi_spec(self.petstore)
        self.assertEqual(report["operation_count"], 4)
        self.assertTrue(report["mcp_valid"])
        self.assertGreater(report["estimated_tokens_full"], report["estimated_tokens_compact"])
        self.assertGreater(report["refs_in_paths"], 0)


if __name__ == "__main__":
    unittest.main()
