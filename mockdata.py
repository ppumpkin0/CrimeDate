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

