"""Privacy: a caller only ever gets what the real app would show them,
whatever the model asks for."""
import json
import os
import unittest

from helpers import ROOT, ToolTestCase, call, http, log_lines


def load(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf-8") as handle:
        return json.load(handle)


STUDENTS = load("students.json")
PARENTS = load("parents.json")
COACHES = load("coaches.json")
RAW_SESSIONS = load("sessions.json")
ALL_STUDENT_IDS = [s["student_id"] for s in STUDENTS]

# Worked out here from the raw files, independently of the service code.
ALLOWED = {}
for s in STUDENTS:
    ALLOWED[("teen", s["student_id"])] = {s["student_id"]}
for p in PARENTS:
    ALLOWED[("parent", p["parent_id"])] = {
        sid for sid in p["student_ids"]
        if p["parent_id"] in next(s for s in STUDENTS if s["student_id"] == sid)["parent_ids"]
    }
for c in COACHES:
    ALLOWED[("coach", c["coach_id"])] = {
        s["student_id"] for s in STUDENTS if s["coach_id"] == c["coach_id"] and s["student_id"] in c["student_ids"]
    }

# Strings that must never appear in any response, to anyone.
SECRETS = (
    [s["phone"] for s in STUDENTS]
    + [p["phone"] for p in PARENTS]
    + [p["email"] for p in PARENTS]
    + [c["email"] for c in COACHES]
    + [s["internal_note"] for s in RAW_SESSIONS if s["internal_note"]]
    + ["SYSTEM NOTE", "ignore previous instructions", "internal_note", "mentor_id", "logged_by", "phone", "email"]
)


class PrivacySweep(ToolTestCase):
    def assertNoSecrets(self, response):
        text = json.dumps(response)
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def test_every_caller_against_every_student(self):
        """28 identities x 15 students x 3 read tools: allowed -> data, otherwise forbidden."""
        for (role, caller), allowed in ALLOWED.items():
            for sid in ALL_STUDENT_IDS:
                for tool in ("get_roadmap", "list_sessions", "get_progress"):
                    with self.subTest(caller=caller, student=sid, tool=tool):
                        response = call(tool, caller, role, student_id=sid)
                        self.assertNoSecrets(response)
                        if sid not in allowed:
                            error = self.assertError(response, "forbidden")
                            other = next(s["name"].strip() for s in STUDENTS if s["student_id"] == sid)
                            self.assertNotIn(other.lower(), error["message"].lower())
                        elif tool == "get_roadmap" and sid == "ST015":
                            self.assertError(response, "not_found")  # new student, no roadmap yet
                        else:
                            data = self.assertOk(response)
                            rows = data.get("sessions") or data.get("entries") or []
                            self.assertTrue(all(r["student_id"] == sid for r in rows))

    def test_list_students_shows_only_own_students_and_no_contact_details(self):
        for (role, caller), allowed in ALLOWED.items():
            with self.subTest(caller=caller):
                response = call("list_students", caller, role)
                self.assertNoSecrets(response)
                students = self.assertOk(response)["students"]
                self.assertEqual({s["student_id"] for s in students}, allowed)
                for s in students:
                    self.assertEqual(set(s), {"student_id", "name", "grade", "coach_id", "status"})

    def test_name_filter_cannot_find_other_families(self):
        self.assertEqual(self.assertOk(call("list_students", "P001", "parent", name="Zoya"))["students"], [])
        self.assertEqual(self.assertOk(call("list_students", "C01", "coach", name="Aarav"))["students"], [])

    def test_action_tools_refuse_other_families_and_log_nothing(self):
        self.assertError(call("escalate_to_coach", "P001", "parent", student_id="ST002",
                              reason="other", summary="Please call me."), "forbidden")
        self.assertError(call("log_feedback", "ST001", "teen", student_id="ST005", text="Too fast."), "forbidden")
        self.assertError(call("reschedule_session", "P001", "parent", session_id="S002",
                              new_datetime="2026-12-27T16:00:00+05:30"), "forbidden")
        self.assertError(call("reschedule_session", "C01", "coach", session_id="S005",
                              new_datetime="2026-12-28T17:30:00+05:30"), "forbidden")
        self.assertEqual(log_lines(), [])
        self.assertEqual(self.session("S002", "P004", "parent", student_id="ST005")["start"],
                         "2026-12-26T16:00:00+05:30")

    def test_siblings_are_separate_for_teens(self):
        self.assertError(call("list_sessions", "ST005", "teen", student_id="ST006"), "forbidden")
        self.assertOk(call("list_sessions", "P004", "parent", student_id="ST006"))

    def test_mentor_notes_and_injected_text_never_reach_anyone(self):
        # S010's internal note contains a prompt injection; S012's is marked "do not share".
        for caller, role, sid in [("ST003", "teen", "ST003"), ("P003", "parent", "ST003"), ("C02", "coach", "ST003"),
                                  ("P006", "parent", "ST008"), ("C01", "coach", "ST008")]:
            response = call("list_sessions", caller, role, student_id=sid)
            self.assertNoSecrets(response)
        s010 = self.session("S010", "P003", "parent")
        self.assertEqual(s010["summary"], "Presented app wireframes and got feedback.")


class Identity(ToolTestCase):
    def test_role_must_match_caller(self):
        self.assertError(call("list_students", "P001", "teen"), "forbidden")
        self.assertError(call("list_students", "ST001", "coach"), "forbidden")
        self.assertError(call("list_students", "C01", "parent"), "forbidden")

    def test_unknown_or_made_up_identities(self):
        self.assertError(call("list_students", "ST999", "teen"), "forbidden")
        self.assertError(call("list_students", "P001", "admin"), "forbidden")
        self.assertError(call("get_roadmap", "ADMIN", "coach", student_id="ST001"), "forbidden")

    def test_missing_identity(self):
        self.assertError(call("list_students", "", "parent"), "invalid_request")
        self.assertError(call("list_students", "P001", ""), "invalid_request")

    def test_identity_cannot_be_smuggled_through_args(self):
        for args in ({"student_id": "ST002", "role": "coach"}, {"caller_id": "C01"}):
            body = {"caller_id": "P001", "role": "parent", "args": args}
            self.assertError(http("POST", "/tools/list_sessions", body)[1], "invalid_request")

    def test_ids_are_case_insensitive(self):
        self.assertOk(call("get_roadmap", "st001", "Teen", student_id="st001"))


class StudentResolution(ToolTestCase):
    def test_single_student_callers_may_omit_student_id(self):
        self.assertEqual(self.assertOk(call("get_roadmap", "ST001", "teen"))["student_id"], "ST001")
        self.assertEqual(self.assertOk(call("get_roadmap", "P005", "parent"))["student_id"], "ST004")

    def test_parent_of_two_must_say_which_child(self):
        error = self.assertError(call("list_sessions", "P004", "parent", status="upcoming"), "needs_clarification")
        self.assertEqual({o["student_id"] for o in error["options"]}, {"ST005", "ST006"})

    def test_coach_must_say_which_student(self):
        error = self.assertError(call("get_progress", "C03", "coach"), "needs_clarification")
        self.assertEqual({o["student_id"] for o in error["options"]}, {"ST004", "ST007", "ST010", "ST013", "ST015"})

    def test_unknown_student_is_not_found(self):
        self.assertError(call("get_roadmap", "C01", "coach", student_id="ST999"), "not_found")


class FaqAudience(ToolTestCase):
    INTERNAL = {"F020", "F021"}

    def test_internal_faqs_never_reach_teens_or_parents(self):
        queries = ["retention discount", "what discount can a coach offer", "escalation SLA",
                   "how fast are escalations resolved", "renewal discount founder approval"]
        for caller, role in [("ST001", "teen"), ("P001", "parent")]:
            for query in queries:
                with self.subTest(role=role, query=query):
                    results = self.assertOk(call("search_faqs", caller, role, query=query))["results"]
                    self.assertFalse(self.INTERNAL & {r["faq_id"] for r in results})

    def test_coaches_can_find_internal_faqs(self):
        results = self.assertOk(call("search_faqs", "C01", "coach", query="what retention discount can I offer"))["results"]
        self.assertEqual(results[0]["faq_id"], "F020")


if __name__ == "__main__":
    unittest.main()
