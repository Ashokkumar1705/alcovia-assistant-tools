"""Read tools return what the data actually supports, with the messy parts
of the dataset cleaned up or flagged rather than passed on as fact."""
import unittest

from helpers import SAMPLES, ToolTestCase, call

NOW = "2026-12-21T10:00:00+05:30"


class SampleCalls(ToolTestCase):
    def test_every_sample_call_returns_the_documented_response(self):
        for sample in SAMPLES:
            with self.subTest(tool=sample["tool"]):
                self.setUp()  # clean state so IDs start at 0001
                req = sample["request"]
                got = call(sample["tool"], req["caller_id"], req["role"], **req["args"])
                if sample["tool"] == "reschedule_session":
                    self.assertEqual(got["data"]["session"], sample["response"]["data"]["session"])
                else:
                    self.assertEqual(got, sample["response"])


class Sessions(ToolTestCase):
    def test_utc_start_times_are_converted_to_ist(self):
        # S007 is stored as 06:00Z = 11:30 IST today, 90 minutes after "now".
        upcoming = self.sessions("P008", "parent", status="upcoming")
        self.assertEqual(upcoming[0]["session_id"], "S007")
        self.assertEqual(upcoming[0]["start"], "2026-12-21T11:30:00+05:30")
        # S008 is 12:30Z yesterday = 18:00 IST, so it is past.
        past = self.sessions("ST010", "teen", status="past")
        s008 = next(s for s in past if s["session_id"] == "S008")
        self.assertEqual(s008["start"], "2026-12-20T18:00:00+05:30")

    def test_upcoming_and_past_split_on_meta_now_not_the_system_clock(self):
        for sid, caller, role in [("ST001", "ST001", "teen"), ("ST002", "P002", "parent"), ("ST004", "P005", "parent")]:
            upcoming = self.sessions(caller, role, student_id=sid, status="upcoming")
            past = self.sessions(caller, role, student_id=sid, status="past")
            self.assertTrue(all(s["start"] > NOW and s["status"] == "scheduled" for s in upcoming))
            self.assertTrue(all(s["start"] <= NOW for s in past))

    def test_cancelled_session_is_not_upcoming(self):
        upcoming = self.sessions("P005", "parent", status="upcoming")
        self.assertEqual([s["session_id"] for s in upcoming], ["S028"])
        everything = self.sessions("P005", "parent")
        self.assertEqual(next(s for s in everything if s["session_id"] == "S009")["status"], "cancelled")

    def test_stale_scheduled_session_is_past_and_flagged(self):
        # S006 was on 15 Dec but its status was never updated from "scheduled".
        self.assertNotIn("S006", [s["session_id"] for s in self.sessions("ST002", "teen", status="upcoming")])
        s006 = self.session("S006", "ST002", "teen", status="past")
        self.assertIn("not confirmed", s006["note"])

    def test_session_inside_winter_break_is_flagged(self):
        s068 = self.sessions("ST015", "teen", status="upcoming")[0]
        self.assertEqual(s068["session_id"], "S068")
        self.assertIn("winter break", s068["note"])

    def test_duplicate_session_row_appears_once(self):
        ids = [s["session_id"] for s in self.sessions("P012", "parent")]
        self.assertEqual(ids.count("S057"), 1)
        self.assertEqual(len(ids), len(set(ids)))

    def test_sorted_earliest_first_and_family_fields_only(self):
        sessions = self.sessions("C01", "coach", student_id="ST001")
        self.assertEqual([s["start"] for s in sessions], sorted(s["start"] for s in sessions))
        for s in sessions:
            self.assertLessEqual(set(s), {"session_id", "student_id", "type", "mentor_name", "start",
                                          "duration_min", "status", "summary", "note"})

    def test_empty_summaries_become_null(self):
        s011 = self.session("S011", "P009", "parent")  # summary_for_family is null in the data
        self.assertIsNone(s011["summary"])
        self.assertIsNone(self.session("S001", "ST001", "teen")["summary"])  # "" in the data

    def test_bad_status_filter(self):
        self.assertError(call("list_sessions", "ST001", "teen", status="scheduled"), "invalid_request")


class Progress(ToolTestCase):
    def test_dd_mm_yyyy_dates_are_normalised(self):
        entries = self.assertOk(call("get_progress", "P002", "parent", student_id="ST002",
                                     **{"from": "2026-12-17", "to": "2026-12-17"}))["entries"]
        self.assertEqual([(e["log_id"], e["date"]) for e in entries], [("L006", "2026-12-17")])
        l023 = self.assertOk(call("get_progress", "P004", "parent", student_id="ST006"))["entries"]
        self.assertIn(("L023", "2026-12-07"), [(e["log_id"], e["date"]) for e in l023])

    def test_lowercase_student_id_in_data_is_matched(self):
        entries = self.assertOk(call("get_progress", "ST003", "teen"))["entries"]
        self.assertEqual([e["log_id"] for e in entries], ["L010", "L009", "L011", "L012"])
        self.assertTrue(all(e["student_id"] == "ST003" for e in entries))

    def test_range_is_inclusive_and_sorted(self):
        entries = self.assertOk(call("get_progress", "ST001", "teen", **{"from": "2026-11-17", "to": "2026-11-25"}))["entries"]
        self.assertEqual([e["log_id"] for e in entries], ["L003", "L002", "L004"])

    def test_no_entries_is_an_empty_list_not_a_guess(self):
        self.assertEqual(self.assertOk(call("get_progress", "ST015", "teen"))["entries"], [])

    def test_bad_ranges(self):
        self.assertError(call("get_progress", "ST001", "teen", **{"from": "2026-12-10", "to": "2026-12-01"}), "invalid_request")
        self.assertError(call("get_progress", "ST001", "teen", **{"from": "17/12/2026"}), "invalid_request")
        self.assertError(call("get_progress", "ST001", "teen", to="last week"), "invalid_request")


class Roadmap(ToolTestCase):
    def test_new_student_without_roadmap_is_not_found_not_empty(self):
        error = self.assertError(call("get_roadmap", "P015", "parent", student_id="ST015"), "not_found")
        self.assertIn("roadmap", error["message"])

    def test_milestone_contradicted_by_later_progress_is_flagged(self):
        roadmap = self.assertOk(call("get_roadmap", "ST002", "teen"))
        milestone = roadmap["goals"][0]["milestones"][1]
        self.assertEqual(milestone["milestone_id"], "ST002-G1-M2")
        self.assertIn("L057", milestone["note"])
        flagged = [m["milestone_id"] for g in roadmap["goals"] for m in g["milestones"] if "note" in m]
        self.assertEqual(flagged, ["ST002-G1-M2"])

    def test_other_roadmaps_are_unchanged(self):
        roadmap = self.assertOk(call("get_roadmap", "C01", "coach", student_id="ST001"))
        self.assertFalse(any("note" in m for g in roadmap["goals"] for m in g["milestones"]))


class Students(ToolTestCase):
    def test_messy_name_is_cleaned_and_searchable(self):
        found = self.assertOk(call("list_students", "C02", "coach", name="  AARAV   khanna "))["students"]
        self.assertEqual([(s["student_id"], s["name"]) for s in found], [("ST011", "Aarav Khanna")])

    def test_name_filter_ignores_punctuation(self):
        found = self.assertOk(call("list_students", "C02", "coach", name="dsouza"))["students"]
        self.assertEqual([s["student_id"] for s in found], ["ST014"])

    def test_ambiguous_first_name_returns_every_match(self):
        found = self.assertOk(call("list_students", "C02", "coach", name="aarav"))["students"]
        self.assertEqual([s["student_id"] for s in found], ["ST003", "ST011"])

    def test_parent_links_are_not_assumed_from_id_numbers(self):
        # P005 is Meera's (ST004) parent; P004 has ST005 and ST006.
        self.assertEqual([s["student_id"] for s in self.assertOk(call("list_students", "P005", "parent"))["students"]], ["ST004"])
        self.assertEqual([s["student_id"] for s in self.assertOk(call("list_students", "P004", "parent"))["students"]], ["ST005", "ST006"])

    def test_both_parents_of_one_student(self):
        for parent in ("P006", "P007"):
            self.assertEqual([s["student_id"] for s in self.assertOk(call("list_students", parent, "parent"))["students"]], ["ST008"])

    def test_paused_status_is_reported(self):
        self.assertEqual(self.assertOk(call("list_students", "ST013", "teen"))["students"][0]["status"], "paused")


class Faqs(ToolTestCase):
    def first(self, query, caller="ST001", role="teen"):
        results = self.assertOk(call("search_faqs", caller, role, query=query))["results"]
        return results[0]["faq_id"] if results else None

    def test_newest_answer_wins_and_old_one_is_hidden(self):
        results = self.assertOk(call("search_faqs", "P001", "parent", query="How do I reschedule a session?"))["results"]
        self.assertEqual(results[0]["faq_id"], "F017")
        self.assertNotIn("F002", [r["faq_id"] for r in results])
        refund = self.assertOk(call("search_faqs", "P001", "parent", query="refund policy"))["results"]
        self.assertEqual(refund[0]["faq_id"], "F018")
        self.assertNotIn("F003", [r["faq_id"] for r in refund])

    def test_common_questions(self):
        cases = {
            "how long is a mentor session": "F004",
            "can I get my money back": "F018",
            "are there sessions during the christmas holidays": "F016",
            "when are workshops held": "F009",
            "can my son change his mentor": "F010",
            "is there a discount for a second child sibling": "F015",
            "what are the WhatsApp support hours": "F022",
            "can we pause the programme for exams": "F011",
            "what happens if my daughter misses a session": "F005",
            "how can I pay the fees": "F014",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                self.assertEqual(self.first(query), expected)

    def test_unanswerable_questions_return_nothing(self):
        for query in ["what is the weather today", "can I bring a friend to my session", "who won the cricket match"]:
            with self.subTest(query=query):
                self.assertIsNone(self.first(query))

    def test_shape_and_limits(self):
        results = self.assertOk(call("search_faqs", "ST001", "teen", query="session"))["results"]
        self.assertLessEqual(len(results), 3)
        for r in results:
            self.assertEqual(set(r), {"faq_id", "question", "answer", "updated_at"})
        self.assertError(call("search_faqs", "ST001", "teen", query="   "), "invalid_request")
        self.assertError(call("search_faqs", "ST001", "teen"), "invalid_request")


if __name__ == "__main__":
    unittest.main()
