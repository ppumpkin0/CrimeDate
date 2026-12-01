#easier to mock since real ones limit info or require legal authorizations (boo)

# note:
#  To utilize API , Run:    python mock_api.py [port]          (default port 8080) on one terminal
#.                  Then:   export CDATA_API_URL=http://localhost:8080.   on another term
#                           export CDATA_API_KEY=demo-key      (override with MOCK_API_KEY)

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import mockdata

API_KEY = os.environ.get("MOCK_API_KEY", "demo-key")


def vendor(first, last, dob, address, offenses, ext_id):
    return {
        "id": ext_id, "givenName": first, "surname": last,
        "birthDate": dob, "lastKnownAddress": address,
        "offenses": [{"offenseDate": d, "description": c, "outcome": o}
                     for d, c, o in offenses],
    }

def build_dataset():
    people = []
    for i, p in enumerate(mockdata.generate_people(40, seed=9001, plate_prefix="EXT")):
        people.append(vendor(p["first"], p["last"], p["dob"], p["address"], p["offenses"], f"X-{1001 + i}")) 
        people.append(vendor("Victor", "Kane", "1979-11-30", "17 Mill Rd, Shelbyville",
                         [("2023-03-09", "Fraud", "Convicted - probation")], "X-2001"))
        people.append(vendor("Victor", "Kane", "1985-06-21", "220 Larkspur Way, Northgate",
                         [("2022-08-14", "DUI", "Convicted - fine")], "X-2002"))
        people.append(vendor("Marcus", "Hale", "1988-03-14", "412 Birch Ln, Springfield",
                         [("2022-11-02", "Trespassing", "Dismissed")], "X-2003"))
   
    return people

DATASET = build_dataset()

class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path) 
        if self.headers.get("Authorization") != f"Bearer {API_KEY}":
           return self ._send(401, {"error": "invalid api key"})
        if url.path != "/v1/persons":
            return self._send(404, {"error": "not found"})
        q = {k: v[0].strip().lower() for k, v in parse_qs(url.query).items() if v[0].strip()}
        hits = [p for p in DATASET
                if q.get("first", "") in p["givenName"].lower()
                and q.get("last", "") in p["surname"].lower()
                and (not q.get("dob") or q["dob"] == p["birthDate"])]
        self._send(200, {"results": hits[:20], "total": len(hits)})

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    print(f"Mock records API on http://localhost:{port}  (key: {API_KEY})")
    try:
        ThreadingHTTPServer(("localhost", port), Handler).serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")