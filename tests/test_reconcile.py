import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from x12.translator import receive

EXAMPLES = Path("examples")
ORDERED = [("PAPER-BOX", 4, "3.25"), ("RED-TAPE", 2, "1.50")]


def example(name):
    return (EXAMPLES / f"{name}.edi").read_text()


def document(name, lines, ref="ORDER-12", cents=None):
    """Rebuild a sample with new lines, its own CTT or TDS and a correct SE count."""
    tag = "PO1" if name == "order" else "IT1"
    segments = example(name).split("~")[:-1]
    first = next(n for n, s in enumerate(segments) if s.startswith(tag + "*"))
    head = [s.replace("ORDER-12", ref) for s in segments[:first]]
    tail = [s for s in segments[first:] if not s.startswith(tag + "*")]
    body = [
        f"{tag}*{n:02d}*{quantity}*EA*{price}**SK*{sku}"
        for n, (sku, quantity, price) in enumerate(lines, 1)
    ]
    if name == "order":
        tail[0] = f"CTT*{len(lines)}"
    else:
        if cents is None:
            total = sum(quantity * Decimal(price) for _, quantity, price in lines)
            cents = total * 100
            assert cents == int(cents)
        tail[0] = f"TDS*{int(cents)}"
    tail[1] = f"SE*{len(lines) + 4}*0100"
    wire = "~".join(head + body + tail) + "~"
    # Every built document is syntactically accepted, so a mismatch below
    # comes from the business comparison rather than a 997 rejection.
    assert receive(wire, ":memory:")[1] == "A"
    return wire


def run(tmp_path, order, invoice, *flags):
    paths = []
    for name, wire in (("order", order), ("invoice", invoice)):
        path = tmp_path / f"{name}.edi"
        path.write_text(wire)
        paths.append(path)
    return subprocess.run(
        [sys.executable, "-m", "x12", "reconcile", *paths, *flags],
        check=False,
        capture_output=True,
        text=True,
    )


def compare(tmp_path, order, invoice):
    done = run(tmp_path, order, invoice, "--json")
    assert done.returncode in (0, 1), done.stderr
    result = json.loads(done.stdout)
    assert done.returncode == (0 if result["result"] == "match" else 1)
    return result


def test_order_reference_cannot_match_across_senders(tmp_path):
    other = example("invoice").replace("LAB-SENDER", "ALT-SENDER")
    assert receive(other, ":memory:")[1] == "A"
    result = run(tmp_path, example("order"), other)
    assert result.returncode == 2 and not result.stdout
    assert "different interchange partners" in result.stderr


def test_sample_invoice_matches_its_order():
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "x12",
            "reconcile",
            "examples/order.edi",
            "examples/invoice.edi",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and done.stderr == ""
    assert done.stdout.splitlines()[-2:] == [
        "Order total 16.00, invoice lines 16.00, invoice TDS 16.00",
        "MATCH: invoice agrees with the order on reference, lines and total",
    ]
    assert "PAPER-BOX        4         4      3.25       3.25   13.00    13.00  ok" in (
        done.stdout
    )


def test_sample_json_names_every_line(tmp_path):
    result = compare(tmp_path, example("order"), example("invoice"))
    assert result["discrepancies"] == []
    assert result["invoice"] == {
        "invoice_id": "INV-12",
        "order_id": "ORDER-12",
        "order_date": "20260115",
        "lines_total": "16.00",
        "tds_total": "16.00",
    }
    assert result["lines"][1] == {
        "sku": "RED-TAPE",
        "order": {
            "quantity": 2,
            "unit_price": "1.50",
            "amount": "3.00",
            "lines": ["02"],
        },
        "invoice": {
            "quantity": 2,
            "unit_price": "1.50",
            "amount": "3.00",
            "lines": ["02"],
        },
        "match": True,
    }


def test_committed_same_total_invoice_is_accepted_by_997_but_mismatches():
    wire = (EXAMPLES / "reconcile/invoice-same-total.edi").read_text()
    assert receive(wire, ":memory:")[1] == "A"
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "x12",
            "reconcile",
            "examples/order.edi",
            "examples/reconcile/invoice-same-total.edi",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert "Order total 16.00, invoice lines 16.00, invoice TDS 16.00" in done.stdout
    assert done.stdout.endswith(
        "MISMATCH: 5 discrepancies\n"
        "  PAPER-BOX unit price: ordered 3.25, invoiced 3.00\n"
        "  PAPER-BOX line amount: ordered 13.00, invoiced 12.00\n"
        "  RED-TAPE quantity: ordered 2, invoiced 4\n"
        "  RED-TAPE unit price: ordered 1.50, invoiced 1.00\n"
        "  RED-TAPE line amount: ordered 3.00, invoiced 4.00\n"
    )


@pytest.mark.parametrize(
    ("lines", "ref", "expected"),
    [
        (
            ORDERED,
            "ORDER-13",
            ["Order reference: invoice cites ORDER-13, order is ORDER-12"],
        ),
        (
            [("PAPER-BOX", 3, "3.25"), ("RED-TAPE", 2, "1.50")],
            "ORDER-12",
            [
                "PAPER-BOX quantity: ordered 4, invoiced 3",
                "PAPER-BOX line amount: ordered 13.00, invoiced 9.75",
                "Invoice TDS 12.75 differs from the order total 16.00",
            ],
        ),
        (
            [("PAPER-BOX", 4, "3.25"), ("RED-TAPE", 2, "1.75")],
            "ORDER-12",
            [
                "RED-TAPE unit price: ordered 1.50, invoiced 1.75",
                "RED-TAPE line amount: ordered 3.00, invoiced 3.50",
                "Invoice TDS 16.50 differs from the order total 16.00",
            ],
        ),
        (
            # Same SKUs, same total, same line amounts: only the split of
            # quantity and price differs, and the comparison still catches it.
            [("PAPER-BOX", 13, "1.00"), ("RED-TAPE", 1, "3.00")],
            "ORDER-12",
            [
                "PAPER-BOX quantity: ordered 4, invoiced 13",
                "PAPER-BOX unit price: ordered 3.25, invoiced 1.00",
                "RED-TAPE quantity: ordered 2, invoiced 1",
                "RED-TAPE unit price: ordered 1.50, invoiced 3.00",
            ],
        ),
        (
            [("PAPER-BOX", 4, "3.25"), ("BLUE-TAPE", 2, "1.50")],
            "ORDER-12",
            [
                "RED-TAPE: ordered 2, not invoiced",
                "BLUE-TAPE: invoiced 2, not on the order",
            ],
        ),
    ],
    ids=["order-reference", "quantity", "price", "same-total", "wrong-sku"],
)
def test_mismatched_invoices_list_each_discrepancy(tmp_path, lines, ref, expected):
    invoice = document("invoice", lines, ref=ref)
    result = compare(tmp_path, example("order"), invoice)
    assert result["result"] == "mismatch"
    assert result["discrepancies"] == expected


def test_invoice_citing_another_order_date(tmp_path):
    invoice = example("invoice").replace("*20260115*ORDER-12", "*20260114*ORDER-12")
    assert receive(invoice, ":memory:")[1] == "A"
    result = compare(tmp_path, example("order"), invoice)
    assert result["discrepancies"] == [
        "Order date: invoice cites 20260114, order is dated 20260115"
    ]


def test_same_total_case_shows_equal_totals_and_diff_rows(tmp_path):
    invoice = document("invoice", [("PAPER-BOX", 13, "1.00"), ("RED-TAPE", 1, "3.00")])
    done = run(tmp_path, example("order"), invoice)
    assert done.returncode == 1
    assert "Order total 16.00, invoice lines 16.00, invoice TDS 16.00" in done.stdout
    rows = done.stdout.splitlines()[3:6]
    assert rows[0].startswith("SKU ") and rows[0].endswith("Inv amt")
    assert rows[1].split() == [
        "PAPER-BOX",
        "4",
        "13",
        "3.25",
        "1.00",
        "13.00",
        "13.00",
        "DIFF",
    ]
    assert rows[2].split() == [
        "RED-TAPE",
        "2",
        "1",
        "1.50",
        "3.00",
        "3.00",
        "3.00",
        "DIFF",
    ]


def test_split_lines_at_one_price_combine_by_sku(tmp_path):
    split = [("PAPER-BOX", 1, "3.25"), ("RED-TAPE", 2, "1.5"), ("PAPER-BOX", 3, "3.25")]
    result = compare(tmp_path, example("order"), document("invoice", split))
    assert result["result"] == "match"
    assert result["lines"][0]["invoice"] == {
        "quantity": 4,
        "unit_price": "3.25",
        "amount": "13.00",
        "lines": ["01", "03"],
    }


def test_split_lines_on_the_order_combine_the_same_way(tmp_path):
    split = [
        ("PAPER-BOX", 2, "3.25"),
        ("PAPER-BOX", 2, "3.25"),
        ("RED-TAPE", 2, "1.50"),
    ]
    result = compare(tmp_path, document("order", split), example("invoice"))
    assert result["result"] == "match"
    assert result["lines"][0]["order"]["lines"] == ["01", "02"]


def test_one_sku_at_two_prices_is_not_comparable(tmp_path):
    lines = [
        ("PAPER-BOX", 2, "3.25"),
        ("PAPER-BOX", 2, "3.00"),
        ("RED-TAPE", 2, "1.50"),
    ]
    done = run(tmp_path, example("order"), document("invoice", lines))
    assert done.returncode == 2 and done.stdout == ""
    assert done.stderr == (
        "invoice: PAPER-BOX appears at unit prices 3.25 and 3.00, "
        "so its lines can't be combined\n"
    )


def test_tds_that_disagrees_with_its_own_lines(tmp_path):
    invoice = document("invoice", ORDERED, cents=1700)
    result = compare(tmp_path, example("order"), invoice)
    assert result["discrepancies"] == [
        "Invoice TDS 17.00 differs from its own lines 16.00",
        "Invoice TDS 17.00 differs from the order total 16.00",
    ]
    assert all(line["match"] for line in result["lines"])


def test_fractional_cents_are_never_rounded(tmp_path):
    lines = [("PAPER-BOX", 3, "0.3333")]
    order = document("order", lines)
    result = compare(tmp_path, order, document("invoice", lines, cents=100))
    assert result["order"]["total"] == "0.9999"
    assert result["discrepancies"] == [
        "Invoice TDS 1.00 differs from its own lines 0.9999",
        "Invoice TDS 1.00 differs from the order total 0.9999",
    ]


@pytest.mark.parametrize(
    ("order", "invoice", "message"),
    [
        ("order", "shipment", "invoice: expected exactly one 810, found 856"),
        ("invoice", "invoice", "order: expected exactly one 850, found 810"),
        ("order", "two-invoices", "invoice: expected exactly one 810, found 810, 810"),
        ("order", "bad-syntax", "invoice: not a valid interchange"),
        ("order", "bad-envelope", "invoice: not a valid interchange"),
    ],
)
def test_inputs_that_cannot_be_compared_exit_2(tmp_path, order, invoice, message):
    sample = example("invoice")
    one_set = sample[sample.index("ST*810") : sample.index("GE*")]
    wires = {
        "order": example("order"),
        "invoice": sample,
        "shipment": example("shipment"),
        # A valid group carrying two invoices: comparison needs exactly one.
        "two-invoices": sample.replace(
            one_set, one_set + one_set.replace("*0100", "*0101")
        ).replace("GE*1*43", "GE*2*43"),
        "bad-syntax": sample.replace("TDS*1600", "TDS*16.00"),
        "bad-envelope": sample.replace("GE*1*43", "GE*1*44"),
    }
    done = run(tmp_path, wires[order], wires[invoice])
    assert done.returncode == 2 and done.stdout == ""
    assert done.stderr.startswith(message)
