# temp for demo

import random
from datetime import date, timedelta

FIRST_F = ["Maren", "Tavia", "Ines", "Odalys", "Brielle", "Sunniva",
           "Calla", "Nadia", "Priya", "Wren", "Leocadia", "Hana"]
FIRST_M = ["Alder", "Corin", "Joss", "Bexley", "Tobias", "Emeka",
           "Rafferty", "Lucan", "Dmitri", "Kofi", "Ansel", "Mateo"]
LAST = ["Vance", "Okafor", "Lindqvist", "Marsh", "Dellacroix", "Pruitt",
        "Ashworth", "Nakamura", "Brandt", "Castellanos", "Idowu", "Fenwick",
        "Halloran", "Ivanov", "Mbeki", "Sorensen", "Tran", "Whitlock"]
NATIONALITIES = ["American"] * 4 + ["Canadian", "Mexican", "Nigerian", "Polish",
                                    "Filipino", "Brazilian", "Indian", "Irish"]
TOWNS = ["Brookhaven", "Northgate", "Ridgemont", "Calder Falls", "Larkspur"]
STREETS = ["Cedar Ct", "Harbor St", "Quarry Rd", "Fig Ln", "Tannery Row", "Willow Way"]

CHARGES = [
    ("Petty theft", ["Convicted - probation", "Convicted - fine", "Dismissed"]),
    ("Reckless driving", ["Convicted - fine", "Dismissed"]),
    ("Trespassing", ["Dismissed", "Convicted - fine"]),
    ("Vandalism", ["Convicted - probation", "Pending"]),
    ("Disorderly conduct", ["Convicted - fine", "Dismissed"]),
    ("Burglary", ["Convicted - prison", "Pending", "Acquitted"]),
    ("Evading police", ["Convicted - probation", "Pending"]),
    ("Fraud", ["Convicted - probation", "Pending", "Acquitted"]),
    ("Assault", ["Convicted - prison", "Pending", "Dismissed"]),
    ("DUI", ["Convicted - fine", "Convicted - probation"]),
]
CARS = [("Toyota", "Corolla"), ("Ford", "Focus"), ("Honda", "Civic"),
        ("Chevrolet", "Malibu"), ("Nissan", "Altima"), ("Subaru", "Outback")]
COLORS = ["Black", "White", "Silver", "Blue", "Red", "Green"]

DOB_START, DOB_END = date(1955, 1, 1), date(2005, 12, 31)
TODAY = date(2026, 11, 1)  # fixed so output is deterministic

def _rand_date(rng, start, end):
    return start + timedelta(days=rng.randint(0, (end - start).days))


def generate_people(n, seed, plate_prefix="MOCK"):
    """Return n fictional people as dicts (with offenses/warrant/vehicle)."""
    rng = random.Random(seed)
    used_plates, people = set(), []
    for _ in range(n):
        sex = rng.choice("MF")
        first = rng.choice(FIRST_F if sex == "F" else FIRST_M)
        last = rng.choice(LAST)
        dob = _rand_date(rng, DOB_START, DOB_END)
        adult = dob + timedelta(days=18 * 365)

        offenses = []
        for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
            charge, outcomes = rng.choice(CHARGES)
            offenses.append((_rand_date(rng, adult, TODAY).isoformat(),
                             charge, rng.choice(outcomes)))
        offenses.sort()

        warrant = None
        if offenses and rng.random() < 0.15:
            warrant = (rng.choice(["ARREST", "BENCH"]),
                       _rand_date(rng, adult, TODAY).isoformat(),
                       f"Failure to appear - {offenses[-1][1].lower()}")

        vehicle = None
        if rng.random() < 0.6:
            while True:
                plate = f"{plate_prefix}{rng.randint(100, 999)}"
                if plate not in used_plates:
                    used_plates.add(plate)
                    break
            make, model = rng.choice(CARS)
            flag = rng.choice([None] * 9 + ["STOLEN-REPORTED"])
            vehicle = (plate, make, model, rng.choice(COLORS), flag)

        people.append({
            "first": first, "last": last, "dob": dob.isoformat(), "sex": sex,
            "height": f"{rng.randint(5, 6)}'{rng.randint(0, 11)}\"",
            "weight": str(rng.randint(115, 245)),
            "nationality": rng.choice(NATIONALITIES),
            "address": f"{rng.randint(10, 999)} {rng.choice(STREETS)}, {rng.choice(TOWNS)}",
            "aliases": f"{first[0]}. {last}" if rng.random() < 0.2 else "",
            "notes": f"Known associate of case #{rng.randint(1000, 9999)}" if rng.random() < 0.15 else "",
            "offenses": offenses, "warrant": warrant, "vehicle": vehicle,
        })
    return people