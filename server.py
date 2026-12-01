#!/usr/bin/env python3
"""Run: python3 server.py  ->  http://127.0.0.1:8000"""
import getpass, json, os, random, re, secrets, sqlite3, time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import mockdata as M
from database import DB, ROLES, now

HERE = os.path.dirname(os.path.abspath(__file__))
EXTRA = """
CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, type TEXT,
  location TEXT, tags TEXT, status TEXT DEFAULT 'OPEN', lead TEXT, summary TEXT, opened TEXT, disposition TEXT);
CREATE TABLE IF NOT EXISTS case_subjects(case_id INTEGER, person_id INTEGER, role TEXT, PRIMARY KEY(case_id, person_id));
CREATE TABLE IF NOT EXISTS case_notes(id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, ts TEXT, badge TEXT, body TEXT);
"""
db = DB(os.path.join(HERE, "cdata.db"))
db.con.executescript(EXTRA)
db.con.row_factory = sqlite3.Row
SESS, FAILS = {}, {}
STOP = set("the and with was were for from that this his her their after near into over".split())
ROLE_TYPES = ("suspect", "victim", "witness", "person of interest")
TAGS = ["night", "forced-entry", "rear-window", "two-suspects", "ski-mask", "cash-only",
        "blue-sedan", "parking-lot", "weekend", "gloves"]


class Denied(Exception):
    pass


def rows(sql, a=()):
    return [dict(r) for r in db.q(sql, a)]


def one(sql, a=()):
    r = db.q(sql, a)
    if not r:
        raise KeyError("Record not found")
    return dict(r[0])


def need(s, role):
    if ROLES.index(s["role"]) < ROLES.index(role):
        db.log(s["badge"], f"DENIED (needs {role})")
        raise Denied(f"This action requires {role} clearance")


def req(d, *keys):
    vals = [str(d.get(k, "")).strip() for k in keys]
    if not all(vals):
        raise ValueError("Required: " + ", ".join(k for k, v in zip(keys, vals) if not v))
    return vals


def isodate(v):
    if v:
        try:
            dt = datetime.strptime(v, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("Dates must be YYYY-MM-DD")
        if dt > date.today():
            raise ValueError("Date cannot be in the future")
    return v


# ---------- demo data
def seed():
    r = random.Random(7)
    ids = []
    for _ in range(45):
        sex = r.choice("MF")
        f = r.choice(M.FIRST_F if sex == "F" else M.FIRST_M)
        dob = M.DOB_START + timedelta(days=r.randint(0, (M.DOB_END - M.DOB_START).days))
        pid = db.x("INSERT INTO persons(first,last,dob,sex,height,weight,address,aliases,notes,created)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (f, r.choice(M.LAST), dob.isoformat(), sex, f"{r.randint(5, 6)}'{r.randint(0, 11)}\"",
                    str(r.randint(110, 230)), f"{r.randint(10, 990)} {r.choice(M.STREETS)}, {r.choice(M.TOWNS)}",
                    "", "", now())).lastrowid
        ids.append(pid)
        for _ in range(r.choice([0, 0, 1, 1, 2, 3])):
            ch, dis = r.choice(M.CHARGES)
            db.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(?,?,?,?,?)",
                 (pid, (M.TODAY - timedelta(days=r.randint(30, 3000))).isoformat(), ch, r.choice(dis), "SEED"))
        if r.random() < .5:
            mk, md = r.choice(M.CARS)
            plate = "".join(r.choices("ABCDEFGHJKLMNPRSTUVWXYZ", k=3)) + str(r.randint(100, 999))
            db.x("INSERT OR IGNORE INTO vehicles VALUES(?,?,?,?,?,?)",
                 (plate, mk, md, r.choice(M.COLORS), pid, "STOLEN-REPORTED" if r.random() < .08 else None))
        if r.random() < .12:
            db.x("INSERT INTO warrants(person_id,type,issued,description,issued_by) VALUES(?,?,?,?,?)",
                 (pid, "ARREST", (M.TODAY - timedelta(days=r.randint(5, 400))).isoformat(),
                  "Failure to appear", "SEED"))
    kinds = [("Burglary", "Residential burglary"), ("Burglary", "Commercial break-in"),
             ("Petty theft", "Shoplifting"), ("Vandalism", "Vandalism"), ("Fraud", "Card fraud"),
             ("Assault", "Assault")]
    for _ in range(14):
        ty, title = r.choice(kinds)
        town, st, tg = r.choice(M.TOWNS), r.choice(M.STREETS), r.sample(TAGS, 3)
        summ = (f"{ty} reported on {st} in {town}. Entry gained via {tg[0]}; witnesses describe {tg[1]} "
                f"and a {r.choice(M.COLORS).lower()} {r.choice(M.CARS)[1]} leaving the scene.")
        cid = db.x("INSERT INTO cases(title,type,location,tags,status,lead,summary,opened) VALUES(?,?,?,?,?,?,?,?)",
                   (f"{title} - {st}", ty, town, ",".join(tg), r.choice(["OPEN", "OPEN", "CLOSED"]),
                    "SEED", summ, (M.TODAY - timedelta(days=r.randint(1, 300))).isoformat())).lastrowid
        for pid in r.sample(ids[:15], r.randint(1, 3)):
            db.x("INSERT OR IGNORE INTO case_subjects VALUES(?,?,?)", (cid, pid, r.choice(ROLE_TYPES)))


# ---------- API
def login(d):
    b = str(d.get("badge", "")).strip()
    n, until = FAILS.get(b, (0, 0))
    if n >= 5 and time.time() < until:
        raise Denied("Too many attempts. Try again in a few minutes.")
    res = db.check_login(b, str(d.get("pin", "")))
    if not res:
        FAILS[b] = (n + 1, time.time() + 300)
        db.log(b or "?", "FAILED LOGIN")
        raise Denied("Invalid badge or PIN")
    FAILS.pop(b, None)
    t = secrets.token_urlsafe(24)
    SESS[t] = dict(badge=b, name=res[0], role=res[1])
    db.log(b, "LOGIN")
    return dict(token=t, **SESS[t])


def stats(s, d):
    return dict(
        people=db.q("SELECT COUNT(*) FROM persons WHERE deleted=0")[0][0], vehicles=db.q("SELECT COUNT(*) FROM vehicles")[0][0],
        open_cases=db.q("SELECT COUNT(*) FROM cases WHERE status='OPEN'")[0][0],
        warrants=db.q("SELECT COUNT(*) FROM warrants WHERE status='ACTIVE'")[0][0],
        warrant_list=rows("SELECT w.id,p.id pid,p.first,p.last,w.type,w.issued,w.description FROM warrants w"
                          " JOIN persons p ON p.id=w.person_id WHERE w.status='ACTIVE' ORDER BY w.issued DESC LIMIT 6"),
        charges=rows("SELECT charge k, COUNT(*) n FROM offenses GROUP BY charge ORDER BY n DESC LIMIT 6"),
        areas=rows("SELECT location k, COUNT(*) n FROM cases GROUP BY location ORDER BY n DESC LIMIT 6"),
        recent=rows("SELECT id,title,type,status,location,opened FROM cases ORDER BY id DESC LIMIT 5"))


def search(s, d):
    q = str(d.get("q", "")).strip()
    if not q:
        raise ValueError("Enter something to search for")
    # Escape backslash first so later escapes are not doubled.
    t = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    ppl = rows("SELECT p.id,p.first,p.last,p.dob,p.address,p.sex,"
               "(SELECT COUNT(*) FROM warrants w WHERE w.person_id=p.id AND w.status='ACTIVE') warrants FROM persons p"
               " WHERE p.deleted=0 AND (p.first LIKE ? ESCAPE '\\' OR p.last LIKE ? ESCAPE '\\'"
               " OR p.aliases LIKE ? ESCAPE '\\' OR p.dob LIKE ? ESCAPE '\\' OR p.first||' '||p.last LIKE ? ESCAPE '\\'"
               " OR p.address LIKE ? ESCAPE '\\' OR p.id IN (SELECT person_id FROM offenses WHERE charge LIKE ? ESCAPE '\\'))"
               " LIMIT 50", (t,) * 7)
    veh = rows("SELECT v.*,p.first,p.last FROM vehicles v LEFT JOIN persons p ON p.id=v.owner_id"
               " WHERE v.plate LIKE ? ESCAPE '\\' OR v.make LIKE ? ESCAPE '\\' OR v.model LIKE ? ESCAPE '\\'"
               " OR v.color||' '||v.make LIKE ? ESCAPE '\\' LIMIT 30", (t,) * 4)
    cs = rows("SELECT id,title,type,status,location,tags FROM cases WHERE title LIKE ? ESCAPE '\\'"
              " OR summary LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\'"
              " OR type LIKE ? ESCAPE '\\' LIMIT 30", (t,) * 5)
    db.log(s["badge"], f"SEARCH '{q}' ({len(ppl)}p/{len(veh)}v/{len(cs)}c)")
    return dict(people=ppl, vehicles=veh, cases=cs)


def person(s, d):
    p = one("SELECT * FROM persons WHERE id=?", (d.get("id"),))
    pid = p["id"]
    db.log(s["badge"], f"VIEW person {pid}")
    return dict(p=p, offenses=rows("SELECT * FROM offenses WHERE person_id=? AND deleted=0 ORDER BY date DESC", (pid,)),
                warrants=rows("SELECT * FROM warrants WHERE person_id=? ORDER BY issued DESC", (pid,)),
                vehicles=rows("SELECT * FROM vehicles WHERE owner_id=?", (pid,)),
                cases=rows("SELECT c.id,c.title,c.status,cs.role FROM case_subjects cs JOIN cases c ON c.id=cs.case_id"
                           " WHERE cs.person_id=?", (pid,)))


def add_person(s, d):
    first, last = req(d, "first", "last")
    g = lambda k: str(d.get(k, "")).strip()
    pid = db.x("INSERT INTO persons(first,last,dob,sex,height,weight,address,aliases,notes,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (first, last, isodate(g("dob")), g("sex"), g("height"), g("weight"), g("address"), g("aliases"),
                g("notes"), now())).lastrowid
    db.log(s["badge"], f"ADD person {pid}")
    return dict(id=pid)


def remove_person(s, d):
    """Soft delete: hide a person from search and the dashboard count, or bring them back.
    Nothing is erased, so their history stays available if they turn up in another case."""
    need(s, "detective")
    pid = one("SELECT id FROM persons WHERE id=?", (d.get("id"),))["id"]
    restore = bool(d.get("restore"))
    db.x("UPDATE persons SET deleted=? WHERE id=?", (0 if restore else 1, pid))
    db.log(s["badge"], f"{'RESTORE' if restore else 'REMOVE'} person {pid}")
    return dict(ok=1)


def add_offense(s, d):
    pid = one("SELECT id FROM persons WHERE id=?", (d.get("person_id"),))["id"]
    date_, charge, disp = req(d, "date", "charge", "disposition")
    db.x("INSERT INTO offenses(person_id,date,charge,disposition,filed_by) VALUES(?,?,?,?,?)",
         (pid, isodate(date_), charge, disp, s["badge"]))
    db.log(s["badge"], f"ADD offense person {pid}: {charge}")
    return dict(ok=1)


def add_vehicle(s, d):
    pid = one("SELECT id FROM persons WHERE id=?", (d.get("person_id"),))["id"]
    plate, make, model, color = req(d, "plate", "make", "model", "color")
    plate = "".join(plate.split()).upper()
    try:
        db.x("INSERT INTO vehicles VALUES(?,?,?,?,?,NULL)", (plate, make, model, color, pid))
    except sqlite3.IntegrityError:
        raise ValueError("That plate is already registered")
    db.log(s["badge"], f"ADD vehicle {plate} -> person {pid}")
    return dict(ok=1)


def add_warrant(s, d):
    need(s, "detective")
    pid = one("SELECT id FROM persons WHERE id=?", (d.get("person_id"),))["id"]
    wtype, desc = req(d, "type", "description")
    wtype = wtype.upper()
    if wtype not in ("ARREST", "SEARCH", "BENCH"):
        raise ValueError("Type must be ARREST, SEARCH or BENCH")
    wid = db.x("INSERT INTO warrants(person_id,type,issued,description,issued_by) VALUES(?,?,?,?,?)",
               (pid, wtype, datetime.now().strftime("%Y-%m-%d"), desc, s["badge"])).lastrowid
    db.log(s["badge"], f"ISSUE warrant {wid} person {pid}")
    return dict(id=wid)


def clear_warrant(s, d):
    need(s, "detective")
    st = str(d.get("status", "SERVED")).upper()
    if st not in ("SERVED", "RECALLED"):
        raise ValueError("Status must be SERVED or RECALLED")
    if not db.x("UPDATE warrants SET status=? WHERE id=?", (st, d.get("id"))).rowcount:
        raise KeyError("Record not found")
    db.log(s["badge"], f"WARRANT {d.get('id')} -> {st}")
    return dict(ok=1)


def cases(s, d):
    st = str(d.get("status", "")).upper()
    sql = ("SELECT c.id,c.title,c.type,c.status,c.location,c.tags,c.opened,"
           "(SELECT COUNT(*) FROM case_subjects x WHERE x.case_id=c.id) subjects FROM cases c")
    return rows(sql + (" WHERE c.status=?" if st in ("OPEN", "CLOSED") else "") + " ORDER BY c.id DESC",
                (st,) if st in ("OPEN", "CLOSED") else ())


def case(s, d):
    c = one("SELECT * FROM cases WHERE id=?", (d.get("id"),))
    db.log(s["badge"], f"VIEW case {c['id']}")
    return dict(c=c, notes=rows("SELECT * FROM case_notes WHERE case_id=? ORDER BY id DESC", (c["id"],)),
                subjects=rows("SELECT p.id,p.first,p.last,p.dob,p.deleted,cs.role FROM case_subjects cs JOIN persons p"
                              " ON p.id=cs.person_id WHERE cs.case_id=?", (c["id"],)))


def add_case(s, d):
    title, ctype, loc, summ = req(d, "title", "type", "location", "summary")
    tags = ",".join(sorted({t.strip().lower().replace(" ", "-") for t in str(d.get("tags", "")).split(",") if t.strip()}))
    cid = db.x("INSERT INTO cases(title,type,location,tags,lead,summary,opened) VALUES(?,?,?,?,?,?,?)",
               (title, ctype, loc, tags, s["badge"], summ, datetime.now().strftime("%Y-%m-%d"))).lastrowid
    db.log(s["badge"], f"OPEN case {cid}")
    return dict(id=cid)


def link_subject(s, d):
    cid = one("SELECT id FROM cases WHERE id=?", (d.get("case_id"),))["id"]
    pid = one("SELECT id FROM persons WHERE id=?", (d.get("person_id"),))["id"]
    role = str(d.get("role", ""))
    if role not in ROLE_TYPES:
        raise ValueError("Pick a valid role")
    db.x("INSERT OR REPLACE INTO case_subjects VALUES(?,?,?)", (cid, pid, role))
    db.log(s["badge"], f"LINK person {pid} -> case {cid} ({role})")
    return dict(ok=1)


def case_note(s, d):
    cid = one("SELECT id FROM cases WHERE id=?", (d.get("case_id"),))["id"]
    (body,) = req(d, "body")
    db.x("INSERT INTO case_notes(case_id,ts,badge,body) VALUES(?,?,?,?)", (cid, now(), s["badge"], body))
    db.log(s["badge"], f"NOTE case {cid}")
    return dict(ok=1)


def close_case(s, d):
    need(s, "detective")
    c = one("SELECT id, status FROM cases WHERE id=?", (d.get("case_id"),))
    if c["status"] == "CLOSED":
        raise ValueError("Case is already closed")
    (disp,) = req(d, "disposition")
    db.x("UPDATE cases SET status='CLOSED', disposition=? WHERE id=?", (disp, c["id"]))
    db.log(s["badge"], f"CLOSE case {c['id']}")
    return dict(ok=1)


def words(t):
    return {w for w in re.findall(r"[a-z]+", t.lower()) if len(w) > 3 and w not in STOP}


def similar(s, d):
    c = one("SELECT * FROM cases WHERE id=?", (d.get("id"),))
    subj = lambda i: {r["person_id"]: r["n"] for r in rows(
        "SELECT cs.person_id, p.first||' '||p.last n FROM case_subjects cs JOIN persons p ON p.id=cs.person_id"
        " WHERE cs.case_id=?", (i,))}
    mine, ctags, out = subj(c["id"]), set(filter(None, c["tags"].split(","))), []
    for o in rows("SELECT * FROM cases WHERE id!=?", (c["id"],)):
        sc, why = 0.0, []
        sh = ctags & set(filter(None, o["tags"].split(",")))
        if sh:
            sc += 1.5 * len(sh)
            why.append("Shared tags: " + ", ".join(sorted(sh)))
        if o["type"] == c["type"]:
            sc += 2
            why.append("Same offense type")
        if o["location"] == c["location"]:
            sc += 2
            why.append("Same area: " + o["location"])
        theirs = subj(o["id"])
        for pid in mine.keys() & theirs.keys():
            sc += 3
            why.append("Shared subject: " + theirs[pid])
        a, b = words(c["summary"]), words(o["summary"])
        j = len(a & b) / len(a | b) if a | b else 0
        if j > .15:
            sc += 4 * j
            why.append(f"Narrative overlap {round(j * 100)}%")
        if sc >= 2:
            out.append(dict(id=o["id"], title=o["title"], type=o["type"], status=o["status"],
                            location=o["location"], score=round(sc, 1), why=why))
    db.log(s["badge"], f"SIMILAR case {c['id']}")
    return sorted(out, key=lambda x: -x["score"])[:6]


def audit(s, d):
    need(s, "admin")
    return rows("SELECT ts,badge,action FROM audit ORDER BY id DESC LIMIT 100")


def setup_status(s, d):
    return dict(needs_setup=not db.q("SELECT 1 FROM officers LIMIT 1"))


def do_setup(d):
    if db.q("SELECT 1 FROM officers LIMIT 1"):
        raise Denied("Setup is already complete. Sign in instead.")
    badge, name, pin = req(d, "badge", "name", "pin")
    if len(pin) < 4:
        raise ValueError("PIN must be at least 4 characters")
    db.add_officer(badge, name, "admin", pin)
    if d.get("demo"):
        seed()
    db.log(badge, "SETUP admin account")
    return login(dict(badge=badge, pin=pin))


def list_users(s, d):
    need(s, "admin")
    return rows("SELECT badge,name,role FROM officers ORDER BY role DESC, badge")


def add_user(s, d):
    need(s, "admin")
    badge, name, role, pin = req(d, "badge", "name", "role", "pin")
    if role not in ROLES:
        raise ValueError("Pick a valid role")
    if len(pin) < 4:
        raise ValueError("PIN must be at least 4 characters")
    try:
        db.add_officer(badge, name, role, pin)
    except sqlite3.IntegrityError:
        raise ValueError("That badge number is already in use")
    db.log(s["badge"], f"ADD user {badge} ({role})")
    return dict(ok=1)


ROUTES = {("GET", "/api/me"): lambda s, d: s, ("GET", "/api/stats"): stats, ("GET", "/api/search"): search,
          ("GET", "/api/person"): person, ("POST", "/api/person"): add_person, ("POST", "/api/person/remove"): remove_person,
          ("POST", "/api/offense"): add_offense,
          ("POST", "/api/vehicle"): add_vehicle, ("POST", "/api/warrant"): add_warrant,
          ("POST", "/api/warrant/clear"): clear_warrant, ("GET", "/api/cases"): cases, ("GET", "/api/case"): case,
          ("POST", "/api/case"): add_case, ("POST", "/api/case/subject"): link_subject,
          ("POST", "/api/case/note"): case_note, ("POST", "/api/case/close"): close_case,
          ("GET", "/api/similar"): similar, ("GET", "/api/audit"): audit,
          ("GET", "/api/users"): list_users, ("POST", "/api/users"): add_user}


class H(BaseHTTPRequestHandler):
    timeout = 5  # Drop idle clients so single-threaded HTTPServer cannot stall.

    def log_message(self, *a):
        pass

    def reply(self, data, code=200, ctype="application/json"):
        b = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, m):
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.reply(f.read(), ctype="text/html; charset=utf-8")
        try:
            if m == "POST":
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if not isinstance(d, dict):
                    raise ValueError("JSON body must be an object")
            else:
                d = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/api/login":
                return self.reply(login(d))
            if u.path == "/api/setup":
                return self.reply(do_setup(d) if m == "POST" else setup_status(None, d))
            tok = self.headers.get("X-Token", "")
            s = SESS.get(tok)
            if not s:
                return self.reply({"error": "Sign in to continue"}, 401)
            if (m, u.path) == ("POST", "/api/logout"):
                SESS.pop(tok, None)
                db.log(s["badge"], "LOGOUT")
                return self.reply(dict(ok=1))
            fn = ROUTES.get((m, u.path))
            return self.reply(fn(s, d) if fn else {"error": "Not found"}, 200 if fn else 404)
        except Denied as e:
            self.reply({"error": str(e)}, 403)
        except KeyError as e:
            self.reply({"error": str(e.args[0])}, 404)
        except (ValueError, json.JSONDecodeError) as e:
            self.reply({"error": str(e)}, 400)


def main():
    print("Beyond the Crime running at http://127.0.0.1:8000  (Ctrl+C to stop)")
    print("Open that address in your browser. First visit? You'll create your admin account there.")
    try:
        HTTPServer(("127.0.0.1", 8000), H).serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
