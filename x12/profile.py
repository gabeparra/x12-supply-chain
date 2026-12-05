"""Business segments in the synthetic 004010 trading agreement."""

import re
from datetime import date, time


class Fault(ValueError):
    """997 transaction syntax error, optionally localized to a segment and field."""

    def __init__(self, code, message, notes=()):
        super().__init__(message)
        self.code = code
        self.notes = list(notes)


def segment_error(tag, position, code, field=None, field_code=None):
    notes = [["AK3", tag, str(position), "", code]]
    if field is not None:
        notes.append(["AK4", str(field), "", field_code])
    return Fault("5", f"{tag} at segment {position}: {notes[-1]}", notes)


# Each field has a JSON name and a local profile rule. Blank placeholders
# retain their wire positions, including BEG04 and PO105.
FIELDS = {
    "BEG": (
        "purpose:=00",
        "order_type:=NE",
        "order_id:id",
        "release:blank",
        "order_date:date",
    ),
    "PO1": (
        "line:id",
        "quantity:quantity",
        "unit:=EA",
        "unit_price:price",
        "basis:blank",
        "item_qualifier:=SK",
        "sku:id",
    ),
    "CTT": ("line_count:count",),
    "BIG": ("invoice_date:date", "invoice_id:id", "order_date:date", "order_id:id"),
    "IT1": (
        "line:id",
        "quantity:quantity",
        "unit:=EA",
        "unit_price:price",
        "basis:blank",
        "item_qualifier:=SK",
        "sku:id",
    ),
    "TDS": ("total_cents:amount",),
    "BSN": ("purpose:=00", "shipment_id:id", "ship_date:date", "ship_time:time"),
    "HL": ("level_id:id", "parent:parent", "level:level"),
    "LIN": ("assigned_id:blank", "item_qualifier:=SK", "sku:id"),
    "SN1": ("assigned_id:blank", "shipped:quantity", "unit:=EA"),
}
GROUPS = {"PO": "850", "SH": "856", "IN": "810"}
# Test lexical form separately from width so AK403 distinguishes a length
# violation (5) from an invalid character (6).
TEXT_FIELDS = {
    "id": (r"[A-Za-z0-9-]+", 12),
    "parent": (r"[A-Za-z0-9-]*", 12),
    "quantity": (r"[0-9]+", 7),
    "count": (r"[0-9]+", 6),
    "amount": (r"[0-9]+", 15),
}
FIXED_WIDTH = {"date": 8, "time": 4, "level": 1}


def valid_date(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        return False
    try:
        date(int(value[:4]), int(value[4:6]), int(value[6:]))
        return True
    except ValueError:
        return False


def valid_time(value):
    if not re.fullmatch(r"[0-9]{4}", value):
        return False
    try:
        time(int(value[:2]), int(value[2:]))
        return True
    except ValueError:
        return False


def field_error(rule, value):
    if value == "" and rule not in {"parent", "blank"}:
        return "1"
    if rule == "blank":
        return "7" if value else None
    width = len(rule) - 1 if rule.startswith("=") else FIXED_WIDTH.get(rule)
    if width is not None and len(value) != width:
        return "4" if len(value) < width else "5"
    if rule.startswith("="):
        return "7" if value != rule[1:] else None
    if rule == "level":
        return "7" if value not in {"S", "I"} else None
    if rule == "date":
        return None if valid_date(value) else "8"
    if rule == "time":
        return None if valid_time(value) else "9"
    if rule == "price":
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            return "6"
        whole, _, fraction = value.partition(".")
        return "5" if len(whole) > 7 or len(fraction) > 4 else None
    pattern, maximum = TEXT_FIELDS[rule]
    if not re.fullmatch(pattern, value):
        return "6"
    return "5" if len(value) > maximum else None


def read_segment(rows, index, tag):
    position = index + 2  # ST occupies position 1.
    if index >= len(rows) or rows[index][0] != tag:
        raise segment_error(tag, position, "3")
    values = rows[index][1:]
    fields = FIELDS[tag]
    if len(values) > len(fields):
        raise segment_error(tag, position, "8", len(fields) + 1, "3")
    record = {"segment": tag}
    for field, spec in enumerate(fields, 1):
        name, rule = spec.split(":")
        value = values[field - 1] if field <= len(values) else ""
        code = field_error(rule, value)
        if code:
            raise segment_error(tag, position, "8", field, code)
        record[name] = value
    return record


def read_body(kind, rows):
    records = []

    def take(tag):
        record = read_segment(rows, len(records), tag)
        records.append(record)
        return record

    def next_tag():
        return rows[len(records)][0] if len(records) < len(rows) else None

    if kind == "856":
        take("BSN")
        shipment = take("HL")
        if shipment["level"] != "S" or shipment["parent"]:
            raise segment_error("HL", 3, "8", 3 if shipment["level"] != "S" else 2, "7")
        ids = {shipment["level_id"]}
        while True:
            item = take("HL")
            for field, valid in enumerate(
                (
                    item["level_id"] not in ids,
                    item["parent"] == shipment["level_id"],
                    item["level"] == "I",
                ),
                1,
            ):
                if not valid:
                    raise segment_error("HL", len(records) + 1, "8", field, "7")
            ids.add(item["level_id"])
            take("LIN")
            take("SN1")
            if next_tag() != "HL":
                break
    else:
        header, line, trailer = (
            ("BEG", "PO1", "CTT") if kind == "850" else ("BIG", "IT1", "TDS")
        )
        take(header)
        take(line)
        while next_tag() == line:
            take(line)
        summary = take(trailer)
        if kind == "850" and int(summary["line_count"]) != len(records) - 2:
            raise segment_error(trailer, len(records) + 1, "8", 1, "7")
    if len(records) != len(rows):
        tag = next_tag()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,2}", tag):
            raise Fault("5", "Invalid segment identifier")
        raise segment_error(tag, len(records) + 2, "2")
    return records
