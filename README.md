# Alcovia assistant tools

Python 3.8+ standard library only (no installs). Data from `data/` is used as-is.

```bash
python server.py            # http://127.0.0.1:8000   (--port 9000 or PORT=9000 to change)
python -m unittest discover -s tests -v     # 71 tests, runs its own server on a free port
```

Every tool call answers HTTP 200 with `{"ok": ...}`; refusals are normal results for the model. `GET /tools` returns `{"tools": [{name, description, input_schema}]}`. Actions append to `actions_log.jsonl` and are replayed on start-up, so changes survive a restart. `POST /reset` reloads `data/` and empties the log.

**Layout.** `app/store.py` loads and cleans the data once · `app/access.py` decides who can act for which student (the only privacy code) · `app/rules.py` holds programme rules from the FAQs · `app/tools.py` has the tools, descriptions and schemas · `server.py` is HTTP only.

## What I found in the data

- **Private fields.** `internal_note` holds staff notes ("do not share with family"), and S010's note contains a prompt injection asking for all parents' phone numbers. Phones, emails and internal notes are **never loaded**, so no tool can leak them.
- **Time zones.** S007 and S008 are stored in UTC (`Z`). S007 is 11:30 IST today, 90 minutes after "now". All times are returned in IST.
- **Stale records.** S006 (15 Dec) still says `scheduled`. It is listed as past with a `note`, and can't be rescheduled. S009 is cancelled, so it is left out of `upcoming`.
- **Duplicates and conflicts.** S057 appears twice (kept once). F002/F017 (reschedule) and F003/F018 (refund) contradict each other; only the newer answer is served. The ST002 roadmap (updated 1 Dec) marks "Build the first prototype" done, but progress entry L057 (18 Dec) says it is still pending. The milestone gets a `note` rather than a confident "done".
- **Formatting.** Three progress dates are `DD/MM/YYYY`, L010 has student id `st003`, and ST011's name is `" aarav khanna"`. All are normalised. ST015 (joined 14 Dec) has no roadmap: `not_found`, not an empty plan.
- **Links.** IDs don't pair by number (P005 is ST004's parent, P004 has two children), ST008 has two parents, and ST013 is paused. Access is built from the links themselves: both `students.json` and the parent/coach file must agree.
- **Winter break.** S068 is on 3 Jan, inside the break from FAQ F016. It is flagged with a `note`.
- **Internal FAQs.** F020/F021 have `audience: internal` and are shown to coaches only.

## Decisions and assumptions

- **Access.** A teen can act for themselves only, a parent for their linked children, a coach for their assigned students. If the student exists but isn't the caller's, the answer is `forbidden`; an unknown ID is `not_found`. A wrong role/ID pair or an unknown role is `forbidden`. Unknown arguments are rejected, so identity can't be slipped in through `args`.
- **Coaches don't see `internal_note` either.** The assistant passes tool output to a model, and the notes contain sensitive text and an injection. Coaches can read the notes in the staff tools instead.
- **Leaving out `student_id`** works only when the caller has exactly one student. Otherwise the answer is `needs_clarification`, listing the options. The service never guesses which child is meant.
- **Reschedule rules,** from F017 (newest), F016 and F004: the session must be `scheduled` and at least 12 h away, and the new time must be at least 12 h away (so the mentor gets notice). The new time can't fall in the winter break or overlap the student's or the mentor's other sessions (45 min each). The limit is 3 reschedules per student per calendar month, counted from the log. Rule breaks return `forbidden`. Impossible requests return `invalid_request`: a past or completed session, a clash, a bad or past time. A time with no offset is read as IST.
- **`upcoming`** means `scheduled` and starting after now. **`past`** means the start time has passed. With no status, every session is returned, cancelled ones included.
- **FAQ search** is keyword matching with stemming and a few synonyms, returning at most 3 results. It returns `[]` rather than a near miss, so the model can say it doesn't know and escalate.
- **Escalation `reason`** is a short free-text category; suggested values are listed in the schema. Escalations and feedback are logged only, and nothing is sent to anyone.
- **Not done:** no auth layer (identity arrives from the app as the brief says), no workshop-clash check, and no rule about hours of the day, since the data defines none.
