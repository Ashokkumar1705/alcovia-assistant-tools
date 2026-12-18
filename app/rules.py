"""Programme rules, taken from the FAQ text, in one place.

F017 (2026-09-01) replaced F002 (2025-08-10): rescheduling needs at least
12 hours' notice and a student may reschedule at most 3 sessions a month.
F016: no sessions run from 30 December to 3 January.
F004: a mentor session is 45 minutes.
"""
from datetime import timedelta

from .common import IST, ToolError, iso_ist, parse_datetime

MIN_NOTICE = timedelta(hours=12)
MAX_RESCHEDULES_PER_MONTH = 3


def in_winter_break(moment):
    day = moment.astimezone(IST).date()
    return (day.month == 12 and day.day >= 30) or (day.month == 1 and day.day <= 3)


def is_upcoming(session, now):
    """A session the student should still expect to attend."""
    return session["status"] == "scheduled" and session["start"] > now


def is_past(session, now):
    return session["start"] <= now


def session_notes(session, now):
    """Plain-language warnings where the record itself cannot be trusted as-is."""
    notes = []
    if session["status"] == "scheduled" and session["start"] <= now:
        notes.append(
            "The start time has passed but the status was never updated from 'scheduled', so "
            "whether it took place is not confirmed in the records. Check with the coach before "
            "saying it happened or was missed."
        )
    if is_upcoming(session, now) and in_winter_break(session["start"]):
        notes.append(
            "This date is inside the winter break (30 Dec to 3 Jan, when no sessions run), "
            "so it may not go ahead. Suggest confirming with the coach."
        )
    return " ".join(notes) or None


def _overlaps(start_a, minutes_a, start_b, minutes_b):
    return start_a < start_b + timedelta(minutes=minutes_b) and start_b < start_a + timedelta(minutes=minutes_a)


def _month(moment):
    local = moment.astimezone(IST)
    return (local.year, local.month)


def reschedules_this_month(store, student_id):
    """Count reschedules made for this student in the current calendar month."""
    this_month = _month(store.now)
    return sum(
        1
        for record in store.actions
        if record["tool"] == "reschedule_session"
        and record["result"]["session"]["student_id"] == student_id
        and _month(parse_datetime(record["at"])) == this_month
    )


def check_reschedule(store, session, new_start):
    """Raise ToolError if moving `session` to `new_start` must not happen."""
    now = store.now
    if session["status"] == "completed":
        raise ToolError("invalid_request", "This session has already been completed, so it cannot be moved.")
    if session["status"] == "cancelled":
        raise ToolError(
            "invalid_request",
            "This session was cancelled, so it cannot be moved. Use escalate_to_coach if the family wants a new session booked.",
        )
    if session["start"] <= now:
        raise ToolError(
            "invalid_request",
            "This session's start time has already passed, so it cannot be rescheduled. "
            "Use escalate_to_coach if the family needs help with it.",
        )
    if session["start"] - now < MIN_NOTICE:
        raise ToolError(
            "forbidden",
            f"Sessions can only be rescheduled with at least 12 hours' notice. This one starts at "
            f"{iso_ist(session['start'])}, which is less than 12 hours away. Use escalate_to_coach if it is urgent.",
        )
    if reschedules_this_month(store, session["student_id"]) >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError(
            "forbidden",
            "This student has already rescheduled 3 sessions this month, the programme limit. "
            "Use escalate_to_coach if another change is needed.",
        )
    if new_start <= now:
        raise ToolError("invalid_request", f"The new time {iso_ist(new_start)} is in the past. Ask the user for a future time.")
    if new_start - now < MIN_NOTICE:
        raise ToolError(
            "forbidden",
            "The new time must be at least 12 hours from now so the mentor has notice. Ask the user for a later time.",
        )
    if new_start == session["start"]:
        raise ToolError("invalid_request", "The session is already at that time; nothing to change.")
    # An appointment ending exactly at midnight does not overlap the break.
    last_instant = new_start + timedelta(minutes=session["duration_min"]) - timedelta(microseconds=1)
    if in_winter_break(new_start) or in_winter_break(last_instant):
        raise ToolError(
            "forbidden",
            "No sessions run during the winter break, 30 December to 3 January. Ask the user for another date.",
        )
    for other in store.sessions.values():
        if other is session or other["status"] == "cancelled":
            continue
        if not _overlaps(new_start, session["duration_min"], other["start"], other["duration_min"]):
            continue
        if other["student_id"] == session["student_id"]:
            raise ToolError(
                "invalid_request",
                f"The student already has session {other['session_id']} at {iso_ist(other['start'])}, "
                "which overlaps the new time. Ask the user for another time.",
            )
        if other["mentor_id"] == session["mentor_id"]:
            raise ToolError(
                "invalid_request",
                "The mentor is already booked at that time. Ask the user for another time.",
            )
