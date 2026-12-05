import argparse
import json
import sys
from pathlib import Path

from .translator import parse, receive, serialize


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
    args = parser.parse_args()
    try:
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
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
