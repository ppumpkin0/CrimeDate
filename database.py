
import cmd
import getpass
import hashlib
import os
import secrets
import shlex
import sqlite3
import sys
from datetime import datetime, date

DB_FILE = "cdata.db"
ROLES = ("officer", "detective", "admin")   # increasing privilege

#  styling
class C:
    G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[94m"
    D = "\033[2m"; BOLD = "\033[1m"; X = "\033[0m"

def clear():
    os.system("cls" if os.name == "nt" else "clear")

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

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
"""

def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()

class DB:
    def __init__(self, path=DB_FILE):
        self.con = sqlite3.connect(path)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.executescript(SCHEMA)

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

    def seed_demo(self):
        """Fictional demo records."""
        if self.q("SELECT 1 FROM persons LIMIT 1"):
            return
        people = [
            ("Marcus", "Hale", "1988-03-14", "M", "6'0\"", "185", "412 Birch Ln, Springfield", "Marc, M. Hale", "Known associate of case #2291"),
            ("Dana", "Whitfield", "1992-07-02", "F", "5'6\"", "140", "88 Orchard Ave, Springfield", "", ""),
            ("Victor", "Kane", "1979-11-30", "M", "5'10\"", "200", "17 Mill Rd, Shelbyville", "Vic", "Caution: prior flight from officers"),
        ]
        for p in people:
            self.x("INSERT INTO persons(first,last,dob,sex,height,weight,address,aliases,notes,created)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?)", (*p, now()))
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(1,'2019-05-11','Petty theft','Convicted - probation','SEED')")
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(3,'2015-09-02','Reckless driving','Convicted - fine','SEED')")
        self.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(3,'2021-01-20','Evading police','Pending','SEED')")
        self.x("INSERT INTO warrants(person_id,type,issued,description,issued_by) VALUES(3,'ARREST','2021-02-01','Failure to appear - evading police','SEED')")
        self.x("INSERT INTO vehicles VALUES('DEMO123','Ford','Focus','Blue',1,NULL)")
        self.x("INSERT INTO vehicles VALUES('FAKE777','Honda','Civic','Black',3,'STOLEN-REPORTED')")

# shell
class CDATA(cmd.Cmd):
    def __init__(self, db, badge, name, role):
        super().__init__()
        self.db, self.badge, self.name, self.role = db, badge, name, role
        self.set_prompt()

    def set_prompt(self):
        self.prompt = f"{C.G}{self.badge}@pdos{C.X}:{C.B}~{C.X}$ "

    # ---- helpers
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

    # lookup
    def do_search(self, line):
        """search <name|alias|dob> - find people records."""
        a = self.args(line, 1)
        if not a: return
        term = f"%{' '.join(a)}%"
        rows = self.db.q(
            "SELECT p.id, p.last||', '||p.first, p.dob, p.address,"
            " (SELECT COUNT(*) FROM warrants w WHERE w.person_id=p.id AND w.status='ACTIVE')"
            " FROM persons p WHERE p.first LIKE ? OR p.last LIKE ? OR p.aliases LIKE ?"
            " OR p.dob LIKE ? OR p.first||' '||p.last LIKE ?", (term,)*5)
        rows = [(r[0], r[1], r[2], r[3], f"{C.R}WARRANT{C.X}" if r[4] else "-") for r in rows]
        self.db.log(self.badge, f"SEARCH '{' '.join(a)}' ({len(rows)} hits)")
        table(rows, ["ID", "NAME", "DOB", "ADDRESS", "FLAG"])

    def do_view(self, line):
        """view <id> - full subject profile: details, offenses, warrants, vehicles."""
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        p = self.db.q("SELECT * FROM persons WHERE id=?", (pid,))[0]
        self.db.log(self.badge, f"VIEW person {pid}")
        print(f"\n{C.BOLD}=== SUBJECT #{p[0]}: {p[2].upper()}, {p[1]} ==={C.X}")
        print(f"  DOB: {p[3]}   Sex: {p[4]}   Ht: {p[5]}   Wt: {p[6]}")
        print(f"  Address: {p[7]}\n  Aliases: {p[8] or '-'}\n  Notes: {p[9] or '-'}")
        w = self.db.q("SELECT id,type,issued,description,status FROM warrants WHERE person_id=?", (pid,))
        print(f"\n{C.BOLD}WARRANTS{C.X}")
        table(w, ["WID", "TYPE", "ISSUED", "DESCRIPTION", "STATUS"])
        o = self.db.q("SELECT id,date,charge,disposition FROM offenses WHERE person_id=? ORDER BY date", (pid,))
        print(f"\n{C.BOLD}CRIMINAL HISTORY{C.X}")
        table(o, ["OID", "DATE", "CHARGE", "DISPOSITION"])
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
                         " FROM warrants w JOIN persons p ON p.id=w.person_id WHERE w.status='ACTIVE'")
        self.db.log(self.badge, "LIST active warrants")
        table(rows, ["WID", "PID", "SUBJECT", "TYPE", "ISSUED", "DESCRIPTION"])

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

    def do_addrecord(self, line):
        """addrecord <person_id> - add an offense to a subject's history."""
        a = self.args(line, 1)
        if not a: return
        pid = self.pid(a[0])
        if not pid: return
        d = self.ask("Date (YYYY-MM-DD)", date.today().isoformat())
        charge = self.ask("Charge")
        if not charge:
            print(f"{C.R}Charge required.{C.X}"); return
        disp = self.ask("Disposition", "Pending")
        self.db.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(?,?,?,?,?)",
                  (pid, d, charge, disp, self.badge))
        self.db.log(self.badge, f"ADD offense person {pid}: {charge}")
        print(f"{C.G}Offense filed.{C.X}")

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
        cur = self.db.x("UPDATE warrants SET status=? WHERE id=?", (status, a[0]))
        self.db.log(self.badge, f"WARRANT {a[0]} -> {status}")
        print(f"{C.G}Updated.{C.X}" if cur.rowcount else f"{C.R}No such warrant.{C.X}")

    # admin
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
        for label, t in [("Subjects", "persons"), ("Offenses", "offenses"),
                         ("Vehicles", "vehicles"), ("Officers", "officers")]:
            print(f"  {label:<10}{self.db.q(f'SELECT COUNT(*) FROM {t}')[0][0]}")
        print(f"  {'Active warrants':<16}{self.db.q(chr(83)+'ELECT COUNT(*) FROM warrants WHERE status=?', ('ACTIVE',))[0][0]}")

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