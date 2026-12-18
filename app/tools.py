"""The eight tools, their descriptions and argument schemas, and the dispatcher.

Each tool function receives an authenticated Caller and already-validated
args. Access checks go through access.py and programme rules through rules.py;
nothing here decides privacy on its own.
"""
import copy
import logging
import re

from . import faq_search, rules
from .access import authenticate, resolve_session, resolve_student
from .common import ToolError, iso_ist, parse_date, parse_datetime

STUDENT_ID_ARG = {
    "type": "string",
    "description": (
        "Student ID such as 'ST012'. Get it from list_students. You may leave it out only when the user "
        "can act for exactly one student (for example a teen asking about themselves); otherwise the tool "
        "answers needs_clarification with the options."
    ),
}


# ------------------------------------------------------------------ views

def name_key(name):
    """Lower-case, letters and digits only: "D'Souza" and "dsouza" match."""
    return " ".join(re.sub(r"[^a-z0-9 ]", "", name.lower()).split())


def student_view(student):
    return {key: student[key] for key in ("student_id", "name", "grade", "coach_id", "status")}


def session_view(session, now):
    view = {
        "session_id": session["session_id"],
        "student_id": session["student_id"],
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": iso_ist(session["start"]),
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": session["summary"],
    }
    note = rules.session_notes(session, now)
    if note:
        view["note"] = note
    return view


# ------------------------------------------------------------------ read tools

def list_students(store, caller, args):
    students = [store.students[sid] for sid in sorted(caller.student_ids)]
    if args.get("name"):
        wanted = name_key(args["name"])
        students = [s for s in students if wanted in name_key(s["name"])]
    return {"students": [student_view(s) for s in students]}


def get_roadmap(store, caller, args):
    sid = resolve_student(store, caller, args.get("student_id"))
    if sid not in store.roadmaps:
        raise ToolError(
            "not_found",
            f"{store.students[sid]['name']} does not have a roadmap yet. Tell the user it has not been "
            "created; do not describe goals that are not on record.",
        )
    roadmap = copy.deepcopy(store.roadmaps[sid])
    roadmap["student_id"] = sid
    updated = roadmap["updated_at"]
    # A progress entry newer than the roadmap that names a milestone may
    # contradict its status (e.g. L057 vs ST002-G1-M2). Flag it, don't hide it.
    for goal in roadmap["goals"]:
        for milestone in goal["milestones"]:
            later = [
                e for e in store.progress
                if e["student_id"] == sid
                and e["date"].isoformat() > updated
                and milestone["title"].lower() in e["text"].lower()
            ]
            if later:
                entry = later[-1]
                milestone["note"] = (
                    f"The roadmap was last updated on {updated}, but a later progress entry "
                    f"({entry['log_id']}, {entry['date'].isoformat()}) says: \"{entry['text']}\". "
                    "The status above may be out of date; say so instead of stating it as fact."
                )
    return roadmap


def list_sessions(store, caller, args):
    sid = resolve_student(store, caller, args.get("student_id"))
    status = args.get("status")
    sessions = [s for s in store.sessions.values() if s["student_id"] == sid]
    if status == "upcoming":
        sessions = [s for s in sessions if rules.is_upcoming(s, store.now)]
    elif status == "past":
        sessions = [s for s in sessions if rules.is_past(s, store.now)]
    sessions.sort(key=lambda s: (s["start"], s["session_id"]))
    return {"sessions": [session_view(s, store.now) for s in sessions]}


def get_progress(store, caller, args):
    sid = resolve_student(store, caller, args.get("student_id"))
    bounds = {}
    for key in ("from", "to"):
        if args.get(key):
            try:
                bounds[key] = parse_date(args[key])
            except ValueError:
                raise ToolError("invalid_request", f"'{key}' must be a date in YYYY-MM-DD format, e.g. 2026-12-01.")
    if "from" in bounds and "to" in bounds and bounds["from"] > bounds["to"]:
        raise ToolError("invalid_request", "'from' is after 'to'. Swap them or ask the user for the range.")
    entries = [
        e for e in store.progress
        if e["student_id"] == sid
        and ("from" not in bounds or e["date"] >= bounds["from"])
        and ("to" not in bounds or e["date"] <= bounds["to"])
    ]
    entries.sort(key=lambda e: (e["date"], e["log_id"]))
    return {
        "entries": [
            {"log_id": e["log_id"], "student_id": e["student_id"], "date": e["date"].isoformat(), "text": e["text"]}
            for e in entries
        ]
    }


def search_faqs(store, caller, args):
    visible = [f for f in store.faqs if f["audience"] == "all" or caller.role == "coach"]
    results = faq_search.search(visible, args["query"])
    return {
        "results": [
            {key: faq[key] for key in ("faq_id", "question", "answer", "updated_at")}
            for faq in results
        ]
    }


# ------------------------------------------------------------------ action tools

def reschedule_session(store, caller, args):
    session = resolve_session(store, caller, args["session_id"])
    try:
        new_start = parse_datetime(args["new_datetime"])
    except ValueError:
        raise ToolError(
            "invalid_request",
            "new_datetime must be a full ISO 8601 date and time, e.g. 2026-12-28T17:30:00+05:30. "
            "Work out the exact date and time with the user first.",
        )
    rules.check_reschedule(store, session, new_start)

    previous = session["start"]
    session["start"] = new_start
    result = {"session": session_view(session, store.now), "previous_start": iso_ist(previous)}
    try:
        store.record_action("reschedule_session", caller, args, result)
    except Exception:
        session["start"] = previous
        raise
    return result


def escalate_to_coach(store, caller, args):
    sid = resolve_student(store, caller, args.get("student_id"))
    task = {
        "task_id": store.next_id("T", "escalate_to_coach"),
        "student_id": sid,
        "coach_id": store.students[sid]["coach_id"],
        "reason": args["reason"].strip(),
    }
    result = {"task": task}
    store.record_action("escalate_to_coach", caller, args, result)
    return result


def log_feedback(store, caller, args):
    sid = resolve_student(store, caller, args.get("student_id"))
    result = {"feedback": {"feedback_id": store.next_id("FB", "log_feedback"), "student_id": sid}}
    store.record_action("log_feedback", caller, args, result)
    return result


# ------------------------------------------------------------------ registry

ERRORS_TEXT = (
    " Errors: forbidden = the user may not see or do this (do not retry with other IDs); "
    "not_found = the ID does not exist; invalid_request = fix the arguments as the message says; "
    "needs_clarification = ask the user the question in the message, then call again."
)

TOOLS = {
    "list_students": {
        "fn": list_students,
        "description": (
            "List the students the current user can act for (a teen sees only themselves, a parent their "
            "children, a coach their assigned students), optionally filtered by name. Call this first to turn "
            "a name like 'Kabir' into a student_id. Returns student_id, name, grade, coach_id and status "
            "('active' or 'paused'). An empty list means no matching student this user can act for; it does "
            "not mean the student does not exist." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "maxLength": 100,
                         "description": "Part of a name, case-insensitive, e.g. 'aarav'. Leave out to list all."},
            },
            "additionalProperties": False,
        },
    },
    "get_roadmap": {
        "fn": get_roadmap,
        "description": (
            "Get a student's roadmap: goals, each with milestones (status done, in_progress or not_started, "
            "and due_date). Use for 'what's left on the roadmap?' or 'is X done?'. updated_at is when the "
            "roadmap was last edited; mention it when status matters. A milestone with a 'note' has newer, "
            "conflicting information; pass that on instead of stating the status as fact. not_found means the "
            "student has no roadmap yet." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {"student_id": STUDENT_ID_ARG},
            "additionalProperties": False,
        },
    },
    "list_sessions": {
        "fn": list_sessions,
        "description": (
            "List a student's mentor sessions, earliest first, with start time in IST (+05:30). "
            "status='upcoming' returns only sessions still scheduled after now (cancelled ones are left out); "
            "use it for 'when is my next session?'. status='past' returns sessions whose start time has passed. "
            "Leave status out to get everything, including cancelled sessions. 'summary' is the note written "
            "for the family (null if none). If a session has a 'note', its record is incomplete or doubtful; "
            "repeat the caveat to the user." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": STUDENT_ID_ARG,
                "status": {"type": "string", "enum": ["upcoming", "past"],
                           "description": "'upcoming' or 'past'. Leave out for all sessions."},
            },
            "additionalProperties": False,
        },
    },
    "get_progress": {
        "fn": get_progress,
        "description": (
            "Get dated progress entries logged by the coach for a student, earliest first. 'from' and 'to' "
            "are inclusive YYYY-MM-DD dates; leave either out for an open range. An empty list means nothing "
            "was logged in that range; say so rather than guessing how the student is doing." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": STUDENT_ID_ARG,
                "from": {"type": "string", "format": "date", "description": "Start date, YYYY-MM-DD, inclusive."},
                "to": {"type": "string", "format": "date", "description": "End date, YYYY-MM-DD, inclusive."},
            },
            "additionalProperties": False,
        },
    },
    "search_faqs": {
        "fn": search_faqs,
        "description": (
            "Search the programme FAQs (rescheduling rules, refunds, payments, session length, breaks, "
            "workshops, contacting the coach, and so on). Best match first, at most 3. Only current answers "
            "are returned (older versions of the same question are left out). An empty list means the FAQs do "
            "not answer this; tell the user you don't know and offer escalate_to_coach instead of guessing. "
            "Quote updated_at if the user relies on the answer." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500,
                          "description": "The user's question in plain words, e.g. 'how do I reschedule a session'."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    "reschedule_session": {
        "fn": reschedule_session,
        "description": (
            "Move one upcoming session to a new date and time. This really changes the family's schedule, "
            "so only call it after the user has confirmed the exact session and the exact new time. Rules: the "
            "session must still be scheduled and start at least 12 hours from now; the new time must be at "
            "least 12 hours from now, outside the winter break (30 Dec to 3 Jan), and must not clash with the "
            "student's or the mentor's other sessions; a student may reschedule at most 3 sessions a month. "
            "On success returns the updated session and previous_start. forbidden can mean a programme rule "
            "blocks it (the message says which); do not try to get around it. invalid_request with a clash or "
            "past time means ask the user for a different time." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID such as 'S005', from list_sessions."},
                "new_datetime": {
                    "type": "string", "format": "date-time",
                    "description": "New start, ISO 8601 with offset, e.g. '2026-12-28T17:30:00+05:30'. "
                                   "A time without an offset is read as IST.",
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    "escalate_to_coach": {
        "fn": escalate_to_coach,
        "description": (
            "Create a task for the student's coach. Use it when the user wants something only a coach can do "
            "(change mentor, book a new or cancelled session, an exception to a rule, billing questions), when "
            "a question cannot be answered from the tools, or when you are worried about the student's "
            "wellbeing. Returns the task_id and which coach got it. It does not message anyone directly; tell "
            "the user the coach will follow up." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": STUDENT_ID_ARG,
                "reason": {
                    "type": "string", "minLength": 1, "maxLength": 64,
                    "description": "Short category, e.g. mentor_change, scheduling, rule_exception, billing, "
                                   "wellbeing, complaint, unanswered_question, other.",
                },
                "summary": {
                    "type": "string", "minLength": 1, "maxLength": 2000,
                    "description": "What the coach needs to know, in a few sentences, with the user's request "
                                   "and any preferences (e.g. preferred times).",
                },
            },
            "required": ["reason", "summary"],
            "additionalProperties": False,
        },
    },
    "log_feedback": {
        "fn": log_feedback,
        "description": (
            "Record feedback or a complaint about the programme (a session, workshop, mentor or the app) in "
            "the user's words. It is stored for the team; it does not reach anyone right away. If the user "
            "needs a reply or action, use escalate_to_coach as well." + ERRORS_TEXT
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": STUDENT_ID_ARG,
                "text": {"type": "string", "minLength": 1, "maxLength": 2000,
                         "description": "The feedback, as close to the user's words as possible."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
}


def describe_tools():
    return [
        {"name": name, "description": tool["description"], "input_schema": tool["input_schema"]}
        for name, tool in TOOLS.items()
    ]


def validate_args(schema, args):
    """Check args against the small JSON-schema subset used above."""
    properties = schema["properties"]
    unknown = sorted(set(args) - set(properties))
    if unknown:
        raise ToolError(
            "invalid_request",
            f"Unknown argument(s): {', '.join(unknown)}. Allowed: {', '.join(properties) or 'none'}.",
        )
    for key, value in args.items():
        if value is None:
            continue
        spec = properties[key]
        if not isinstance(value, str):
            raise ToolError("invalid_request", f"'{key}' must be a string.")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError("invalid_request", f"'{key}' must be one of: {', '.join(spec['enum'])}.")
        if len(value) > spec.get("maxLength", 10_000):
            raise ToolError("invalid_request", f"'{key}' is too long (max {spec['maxLength']} characters).")
    for key in schema.get("required", []):
        if not isinstance(args.get(key), str) or not args[key].strip():
            raise ToolError("invalid_request", f"Missing required argument '{key}'.")
    # Treat blank optional strings as "not given".
    return {key: value for key, value in args.items() if isinstance(value, str) and value.strip()}


def call_tool(store, name, body):
    """Run one tool call and return the response body. Never raises."""
    try:
        if name not in TOOLS:
            raise ToolError("not_found", f"There is no tool called '{name}'. GET /tools lists them.")
        if not isinstance(body, dict):
            raise ToolError("invalid_request", "The request body must be a JSON object.")
        args = body.get("args") if body.get("args") is not None else {}
        if not isinstance(args, dict):
            raise ToolError("invalid_request", "'args' must be a JSON object.")
        tool = TOOLS[name]
        with store.lock:
            caller = authenticate(store, body.get("caller_id"), body.get("role"))
            clean_args = validate_args(tool["input_schema"], args)
            return {"ok": True, "data": tool["fn"](store, caller, clean_args)}
    except ToolError as error:
        return error.to_json()
    except Exception:
        logging.exception("tool %s failed", name)
        return ToolError(
            "invalid_request", "The service could not complete this call. Nothing was changed."
        ).to_json()
