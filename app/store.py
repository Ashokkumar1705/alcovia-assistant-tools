"""Loads the dataset, cleans it once, and holds the live state.

Every quirk found in data/ is fixed here, at load time, so the tools only ever
see clean records. Fields that no caller may ever see (phone numbers, emails,
mentors' internal notes) are dropped here and never enter memory, so no tool
can leak them by mistake.
"""
import json
import os
import re
import threading
from datetime import date

from .common import iso_ist, parse_date, parse_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(ROOT, "data")
DEFAULT_LOG_PATH = os.path.join(ROOT, "actions_log.jsonl")

_DD_MM_YYYY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def clean_name(raw):
    """' aarav khanna' -> 'Aarav Khanna'. Names already cased are left alone."""
    name = " ".join(raw.split())
    return name.title() if name == name.lower() else name


def clean_log_date(raw):
    """Progress dates come as YYYY-MM-DD or DD/MM/YYYY (e.g. '17/12/2026')."""
    text = raw.strip()
    match = _DD_MM_YYYY.match(text)
    if match:
        day, month, year = (int(part) for part in match.groups())
        return date(year, month, day)
    return parse_date(text)


def blank_to_none(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def question_key(question):
    return re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()


class Store:
    def __init__(self, data_dir=DEFAULT_DATA_DIR, log_path=DEFAULT_LOG_PATH):
        self.data_dir = data_dir
        self.log_path = log_path
        self.lock = threading.RLock()
        self._load()
        self._replay_log()

    # ------------------------------------------------------------------ load

    def _read(self, name):
        with open(os.path.join(self.data_dir, name), encoding="utf-8") as handle:
            return json.load(handle)

    def _load(self):
        self.warnings = []
        self.actions = []  # successful action records, in order
        self.now = parse_datetime(self._read("meta.json")["now"])

        self.students = {}
        for raw in self._read("students.json"):
            sid = raw["student_id"].strip().upper()
            self.students[sid] = {
                "student_id": sid,
                "name": clean_name(raw["name"]),
                "grade": raw["grade"],
                "coach_id": raw["coach_id"].strip().upper(),
                "parent_ids": [p.strip().upper() for p in raw["parent_ids"]],
                "status": raw["status"],
            }
            if raw["name"] != self.students[sid]["name"]:
                self.warnings.append(f"{sid}: name {raw['name']!r} cleaned")

        self.parents = {
            raw["parent_id"].strip().upper(): {
                "parent_id": raw["parent_id"].strip().upper(),
                "student_ids": [s.strip().upper() for s in raw["student_ids"]],
            }
            for raw in self._read("parents.json")
        }
        self.coaches = {
            raw["coach_id"].strip().upper(): {
                "coach_id": raw["coach_id"].strip().upper(),
                "student_ids": [s.strip().upper() for s in raw["student_ids"]],
            }
            for raw in self._read("coaches.json")
        }

        self.roadmaps = {}
        for raw in self._read("roadmaps.json"):
            self.roadmaps[raw["student_id"].strip().upper()] = raw
        for sid in self.students:
            if sid not in self.roadmaps:
                self.warnings.append(f"{sid}: has no roadmap")

        self.sessions = {}  # session_id -> session, in file order
        for raw in self._read("sessions.json"):
            session_id = raw["session_id"].strip().upper()
            if session_id in self.sessions:
                self.warnings.append(f"{session_id}: duplicate row ignored")
                continue
            if raw["start"].endswith("Z"):
                self.warnings.append(f"{session_id}: start given in UTC, shown in IST")
            # internal_note is deliberately not copied: it is for staff only.
            self.sessions[session_id] = {
                "session_id": session_id,
                "student_id": raw["student_id"].strip().upper(),
                "mentor_id": raw["mentor_id"],
                "mentor_name": raw["mentor_name"],
                "type": raw["type"],
                "start": parse_datetime(raw["start"]),
                "duration_min": raw["duration_min"],
                "status": raw["status"],
                "summary": blank_to_none(raw.get("summary_for_family")),
            }

        self.progress = []
        for raw in self._read("progress_logs.json"):
            entry = {
                "log_id": raw["log_id"],
                "student_id": raw["student_id"].strip().upper(),
                "date": clean_log_date(raw["date"]),
                "text": raw["text"],
            }
            if raw["student_id"] != entry["student_id"]:
                self.warnings.append(f"{raw['log_id']}: student id {raw['student_id']!r} fixed")
            if raw["date"] != entry["date"].isoformat():
                self.warnings.append(f"{raw['log_id']}: date {raw['date']!r} read as DD/MM/YYYY")
            self.progress.append(entry)

        # When the same question appears twice, only the newest answer is live.
        faqs = self._read("faqs.json")
        newest = {}
        for faq in faqs:
            key = question_key(faq["question"])
            if key not in newest or faq["updated_at"] > newest[key]["updated_at"]:
                newest[key] = faq
        self.faqs = [faq for faq in faqs if newest[question_key(faq["question"])] is faq]
        for faq in faqs:
            if faq not in self.faqs:
                self.warnings.append(f"{faq['faq_id']}: superseded by a newer answer")

    # ------------------------------------------------------------ action log

    def _replay_log(self):
        """Re-apply logged actions so state survives a restart."""
        if not os.path.exists(self.log_path):
            return
        with open(self.log_path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    self._apply(json.loads(line))

    def _apply(self, record):
        if record["tool"] == "reschedule_session":
            session = record["result"]["session"]
            self.sessions[session["session_id"]]["start"] = parse_datetime(session["start"])
        self.actions.append(record)

    def reset(self):
        with self.lock:
            self._load()
            open(self.log_path, "w", encoding="utf-8").close()

    def next_id(self, prefix, tool):
        count = sum(1 for record in self.actions if record["tool"] == tool)
        return f"{prefix}-{count + 1:04d}"

    def record_action(self, tool, caller, args, result):
        """Append one successful action to actions_log.jsonl."""
        record = {
            "seq": len(self.actions) + 1,
            "at": iso_ist(self.now),
            "tool": tool,
            "caller_id": caller.caller_id,
            "role": caller.role,
            "args": args,
            "result": result,
        }
        with open(self.log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.actions.append(record)
