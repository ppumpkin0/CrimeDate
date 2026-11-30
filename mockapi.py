#easier to mock since real ones limit info or require legal authorizations (boo)

# note:
#  To utilize API , Run:    python mock_api.py [port]          (default port 8080)
#.                  Then:   export CDATA_API_URL=http://localhost:8080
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

