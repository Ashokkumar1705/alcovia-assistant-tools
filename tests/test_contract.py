"""The HTTP contract: request/response shapes, GET /tools, and bad input."""
import unittest

from helpers import ToolTestCase, call, http

EXPECTED_ARGS = {
    "list_students": {"name"},
    "get_roadmap": {"student_id"},
    "list_sessions": {"student_id", "status"},
    "get_progress": {"student_id", "from", "to"},
    "search_faqs": {"query"},
    "reschedule_session": {"session_id", "new_datetime"},
    "escalate_to_coach": {"student_id", "reason", "summary"},
    "log_feedback": {"student_id", "text"},
}


class ToolCatalogue(ToolTestCase):
    def test_get_tools_lists_all_eight_with_schemas(self):
        status, body = http("GET", "/tools")
        self.assertEqual(status, 200)
        tools = {t["name"]: t for t in body["tools"]}
        self.assertEqual(set(tools), set(EXPECTED_ARGS))
        for name, tool in tools.items():
            with self.subTest(tool=name):
                self.assertGreater(len(tool["description"]), 150)
                for code in ("forbidden", "not_found", "invalid_request", "needs_clarification"):
                    self.assertIn(code, tool["description"])
                schema = tool["input_schema"]
                self.assertEqual(schema["type"], "object")
                self.assertFalse(schema["additionalProperties"])
                self.assertEqual(set(schema["properties"]), EXPECTED_ARGS[name])
                for prop in schema["properties"].values():
                    self.assertTrue(prop.get("description"))

    def test_reset_endpoint(self):
        status, body = http("POST", "/reset", {})
        self.assertEqual((status, body["ok"]), (200, True))


class BadInput(ToolTestCase):
    def test_unknown_tool(self):
        status, body = http("POST", "/tools/delete_student", {"caller_id": "C01", "role": "coach", "args": {}})
        self.assertEqual(status, 200)
        self.assertError(body, "not_found")

    def test_malformed_bodies(self):
        self.assertError(http("POST", "/tools/list_students", raw=b"{not json")[1], "invalid_request")
        self.assertError(http("POST", "/tools/list_students", ["P001"])[1], "invalid_request")
        self.assertError(http("POST", "/tools/list_students", {"caller_id": "P001", "role": "parent", "args": "x"})[1],
                         "invalid_request")

    def test_args_may_be_omitted_or_null(self):
        self.assertOk(http("POST", "/tools/list_students", {"caller_id": "P001", "role": "parent"})[1])
        self.assertOk(http("POST", "/tools/list_students", {"caller_id": "P001", "role": "parent", "args": None})[1])

    def test_unknown_and_wrongly_typed_args(self):
        self.assertError(call("list_sessions", "ST001", "teen", include_internal_notes="yes"), "invalid_request")
        self.assertError(call("get_roadmap", "ST001", "teen", student_id=1), "invalid_request")
        self.assertError(call("list_students", "ST001", "teen", name="x" * 101), "invalid_request")

    def test_every_response_has_the_documented_shape(self):
        responses = [
            call("list_students", "P001", "parent"),
            call("get_roadmap", "P001", "parent", student_id="ST002"),
            call("list_sessions", "C01", "coach"),
            call("reschedule_session", "P001", "parent", session_id="S999", new_datetime="2027-01-06T17:00:00+05:30"),
        ]
        for response in responses:
            if response["ok"]:
                self.assertEqual(set(response), {"ok", "data"})
            else:
                self.assertEqual(set(response), {"ok", "error"})
                self.assertIn(response["error"]["code"], {"forbidden", "not_found", "invalid_request", "needs_clarification"})
                self.assertTrue(response["error"]["message"])


if __name__ == "__main__":
    unittest.main()
