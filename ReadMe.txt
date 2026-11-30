# CDATA: Crime Data Operating System


A terminal-based simulation of a police records management system (RMS), written in pure Python. It behaves like a tiny "operating system": you boot it, log in with a badge number and PIN, and work inside a command shell where every action runs against a database of people, cases, evidence, and reports.

> **All demo data is fictional.** CDATA is a learning and simulation project, not a production system. 

---

## The idea

Real police software is built around a few core questions an officer needs answered quickly:

- **Who is this person?** Do they have a history, a warrant, or a known vehicle?
- **What is going on with this case?** Who is involved, what evidence exists, and who has touched it?
- **Who did what, and when?** Every lookup and edit has to be traceable.

CDATA models those workflows in a small, readable codebase. The goal is to show how a records system is structured: 
relational data, role-based access, an audit trail, and chain-of-custody tracking.
 It also works as a base for games, roleplay tools, or coursework.

Design principles:

1. **Everything is a command.** The shell (built on Python's `cmd` module) feels like a terminal, not a menu app, but is subject to change.
2. **Accountability first.** Every search, view, edit, and denied action is written to an audit log with the officer's badge and a timestamp.
3. **Least privilege.** Features are gated by clearance level.
4. **Zero dependencies.** Only the standard library (`sqlite3`, `hashlib`, `getpass`, `cmd`), so it runs anywhere Python 3 does.

---

## Quick start

```bash
python3 pdos.py
```

On first launch you are asked to create an administrator account (badge number, name, PIN) and can optionally load **fictional demo data**. Afterwards, log in with your badge and PIN. Three failed attempts lock the terminal.

The database is a local SQLite file, `cdata.db`, created automatically. To reset everything, delete it.

---

## Core concepts

### Subjects (people)
A subject record holds identifying details (name, DOB, sex, height, weight, address), aliases, and notes. From a subject you can reach their **criminal history** (offenses with charge, date, and disposition), **warrants**, **registered vehicles**, **linked cases**, and any **active BOLOs**.

### Warrants
Warrants are tied to a subject and have a type (ARREST, SEARCH, BENCH), an issue date, a description, and a status (ACTIVE, SERVED, RECALLED). Subjects with active warrants are flagged in search results.

### Vehicles
Plates map to a make, model, color, and owner. A vehicle can carry a flag such as `STOLEN-REPORTED`, which shows up on plate lookups.

### Cases
A case file (`C-0001`, `C-0002`, ...) has a title, type, lead officer, status, and summary. You can link subjects with a role (suspect, victim, witness, person of interest), attach reports and evidence, and add timestamped notes. Closing a case records a disposition, and a case can be exported to a plain-text file.

### Evidence and chain of custody
Each evidence item (`E-0001`, ...) belongs to a case and always has a current holder. Every handoff, such as from an officer to the lab, creates a new row in the custody log with the previous holder, the new holder, a time, and a reason. This history cannot be edited from within the system. Items that are released, returned, or destroyed can no longer be transferred.

### Incident reports
Reports (`R-0001`, ...) are multi-line narratives with a type, location, author, and an optional case link.

### BOLOs ("be on the lookout")
Short alerts, optionally tied to a subject. Active BOLOs are shown in red on that subject's profile.

### Audit log
Every action is recorded: logins (and failures), searches, views, edits, exports, and access denials. Admins can review it with `audit`.

---

## Access levels

| Level | Can do |
|-------|--------|
| **officer** | Search and view records, add subjects/offenses/vehicles, open cases, add notes, log and transfer evidence, file reports, issue BOLOs |
| **detective** | Everything above, plus issue and clear warrants, flag plates, close cases, export case files, change evidence status, clear BOLOs |
| **admin** | Everything above, plus create accounts and read the audit log |

---

## Command reference

Type `help` in the shell for the grouped list, or `help <command>` for one command.

| Group | Commands |
|-------|----------|
| Records | `search`, `view`, `plate`, `warrants`, `addperson`, `addrecord`, `addvehicle` |
| Cases | `newcase`, `cases`, `case`, `linkcase`, `casenote`, `closecase`, `export` |
| Evidence | `addevidence`, `evidence`, `transfer`, `evidstatus` |
| Reports & alerts | `newreport`, `reports`, `readreport`, `bolo`, `warrant`, `clearwarrant`, `flagplate` |
| System | `whoami`, `stats`, `passwd`, `clear`, `logout`, `adduser`, `audit` |

### Example session

```text
1001@pdos:~$ search kane
1001@pdos:~$ view 3
1001@pdos:~$ plate FAKE777
1001@pdos:~$ newcase
1001@pdos:~$ linkcase 2 3
1001@pdos:~$ addevidence 2
1001@pdos:~$ transfer E-0002
1001@pdos:~$ export 2
```

---

## How it's built

```
pdos.py
├── DB class         SQLite wrapper: schema, queries, login checks, demo seed data
├── PDOS(cmd.Cmd)    The command shell; each do_<name> method is one command
└── boot() / login() Boot banner, first-run setup, badge + PIN authentication
```

**Data model (SQLite):**

```
officers ─┐
persons ──┼── offenses
          ├── warrants
          ├── vehicles
          ├── case_subjects ── cases ──┬── case_notes
          │                            ├── evidence ── custody
          │                            └── reports
          └── bolos
audit  (written by every command)
```

**Security notes:**
- PINs are never stored. Each is salted and hashed with PBKDF2-SHA256 (200,000 iterations) and compared in constant time.
- All SQL uses parameterized queries.
- Clearance is checked inside each privileged command.

---

## Limitations

This is a simulation, so several things a real system needs are intentionally missing:

- Single local user session, with no networking and no multi-user concurrency
- The SQLite file is not encrypted (needs to be)
- The audit log is stored in the same database, so an admin with file access could alter it
- No fingerprint, photo, or biometric data (subject to change)
- Simple 4+ character PINs rather than real multi-factor authentication (possible, but not a priority)

---

## Ideas for extending it

- Command history and a `who`/`lock` command for sessions
- Backup and restore commands
- Court dates and case timelines
- Search filters (by date range, charge, or location)
- Report templates and a CSV export
- Role customization and per-case access restrictions

---

## Requirements

- Python 3.8 or newer
- Any terminal that supports ANSI colors (nearly all do; Windows 10+ terminals work)


Inspired by FarhaKousar1601/Criminal-DBMS; all code and data are original.