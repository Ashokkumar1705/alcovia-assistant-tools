"""Who may act for whom. Every privacy decision in the service is made here.

A caller can act for a fixed set of students:
  teen   -> only themselves
  parent -> their linked children (the link must appear in both students.json
            and parents.json)
  coach  -> the students assigned to them (again, both files must agree)
Tools never look up a student or session without going through this module.
"""
from .common import ToolError

ROLES = ("teen", "parent", "coach")


class Caller:
    def __init__(self, caller_id, role, student_ids):
        self.caller_id = caller_id
        self.role = role
        self.student_ids = frozenset(student_ids)


def authenticate(store, caller_id, role):
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id is missing.")
    if not isinstance(role, str) or not role.strip():
        raise ToolError("invalid_request", "role is missing.")
    caller_id, role = caller_id.strip().upper(), role.strip().lower()

    if role == "teen" and caller_id in store.students:
        allowed = {caller_id}
    elif role == "parent" and caller_id in store.parents:
        allowed = {
            sid for sid in store.parents[caller_id]["student_ids"]
            if caller_id in store.students.get(sid, {}).get("parent_ids", [])
        }
    elif role == "coach" and caller_id in store.coaches:
        allowed = {
            sid for sid in store.coaches[caller_id]["student_ids"]
            if store.students.get(sid, {}).get("coach_id") == caller_id
        }
    else:
        raise ToolError(
            "forbidden",
            "This caller_id and role do not match a known account, so nothing can be shown or changed.",
        )
    return Caller(caller_id, role, allowed)


def resolve_student(store, caller, student_id):
    """Return the student_id the call is about, or raise.

    If student_id is omitted and the caller can act for exactly one student,
    that student is meant. With more than one, we ask instead of guessing.
    """
    if student_id is None:
        if len(caller.student_ids) == 1:
            return next(iter(caller.student_ids))
        options = [
            {"student_id": sid, "name": store.students[sid]["name"]}
            for sid in sorted(caller.student_ids)
        ]
        names = ", ".join(f"{o['name']} ({o['student_id']})" for o in options)
        raise ToolError(
            "needs_clarification",
            f"Which student is this about? You can act for: {names}. Ask the user, then call again with student_id.",
            options=options,
        )

    sid = student_id.strip().upper()
    if sid in caller.student_ids:
        return sid
    if sid in store.students:
        raise ToolError(
            "forbidden",
            "You are not allowed to see or act for this student. Do not retry with another ID; "
            "call list_students to see the students this user can act for.",
        )
    raise ToolError(
        "not_found",
        "There is no student with that ID. Call list_students to get valid IDs.",
    )


def resolve_session(store, caller, session_id):
    """Return the session, but only if it belongs to a student the caller can act for."""
    session = store.sessions.get(session_id.strip().upper())
    if session is None:
        raise ToolError(
            "not_found",
            "There is no session with that ID. Call list_sessions to get valid IDs.",
        )
    if session["student_id"] not in caller.student_ids:
        raise ToolError("forbidden", "This session belongs to a student you are not allowed to act for.")
    return session
