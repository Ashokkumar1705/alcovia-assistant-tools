"""Actions change a real family's week: they happen only when they should,
they are logged, later reads see them, and /reset undoes them."""
import unittest

from helpers import LOG_PATH, ToolTestCase, call, log_lines, reset

from app.store import Store


def move(session_id, new_datetime, caller="P014", role="parent"):
    return call("reschedule_session", caller, role, session_id=session_id, new_datetime=new_datetime)


class Reschedule(ToolTestCase):
    def assertRefused(self, response, code, session_id, caller, role, start):
        self.assertError(response, code)
        self.assertEqual(self.session(session_id, caller, role)["start"], start)
        self.assertEqual(log_lines(), [])

    def test_success_is_logged_and_visible_to_later_reads(self):
        data = self.assertOk(move("S005", "2026-12-28T17:30:00+05:30"))
        self.assertEqual(set(data), {"session"})
        self.assertEqual(self.session("S005", "ST014", "teen", status="upcoming")["start"], "2026-12-28T17:30:00+05:30")
        # The coach sees the same change.
        self.assertEqual(self.session("S005", "C02", "coach", student_id="ST014")["start"], "2026-12-28T17:30:00+05:30")
        [entry] = log_lines()
        self.assertEqual((entry["tool"], entry["caller_id"], entry["role"]), ("reschedule_session", "P014", "parent"))
        self.assertEqual(entry["args"]["session_id"], "S005")

    def test_upcoming_order_follows_the_new_time(self):
        self.assertOk(move("S067", "2027-01-08T17:00:00+05:30"))  # S067 was before S005; now after
        self.assertEqual([s["session_id"] for s in self.sessions("P014", "parent", status="upcoming")], ["S005", "S067"])

    def test_less_than_12_hours_notice_is_refused(self):
        # S007 starts at 11:30 IST today (stored as 06:00Z), 90 minutes after "now".
        self.assertRefused(move("S007", "2026-12-28T17:00:00+05:30", "P008"), "forbidden",
                           "S007", "P008", "parent", "2026-12-21T11:30:00+05:30")

    def test_past_completed_and_cancelled_sessions_cannot_move(self):
        self.assertRefused(move("S006", "2026-12-28T16:00:00+05:30", "P002"), "invalid_request",
                           "S006", "P002", "parent", "2026-12-15T17:00:00+05:30")  # stale "scheduled"
        self.assertRefused(move("S013", "2026-12-28T16:00:00+05:30", "ST001", "teen"), "invalid_request",
                           "S013", "ST001", "teen", "2026-12-16T17:30:00+05:30")  # completed
        self.assertRefused(move("S009", "2026-12-28T16:00:00+05:30", "P005"), "invalid_request",
                           "S009", "P005", "parent", "2026-12-23T18:00:00+05:30")  # cancelled

    def test_new_time_must_be_in_the_future_with_notice(self):
        start = "2026-12-29T16:30:00+05:30"
        self.assertRefused(move("S005", "2026-12-20T17:00:00+05:30"), "invalid_request", "S005", "P014", "parent", start)
        self.assertRefused(move("S005", "2026-12-21T18:00:00+05:30"), "forbidden", "S005", "P014", "parent", start)

    def test_winter_break_overlap(self):
        self.assertError(move("S005", "2026-12-29T23:45:00+05:30"), "forbidden")
        self.assertEqual(log_lines(), [])
        self.assertOk(move("S005", "2026-12-29T23:15:00+05:30"))

    def test_winter_break_is_refused_including_via_utc(self):
        start = "2026-12-29T16:30:00+05:30"
        for when in ["2026-12-31T17:00:00+05:30", "2027-01-03T17:00:00+05:30", "2026-12-29T19:00:00Z"]:
            with self.subTest(when=when):  # 19:00Z on 29 Dec is 00:30 IST on 30 Dec
                self.assertRefused(move("S005", when), "forbidden", "S005", "P014", "parent", start)
        self.assertOk(move("S005", "2027-01-04T17:00:00+05:30"))

    def test_clash_with_students_own_session(self):
        start = "2026-12-29T16:30:00+05:30"
        for when in ["2026-12-26T18:00:00+05:30", "2026-12-26T18:30:00+05:30"]:  # S067 is 18:00-18:45
            with self.subTest(when=when):
                self.assertRefused(move("S005", when), "invalid_request", "S005", "P014", "parent", start)

    def test_clash_with_mentors_other_student_does_not_reveal_them(self):
        # Mentor M05 also sees ST007 (S040) on 29 Dec 18:00-18:45.
        response = move("S005", "2026-12-29T18:15:00+05:30")
        error = self.assertError(response, "invalid_request")
        for leak in ("ST007", "Rohan", "S040"):
            self.assertNotIn(leak, error["message"])
        self.assertOk(move("S005", "2026-12-29T17:15:00+05:30"))  # ends exactly at 18:00: fine

    def test_same_time_and_bad_formats(self):
        start = "2026-12-29T16:30:00+05:30"
        for when in ["2026-12-29T16:30:00+05:30", "2026-12-29T11:00:00Z", "next Monday 5pm", "2026-12-28"]:
            with self.subTest(when=when):
                self.assertRefused(move("S005", when), "invalid_request", "S005", "P014", "parent", start)
        self.assertError(call("reschedule_session", "P014", "parent", session_id="S005"), "invalid_request")
        self.assertError(call("reschedule_session", "P014", "parent", new_datetime="2026-12-28T17:30:00+05:30"), "invalid_request")

    def test_time_without_offset_is_read_as_ist(self):
        data = self.assertOk(move("S005", "2026-12-28T17:30:00"))
        self.assertEqual(data["session"]["start"], "2026-12-28T17:30:00+05:30")

    def test_unknown_session(self):
        self.assertError(move("S999", "2026-12-28T17:30:00+05:30"), "not_found")

    def test_assigned_coach_can_reschedule(self):
        self.assertOk(move("S005", "2026-12-28T17:30:00+05:30", "C02", "coach"))

    def test_three_reschedules_a_month_per_student(self):
        for when in ["2026-12-23T18:00:00+05:30", "2026-12-24T18:00:00+05:30"]:
            self.assertOk(move("S001", when, "ST001", "teen"))
        self.assertOk(move("S016", "2027-01-06T18:00:00+05:30", "P001"))  # a different session still counts
        self.assertError(move("S001", "2026-12-28T18:00:00+05:30", "ST001", "teen"), "forbidden")
        self.assertEqual(self.session("S001", "ST001", "teen")["start"], "2026-12-24T18:00:00+05:30")
        self.assertEqual(len(log_lines()), 3)
        self.assertOk(move("S005", "2026-12-28T17:30:00+05:30"))  # other students are unaffected


class EscalateAndFeedback(ToolTestCase):
    def test_task_goes_to_the_students_own_coach(self):
        task = self.assertOk(call("escalate_to_coach", "P005", "parent", student_id="ST004",
                                  reason="scheduling", summary="Family is travelling; please rebook."))["task"]
        self.assertEqual((task["student_id"], task["coach_id"]), ("ST004", "C03"))
        [entry] = log_lines()
        self.assertEqual(entry["args"]["summary"], "Family is travelling; please rebook.")

    def test_ids_are_unique(self):
        ids = {self.assertOk(call("escalate_to_coach", "ST001", "teen", reason="other", summary=f"note {i}"))["task"]["task_id"]
               for i in range(3)}
        self.assertEqual(len(ids), 3)
        fb = [self.assertOk(call("log_feedback", "P004", "parent", student_id="ST005", text=f"t{i}"))["feedback"]["feedback_id"]
              for i in range(2)]
        self.assertEqual(fb, ["FB-0001", "FB-0002"])

    def test_missing_fields_are_refused_and_not_logged(self):
        self.assertError(call("escalate_to_coach", "ST001", "teen", reason="other"), "invalid_request")
        self.assertError(call("escalate_to_coach", "ST001", "teen", summary="help"), "invalid_request")
        self.assertError(call("escalate_to_coach", "ST001", "teen", reason="other", summary="   "), "invalid_request")
        self.assertError(call("log_feedback", "ST001", "teen", text=""), "invalid_request")
        self.assertError(call("log_feedback", "ST001", "teen", text="x" * 2001), "invalid_request")
        self.assertEqual(log_lines(), [])

    def test_parent_of_two_must_choose_before_an_action(self):
        self.assertError(call("log_feedback", "P004", "parent", text="Great workshop"), "needs_clarification")
        self.assertEqual(log_lines(), [])


class ResetAndRestart(ToolTestCase):
    def test_reset_restores_data_and_clears_log(self):
        self.assertOk(move("S005", "2026-12-28T17:30:00+05:30"))
        self.assertOk(call("log_feedback", "ST010", "teen", text="Too fast"))
        reset()
        self.assertEqual(log_lines(), [])
        self.assertEqual(self.session("S005", "P014", "parent")["start"], "2026-12-29T16:30:00+05:30")
        fb = self.assertOk(call("log_feedback", "ST010", "teen", text="Again"))["feedback"]["feedback_id"]
        self.assertEqual(fb, "FB-0001")

    def test_changes_survive_a_restart(self):
        self.assertOk(move("S005", "2026-12-28T17:30:00+05:30"))
        restarted = Store(log_path=LOG_PATH)
        self.assertEqual(restarted.sessions["S005"]["start"].isoformat(), "2026-12-28T17:30:00+05:30")
        self.assertEqual(restarted.next_id("T", "escalate_to_coach"), "T-0001")
        self.assertEqual(restarted.next_id("X", "reschedule_session"), "X-0002")


if __name__ == "__main__":
    unittest.main()
