"""Compare one synthetic 850 purchase order with one 810 invoice, read-only.

Both files must parse under the local agreement first. The comparison never
calls the receiver, so a 997 or TA1 outcome neither implies nor blocks a match.

Line policy: lines pair by SKU, not by PO101/IT101 line number. Repeated lines
for one SKU at one unit price are combined by summing their quantities, so a
split invoice line still matches. One SKU at two unit prices in the same
document is ambiguous and the pair is reported as not comparable.

Money stays in Decimal from the wire text. Nothing is rounded, so a line sum
with fractions of a cent can never equal a TDS stated in whole cents.
"""

from decimal import Decimal

from .translator import parse

CENT = Decimal("0.01")
KINDS = {"850": ("order", "PO1"), "810": ("invoice", "IT1")}


class NotComparable(ValueError):
    """The two files can't be compared under this agreement."""


def money(value):
    cents = value.quantize(CENT)
    return str(cents) if cents == value else format(value.normalize(), "f")


def single(wire, kind):
    label, line_tag = KINDS[kind]
    try:
        document = parse(wire)
    except ValueError as error:
        raise NotComparable(f"{label}: not a valid interchange ({error})") from error
    types = [tx["type"] for tx in document["transactions"]]
    if types != [kind]:
        found = ", ".join(types)
        raise NotComparable(f"{label}: expected exactly one {kind}, found {found}")
    tx = document["transactions"][0]
    items = {}
    for record in tx["body"]:
        if record["segment"] != line_tag:
            continue
        sku, price = record["sku"], Decimal(record["unit_price"])
        item = items.setdefault(sku, {"quantity": 0, "unit_price": price, "lines": []})
        if item["unit_price"] != price:
            raise NotComparable(
                f"{label}: {sku} appears at unit prices {item['unit_price']} and "
                f"{price}, so its lines can't be combined"
            )
        item["quantity"] += int(record["quantity"])
        item["lines"].append(record["line"])
    for item in items.values():
        item["amount"] = item["quantity"] * item["unit_price"]
    # ISA05 through ISA08 identify the qualified interchange sender and receiver.
    return document["isa"][4:8], tx, items


def side(item):
    if item is None:
        return None
    return {
        "quantity": item["quantity"],
        "unit_price": money(item["unit_price"]),
        "amount": money(item["amount"]),
        "lines": item["lines"],
    }


def reconcile(order_wire, invoice_wire):
    """Return the comparison, or raise NotComparable for unusable inputs."""
    order_partners, order, ordered = single(order_wire, "850")
    invoice_partners, invoice, invoiced = single(invoice_wire, "810")
    if order_partners != invoice_partners:
        raise NotComparable("Order and invoice have different interchange partners")
    beg, big, tds = order["body"][0], invoice["body"][0], invoice["body"][-1]
    found = []
    if big["order_id"] != beg["order_id"]:
        found.append(
            f"Order reference: invoice cites {big['order_id']}, "
            f"order is {beg['order_id']}"
        )
    if big["order_date"] != beg["order_date"]:
        found.append(
            f"Order date: invoice cites {big['order_date']}, "
            f"order is dated {beg['order_date']}"
        )
    lines = []
    for sku in [*ordered, *(sku for sku in invoiced if sku not in ordered)]:
        o, i = ordered.get(sku), invoiced.get(sku)
        before = len(found)
        if i is None:
            found.append(f"{sku}: ordered {o['quantity']}, not invoiced")
        elif o is None:
            found.append(f"{sku}: invoiced {i['quantity']}, not on the order")
        else:
            for name, key, show in (
                ("quantity", "quantity", str),
                ("unit price", "unit_price", money),
                ("line amount", "amount", money),
            ):
                if o[key] != i[key]:
                    found.append(
                        f"{sku} {name}: ordered {show(o[key])}, invoiced {show(i[key])}"
                    )
        lines.append(
            {
                "sku": sku,
                "order": side(o),
                "invoice": side(i),
                "match": len(found) == before,
            }
        )
    order_total = sum((o["amount"] for o in ordered.values()), Decimal("0.00"))
    line_total = sum((i["amount"] for i in invoiced.values()), Decimal("0.00"))
    billed = Decimal(tds["total_cents"]).scaleb(-2)
    if billed != line_total:
        found.append(
            f"Invoice TDS {money(billed)} differs from its own lines "
            f"{money(line_total)}"
        )
    if billed != order_total:
        found.append(
            f"Invoice TDS {money(billed)} differs from the order total "
            f"{money(order_total)}"
        )
    return {
        "result": "mismatch" if found else "match",
        "order": {
            "order_id": beg["order_id"],
            "order_date": beg["order_date"],
            "total": money(order_total),
        },
        "invoice": {
            "invoice_id": big["invoice_id"],
            "order_id": big["order_id"],
            "order_date": big["order_date"],
            "lines_total": money(line_total),
            "tds_total": money(billed),
        },
        "lines": lines,
        "discrepancies": found,
    }


def describe(result):
    """Render a comparison as a short plain-text table."""
    order, invoice = result["order"], result["invoice"]
    out = [
        f"Order {order['order_id']} dated {order['order_date']}",
        (
            f"Invoice {invoice['invoice_id']} cites order {invoice['order_id']} "
            f"dated {invoice['order_date']}"
        ),
        "",
    ]
    header = (
        "SKU",
        "Ordered",
        "Invoiced",
        "PO price",
        "Inv price",
        "PO amt",
        "Inv amt",
    )
    rows = [header]
    for line in result["lines"]:
        o, i = line["order"] or {}, line["invoice"] or {}
        # Each order value sits beside its invoice counterpart.
        rows.append(
            (
                line["sku"],
                *(
                    str(part.get(key, "-"))
                    for key in ("quantity", "unit_price", "amount")
                    for part in (o, i)
                ),
            )
        )
    widths = [max(len(row[n]) for row in rows) for n in range(7)]
    for row, line in zip(rows, [None, *result["lines"]], strict=True):
        cells = [row[0].ljust(widths[0])]
        cells += [cell.rjust(width) for cell, width in zip(row[1:], widths[1:])]
        status = "" if line is None else "  ok" if line["match"] else "  DIFF"
        out.append("  ".join(cells) + status)
    out += [
        "",
        (
            f"Order total {order['total']}, invoice lines {invoice['lines_total']}, "
            f"invoice TDS {invoice['tds_total']}"
        ),
    ]
    if result["discrepancies"]:
        count = len(result["discrepancies"])
        out.append(f"MISMATCH: {count} discrepanc{'y' if count == 1 else 'ies'}")
        out += [f"  {item}" for item in result["discrepancies"]]
    else:
        out.append("MATCH: invoice agrees with the order on reference, lines and total")
    return "\n".join(out)
