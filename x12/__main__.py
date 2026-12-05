import argparse
import json
import sys
from pathlib import Path

from .reconcile import describe, reconcile
from .report import render
from .translator import InterchangeRejected, parse, receive, serialize


def main():
    parser = argparse.ArgumentParser(
        description="Translate a synthetic X12 004010 interchange"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("decode", "encode", "receive"):
        command = commands.add_parser(name)
        command.add_argument("file", type=Path)
        if name == "receive":
            command.add_argument("--ledger", required=True)
    report = commands.add_parser(
        "report", help="inspect a disposable receiver session as HTML"
    )
    report.add_argument("files", nargs="+", type=Path)
    compare = commands.add_parser(
        "reconcile", help="compare one 850 order with one 810 invoice"
    )
    compare.add_argument("order", type=Path)
    compare.add_argument("invoice", type=Path)
    compare.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "report":
            print(render(args.files))
            return 0
        if args.command == "reconcile":
            result = reconcile(
                args.order.read_text(encoding="ascii"),
                args.invoice.read_text(encoding="ascii"),
            )
            print(json.dumps(result, indent=2) if args.json else describe(result))
            return 0 if result["result"] == "match" else 1
        data = args.file.read_text(encoding="ascii")
        if args.command == "decode":
            print(json.dumps(parse(data), indent=2))
        elif args.command == "encode":
            sys.stdout.write(serialize(json.loads(data)))
        else:
            ack, status = receive(data, args.ledger)
            sys.stdout.write(ack)
            return 0 if status == "A" else 2
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OSError,
    ) as exc:
        if isinstance(exc, InterchangeRejected):
            sys.stdout.write(exc.ack)
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
