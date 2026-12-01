#!/usr/bin/env python3
"""PDOS: the operating-system layer of the CDATA terminal.   Run: python3 pdos.py

Strategy
  The records shell in database.py (class CDATA) is reused unchanged. This file
  subclasses it and adds three operating-system services:

  1. File system    A tree of folders and files kept in one table (fs_nodes) of the
                    same SQLite database. Every node has an owner badge and a
                    minimum clearance, so access control reuses the existing roles.
                    /cases, /people and /warrants are views of the live records,
                    like /proc in Linux: nothing is stored there. Each file is
                    built from the records tables when it is opened. `write` on a
                    case file adds a case note and `edit` changes one field of a
                    record, so the website shows the change too.
  2. Process table  Background programs are processes with a PID and a state
                    (READY, RUNNING, DONE, KILLED, FAILED). The table lives in
                    memory and is lost at logout, as in a real system.
  3. Scheduler      Four policies decide which READY process runs next. Round
                    robin gives each a fixed number of steps (the quantum) and
                    sends it to the back of the queue. First come first served,
                    shortest job first and priority each run one process to its
                    end, and differ only in the order they pick.

  It is a simulation and single-threaded on purpose. A program is a Python
  generator and each `yield` ends one step, so the scheduler can pause and resume
  it without threads. That keeps the one shared database connection safe.
"""
import functools
import itertools
import os
import re
import sqlite3
import sys
import textwrap
from collections import deque, namedtuple
from dataclasses import dataclass
from urllib.parse import quote

from database import BANNER, C, CDATA, DB, ROLES, boot, clear, login, now, table

HERE = os.path.dirname(os.path.abspath(__file__))

FS_SCHEMA = """
CREATE TABLE IF NOT EXISTS fs_nodes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER REFERENCES fs_nodes(id),   -- NULL only for the root folder
    name TEXT NOT NULL, is_dir INTEGER NOT NULL,
    owner TEXT NOT NULL, min_role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '', modified TEXT NOT NULL,
    UNIQUE(parent_id, name));
"""
NODE_COLUMNS = "id, parent_id, name, is_dir, owner, min_role, content, modified"
Node = namedtuple("Node", NODE_COLUMNS.replace(",", ""))

MAX_NAME = 255      # longest file or folder name
MAX_QUANTUM = 100   # largest time slice `sched` accepts
AUDIT_CHUNK = 50    # audit rows the auditreport program reads per step
SHELL_PID = 1
DEFAULT_PRIORITY = 5   # 1 runs first, 9 runs last
STATS_TABLES = ("persons", "offenses", "warrants", "vehicles", "officers", "audit")


class FsError(Exception):
    """A file-system request that cannot be carried out; the text is shown to the user."""


class NotFound(FsError):
    """The path names nothing. cp and mv need to tell this apart from other failures."""


def fs_command(command):
    """Print an FsError as a normal error line instead of crashing the shell."""
    @functools.wraps(command)   # keeps the docstring that `help` prints
    def run(self, line):
        try:
            return command(self, line)
        except FsError as error:
            print(f"{C.R}{error}{C.X}")
    return run


@dataclass
class Process:
    pid: int
    program: str
    state: str
    steps: object = None   # the paused generator; None for the shell itself
    priority: int = DEFAULT_PRIORITY
    size: int = 0          # steps the whole job needs, counted when it is spawned
    ran: int = 0           # steps of work done so far


class PDOS(CDATA):
    cwd_path = "/"   # CDATA.__init__ draws the prompt before the home folder exists
    record_dirs = {}   # folder id -> "cases", "people" or "warrants"; filled in __init__

    def __init__(self, db, badge, name, role):
        super().__init__(db, badge, name, role)
        db.con.executescript(FS_SCHEMA)
        root = db.q("SELECT id FROM fs_nodes WHERE parent_id IS NULL")
        self.root = root[0][0] if root else db.x(
            "INSERT INTO fs_nodes(parent_id,name,is_dir,owner,min_role,modified)"
            " VALUES(NULL,'',1,'system','officer',?)", (now(),)).lastrowid
        self.reports = self._ensure_dir(self.root, "reports", "system")
        # A record folder is mounted only when its tables exist: the case tables are
        # created by the web server, so a database used only from here has none.
        tables = {name for (name,) in db.q("SELECT name FROM sqlite_master WHERE type='table'")}
        self.has_cases = {"cases", "case_subjects", "case_notes"} <= tables
        self.record_dirs = {self._ensure_dir(self.root, kind, "system"): kind
                            for kind in self.RECORD_SQL if kind != "cases" or self.has_cases}
        self.homes = self._ensure_dir(self.root, "home", "system")
        self._make_homes()
        self.home = self._ensure_dir(self.homes, self._home_name(badge), badge)
        self.cwd = self.home
        self.cwd_path = self._path(self._node(self.cwd))
        self.set_prompt()
        self.procs = {SHELL_PID: Process(SHELL_PID, "shell", "RUNNING")}
        self.ready = deque()   # PIDs waiting for the CPU, in round-robin order

    def set_prompt(self):
        self.prompt = f"{C.G}{self.badge}@pdos{C.X}:{C.B}{self.cwd_path}{C.X}$ "

    # `help` alone prints the commands by job instead of cmd's alphabetical list.
    HELP_GROUPS = (
        ("FILES", "ls cd pwd cat write edit find mkdir cp mv rm chmod"),
        ("PROCESSES", "spawn ps kill"),
        ("SCHEDULER", "sched"),
        ("RECORDS", "search view plate warrants addperson addrecord addvehicle warrant clearwarrant flagplate"
                    " editperson editrecord rmrecord rmperson restore trash lookup import gendata"),
        ("ACCOUNTS", "adduser deluser whoami audit"),
        ("SYSTEM", "stats clear help logout"))

    def do_help(self, arg):
        """help [command] - list the commands by group, or explain one command."""
        if arg:
            return super().do_help(arg)
        print()
        for group, commands in self.HELP_GROUPS:
            lines = textwrap.wrap("  ".join(commands.split()), width=60)
            print(f"  {C.BOLD}{group:<11}{C.X}{lines[0]}")
            for line in lines[1:]:
                print(f"  {'':<11}{line}")
        print(f"\n{C.D}  Type help <command> for details, e.g. help sched{C.X}\n")

    # ------------------------------------------------------------ file system
    def _node(self, node_id):
        found = self.db.q(f"SELECT {NODE_COLUMNS} FROM fs_nodes WHERE id=?", (node_id,))
        if not found:   # another session removed the folder this one was standing in
            raise FsError("This folder no longer exists. Type 'cd' to go home.")
        return Node(*found[0])

    def _child(self, parent_id, name):
        if parent_id in self.record_dirs:
            return self._record(parent_id, name)
        found = self.db.q(f"SELECT {NODE_COLUMNS} FROM fs_nodes WHERE parent_id=? AND name=?",
                          (parent_id, name))
        return Node(*found[0]) if found else None

    def _ensure_dir(self, parent_id, name, owner):
        """Create a system folder on first use and return its id."""
        self.db.x("INSERT OR IGNORE INTO fs_nodes(parent_id,name,is_dir,owner,min_role,modified)"
                  " VALUES(?,?,1,?,'officer',?)", (parent_id, name, owner, now()))
        return self._child(parent_id, name).id

    @staticmethod
    def _home_name(badge):
        # A badge is free text. Percent-encoding keeps '/', '.' and '..' from being
        # read as path parts, and two different badges can never share a home.
        return quote(badge, safe="").replace(".", "%2E") or "%00"

    def _make_homes(self):
        """Give every account a home folder, including accounts made on the website."""
        for (badge,) in self.db.q("SELECT badge FROM officers"):
            self._ensure_dir(self.homes, self._home_name(badge), badge)

    def do_adduser(self, line):
        """adduser - create an officer account (admin). Its home folder appears in /home."""
        super().do_adduser(line)
        self._make_homes()

    def do_deluser(self, line):
        """deluser <badge> - delete an account and its home folder (admin). You cannot delete your own."""
        if not self.need("admin"): return
        a = self.args(line, 1)
        if not a: return
        badge = a[0]
        if badge == self.badge:   # so the system always keeps at least one admin
            print(f"{C.R}You cannot delete the account you are logged in with.{C.X}"); return
        if not self.db.q("SELECT 1 FROM officers WHERE badge=?", (badge,)):
            print(f"{C.R}No such badge: {badge}{C.X}"); return
        print(f"{C.Y}  This deletes account {badge} and everything in its home folder.{C.X}")
        if self.ask(f"Type {badge} to confirm") != badge:
            print(f"{C.Y}Cancelled. Nothing was deleted.{C.X}"); return
        home = self._child(self.homes, self._home_name(badge))
        with self.db.con:   # one transaction: the account and its folder go together
            self.db.con.execute("DELETE FROM officers WHERE badge=?", (badge,))
            if home:   # the folder and everything below it, in one statement
                self.db.con.execute(
                    "WITH RECURSIVE inside(id) AS (SELECT ? UNION ALL SELECT f.id FROM fs_nodes f"
                    " JOIN inside ON f.parent_id=inside.id) DELETE FROM fs_nodes WHERE id IN (SELECT id FROM inside)",
                    (home.id,))
        self.db.log(self.badge, f"DELETE user {badge}")
        print(f"{C.G}Account {badge} deleted.{C.X}")

    def _path(self, node):
        parts = []
        while node.parent_id is not None:
            parts.append(node.name)
            node = self._node(node.parent_id)
        return "/" + "/".join(reversed(parts))

    def _can_read(self, node):
        return node.owner == self.badge or self.level() >= ROLES.index(node.min_role)

    def _can_change(self, node):
        return node.owner == self.badge or self.role == "admin"

    def _deny(self, path):
        self.db.log(self.badge, f"DENIED file {path}")
        raise FsError(f"Permission denied: {path}")

    def _resolve(self, path):
        """Follow a path from the root ('/a/b') or from the current folder ('a/b', '..')."""
        node = self._node(self.root if path.startswith("/") else self.cwd)
        for part in path.split("/"):
            if part == "":
                continue
            if not node.is_dir:   # also stops 'file/..' and 'file/.'
                raise FsError(f"Not a directory: {path}")
            if part == ".":
                continue
            if part == "..":
                if node.parent_id is not None:   # the root is its own parent
                    node = self._node(node.parent_id)
                continue
            if not self._can_read(node):   # a locked folder also hides what is inside it
                self._deny(path)
            node = self._child(node.id, part)
            if node is None:
                raise NotFound(f"No such file or directory: {path}")
        if path.endswith("/") and not node.is_dir:   # 'file/' names a folder that is not there
            raise FsError(f"Not a directory: {path}")
        return node

    def _parent_and_name(self, path):
        """Split a path for a node that may not exist yet into its folder and its name."""
        head, _, name = path.rstrip("/").rpartition("/")
        if not name or name in (".", "..") or len(name) > MAX_NAME:
            raise FsError(f"Invalid name: {path}")
        parent = self._resolve(head or ("/" if path.startswith("/") else "."))
        if not parent.is_dir:
            raise FsError(f"Not a directory: {head}")
        # Home folders are made only at login, so nobody can prepare one for another badge.
        if parent.id == self.homes or not self._can_read(parent):
            self._deny(path)
        return parent, name

    def _save(self, parent, name, content, min_role=None):
        """Create a file or replace its content. A new file takes its folder's clearance.
        In /cases the text is added to the case as a note instead."""
        existing = self._child(parent.id, name)
        if parent.id in self.record_dirs:
            if existing is None or self.record_dirs[parent.id] != "cases":
                raise FsError("Only an existing case file accepts writes; the text becomes a case note")
            self.db.x("INSERT INTO case_notes(case_id,ts,badge,body) VALUES(?,?,?,?)",
                      (-existing.id, now(), self.badge, content))
            return
        if existing is None:
            self.db.x("INSERT INTO fs_nodes(parent_id,name,is_dir,owner,min_role,content,modified)"
                      " VALUES(?,?,0,?,?,?,?)",
                      (parent.id, name, self.badge, min_role or parent.min_role, content, now()))
            return
        if existing.is_dir:
            raise FsError(f"Is a directory: {name}")
        if not self._can_change(existing):
            self._deny(name)
        self.db.x("UPDATE fs_nodes SET content=?, modified=? WHERE id=?", (content, now(), existing.id))

    # ------------------------------------------------- records shown as files
    # A record file is never stored. Its Node is built on request and carries the
    # record's id as a negative number, which no stored node can have.
    @staticmethod
    def _record_name(row_id, label):
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40]
        return f"{row_id}-{slug}.txt" if slug else f"{row_id}.txt"

    # kind -> (query for id, label, owner, date; the id column to filter and sort by)
    RECORD_SQL = {
        "cases": ("SELECT id, COALESCE(title,''), COALESCE(lead,'system'), COALESCE(opened,'') FROM cases", "id"),
        "people": ("SELECT id, last||' '||first, 'system', COALESCE(created,'') FROM persons", "id"),
        "warrants": ("SELECT w.id, COALESCE(w.type,'')||' '||p.last||' '||p.first, COALESCE(w.issued_by,'system'),"
                     " COALESCE(w.issued,'') FROM warrants w JOIN persons p ON p.id=w.person_id", "w.id")}
    # kind -> (table, {field `edit` may change: must it be non-empty?}, clearance needed)
    EDITABLE = {
        "cases": ("cases", {"title": True, "type": True, "location": True, "summary": True, "tags": False,
                            "status": True}, "detective"),   # the case lead may also edit, except status
        "people": ("persons", {"address": False, "aliases": False, "notes": False, "height": False,
                               "weight": False, "status": True}, "officer"),
        "warrants": ("warrants", {"description": True, "status": True}, "detective")}
    STATUS_USAGE = {"cases": "status open   or   status closed <outcome>",
                    "people": "status removed   or   status active",
                    "warrants": "status active, status served   or   status recalled"}

    def _record_rows(self, kind, row_id=None):
        """(id, label, owner, date) of one record, or of all records of that kind."""
        sql, id_column = self.RECORD_SQL[kind]
        if row_id is None:
            return self.db.q(f"{sql} ORDER BY {id_column}")
        return self.db.q(f"{sql} WHERE {id_column}=?", (row_id,))

    def _record(self, dir_id, name):
        """The record behind a file name: the short '15' or the full '15-some-title.txt'."""
        kind = self.record_dirs[dir_id]
        number = re.match(r"[0-9]{1,9}", name)   # 9 digits always fit a database integer
        found = self._record_rows(kind, int(number.group())) if number else None
        if not found:
            return None
        row_id, label, owner, date = found[0]
        full_name = self._record_name(row_id, label)
        if name not in (str(row_id), full_name):
            return None
        text = {"cases": self._case_text, "people": self._person_text,
                "warrants": self._warrant_text}[kind](row_id)
        return Node(-row_id, dir_id, full_name, 0, owner, "officer", text, date)

    def _stored(self, node, path):
        """Refuse a change that only makes sense for a stored file."""
        if node.id < 0:
            raise FsError(f"{path} is a live record: read it with cat, change it with edit")

    @staticmethod
    def _block(heading, lines):
        return ["", heading] + (lines or ["  (none)"])

    def _case_text(self, case_id):
        title, kind, location, tags, status, lead, summary, opened, disposition = self.db.q(
            "SELECT title,type,location,tags,status,lead,summary,opened,disposition FROM cases WHERE id=?",
            (case_id,))[0]
        subjects = self.db.q("SELECT p.id, p.last||' '||p.first, cs.role, p.deleted FROM case_subjects cs"
                             " JOIN persons p ON p.id=cs.person_id WHERE cs.case_id=? ORDER BY p.id", (case_id,))
        notes = self.db.q("SELECT ts, badge, body FROM case_notes WHERE case_id=? ORDER BY id", (case_id,))
        return "\n".join(
            [f"CASE C-{case_id:04}  {title}",
             f"Type: {kind}   Location: {location}   Status: {status}",
             f"Lead: {lead}   Opened: {opened}   Disposition: {disposition or '-'}",
             f"Tags: {tags or '-'}"]
            + self._block("SUMMARY", [f"  {summary}"])
            # each subject is a path, so the person's own file is one cat away
            + self._block("SUBJECTS", [f"  {role:<19} /people/{self._record_name(person_id, name)}"
                                       + ("   REMOVED" if removed else "")   # hidden on the website, kept on the case
                                       for person_id, name, role, removed in subjects])
            + self._block("NOTES", [f"  {ts}  badge {badge}: {body}" for ts, badge, body in notes]))

    def _person_text(self, person_id):
        first, last, dob, sex, height, weight, address, aliases, notes, removed = self.db.q(
            "SELECT first,last,dob,sex,height,weight,address,aliases,notes,deleted FROM persons WHERE id=?",
            (person_id,))[0]
        warrants = self.db.q("SELECT id, type, status FROM warrants WHERE person_id=? ORDER BY id", (person_id,))
        offenses = self.db.q("SELECT date, charge, disposition FROM offenses"
                             " WHERE person_id=? AND deleted=0 ORDER BY date", (person_id,))
        vehicles = self.db.q("SELECT plate, color, make, model, flag FROM vehicles"
                             " WHERE owner_id=? ORDER BY plate", (person_id,))
        # a person in several cases gets one line per case, each a path into /cases
        cases = self.db.q("SELECT c.id, COALESCE(c.title,''), cs.role FROM case_subjects cs JOIN cases c"
                          " ON c.id=cs.case_id WHERE cs.person_id=? ORDER BY c.id",
                          (person_id,)) if self.has_cases else []
        return "\n".join(
            [f"SUBJECT #{person_id}  {last}, {first}",
             "Status: REMOVED (hidden on the website)" if removed else "Status: ACTIVE",
             f"DOB: {dob or '-'}   Sex: {sex or '-'}   Height: {height or '-'}   Weight: {weight or '-'}",
             f"Address: {address or '-'}", f"Aliases: {aliases or '-'}", f"Notes: {notes or '-'}"]
            + self._block("WARRANTS", [f"  {status:<19} /warrants/"
                                       + self._record_name(warrant_id, f"{kind or ''} {last} {first}")
                                       for warrant_id, kind, status in warrants])
            + self._block("OFFENSES", [f"  {date}  {charge}  ({disposition})"
                                       for date, charge, disposition in offenses])
            + self._block("VEHICLES", [f"  {plate}  {color} {make} {model}" + (f"  FLAG: {flag}" if flag else "")
                                       for plate, color, make, model, flag in vehicles])
            + self._block("CASES", [f"  {role:<19} /cases/{self._record_name(case_id, title)}"
                                    for case_id, title, role in cases]))

    def _warrant_text(self, warrant_id):
        kind, issued, status, issued_by, description, person_id, name = self.db.q(
            "SELECT w.type, w.issued, w.status, w.issued_by, w.description, p.id, p.last||' '||p.first"
            " FROM warrants w JOIN persons p ON p.id=w.person_id WHERE w.id=?", (warrant_id,))[0]
        return "\n".join(
            [f"WARRANT #{warrant_id}  {kind}",
             f"Status: {status}   Issued: {issued}   Issued by: {issued_by}",
             f"Subject: /people/{self._record_name(person_id, name)}"]
            + self._block("DESCRIPTION", [f"  {description}"]))

    def _erase_person(self, person_id):
        """Hard delete. The website can only hide a person (status removed); this is the
        one place a record leaves the database, so it needs an admin and a typed confirmation."""
        if not self.need("admin"):
            return
        print(f"{C.Y}  This erases subject #{person_id} with their offenses, warrants, vehicles and case links.{C.X}")
        if self.ask(f"Type {person_id} to confirm") != str(person_id):
            print(f"{C.Y}Cancelled. Nothing was removed.{C.X}")
            return
        owned = [("offenses", "person_id"), ("warrants", "person_id"), ("vehicles", "owner_id"), ("persons", "id")]
        if self.has_cases:
            owned.insert(0, ("case_subjects", "person_id"))
        with self.db.con:   # one transaction: everything goes, or nothing does
            for records, column in owned:   # the person row last: the others point at it
                self.db.con.execute(f"DELETE FROM {records} WHERE {column}=?", (person_id,))
        self.db.log(self.badge, f"ERASE person {person_id}")
        print(f"{C.G}Subject #{person_id} erased.{C.X}")

    def _destination(self, target, default_name):
        """Where cp or mv puts something: inside `target` when that is a folder, else at that path."""
        try:
            folder = self._resolve(target)
        except NotFound:
            return self._parent_and_name(target)
        if not folder.is_dir:
            return self._parent_and_name(target)
        # going back through the path applies the same folder checks as any other new file
        return self._parent_and_name(f"{self._path(folder).rstrip('/')}/{default_name}")

    # ------------------------------------------------------- file commands
    def do_pwd(self, line):
        """pwd - print the current folder."""
        print(f"  {self.cwd_path}")

    @fs_command
    def do_ls(self, line):
        """ls [path] - list a folder (default: the current one)."""
        a = self.args(line)
        if a is None: return
        node = self._resolve(a[0] if a else ".")
        if not self._can_read(node):
            self._deny(self._path(node))
        if node.id in self.record_dirs:   # one line per live record, no file is built
            rows = [(self._record_name(row_id, label), 0, owner, "officer", "-", date)
                    for row_id, label, owner, date in self._record_rows(self.record_dirs[node.id])]
        elif node.id < 0:
            rows = [(node.name, 0, node.owner, node.min_role, len(node.content), node.modified)]
        else:
            where = "parent_id=?" if node.is_dir else "id=?"
            # length() keeps file contents out of memory when only the size is shown
            rows = self.db.q("SELECT name, is_dir, owner, min_role, length(content), modified FROM fs_nodes"
                             f" WHERE {where} ORDER BY is_dir DESC, name", (node.id,))
        table([(name + "/" if is_dir else name, "dir" if is_dir else "file", owner, role,
                "-" if is_dir else size, modified) for name, is_dir, owner, role, size, modified in rows],
              ["NAME", "TYPE", "OWNER", "CLEARANCE", "SIZE", "MODIFIED"])

    @fs_command
    def do_cd(self, line):
        """cd [path] - change folder (default: your home folder)."""
        a = self.args(line)
        if a is None: return
        node = self._resolve(a[0]) if a else self._node(self.home)
        if not node.is_dir:
            raise FsError(f"Not a directory: {a[0]}")
        if not self._can_read(node):
            self._deny(self._path(node))
        self.cwd, self.cwd_path = node.id, self._path(node)
        self.set_prompt()

    @fs_command
    def do_mkdir(self, line):
        """mkdir <path> - create a folder. It takes the clearance of the folder it is in."""
        a = self.args(line, 1)
        if not a: return
        parent, name = self._parent_and_name(a[0])
        if parent.id in self.record_dirs:
            raise FsError(f"{self._path(parent)} shows live records and cannot hold folders")
        if self._child(parent.id, name):
            raise FsError(f"Already exists: {a[0]}")
        self.db.x("INSERT INTO fs_nodes(parent_id,name,is_dir,owner,min_role,modified) VALUES(?,?,1,?,?,?)",
                  (parent.id, name, self.badge, parent.min_role, now()))
        self.db.log(self.badge, f"MKDIR {self._path(parent).rstrip('/')}/{name}")
        print(f"{C.G}Folder created.{C.X}")

    @fs_command
    def do_write(self, line):
        """write <path> [text] - create a file, or replace one you own. On a file in /cases it adds a case note.
        Leave the text out and you are asked for it."""
        a = self.args(line, 1)
        if not a: return
        if a[0].endswith("/"):
            raise FsError(f"Is a directory: {a[0]}")
        parent, name = self._parent_and_name(a[0])
        text = " ".join(a[1:]) if len(a) > 1 else self.ask("Text")
        if not text:
            print(f"{C.Y}Nothing to save.{C.X}")
            return
        self._save(parent, name, text)
        self.db.log(self.badge, f"WRITE {self._path(parent).rstrip('/')}/{name}")
        print(f"{C.G}Saved.{C.X}")

    @fs_command
    def do_cat(self, line):
        """cat <path> - print a file. /cases/<number>, /people/<number> and /warrants/<number> print the live record."""
        a = self.args(line, 1)
        if not a: return
        node = self._resolve(a[0])
        if node.is_dir:
            raise FsError(f"Is a directory: {a[0]}")
        if not self._can_read(node):
            self._deny(self._path(node))
        self.db.log(self.badge, f"READ {self._path(node)}")
        print(node.content)

    @fs_command
    def do_edit(self, line):
        """edit <record> <field> <new text> - change one field of a live record, e.g. edit /cases/15 title New title.
        Cases: title, type, location, summary, tags, status (open, or closed <outcome>).
        People: address, aliases, notes, height, weight, status (removed hides them on the website, active brings them back).
        Warrants: description, status (active, served or recalled)."""
        a = self.args(line, 3)
        if not a: return
        node = self._resolve(a[0])
        if node.id >= 0:
            raise FsError("edit changes records in /cases, /people and /warrants; use write for your own files")
        kind = self.record_dirs[node.parent_id]
        table_name, fields, role = self.EDITABLE[kind]
        field, value = a[1].lower(), " ".join(a[2:]).strip()
        if field not in fields:
            raise FsError(f"Fields you can edit here: {', '.join(fields)}")
        if fields[field] and not value:
            raise FsError(f"{field} cannot be empty")
        if field == "status":
            # A closed case always carries its outcome. A removed person is only hidden
            # (soft delete), never erased here. Both changes need a detective, even
            # for the case lead: these are the website's rules.
            word, _, outcome = value.partition(" ")
            word = word.upper()
            if kind == "cases" and word in ("OPEN", "OPENED"):
                status, change, values = "OPEN", "status='OPEN', disposition=NULL", ()
            elif kind == "cases" and word in ("CLOSE", "CLOSED") and outcome.strip():
                status, change, values = "CLOSED", "status='CLOSED', disposition=?", (outcome.strip(),)
            elif kind == "people" and word == "ACTIVE":
                status, change, values = "ACTIVE", "deleted=0", ()
            elif kind == "people" and word in ("REMOVE", "REMOVED"):
                status, change, values = "REMOVED", "deleted=1", ()
            elif kind == "warrants" and word in ("ACTIVE", "SERVED", "RECALLED") and not outcome:
                status, change, values = word, "status=?", (word,)
            else:
                raise FsError(f"Use: {self.STATUS_USAGE[kind]}")
            if not self.need("detective"):
                return
            self.db.x(f"UPDATE {table_name} SET {change} WHERE id=?", (*values, -node.id))
            self.db.log(self.badge, f"EDIT {self._path(node)} status -> {status}")
            print(f"{C.G}Status is now {status}.{C.X}")
            return
        if not (kind == "cases" and node.owner == self.badge) and not self.need(role):
            return
        if field == "tags":   # same spelling rule as the website: lower case, dashes, no repeats
            value = ",".join(sorted({tag.strip().lower().replace(" ", "-") for tag in value.split(",") if tag.strip()}))
        # table and field come from EDITABLE above, never from what the user typed
        self.db.x(f"UPDATE {table_name} SET {field}=? WHERE id=?", (value, -node.id))
        self.db.log(self.badge, f"EDIT {self._path(node)} {field}")
        print(f"{C.G}Updated.{C.X}")

    @fs_command
    def do_find(self, line):
        """find <folder> <text> - list the files in a folder that contain the text as a whole word,
        e.g. find /cases open   or   find /people Brookhaven. Upper and lower case count as the same."""
        a = self.args(line, 2)
        if not a: return
        folder = self._resolve(a[0])
        path = self._path(folder)
        if not folder.is_dir:
            raise FsError(f"Not a directory: {a[0]}")
        if not self._can_read(folder):
            self._deny(path)
        if folder.id in self.record_dirs:
            names = [self._record_name(row_id, label)
                     for row_id, label, _, _ in self._record_rows(self.record_dirs[folder.id])]
        else:
            names = [name for (name,) in self.db.q(
                "SELECT name FROM fs_nodes WHERE parent_id=? AND is_dir=0 ORDER BY name", (folder.id,))]
        # A whole word, so "open" finds Status: OPEN but not the "Opened:" label every case has.
        wanted = re.compile(rf"(?<!\w){re.escape(' '.join(a[1:]))}(?!\w)", re.IGNORECASE)
        files = [self._child(folder.id, name) for name in names]
        hits = [(f.name, f.owner, f.min_role, len(f.content), f.modified) for f in files
                if self._can_read(f) and wanted.search(f"{f.name}\n{f.content}")]
        self.db.log(self.badge, f"FIND in {path} ({len(hits)} of {len(files)} files)")
        table(hits, ["NAME", "OWNER", "CLEARANCE", "SIZE", "MODIFIED"])

    @fs_command
    def do_cp(self, line):
        """cp <file> <target> - copy a file. Copying a record, e.g. cp /cases/15 . , saves a snapshot of it."""
        a = self.args(line, 2)
        if not a: return
        source = self._resolve(a[0])
        if source.is_dir:
            raise FsError("cp copies files, not folders")
        if not self._can_read(source):
            self._deny(self._path(source))
        parent, name = self._destination(a[1], source.name)
        # the copy never needs less clearance than the original did
        self._save(parent, name, source.content, max(source.min_role, parent.min_role, key=ROLES.index))
        self.db.log(self.badge, f"COPY {self._path(source)} -> {self._path(parent).rstrip('/')}/{name}")
        print(f"{C.G}Copied.{C.X}")

    @fs_command
    def do_mv(self, line):
        """mv <path> <target> - move or rename a file or folder you own."""
        a = self.args(line, 2)
        if not a: return
        source = self._resolve(a[0])
        path = self._path(source)
        self._stored(source, path)
        if source.owner == "system" or source.parent_id in (None, self.homes):
            raise FsError(f"Cannot move {path}: it is in use by the system")
        if not self._can_change(source):
            self._deny(path)
        parent, name = self._destination(a[1], source.name)
        if parent.id in self.record_dirs:
            raise FsError(f"{self._path(parent)} shows live records and cannot hold other files")
        if self._child(parent.id, name):
            raise FsError(f"Already exists: {a[1]}")
        above = parent   # a folder moved below itself would be cut off from the root
        while above.id != source.id and above.parent_id is not None:
            above = self._node(above.parent_id)
        if above.id == source.id:
            raise FsError("Cannot move a folder into itself")
        self.db.x("UPDATE fs_nodes SET parent_id=?, name=?, modified=? WHERE id=?",
                  (parent.id, name, now(), source.id))
        self.db.log(self.badge, f"MOVE {path} -> {self._path(parent).rstrip('/')}/{name}")
        print(f"{C.G}Moved.{C.X}")
        self.cwd_path = self._path(self._node(self.cwd))   # the current folder may have moved with it
        self.set_prompt()

    @fs_command
    def do_rm(self, line):
        """rm <path> - delete a file or an empty folder (owner or admin).
        rm /people/<number> erases that person for good (admin, asks you to confirm)."""
        a = self.args(line, 1)
        if not a: return
        node = self._resolve(a[0])
        path = self._path(node)
        if node.id < 0 and self.record_dirs[node.parent_id] == "people":
            return self._erase_person(-node.id)
        self._stored(node, path)
        # Home folders stay: a session that is logged in may be standing in one.
        if node.owner == "system" or node.id == self.cwd or node.parent_id == self.homes:
            raise FsError(f"Cannot remove {path}: it is in use by the system")
        if not self._can_change(node):
            self._deny(path)
        if self.db.q("SELECT 1 FROM fs_nodes WHERE parent_id=? LIMIT 1", (node.id,)):
            raise FsError(f"Folder not empty: {path}")
        self.db.x("DELETE FROM fs_nodes WHERE id=?", (node.id,))
        self.db.log(self.badge, f"RM {path}")
        print(f"{C.G}Removed.{C.X}")

    @fs_command
    def do_chmod(self, line):
        """chmod <path> <officer|detective|admin> - set the clearance needed to read (owner or admin)."""
        a = self.args(line, 2)
        if not a: return
        node = self._resolve(a[0])
        if a[1] not in ROLES:
            raise FsError(f"Clearance must be one of: {', '.join(ROLES)}")
        self._stored(node, self._path(node))
        if node.owner == "system" or not self._can_change(node):
            self._deny(self._path(node))
        self.db.x("UPDATE fs_nodes SET min_role=?, modified=? WHERE id=?", (a[1], now(), node.id))
        self.db.log(self.badge, f"CHMOD {self._path(node)} -> {a[1]}")
        print(f"{C.G}Updated.{C.X}")

    # ---------------------------------------------- programs (run as processes)
    # Each program is a generator: one `yield` ends one step of work, which is
    # where the scheduler may switch to another process. Its final step saves the
    # result as a file in /reports, so the three services meet in one place.
    def _report(self, program, lines, min_role="officer"):
        folder = self._node(self.reports)
        number = 1   # the lowest free number: short to type, and never reuses a name in use
        while self._child(folder.id, f"{program}-{number}.txt"):
            number += 1
        name = f"{program}-{number}.txt"
        self._save(folder, name, "\n".join(lines), min_role)
        self.db.log(self.badge, f"WRITE /reports/{name}")

    def _warrantscan(self):
        """List every active warrant. One step per warrant."""
        lines = []
        for warrant_id, subject, kind, issued in self.db.q(
                "SELECT w.id, p.last||', '||p.first, w.type, w.issued FROM warrants w"
                " JOIN persons p ON p.id=w.person_id WHERE w.status='ACTIVE' ORDER BY w.id"):
            lines.append(f"#{warrant_id}  {subject}  {kind}  issued {issued}")
            yield
        self._report("warrantscan", lines or ["No active warrants."])

    def _casescan(self):
        """List every open case. One step per case."""
        lines = []
        for case_id, title, kind, location, opened in self.db.q(
                "SELECT id, title, type, location, opened FROM cases WHERE status='OPEN' ORDER BY id"):
            lines.append(f"C-{case_id:04}  {title}  {kind}  {location}  opened {opened}")
            yield
        self._report("casescan", lines or ["No open cases."])

    def _peoplescan(self):
        """List every person, marking the ones hidden on the website. One step per person."""
        lines = []
        for person_id, name, removed in self.db.q(
                "SELECT id, last||', '||first, deleted FROM persons ORDER BY id"):
            lines.append(f"#{person_id}  {name}" + ("  REMOVED" if removed else ""))
            yield
        self._report("peoplescan", lines or ["No people on file."])

    def _statsreport(self):
        """Count the rows of each records table. One step per table."""
        lines = []
        for records in STATS_TABLES:
            lines.append(f"{records:<10}{self.db.q(f'SELECT COUNT(*) FROM {records}')[0][0]}")
            yield
        self._report("statsreport", lines)

    def _auditreport(self):
        """Count audit entries per badge. One step per AUDIT_CHUNK rows, so a long log
        is read in slices and never loaded whole."""
        counts, last_id = {}, 0
        while True:
            chunk = self.db.q("SELECT id, badge FROM audit WHERE id>? ORDER BY id LIMIT ?",
                              (last_id, AUDIT_CHUNK))
            if not chunk:
                break
            for last_id, badge in chunk:
                counts[badge] = counts.get(badge, 0) + 1
            yield
        ranked = sorted(counts.items(), key=lambda item: -item[1])
        self._report("auditreport", [f"{badge:<12}{n}" for badge, n in ranked], "admin")

    # program name -> (generator method, clearance needed to start it, query for its work steps)
    PROGRAMS = {
        "warrantscan": (_warrantscan, "officer", "SELECT COUNT(*) FROM warrants WHERE status='ACTIVE'"),
        "casescan": (_casescan, "officer", "SELECT COUNT(*) FROM cases WHERE status='OPEN'"),
        "peoplescan": (_peoplescan, "officer", "SELECT COUNT(*) FROM persons"),
        "statsreport": (_statsreport, "officer", f"SELECT {len(STATS_TABLES)}"),
        "auditreport": (_auditreport, "admin", f"SELECT (COUNT(*) + {AUDIT_CHUNK - 1}) / {AUDIT_CHUNK} FROM audit")}
    # policy name -> (title, what READY processes are sorted by; None keeps arrival order)
    SCHEDULERS = {
        "rr": ("Round robin", None),
        "fcfs": ("First come, first served", None),
        "sjf": ("Shortest job first", lambda process: process.size - process.ran),
        "priority": ("Priority", lambda process: process.priority)}

    # ------------------------------------------------- processes and scheduler
    def do_spawn(self, line):
        """spawn <program> [priority] - start a background process. Priority runs from 1 (first) to 9 (last), default 5.
        Programs: warrantscan, casescan, peoplescan, statsreport, auditreport (admin)."""
        a = self.args(line, 1)
        if not a: return
        if a[0] not in self.PROGRAMS:
            print(f"{C.R}No such program. Choose from: {', '.join(self.PROGRAMS)}{C.X}"); return
        if len(a) > 1 and not (a[1].isdecimal() and 1 <= int(a[1]) <= 9):
            print(f"{C.R}Priority must be a whole number from 1 (first) to 9 (last).{C.X}"); return
        if a[0] == "casescan" and not self.has_cases:
            print(f"{C.R}casescan needs the case tables, which the website creates.{C.X}"); return
        program, role, steps_query = self.PROGRAMS[a[0]]
        if not self.need(role): return
        pid = max(self.procs) + 1
        size = self.db.q(steps_query)[0][0] + 1   # + the step that saves the report
        self.procs[pid] = Process(pid, a[0], "READY", program(self),
                                  int(a[1]) if len(a) > 1 else DEFAULT_PRIORITY, size)
        self.ready.append(pid)
        self.db.log(self.badge, f"SPAWN {a[0]} (pid {pid})")
        print(f"{C.G}Process {pid} is READY. Type 'sched' to run the queue.{C.X}")

    def do_ps(self, line):
        """ps - list this session's processes. SIZE is the steps the job needs, RAN the steps done."""
        table([(p.pid, self.badge, p.program, p.state) + (("-", "-") if p.steps is None else (p.priority, p.size))
               + (p.ran,) for p in self.procs.values()],
              ["PID", "OWNER", "PROGRAM", "STATE", "PRIORITY", "SIZE", "RAN"])

    def do_kill(self, line):
        """kill <pid> - stop a process that is waiting to run."""
        a = self.args(line, 1)
        if not a: return
        process = self.procs.get(int(a[0])) if a[0].isdecimal() else None   # isdigit() lets '²' through to int()
        if process is None:
            print(f"{C.R}No such process: {a[0]}{C.X}"); return
        if process.pid == SHELL_PID:
            print(f"{C.R}Cannot kill the shell. Use 'logout'.{C.X}"); return
        if process.state != "READY":
            print(f"{C.Y}Process {process.pid} is already {process.state}.{C.X}"); return
        process.steps.close()
        process.state = "KILLED"
        self.ready.remove(process.pid)
        self.db.log(self.badge, f"KILL pid {process.pid}")
        print(f"{C.G}Process {process.pid} killed.{C.X}")

    def do_sched(self, line):
        """sched [rr [quantum] | fcfs | sjf | priority] - run all READY processes.
        rr (the default): round robin, each process gets <quantum> steps per turn (default 2).
        fcfs: first come, first served. sjf: shortest job first. priority: lowest number first.
        The last three run one process to its end before starting the next."""
        a = self.args(line)
        if a is None: return
        policy = a.pop(0).lower() if a and a[0].lower() in self.SCHEDULERS else "rr"
        quantum = 2 if policy == "rr" else None   # None: no time slice, a process runs to its end
        if a:
            if policy != "rr" or len(a) > 1 or not (a[0].isdecimal() and 1 <= int(a[0]) <= MAX_QUANTUM):
                print(f"{C.R}Use: sched [rr [quantum] | fcfs | sjf | priority]. "
                      f"Quantum must be a whole number from 1 to {MAX_QUANTUM}.{C.X}"); return
            quantum = int(a[0])
        if not self.ready:
            print(f"{C.D}  (no READY processes; start one with 'spawn'){C.X}"); return
        title, sort_key = self.SCHEDULERS[policy]
        if sort_key:   # ties keep arrival order, which is the PID order
            self.ready = deque(sorted(self.ready, key=lambda pid: (sort_key(self.procs[pid]), pid)))
        self.db.log(self.badge, f"SCHED {policy} ({len(self.ready)} processes)")
        print(f"  {title}" + (f", quantum {quantum}" if quantum else ""))
        print(f"{C.BOLD}  TIME  PID  PROGRAM       RAN  THEN{C.X}")
        clock = 0
        while self.ready:
            process = self.procs[self.ready.popleft()]
            process.state, used = "RUNNING", 0
            try:
                for _ in range(quantum) if quantum else itertools.count():
                    next(process.steps)
                    used += 1
                process.state = "READY"          # slice used up: back of the queue
                self.ready.append(process.pid)
            except StopIteration:
                used += 1                        # the last step saved the report
                process.state = "DONE"
            except (FsError, sqlite3.Error) as error:   # one failed program must not stop the rest
                process.state = "FAILED"
                print(f"{C.R}  pid {process.pid} failed: {error}{C.X}")
            process.ran += used
            print(f"  {clock:<4}  {process.pid:<3}  {process.program:<12}  {used:<3}  {process.state}")
            clock += used
        print(f"{C.D}  Queue empty after {clock} steps. Results are in /reports.{C.X}")


def main():
    db = DB(os.path.join(HERE, "cdata.db"))   # the same database the web server uses
    boot(db)
    session = login(db)
    if not session:
        print(f"{C.R}Too many failed attempts. Terminal locked.{C.X}")
        sys.exit(1)
    badge, name, role = session
    clear()
    print(BANNER)
    print(f"Welcome, {C.BOLD}{name}{C.X} ({role}). Type 'help' for commands.\n")
    PDOS(db, badge, name, role).cmdloop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nTerminal terminated.")
