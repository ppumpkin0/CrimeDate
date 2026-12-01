import cmd
import hashlib
import getpass
import json
import os
import re
import secrets
import shlex
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import mockdata
from datetime import datetime, date


HERE = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.environ.get("CDATA_DB") or os.path.join(HERE, "cdata.db")
ROLES = ("officer", "detective", "admin")  



# database
SCHEMA = """
CREATE TABLE IF NOT EXISTS officers(
    badge TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
    salt TEXT NOT NULL, pin_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS persons(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    first TEXT NOT NULL, last TEXT NOT NULL, dob TEXT, sex TEXT,
    height TEXT, weight TEXT, address TEXT, aliases TEXT, notes TEXT,
    created TEXT);
CREATE TABLE IF NOT EXISTS offenses(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL REFERENCES persons(id),
    date TEXT, charge TEXT, disposition TEXT, filed_by TEXT);
CREATE TABLE IF NOT EXISTS warrants(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL REFERENCES persons(id),
    type TEXT, issued TEXT, description TEXT,
    status TEXT DEFAULT 'ACTIVE', issued_by TEXT);
CREATE TABLE IF NOT EXISTS vehicles(
    plate TEXT PRIMARY KEY, make TEXT, model TEXT, color TEXT,
    owner_id INTEGER REFERENCES persons(id), flag TEXT);
CREATE TABLE IF NOT EXISTS audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, badge TEXT, action TEXT);
CREATE TABLE IF NOT EXISTS api_cache(
    key TEXT PRIMARY KEY, fetched TEXT, payload TEXT);
"""

#db gaurds
MIGRATIONS = [
    ("persons",  "nationality", "TEXT"),
    ("persons",  "source",      "TEXT DEFAULT 'LOCAL'"),
    ("persons",  "ext_id",      "TEXT"),
    ("persons",  "deleted",     "INTEGER DEFAULT 0"),
    ("offenses", "source",      "TEXT DEFAULT 'LOCAL'"),
    ("offenses", "deleted",     "INTEGER DEFAULT 0"),
]


def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()


class DB:
    def __init__(self, path=DB_FILE):
        self.con = sqlite3.connect(path)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.executescript(SCHEMA)
        self.migrate()

    def migrate(self):
        for table_name, col, ddl in MIGRATIONS:
            cols = {r[1] for r in self.con.execute(f"PRAGMA table_info({table_name})")}
            if col not in cols:
                self.con.execute(f"ALTER TABLE {table_name} ADD COLUMN {col} {ddl}")
        self.con.commit()

    def q(self, sql, args=()):
        return self.con.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        cur = self.con.execute(sql, args)
        self.con.commit()
        return cur

    def log(self, badge, action):
        self.x("INSERT INTO audit(ts,badge,action) VALUES(?,?,?)", (now(), badge, action))

    def add_officer(self, badge, name, role, pin):
        salt = secrets.token_hex(8)
        self.x("INSERT INTO officers VALUES(?,?,?,?,?)",
               (badge, name, role, salt, hash_pin(pin, salt)))

    def check_login(self, badge, pin):
        r = self.q("SELECT name, role, salt, pin_hash FROM officers WHERE badge=?", (badge,))
        if r and secrets.compare_digest(r[0][3], hash_pin(pin, r[0][2])):
            return r[0][0], r[0][1]
        return None

    # ---- fictional data
    def seed_generated(self, n=25, seed=2026):
        """Insert n generated fictional people (see mockdata.py)."""
        for p in mockdata.generate_people(n, seed, plate_prefix="MOCK"):
            cur = self.x(
                "INSERT INTO persons(first,last,dob,sex,height,weight,nationality,"
                "address,aliases,notes,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (p["first"], p["last"], p["dob"], p["sex"], p["height"], p["weight"],
                 p["nationality"], p["address"], p["aliases"], p["notes"], now()))
            pid = cur.lastrowid
            for d, charge, disp in p["offenses"]:
                self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by)"
                       " VALUES(?,?,?,?,'SEED')", (pid, d, charge, disp))
            if p["warrant"]:
                wtype, issued, desc = p["warrant"]
                self.x("INSERT INTO warrants(person_id,type,issued,description,issued_by)"
                       " VALUES(?,?,?,?,'SEED')", (pid, wtype, issued, desc))
            if p["vehicle"]:
                plate, make, model, color, flag = p["vehicle"]
                self.x("INSERT OR IGNORE INTO vehicles(plate,make,model,color,owner_id,flag)"
                       " VALUES(?,?,?,?,?,?)", (plate, make, model, color, pid, flag))

    def seed_demo(self):
        """Hand-written fictional records plus a generated batch."""
        if self.q("SELECT 1 FROM persons LIMIT 1"):
            return
        people = [
            ("Marcus", "Hale", "1988-03-14", "M", "6'0\"", "185", "American", "412 Birch Ln, Springfield", "Marc, M. Hale", "Known associate of case #2291"),
            ("Dana", "Whitfield", "1992-07-02", "F", "5'6\"", "140", "Canadian", "88 Orchard Ave, Springfield", "", ""),
            ("Victor", "Kane", "1979-11-30", "M", "5'10\"", "200", "American", "17 Mill Rd, Shelbyville", "Vic", "Caution: prior flight from officers"),
        ]
        for p in people:
            self.x("INSERT INTO persons(first,last,dob,sex,height,weight,nationality,address,aliases,notes,created)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (*p, now()))
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(1,'2019-05-11','Petty theft','Convicted - probation','SEED')")
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(3,'2015-09-02','Reckless driving','Convicted - fine','SEED')")
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(3,'2021-01-20','Evading police','Pending','SEED')")
        self.x("INSERT INTO warrants(person_id,type,issued,description,issued_by) VALUES(3,'ARREST','2021-02-01','Failure to appear - evading police','SEED')")
        self.x("INSERT INTO vehicles VALUES('DEMO123','Ford','Focus','Blue',1,NULL)")
        self.x("INSERT INTO vehicles VALUES('FAKE777','Honda','Civic','Black',3,'STOLEN-REPORTED')")
        self.seed_generated(25)

#style

class C:
    G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[94m"
    D = "\033[2m"; BOLD = "\033[1m"; X = "\033[0m"


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def clear():
    os.system("cls" if os.name == "nt" else "clear")


def valid_date(s):
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def table(rows, headers):
    """Print a simple aligned text table."""
    if not rows:
        print(f"{C.D}  (no results){C.X}")
        return
    rows = [[str(c) if c is not None else "" for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print(f"{C.BOLD}{line}{C.X}")
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))


#external src

class ExternalSource:
    """Adapter for one remote records API. Swap this class to change vendors.

    Everything vendor-specific lives in _get() and _normalize(); the rest of
    the system only ever sees our own record shape. Responses are cached in
    SQLite (api_cache) with a short TTL, because warrant status goes stale fast.
    """
    TTL = 15 * 60  # seconds

    def __init__(self, db):
        self.db = db
        self.base = (os.environ.get("CDATA_API_URL") or "").rstrip("/")
        self.key = os.environ.get("CDATA_API_KEY")   # never hardcode keys
        self.timeout = 8

    @property
    def configured(self):
        return bool(self.base and self.key)

    def _get(self, path, params):
        url = f"{self.base}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {self.key}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r)

    @staticmethod
    def _normalize(raw):
        """Vendor fields -> our schema. Malformed entries are skipped."""
        out = []
        for p in raw.get("results", []):
            try:
                out.append({
                    "ext_id": str(p["id"]),
                    "first": p["givenName"], "last": p["surname"],
                    "dob": p.get("birthDate"), "address": p.get("lastKnownAddress"),
                    "offenses": [{"date": o.get("offenseDate"),
                                  "charge": o.get("description", "Unknown"),
                                  "disposition": o.get("outcome", "Unknown")}
                                 for o in p.get("offenses", [])],
                })
            except (KeyError, TypeError, AttributeError):
                continue
        return out

    def search_person(self, first, last, dob=None):
        """Return (results, retrieved_at, from_cache)."""
        key = f"person|{first.lower()}|{last.lower()}|{dob or ''}"
        row = self.db.q("SELECT fetched, payload FROM api_cache WHERE key=?", (key,))
        if row:
            age = (datetime.now() - datetime.fromisoformat(row[0][0])).total_seconds()
            if age < self.TTL:
                return json.loads(row[0][1]), row[0][0], True
        params = {"first": first, "last": last}
        if dob:
            params["dob"] = dob
        results = self._normalize(self._get("/v1/persons", params))
        ts = now()
        self.db.x("INSERT OR REPLACE INTO api_cache(key,fetched,payload) VALUES(?,?,?)",
                  (key, ts, json.dumps(results)))
        return results, ts, False
    
# shell

AGE_SQL = "CAST((julianday('now') - julianday(p.dob)) / 365.25 AS INTEGER)"
class CDATA(cmd.Cmd):
    def __init__(self, db, badge, name, role):
        super().__init__()
        self.db, self.badge, self.name, self.role = db, badge, name, role
        self.last_ext = None
        self.set_prompt()

    def set_prompt(self):
        self.prompt = f"{C.G}{self.badge}@pdos{C.X}:{C.B}~{C.X}$ "

    # assist
    def level(self):
        return ROLES.index(self.role)

    def need(self, role):
        if self.level() < ROLES.index(role):
            print(f"{C.R}ACCESS DENIED: requires '{role}' clearance.{C.X}")
            self.db.log(self.badge, f"DENIED (needs {role})")
            return False
        return True

    def args(self, line, n=0):
        try:
            a = shlex.split(line)
        except ValueError as e:
            print(f"{C.R}Parse error: {e}{C.X}")
            return None
        if len(a) < n:
            print(f"{C.Y}Missing arguments. Type 'help' for usage.{C.X}")
            return None
        return a

    def ask(self, label, default=""):
        v = input(f"  {label}{f' [{default}]' if default else ''}: ").strip()
        return v or default

    def pid(self, s):
        if not s.isdigit() or not self.db.q("SELECT 1 FROM persons WHERE id=?", (s,)):
            print(f"{C.R}No such person ID: {s}{C.X}")
            return None
        return int(s)

    def emptyline(self):
        pass

    def default(self, line):
        print(f"{C.R}pdos: command not found: {line.split()[0]}{C.X}  (try 'help')")
   

    def level(self):
        return ROLES.index(self.role)

    def need(self, role):
        if self.level() < ROLES.index(role):
            print(f"{C.R}ACCESS DENIED: requires '{role}' clearance.{C.X}")
            self.db.log(self.badge, f"DENIED (needs {role})")
            return False
        return True

    def args(self, line, n=0):
        try:
            a = shlex.split(line)
        except ValueError as e:
            print(f"{C.R}Parse error: {e}{C.X}")
            return None
        if len(a) < n:
            print(f"{C.Y}Missing arguments. Type 'help' for usage.{C.X}")
            return None
        return a

    def ask(self, label, default=""):
        v = input(f"  {label}{f' [{default}]' if default else ''}: ").strip()
        return v or default

    def ask_edit(self, label, current):
        """Enter keeps the current value; '-' clears it."""
        v = input(f"  {label} [{current or ''}]: ").strip()
        return "" if v == "-" else (v or current or "")

    def confirm(self, prompt):
        return input(f"  {prompt} (yes/no): ").strip().lower() == "yes"

    def pid(self, s):
        if not s.isdigit() or not self.db.q("SELECT 1 FROM persons WHERE id=? AND deleted=0", (s,)):
            print(f"{C.R}No such person ID: {s}{C.X}")
            return None
        return int(s)

    def emptyline(self):
        pass

    def default(self, line):
        print(f"{C.R}pdos: command not found: {line.split()[0]}{C.X}  (try 'help')")


    # lookup
    def do_search(self, line):
        """search [terms] [--sex M|F] [--age 25-40] [--charge txt] [--nationality txt] [--warrant] [--source LOCAL|EXT]
        Find people. Terms match name, alias, or DOB; filters combine with AND."""
        a = self.args(line)
        if a is None: return
        terms, f, i = [], {}, 0
        while i < len(a):
            t = a[i]
            if t == "--warrant":
                f["warrant"] = True; i += 1
            elif t in ("--sex", "--age", "--charge", "--nationality", "--source"):
                if i + 1 >= len(a):
                    print(f"{C.Y}{t} needs a value.{C.X}"); return
                f[t[2:]] = a[i + 1]; i += 2
            elif t.startswith("--"):
                print(f"{C.R}Unknown filter {t}. Type 'help search'.{C.X}"); return
            else:
                terms.append(t); i += 1
        if not terms and not f:
            print(f"{C.Y}Give a search term or at least one filter.{C.X}"); return

        where, params = ["p.deleted=0"], []
        if terms:
            term = f"%{' '.join(terms)}%"
            where.append("(p.first LIKE ? OR p.last LIKE ? OR p.aliases LIKE ? OR p.dob LIKE ?"
                         " OR p.first||' '||p.last LIKE ?)")
            params += [term] * 5
        if "sex" in f:
            where.append("UPPER(p.sex)=?"); params.append(f["sex"].upper())
        if "age" in f:
            m = re.fullmatch(r"(\d+)(?:-(\d+))?", f["age"])
            if not m:
                print(f"{C.R}--age takes N or N-M (e.g. 25-40).{C.X}"); return
            lo, hi = int(m[1]), int(m[2] or m[1])
            where.append(f"{AGE_SQL} BETWEEN ? AND ?"); params += [lo, hi]
        if "charge" in f:
            where.append("EXISTS (SELECT 1 FROM offenses o WHERE o.person_id=p.id"
                         " AND o.deleted=0 AND o.charge LIKE ?)")
            params.append(f"%{f['charge']}%")
        if "nationality" in f:
            where.append("p.nationality LIKE ?"); params.append(f"%{f['nationality']}%")
        if "source" in f:
            where.append("p.source=?"); params.append(f["source"].upper())
        if f.get("warrant"):
            where.append("EXISTS (SELECT 1 FROM warrants w WHERE w.person_id=p.id AND w.status='ACTIVE')")

        rows = self.db.q(
            f"SELECT p.id, p.last||', '||p.first, {AGE_SQL}, p.sex, p.nationality, p.source,"
            " (SELECT COUNT(*) FROM warrants w WHERE w.person_id=p.id AND w.status='ACTIVE')"
            f" FROM persons p WHERE {' AND '.join(where)} ORDER BY p.last, p.first", params)
        rows = [(r[0], r[1], r[2], r[3], r[4], r[5], f"{C.R}WARRANT{C.X}" if r[6] else "-")
                for r in rows]
        self.db.log(self.badge, f"SEARCH '{line.strip()}' ({len(rows)} hits)")
        table(rows, ["ID", "NAME", "AGE", "SEX", "NATIONALITY", "SRC", "FLAG"])

    def do_view(self, line):
        """view <id> - full subject profile: details, offenses, warrants, vehicles."""
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        p = self.db.q("SELECT id,first,last,dob,sex,height,weight,nationality,address,"
                      "aliases,notes,source,ext_id,created FROM persons WHERE id=?", (pid,))[0]
        self.db.log(self.badge, f"VIEW person {pid}")
        tag = f"[{p[11]}]" + (f" ext {p[12]}, imported {p[13]}" if p[11] == "EXT" else "")
        print(f"\n{C.BOLD}=== SUBJECT #{p[0]}: {p[2].upper()}, {p[1]} ==={C.X}  {C.D}{tag}{C.X}")
        print(f"  DOB: {p[3] or '-'}   Sex: {p[4] or '-'}   Ht: {p[5] or '-'}   Wt: {p[6] or '-'}   Nationality: {p[7] or '-'}")
        print(f"  Address: {p[8] or '-'}\n  Aliases: {p[9] or '-'}\n  Notes: {p[10] or '-'}")
        w = self.db.q("SELECT id,type,issued,description,status FROM warrants WHERE person_id=?", (pid,))
        print(f"\n{C.BOLD}WARRANTS{C.X}")
        table(w, ["WID", "TYPE", "ISSUED", "DESCRIPTION", "STATUS"])
        o = self.db.q("SELECT id,date,charge,disposition,source FROM offenses"
                      " WHERE person_id=? AND deleted=0 ORDER BY date", (pid,))
        print(f"\n{C.BOLD}CRIMINAL HISTORY{C.X}")
        table(o, ["OID", "DATE", "CHARGE", "DISPOSITION", "SRC"])
        v = self.db.q("SELECT plate,make,model,color,flag FROM vehicles WHERE owner_id=?", (pid,))
        print(f"\n{C.BOLD}REGISTERED VEHICLES{C.X}")
        table(v, ["PLATE", "MAKE", "MODEL", "COLOR", "FLAG"])
        print()

    def do_plate(self, line):
        """plate <plate> - vehicle registration lookup."""
        a = self.args(line, 1)
        if not a: return
        plate = a[0].upper()
        r = self.db.q("SELECT v.plate,v.make,v.model,v.color,v.flag,p.id,p.last||', '||p.first"
                      " FROM vehicles v LEFT JOIN persons p ON p.id=v.owner_id WHERE v.plate=?", (plate,))
        self.db.log(self.badge, f"PLATE {plate}")
        if not r:
            print(f"{C.D}  No record for {plate}{C.X}"); return
        r = r[0]
        print(f"  {r[0]}  {r[3]} {r[1]} {r[2]}   Owner: {r[6]} (ID {r[5]})")
        if r[4]:
            print(f"  {C.R}*** FLAG: {r[4]} ***{C.X}")

    def do_warrants(self, line):
        """warrants - list all ACTIVE warrants."""
        rows = self.db.q("SELECT w.id,p.id,p.last||', '||p.first,w.type,w.issued,w.description"
                         " FROM warrants w JOIN persons p ON p.id=w.person_id"
                         " WHERE w.status='ACTIVE' AND p.deleted=0")
        self.db.log(self.badge, "LIST active warrants")
        table(rows, ["WID", "PID", "SUBJECT", "TYPE", "ISSUED", "DESCRIPTION"])

    #external 

    def do_lookup(self, line):
        """lookup <first> <last> [dob] - query the external records API (detective+)."""
        if not self.need("detective"): return
        a = self.args(line, 2)
        if not a: return
        first, last, dob = a[0], a[1], (a[2] if len(a) > 2 else None)
        if dob and not valid_date(dob):
            print(f"{C.R}DOB must be YYYY-MM-DD.{C.X}"); return
        src = ExternalSource(self.db)
        if not src.configured:
            print(f"{C.Y}External source not configured (set CDATA_API_URL and CDATA_API_KEY).{C.X}")
            return
        self.db.log(self.badge, f"EXT LOOKUP {first} {last} {dob or ''}")  # logged before the call
        try:
            results, ts, cached = src.search_person(first, last, dob)
        except urllib.error.HTTPError as e:
            msg = "credentials rejected" if e.code in (401, 403) else "request failed"
            print(f"{C.R}API error {e.code}: {msg}.{C.X}"); return
        except (urllib.error.URLError, TimeoutError):
            print(f"{C.R}External source unreachable. Local records still available.{C.X}"); return
        except ValueError:
            print(f"{C.R}External source returned an unreadable response.{C.X}"); return
        self.last_ext = {"results": results, "retrieved": ts, "cached": cached}
        print(f"{C.D}  Retrieved {ts} ({'cache' if cached else 'live'}); not saved locally "
              f"until you 'import' it.{C.X}")
        table([(i, f"{r['last']}, {r['first']}", r["dob"], r["address"], len(r["offenses"]))
               for i, r in enumerate(results)], ["#", "NAME", "DOB", "ADDRESS", "OFFENSES"])

    def do_import(self, line):
        """import <#> - save a lookup result into local records (detective+)."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        if not self.last_ext or not self.last_ext["results"]:
            print(f"{C.Y}Nothing to import. Run 'lookup' first.{C.X}"); return
        res = self.last_ext["results"]
        if not a[0].isdigit() or int(a[0]) >= len(res):
            print(f"{C.R}Pick a # from 0 to {len(res) - 1}.{C.X}"); return
        r = res[int(a[0])]
        print(f"\n  {r['last']}, {r['first']}  DOB {r['dob']}  {r['address']}")
        for o in r["offenses"]:
            print(f"    {o['date']}  {o['charge']}  ({o['disposition']})")
        print(f"{C.Y}  Names collide. Confirm this is the same person via DOB or another identifier.{C.X}")
        if not self.confirm("Identity confirmed?"):
            print("Import cancelled."); return

        existing = self.db.q("SELECT id, deleted FROM persons WHERE ext_id=?", (r["ext_id"],))
        if existing and existing[0][1]:
            print(f"{C.R}That record was deleted locally; an admin must 'restore' it first.{C.X}"); return
        if existing:   # re-import refreshes vendor-owned fields only, never local notes
            pid, verb = existing[0][0], "UPDATE"
            self.db.x("UPDATE persons SET first=?, last=?, dob=?, address=? WHERE id=?",
                      (r["first"], r["last"], r["dob"], r["address"], pid))
            self.db.x("DELETE FROM offenses WHERE person_id=? AND source='EXT'", (pid,))
        else:
            verb = "NEW"
            pid = self.db.x(
                "INSERT INTO persons(first,last,dob,address,created,source,ext_id)"
                " VALUES(?,?,?,?,?,'EXT',?)",
                (r["first"], r["last"], r["dob"], r["address"], now(), r["ext_id"])).lastrowid
        for o in r["offenses"]:
            self.db.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by,source)"
                      " VALUES(?,?,?,?,?,'EXT')",
                      (pid, o["date"], o["charge"], o["disposition"], self.badge))
        self.db.log(self.badge, f"IMPORT {verb} person {pid} from ext {r['ext_id']}")
        print(f"{C.G}Imported as subject #{pid} ({verb.lower()}).{C.X}")

    # data entry
    def do_addperson(self, line):
        """addperson - register a new subject (interactive)."""
        print(f"{C.B}-- NEW SUBJECT --{C.X}")
        first, last = self.ask("First name"), self.ask("Last name")
        if not first or not last:
            print(f"{C.R}Name required.{C.X}"); return
        dob = self.ask("DOB (YYYY-MM-DD)")
        if dob:
            try: datetime.strptime(dob, "%Y-%m-%d")
            except ValueError:
                print(f"{C.R}Bad date format.{C.X}"); return
        cur = self.db.x(
            "INSERT INTO persons(first,last,dob,sex,height,weight,address,aliases,notes,created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (first, last, dob, self.ask("Sex"), self.ask("Height"), self.ask("Weight"),
             self.ask("Address"), self.ask("Aliases"), self.ask("Notes"), now()))
        self.db.log(self.badge, f"ADD person {cur.lastrowid}")
        print(f"{C.G}Subject registered with ID {cur.lastrowid}.{C.X}")
    
    def do_editperson(self, line):
        """editperson <id> - edit a subject (detective+). Enter keeps a value; '-' clears it."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        cols = ["first", "last", "dob", "sex", "height", "weight", "nationality",
                "address", "aliases", "notes"]
        cur = dict(zip(cols, self.db.q(f"SELECT {','.join(cols)} FROM persons WHERE id=?", (pid,))[0]))
        new = {c: self.ask_edit(c.capitalize(), cur[c]) for c in cols}
        if not new["first"] or not new["last"]:
            print(f"{C.R}Name required.{C.X}"); return
        if new["dob"] and not valid_date(new["dob"]):
            print(f"{C.R}Bad date format.{C.X}"); return
        changed = [c for c in cols if (new[c] or "") != (cur[c] or "")]
        if not changed:
            print("No changes."); return
        self.db.x(f"UPDATE persons SET {','.join(c + '=?' for c in changed)} WHERE id=?",
                  [new[c] for c in changed] + [pid])
        self.db.log(self.badge, f"EDIT person {pid}: {', '.join(changed)}")
        print(f"{C.G}Updated: {', '.join(changed)}.{C.X}")

    def do_addrecord(self, line):
        """addrecord <person_id> - add an offense to a subject's history."""
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        d = self.ask("Date (YYYY-MM-DD)", date.today().isoformat())
        if not valid_date(d):
            print(f"{C.R}Bad date format.{C.X}"); return
        charge = self.ask("Charge")
        if not charge:
            print(f"{C.R}Charge required.{C.X}"); return
        disp = self.ask("Disposition", "Pending")
        self.db.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(?,?,?,?,?)",
                  (pid, d, charge, disp, self.badge))
        self.db.log(self.badge, f"ADD offense person {pid}: {charge}")
        print(f"{C.G}Offense filed.{C.X}")

    def _offense(self, s):
        r = self.db.q("SELECT id,person_id,date,charge,disposition FROM offenses"
                      " WHERE id=? AND deleted=0", (s,)) if s.isdigit() else []
        if not r:
            print(f"{C.R}No such offense ID: {s}{C.X}")
            return None
        return r[0]
    
    def do_editrecord(self, line):
        """editrecord <offense_id> - edit an offense entry (detective+). Enter keeps; '-' clears."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        o = self._offense(a[0])
        if not o: return
        d = self.ask_edit("Date (YYYY-MM-DD)", o[2])
        charge = self.ask_edit("Charge", o[3])
        disp = self.ask_edit("Disposition", o[4])
        if (d and not valid_date(d)) or not charge:
            print(f"{C.R}Valid date and a charge are required.{C.X}"); return
        self.db.x("UPDATE offenses SET date=?, charge=?, disposition=? WHERE id=?",
                  (d, charge, disp, o[0]))
        self.db.log(self.badge, f"EDIT offense {o[0]} (person {o[1]})")
        print(f"{C.G}Updated.{C.X}")

    def do_rmrecord(self, line):
        """rmrecord <offense_id> - soft-delete an offense entry (detective+, admin can restore)."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        o = self._offense(a[0])
        if not o: return
        print(f"  Offense {o[0]}: {o[2]} {o[3]} ({o[4]}) on subject #{o[1]}")
        if not self.confirm("Delete this entry?"):
            print("Cancelled."); return
        self.db.x("UPDATE offenses SET deleted=1 WHERE id=?", (o[0],))
        self.db.log(self.badge, f"DELETE offense {o[0]} (person {o[1]})")
        print(f"{C.G}Entry removed (recoverable by an admin).{C.X}")

    def do_rmperson(self, line):
        """rmperson <id> - soft-delete a subject (admin; recoverable with 'restore')."""
        if not self.need("admin"): return
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        p = self.db.q("SELECT last,first FROM persons WHERE id=?", (pid,))[0]
        active = self.db.q("SELECT COUNT(*) FROM warrants WHERE person_id=? AND status='ACTIVE'", (pid,))[0][0]
        if active:
            print(f"{C.Y}  Warning: subject has {active} ACTIVE warrant(s).{C.X}")
        if not self.confirm(f"Delete {p[0]}, {p[1]} (#{pid})?"):
            print("Cancelled."); return
        self.db.x("UPDATE persons SET deleted=1 WHERE id=?", (pid,))
        self.db.log(self.badge, f"DELETE person {pid}")
        print(f"{C.G}Subject removed (recoverable).{C.X}")

    def do_addvehicle(self, line):
        """addvehicle <person_id> - register a vehicle to a subject."""
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        plate = self.ask("Plate").upper()
        try:
            self.db.x("INSERT INTO vehicles VALUES(?,?,?,?,?,NULL)",
                      (plate, self.ask("Make"), self.ask("Model"), self.ask("Color"), pid))
        except sqlite3.IntegrityError:
            print(f"{C.R}Plate already registered.{C.X}"); return
        self.db.log(self.badge, f"ADD vehicle {plate} -> person {pid}")
        print(f"{C.G}Vehicle registered.{C.X}")

    def do_flagplate(self, line):
        """flagplate <plate> [text|clear] - flag/unflag a vehicle (detective+)."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        plate = a[0].upper()
        flag = None if len(a) > 1 and a[1] == "clear" else " ".join(a[1:]).upper() or "FLAGGED"
        cur = self.db.x("UPDATE vehicles SET flag=? WHERE plate=?", (flag, plate))
        self.db.log(self.badge, f"FLAG {plate} = {flag}")
        print(f"{C.G}Updated.{C.X}" if cur.rowcount else f"{C.R}No such plate.{C.X}")

    def do_warrant(self, line):
        """warrant <person_id> - issue a new warrant (detective+)."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        wtype = self.ask("Type (ARREST/SEARCH/BENCH)", "ARREST").upper()
        if wtype not in ("ARREST", "SEARCH", "BENCH"):
            print(f"{C.R}Type must be ARREST, SEARCH, or BENCH.{C.X}"); return
        desc = self.ask("Description")
        cur = self.db.x("INSERT INTO warrants(person_id,type,issued,description,issued_by) VALUES(?,?,?,?,?)",
                        (pid, wtype, date.today().isoformat(), desc, self.badge))
        self.db.log(self.badge, f"ISSUE warrant {cur.lastrowid} person {pid}")
        print(f"{C.G}Warrant {cur.lastrowid} issued.{C.X}")

    def do_clearwarrant(self, line):
        """clearwarrant <warrant_id> - mark a warrant SERVED/RECALLED (detective+)."""
        if not self.need("detective"): return
        a = self.args(line, 1)
        if not a: return
        status = self.ask("New status (SERVED/RECALLED)", "SERVED").upper()
        if status not in ("SERVED", "RECALLED"):
            print(f"{C.R}Status must be SERVED or RECALLED.{C.X}"); return
        cur = self.db.x("UPDATE warrants SET status=? WHERE id=?", (status, a[0]))
        self.db.log(self.badge, f"WARRANT {a[0]} -> {status}")
        print(f"{C.G}Updated.{C.X}" if cur.rowcount else f"{C.R}No such warrant.{C.X}")

    # admin



    def do_restore(self, line):
        """restore person|record <id> - undo a soft delete (admin)."""
        if not self.need("admin"): return
        a = self.args(line, 2)
        if not a: return
        tables = {"person": "persons", "record": "offenses"}
        if a[0] not in tables or not a[1].isdigit():
            print(f"{C.Y}Usage: restore person|record <id>{C.X}"); return
        cur = self.db.x(f"UPDATE {tables[a[0]]} SET deleted=0 WHERE id=? AND deleted=1", (a[1],))
        self.db.log(self.badge, f"RESTORE {a[0]} {a[1]}")
        print(f"{C.G}Restored.{C.X}" if cur.rowcount else f"{C.R}Nothing to restore with that ID.{C.X}")

    def do_gendata(self, line):
        """gendata [n] [seed] - add n generated fictional subjects (admin)."""
        if not self.need("admin"): return
        a = self.args(line)
        if a is None: return
        n = int(a[0]) if a and a[0].isdigit() else 10
        seed = int(a[1]) if len(a) > 1 and a[1].isdigit() else secrets.randbelow(10**6)
        self.db.seed_generated(min(n, 500), seed)
        self.db.log(self.badge, f"GENDATA n={n} seed={seed}")
        print(f"{C.G}Added {min(n, 500)} fictional subjects (seed {seed}).{C.X}")

    def do_adduser(self, line):
        """adduser - create an officer account (admin)."""
        if not self.need("admin"): return
        badge, name = self.ask("Badge #"), self.ask("Full name")
        role = self.ask(f"Role {ROLES}", "officer")
        if role not in ROLES or not badge or not name:
            print(f"{C.R}Invalid input.{C.X}"); return
        pin = getpass.getpass("  PIN: ")
        if len(pin) < 4:
            print(f"{C.R}PIN must be at least 4 characters.{C.X}"); return
        try:
            self.db.add_officer(badge, name, role, pin)
        except sqlite3.IntegrityError:
            print(f"{C.R}Badge already exists.{C.X}"); return
        self.db.log(self.badge, f"ADD user {badge} ({role})")
        print(f"{C.G}Account created.{C.X}")

    def do_audit(self, line):
        """audit [n] - show the last n audit log entries (admin, default 20)."""
        if not self.need("admin"): return
        n = int(line) if line.strip().isdigit() else 20
        table(self.db.q("SELECT ts,badge,action FROM audit ORDER BY id DESC LIMIT ?", (n,)),
              ["TIME", "BADGE", "ACTION"])

    #  system
    def do_whoami(self, line):
        """whoami - show current session."""
        print(f"  {self.name}  badge {self.badge}  clearance: {self.role}")

    def do_stats(self, line):
        """stats - database summary."""
        counts = [
            ("Subjects", "SELECT COUNT(*) FROM persons WHERE deleted=0"),
            ("Offenses", "SELECT COUNT(*) FROM offenses WHERE deleted=0"),
            ("Vehicles", "SELECT COUNT(*) FROM vehicles"),
            ("Officers", "SELECT COUNT(*) FROM officers"),
            ("Active warrants", "SELECT COUNT(*) FROM warrants WHERE status='ACTIVE'"),
            ("Imported (EXT)", "SELECT COUNT(*) FROM persons WHERE source='EXT' AND deleted=0"),
        ]
        for label, sql in counts:
            print(f"  {label:<16}{self.db.q(sql)[0][0]}")

    def do_trash(self, line):
        """trash - list soft-deleted subjects and offense entries (admin)."""
        if not self.need("admin"): return
        print(f"{C.BOLD}DELETED SUBJECTS{C.X}")
        table(self.db.q("SELECT id, last||', '||first, dob FROM persons WHERE deleted=1"),
              ["ID", "NAME", "DOB"])
        print(f"\n{C.BOLD}DELETED OFFENSES{C.X}")
        table(self.db.q("SELECT id, person_id, date, charge FROM offenses WHERE deleted=1"),
              ["OID", "PID", "DATE", "CHARGE"])

    def do_clear(self, line):
        """clear - clear the screen."""
        clear()

    def do_logout(self, line):
        """logout - end session."""
        self.db.log(self.badge, "LOGOUT")
        print("Session closed.")
        return True

    do_exit = do_quit = do_logout
    do_EOF = lambda self, line: (print(), self.do_logout(line))[1]

# ----------------------------------------------------------------- boot
BANNER = f"""{C.B}
 _____   ____    ___   _____  ___
|  _  \\|  _ \\ / _ \\|____\\/ _ \\ CrimeData Operating System
| |  \_||  | | | |_| |  | | | |_| | Records Management Terminal v1.0
| |__/-||  |_| | |_| |  | | | |_| |
|______||_____/|_| |_|  |_| |_| |_|{C.R}AUTHORIZED PERSONNEL ONLY{C.B}
{C.X}{C.D}All activity on this system is logged and audited.{C.X}
"""

def boot(db):
    clear()
    print(BANNER)
    if not db.q("SELECT 1 FROM officers LIMIT 1"):
        print(f"{C.Y}First-time setup: create the administrator account.{C.X}")
        badge = input("  Admin badge #: ").strip()
        name = input("  Full name: ").strip()
        while True:
            pin = getpass.getpass("  Choose PIN (4+ chars): ")
            if len(pin) >= 4 and pin == getpass.getpass("  Confirm PIN: "):
                break
            print(f"{C.R}  PINs must match and be 4+ characters.{C.X}")
        db.add_officer(badge, name, "admin", pin)
        if input("  Load FICTIONAL demo data? [Y/n]: ").lower() != "n":
            db.seed_demo()
        print(f"{C.G}Setup complete.{C.X}\n")

def login(db):
    for attempt in range(3):
        badge = input("Badge #: ").strip()
        pin = getpass.getpass("PIN: ")
        res = db.check_login(badge, pin)
        if res:
            db.log(badge, "LOGIN")
            return badge, *res
        db.log(badge or "?", "FAILED LOGIN")
        print(f"{C.R}Invalid credentials ({2 - attempt} attempts left).{C.X}")
    return None

def main():
    db = DB()
    boot(db)
    session = login(db)
    if not session:
        print(f"{C.R}Too many failed attempts. Terminal locked.{C.X}")
        sys.exit(1)
    badge, name, role = session
    clear()
    print(BANNER)
    print(f"Welcome, {C.BOLD}{name}{C.X} ({role}). Type 'help' for commands.\n")
    CDATA(db, badge, name, role).cmdloop()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nTerminal terminated.")