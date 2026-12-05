"""Read the test interchange, map business fields, and generate 4010 acknowledgments."""

import re
import sqlite3
import string
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime

from .profile import FIELDS, GROUPS, Fault, read_body, valid_date, valid_time

ISA_WIDTHS = (2, 10, 2, 10, 2, 15, 2, 15, 6, 4, 1, 5, 9, 1, 1, 1)


def digits(value, minimum, maximum):
    return value.isascii() and value.isdigit() and minimum <= len(value) <= maximum


@dataclass
class Envelope:
    element: str
    end: str
    isa: list
    gs: list
    sets: list
    ge: list
    iea: list


def split_wire(wire):
    if len(wire) < 106 or not wire.startswith("ISA"):
        raise ValueError("Missing fixed-width ISA")
    element, component, end = wire[3], wire[104], wire[105]
    separators = {element, component, end}
    if len(separators) != 3 or not separators.issubset(string.punctuation):
        raise ValueError("Expected three distinct punctuation separators")
    pieces = wire.rstrip("\r\n").split(end)
    if pieces.pop() != "":
        raise ValueError("Missing final segment terminator")
    rows = [piece.lstrip("\r\n").split(element) for piece in pieces]
    if any(
        not value.isascii() or not value.isprintable()
        for row in rows
        for value in row
        if value
    ):
        raise ValueError("Expected printable ASCII elements")
    isa = rows[0]
    if tuple(map(len, isa[1:])) != ISA_WIDTHS:
        raise ValueError("Invalid ISA field widths")
    if (
        isa[1:6] != ["00", " " * 10, "00", " " * 10, "ZZ"]
        or isa[7] != "ZZ"
        or not all(re.fullmatch(r"[A-Z0-9-]+ *", isa[i]) for i in (6, 8))
        or not valid_date("20" + isa[9])
        or not valid_time(isa[10])
        or isa[11:13] != ["U", "00401"]
        or not digits(isa[13], 9, 9)
        or isa[14:16] != ["0", "T"]
    ):
        raise ValueError("ISA outside synthetic test profile")
    if any(component in value for value in isa[1:-1]) or any(
        component in value for row in rows[1:] for value in row
    ):
        raise ValueError("Composite elements are outside the profile")
    iea = rows[-1]
    if (
        len(iea) != 3
        or iea[0] != "IEA"
        or not digits(iea[1], 1, 5)
        or int(iea[1]) != 1
        or iea[2] != isa[13]
    ):
        raise ValueError("Invalid IEA group count or interchange control number")
    if len(rows) < 3 or sum(row[0] == "GS" for row in rows) != 1:
        raise ValueError("Expected one functional group")
    gs = rows[1]
    if (
        len(gs) != 9
        or gs[0] != "GS"
        or not re.fullmatch(r"[A-Z]{2}", gs[1])
        or not all(re.fullmatch(r"[A-Z0-9-]{2,15}", value) for value in gs[2:4])
        or not valid_date(gs[4])
        or not valid_time(gs[5])
        or not digits(gs[6], 1, 9)
        or gs[7] != "X"
    ):
        raise ValueError("Invalid GS routing fields")
    payload = rows[2:-1]
    ge = payload.pop() if payload and payload[-1][0] == "GE" else []
    sets = []
    for row in payload:
        if row[0] == "ST":
            sets.append([])
        if not sets or row[0] in {"GS", "GE", "ISA", "IEA"}:
            raise ValueError("Unexpected envelope boundary")
        sets[-1].append(row)
    return Envelope(element, end, isa, gs, sets, ge, iea)


def group_fault(env):
    if env.gs[1] not in GROUPS:
        return "1"
    if env.gs[8] != "004010":
        return "2"
    if not env.ge:
        return "3"
    if len(env.ge) != 3 or not digits(env.ge[1], 1, 6):
        raise ValueError("Malformed GE")
    if env.ge[2] != env.gs[6]:
        return "4"
    if int(env.ge[1]) != len(env.sets):
        return "5"
    if not env.sets:
        raise ValueError("Empty functional group")
    return None


def transaction(rows, expected, seen):
    st = rows[0]
    if len(st) != 3 or not re.fullmatch(r"[0-9]{3}", st[1]):
        raise Fault("6", "Invalid ST identifier")
    if not re.fullmatch(r"[A-Za-z0-9]{4,9}", st[2]) or st[2] in seen:
        raise Fault("7", "Invalid or repeated ST control number")
    seen.add(st[2])
    if st[1] != expected:
        raise Fault("1", "Transaction type outside this group")
    se = rows[-1]
    if se[0] != "SE":
        raise Fault("2", "Missing SE")
    if len(se) != 3 or se[2] != st[2]:
        raise Fault("3", "ST and SE controls differ")
    if not digits(se[1], 1, 10) or int(se[1]) != len(rows):
        raise Fault("4", "SE segment count differs")
    return {
        "type": st[1],
        "control": st[2],
        "segment_count": se[1],
        "body": read_body(st[1], rows[1:-1]),
    }


def parse(wire):
    env = split_wire(wire)
    code = group_fault(env)
    if code:
        raise ValueError(f"Functional group rejected (AK905 {code})")
    seen = set()
    return {
        "element_separator": env.element,
        "terminator": env.end,
        "isa": env.isa[1:],
        "gs": env.gs[1:],
        "transactions": [
            transaction(rows, GROUPS[env.gs[1]], seen) for rows in env.sets
        ],
        "ge": env.ge[1:],
        "iea": env.iea[1:],
    }


def join_rows(rows, element, end):
    return end.join(element.join(row) for row in rows) + end


def serialize(document):
    rows = [["ISA", *document["isa"]], ["GS", *document["gs"]]]
    for tx in document["transactions"]:
        rows.append(["ST", tx["type"], tx["control"]])
        for record in tx["body"]:
            tag = record["segment"]
            rows.append([tag, *(record[spec.split(":")[0]] for spec in FIELDS[tag])])
        rows.append(["SE", tx["segment_count"], tx["control"]])
    rows.extend([["GE", *document["ge"]], ["IEA", *document["iea"]]])
    wire = join_rows(rows, document["element_separator"], document["terminator"])
    if parse(wire) != document:
        raise ValueError(
            "JSON document cannot be represented losslessly in this profile"
        )
    return wire


def receipt(env, sequence, now):
    group_error = group_fault(env)
    gs = env.gs
    st_control = "0001"
    body = [["ST", "997", st_control], ["AK1", gs[1], gs[6]]]
    accepted = 0
    seen = set()
    if not group_error:
        for rows in env.sets:
            st = rows[0]
            # If the incoming identifiers cannot be echoed in a valid AK2,
            # reject locally instead of issuing an ambiguous response.
            if (
                len(st) < 3
                or not re.fullmatch(r"[0-9]{3}", st[1])
                or not re.fullmatch(r"[A-Za-z0-9]{4,9}", st[2])
            ):
                raise ValueError("Unaddressable transaction")
            body.append(["AK2", st[1], st[2]])
            try:
                transaction(rows, GROUPS[gs[1]], seen)
            except Fault as error:
                body.extend(error.notes)
                body.append(["AK5", "R", error.code])
            else:
                body.append(["AK5", "A"])
                accepted += 1
    status = "R" if not accepted else "A" if accepted == len(env.sets) else "P"
    declared = (
        env.ge[1] if len(env.ge) > 1 and digits(env.ge[1], 1, 6) else str(len(env.sets))
    )
    summary = ["AK9", status, declared, str(len(env.sets)), str(accepted)]
    if group_error:
        summary.append(group_error)
    body.append(summary)
    body.append(["SE", str(len(body) + 1), st_control])
    isa = env.isa.copy()
    isa[5:9] = isa[7:9] + isa[5:7]
    isa[9:11] = [now.strftime("%y%m%d"), now.strftime("%H%M")]
    isa[13] = f"{sequence:09d}"
    if len(isa[13]) > 9:
        raise ValueError("Outbound control sequence exhausted")
    group = [
        "GS",
        "FA",
        gs[3],
        gs[2],
        now.strftime("%Y%m%d"),
        isa[10],
        str(sequence),
        "X",
        "004010",
    ]
    rows = [isa, group, *body, ["GE", "1", str(sequence)], ["IEA", "1", isa[13]]]
    return join_rows(rows, env.element, env.end), status


def receive(wire, ledger):
    env = split_wire(wire)
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            sequence INTEGER PRIMARY KEY, sender TEXT, receiver TEXT, control TEXT,
            UNIQUE(sender, receiver, control))""")
        try:
            row = db.execute(
                "INSERT INTO receipts(sender, receiver, control) VALUES (?, ?, ?)",
                (env.isa[6], env.isa[8], env.isa[13]),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate interchange control number") from error
        return receipt(env, row.lastrowid, datetime.now(UTC))
