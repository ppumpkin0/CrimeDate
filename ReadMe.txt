# CDATA: Crime Data Operating System

# CrimeDate OS (cdata) / Beyond the Crime

A records-management system for fictional criminal-records data with two
front ends on one shared database: a terminal shell (`cdata.py`) and a web app
(`server.py` + `index.html`). Role-based login, audit trail, cases, and an
optional external records API. Python 3.8+ standard library only (no installs).

> **All data is fictional.** Names, addresses, plates, and cases are invented
> by `mockdata.py`. Do not load real personal data into this project.

Inspired by [FarhaKousar1601/Criminal-DBMS](https://github.com/FarhaKousar1601/Criminal-DBMS)
(a Tkinter CRUD app). This project shares the general idea of a criminal-records
database, but the architecture (command shell, role tiers, audit log, normalized
multi-table schema, API adapter), code, and data are original.

## Files

| File | Purpose |
|---|---|
| `server.py` | Web server ("Beyond the Crime"): JSON API plus `index.html` on port 8000 |
| `index.html` | Web front end (served by `server.py`) |
| `cdata.py` | Terminal shell and external-API adapter |
| `database.py` | Shared database layer (schema, migrations, logins, seeding), used by both |
| `mockdata.py` | Seeded generator and name/place pools for fictional data |
| `mock_api.py` | Fake "vendor" records API for demos (vendor-shaped JSON) |

All files must sit in the same folder. `cdata.db` is created there on first run
and is shared by the web app and the terminal (override with `CDATA_DB` for the
terminal).

## Quick start

### Web app

```bash
python server.py
```

Open http://127.0.0.1:8000. On first visit you create the admin account in the
browser (with an option to load demo data: 45 people, vehicles, warrants, and
14 cases).

### Terminal

```bash
python cdata.py
```

Works against the same `cdata.db`. If the database is new, the terminal's first
run asks you to create an admin account and (optionally) load its own demo data
(3 hand-written subjects plus 25 generated ones).

### With the mock external API

```bash
# terminal 1
python mock_api.py 8080

# terminal 2
export CDATA_API_URL=http://localhost:8080
export CDATA_API_KEY=demo-key
python cdata.py
```

Try `lookup victor kane`: two different people share that name, which is the
point of the confirm-identity step in `import`.

Environment variables: `CDATA_DB` (database path, default `cdata.db`),
`CDATA_API_URL`, `CDATA_API_KEY`, `MOCK_API_KEY` (mock server's expected key).

## Roles

`officer` < `detective` < `admin`

## Commands

| Command | Role | What it does |
|---|---|---|
| `search [terms] [filters]` | officer | Filters: `--sex`, `--age 25-40`, `--charge`, `--nationality`, `--warrant`, `--source LOCAL\|EXT` |
| `view <id>` | officer | Full profile with provenance labels (`LOCAL`/`EXT`) |
| `plate <plate>` | officer | Vehicle lookup |
| `warrants` | officer | All active warrants |
| `addperson`, `addrecord <id>`, `addvehicle <id>` | officer | Data entry |
| `editperson <id>`, `editrecord <oid>` | detective | Edit (Enter keeps a value, `-` clears it) |
| `rmrecord <oid>` | detective | Soft-delete an offense entry |
| `flagplate`, `warrant <id>`, `clearwarrant <wid>` | detective | Vehicle flags and warrants |
| `lookup <first> <last> [dob]` | detective | Query the external API (not saved) |
| `import <#>` | detective | Save a lookup result locally after identity confirmation |
| `rmperson <id>`, `restore person\|record <id>`, `trash` | admin | Soft delete, undo, and list deleted |
| `adduser`, `audit [n]`, `gendata [n] [seed]` | admin | Accounts, audit log, more fictional data |
| `whoami`, `stats`, `clear`, `logout` | officer | Session utilities |

## Design notes

- **Adapter layer:** `ExternalSource` is the only vendor-specific code. Swap its
  `_get()` and `_normalize()` to change providers.
- **Lookup and import are separate:** viewing remote data never writes to the DB,
  and names are never auto-merged. Re-importing the same `ext_id` updates
  vendor-owned fields only; local notes are untouched.
- **Cache with TTL:** lookups are cached 15 minutes (`api_cache`), since warrant
  status goes stale quickly.
- **Soft deletes:** records are flagged, not removed, so mistakes are recoverable
  and the audit trail stays meaningful.
- **Audit everything:** lookups are logged before the network call; denied
  commands are logged too.
- **Migration:** new columns are added by a guarded `PRAGMA table_info` migration,
  so databases from v1.0 upgrade in place.
- **Fail soft:** API timeouts or outages never block local commands.

## Limits (be upfront about these in your write-up)

- The web app and terminal share data, but not every feature: cases and case
  notes are web-only; soft delete, `lookup`/`import`, and the filtered `search`
  are terminal-only. The web app doesn't yet hide soft-deleted subjects.

- Real person-level criminal data sources (NCIC and state repositories) require
  CJIS authorization and compliance; this project only talks to the included mock.
- PIN auth is course-project grade (PBKDF2, 3 attempts), not a production
  security model.