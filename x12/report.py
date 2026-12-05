"""Render one disposable receiver session as a self-contained HTML report."""

import json
import re
from html import escape
from pathlib import Path
from string import Template
from tempfile import TemporaryDirectory

from .translator import (
    EnvelopeError,
    InterchangeRejected,
    parse,
    receive,
    split_wire,
)

TITLES = {"850": "Purchase order", "856": "Ship notice", "810": "Invoice"}
STATUS = {"A": "Accepted", "P": "Partial", "R": "Rejected"}


CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def detail(label, value):
    # Browsers drop NUL and most control bytes, so spell them out instead.
    shown = CONTROL.sub(lambda match: f"\\x{ord(match.group()):02x}", value)
    return f"<details><summary>{label}</summary><pre>{escape(shown)}</pre></details>"


def transaction_view(tx):
    fields = tx["body"]
    header = fields[0]
    reference = (
        header.get("invoice_id") or header.get("shipment_id") or header["order_id"]
    )
    rows = []
    for i, field in enumerate(fields):
        if field["segment"] == "LIN":
            quantity = fields[i + 1]["shipped"]
            rows.append((field["sku"], quantity, fields[i + 1]["unit"], ""))
        elif field["segment"] in {"IT1", "PO1"}:
            rows.append(
                (field["sku"], field["quantity"], field["unit"], field["unit_price"])
            )
    has_price = tx["type"] != "856"
    columns = ["SKU", "Quantity", "Unit"] + (["Unit price"] if has_price else [])
    headings = "".join(f"<th scope=col>{label}</th>" for label in columns)
    body = "".join(
        "<tr>"
        + "".join(f'<td class="number">{escape(v)}</td>' for v in row[: len(columns)])
        + "</tr>"
        for row in rows
    )
    return (
        f'<section class="section"><h3>{TITLES[tx["type"]]} · {escape(reference)}</h3>'
        f'<div class="scroller"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody>'
        "</table></div></section>"
    )


def inspect_file(path, ledger):
    raw = path.read_bytes()
    wire = raw.decode("ascii", "backslashreplace")
    title, route, controls, body, ack = path.name, "", "", "", ""
    try:
        if not raw.isascii():
            offset = next(i for i, byte in enumerate(raw) if byte > 0x7F)
            raise ValueError(f"Non-ASCII byte 0x{raw[offset]:02X} at offset {offset}")
        env = split_wire(wire)
        kind = env.sets[0][0][1] if env.sets and len(env.sets[0][0]) > 1 else ""
        title = TITLES.get(kind, path.name)
        route = f"{env.isa[6].strip()} → {env.isa[8].strip()}"
        controls = "".join(
            f"<div><dt>{label}</dt><dd>{escape(value)}</dd></div>"
            for label, value in [
                ("ISA13", env.isa[13]),
                ("GS06", env.gs[6]),
                ("Group", env.gs[1]),
            ]
        )
        ack, code = receive(wire, ledger)
        status = STATUS[code]
        picture = wire.replace(env.end, env.end + "\n").strip()
        if code == "A":
            doc = parse(wire)
            body = "".join(transaction_view(tx) for tx in doc["transactions"])
            mapped = detail("Named JSON", json.dumps(doc, indent=2))
        else:
            mapped = ""
        ack_rows = ack.split(env.end)
        notes = [r for r in ack_rows if r.startswith(("AK3", "AK4", "AK5", "AK9"))]
        body += (
            '<section class="section"><h3>Functional acknowledgment</h3><pre>'
            + escape("\n".join(notes))
            + "</pre></section>"
        )
        body += detail("Complete 997", "\n".join(ack_rows).strip()) + mapped
    except ValueError as error:
        if isinstance(error, EnvelopeError) and error.note:
            # Ask the receiver for the TA1 it sends for this readable envelope.
            try:
                receive(wire, ledger)
            except ValueError as answered:
                error = answered
        status = "Rejected"
        picture = wire
        body = f'<section class="section"><h3>Receiver notice</h3><p>{escape(str(error))}</p></section>'
        if isinstance(error, InterchangeRejected):
            isa, end = error.isa, error.ack[105]
            route = f"{isa[6].strip()} → {isa[8].strip()}"
            controls = "".join(
                f"<div><dt>{label}</dt><dd>{escape(value)}</dd></div>"
                for label, value in [
                    ("ISA13", isa[13]),
                    ("TA104", "R"),
                    ("TA105", error.note),
                ]
            )
            rows = error.ack.split(end)
            body += (
                '<section class="section"><h3>Interchange acknowledgment</h3><pre>'
                + escape(next(row for row in rows if row.startswith("TA1")))
                + "</pre></section>"
                + detail("Complete TA1", "\n".join(rows).strip())
            )
    if controls:
        body = f'<section class="section"><dl>{controls}</dl></section>' + body
    body += detail("Source interchange", picture)
    return title, route, status, body


def render(files):
    nav, records, states = [], [], []
    with TemporaryDirectory() as temp:
        for i, path in enumerate(files, 1):
            title, route, status, body = inspect_file(
                path, Path(temp) / "receipts.sqlite"
            )
            states.append(status)
            key = f"record-{i}"
            nav.append(
                f'<a class="navitem" href="#{key}"><strong>{escape(title)}</strong>'
                f"<small>{escape(path.name)} · {status}</small></a>"
            )
            tone = "ok" if status == "Accepted" else "warn"
            records.append(
                f'<article id="{key}" class="panel"><div class="report-head">'
                f'<span class="label">{escape(path.name)}</span><h2>{escape(title)}</h2>'
                f'<div class="meta"><span class="pill {tone}">{status}</span>{escape(route)}</div>'
                f"</div>{body}</article>"
            )
    totals = [
        (len(files), "Documents"),
        (states.count("Accepted"), "Accepted"),
        (len(files) - states.count("Accepted"), "Need review"),
    ]
    stats = "".join(
        f'<div class="stat"><b>{n}</b><small>{s}</small></div>' for n, s in totals
    )
    return Template(Path(__file__).with_name("report.html").read_text()).substitute(
        stats=stats, nav="".join(nav), records="".join(records)
    )
