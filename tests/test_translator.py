import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from x12.translator import (
    InterchangeRejected,
    interchange_header,
    parse,
    receive,
    serialize,
    technical_ack,
)

EXAMPLES = Path("examples")


def example(name="order"):
    return (EXAMPLES / f"{name}.edi").read_text()


@pytest.mark.parametrize("name", ["order", "shipment", "invoice"])
def test_golden_round_trip(name):
    golden = json.loads(Path(f"tests/golden/{name}.json").read_text())
    wire = example(name)
    assert parse(wire) == golden
    assert serialize(golden) == wire


@pytest.mark.parametrize(
    ("name", "before", "after", "expected"),
    [
        ("order", "GE*1*41", "GE*1*99", "AK9*R*1*1*0*4"),
        ("order", "GE*1*41", "GE*9*41", "AK9*R*9*1*0*5"),
        ("order", "GE*1*41~", "", "AK9*R*1*1*0*3"),
        ("order", "*004010~", "*005010~", "AK9*R*1*1*0*2"),
        ("order", "GS*PO", "GS*XX", "AK9*R*1*1*0*1"),
        ("order", "SE*6*0100", "SE*6*0200", "AK5*R*3"),
        ("order", "SE*6", "SE*9", "AK5*R*4"),
        ("order", "SE*6*0100~", "", "AK5*R*2"),
        ("order", "ST*850", "ST*810", "AK5*R*1"),
        ("order", "BEG*00", "BEG*XX", "AK3*BEG*2**8~AK4*1**7~AK5*R*5"),
        ("order", "20260115", "20260231", "AK3*BEG*2**8~AK4*5**8"),
        ("order", "*PAPER-BOX", "*", "AK3*PO1*3**8~AK4*7**1"),
        ("order", "*4*EA", "*12345678*EA", "AK3*PO1*3**8~AK4*2**5"),
        ("order", "*4*EA", "*4X*EA", "AK3*PO1*3**8~AK4*2**6"),
        ("order", "*3.25*", "*3.12345*", "AK3*PO1*3**8~AK4*4**5"),
        ("order", "*00*NE*", "*00*N*", "AK3*BEG*2**8~AK4*2**4"),
        ("shipment", "0930", "09301", "AK3*BSN*2**8~AK4*4**5"),
        ("order", "CTT*2", "REF*2", "AK3*CTT*5**3~AK5*R*5"),
        ("order", "CTT*2", "CTT*2*2", "AK3*CTT*5**8~AK4*2**3"),
        ("order", "CTT*2", "CTT*1", "AK3*CTT*5**8~AK4*1**7"),
        ("shipment", "0930", "2561", "AK3*BSN*2**8~AK4*4**9"),
        ("shipment", "HL*3*1*I", "HL*2*1*I", "AK3*HL*7**8~AK4*1**7"),
        ("shipment", "HL*3*1*I", "HL*3*9*I", "AK3*HL*7**8~AK4*2**7"),
        ("invoice", "TDS*1600", "TDS*16.00", "AK3*TDS*5**8~AK4*1**6"),
    ],
)
def test_rejects_with_localized_997(name, before, after, expected):
    wire = example(name).replace(before, after)
    with pytest.raises(ValueError):
        parse(wire)
    ack, status = receive(wire, ":memory:")
    assert status == "R"
    assert f"~{expected}~" in ack
    segments = ack.split("~")
    se = segments[-4].split("*")
    assert se == ["SE", str(len(segments[2:-3])), "0001"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("*0*T*:", "*0*T**"),
        ("LAB-SENDER     *", "LAB-SENDER*"),
        ("*ZZ*LAB-SENDER", "*01*LAB-SENDER"),
        ("*000000041*0*T", "*00000004A*0*T"),
    ],
)
def test_unaddressable_input_does_not_consume_control_number(tmp_path, old, new):
    ledger = tmp_path / "ledger"
    with pytest.raises(ValueError) as caught:
        receive(example().replace(old, new), ledger)
    assert not isinstance(caught.value, InterchangeRejected)
    ack, status = receive(example(), ledger)
    assert status == "A"
    assert ack.endswith("GE*1*1~IEA*1*000000001~")


@pytest.mark.parametrize(
    ("old", "new", "note"),
    [
        ("IEA*1*000000041", "IEA*1*000000099", "001"),
        ("ISA*00*", "ISA*01*", "010"),
        ("ISA*00*          *", "ISA*00*AUTHVALUE1*", "011"),
        ("*          *00*          *ZZ", "*          *01*          *ZZ", "012"),
        ("*00*          *ZZ*LAB-S", "*00*SECURITY01*ZZ*LAB-S", "013"),
        ("*ZZ*LAB-RECEIVER   *", "*ZZ*LAB-OTHER      *", "009"),
        ("260117*0935", "260117*2561", "015"),
        ("*U*00401*", "*X*00401*", "016"),
        ("*00401*", "*00501*", "017"),
        ("*000000041*0*T*:", "*000000041*1*T*:", "019"),
        ("*0*T*:", "*0*P*:", "020"),
        ("IEA*1*", "IEA*2*", "021"),
        ("~IEA", "~GS~IEA", "021"),
        ("~GE*", "~ISA~GE*", "022"),
        ("~IEA*1*000000041~", "~", "023"),
        ("*41*X*", "*ABC*X*", "024"),
        ("ST*850*0100", "ST*850*AB", "024"),
        ("GE*1*41~", "GE*1*41*9~", "024"),
        ("*LAB-SENDER*LAB-RECEIVER*", "*LAB-SENDER*LAB-R0CEIVER*", "024"),
        ("*LAB-SENDER*LAB-RECEIVER*", "*LAB-SENDEWR*LAB-RECEIVER*", "024"),
    ],
)
def test_readable_envelope_faults_return_ta1_without_claiming_the_control(
    tmp_path, old, new, note
):
    ledger = tmp_path / "ledger"
    wire = example().replace(old, new, 1)
    with pytest.raises(InterchangeRejected) as caught:
        receive(wire, ledger)
    ta1 = caught.value.ack
    isa = wire[:105].split("*")
    assert caught.value.note == note and isa[13] == "000000041"
    assert f"~TA1*000000041*{isa[9]}*{isa[10]}*R*{note}~IEA*0*000000001~" in ta1
    assert ta1[35:50].strip() == "LAB-RECEIVER"
    assert ta1[54:69].strip() == "LAB-SENDER"
    ack, status = receive(example(), ledger)
    assert status == "A"
    assert ack.endswith("GE*1*2~IEA*1*000000002~")


def test_ta1_echoes_an_impossible_date_and_time_verbatim(tmp_path):
    with pytest.raises(InterchangeRejected) as caught:
        receive(example().replace("260117*0935", "260231*0960"), tmp_path / "l")
    assert caught.value.note == "014"
    assert "~TA1*000000041*260231*0960*R*014~" in caught.value.ack


def test_golden_ta1_wire():
    wire = example().replace("IEA*1*000000041", "IEA*1*000000099")
    now = datetime(2026, 12, 5, 9, 30, tzinfo=UTC)
    assert technical_ack(interchange_header(wire), 7, "001", now) == (
        "ISA*00*          *00*          *ZZ*LAB-RECEIVER   *ZZ*LAB-SENDER     "
        "*261205*0930*U*00401*000000007*0*T*:~"
        "TA1*000000041*260117*0935*R*001~IEA*0*000000007~"
    )


def test_partial_acceptance_and_duplicate_transaction_control():
    wire = example()
    tx = wire[wire.index("ST*") : wire.index("GE*")]
    wire = wire.replace("GE*1*41", tx + "GE*2*41")
    ack, status = receive(wire, ":memory:")
    assert status == "P"
    assert "AK2*850*0100~AK5*A~AK2*850*0100~AK5*R*7~AK9*P*2*2*1~" in ack
    fixed = wire.replace(tx + tx, tx + tx.replace("0100", "0101"))
    assert serialize(parse(fixed)) == fixed


def test_two_simultaneous_receivers_claim_one_interchange(tmp_path):
    ledger = tmp_path / "ledger"

    def attempt(_):
        try:
            return receive(example(), ledger)[1]
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [
            "A",
            "Duplicate interchange control number",
        ]
    with sqlite3.connect(ledger) as db:
        claims = "select count(*) from receipts where control is not null"
        assert db.execute(claims).fetchone() == (1,)
        # The loser's TA1 took outbound control 2 without claiming an interchange.
        replies = "select count(*) from receipts where control is null"
        assert db.execute(replies).fetchone() == (1,)
    other_sender = example().replace("LAB-SENDER", "LAB-SECOND")
    assert "IEA*1*000000003~" in receive(other_sender, ledger)[0]


def test_conflicting_json_cannot_smuggle_a_segment():
    doc = parse(example())
    doc["transactions"][0]["body"][1]["sku"] = "BOX~CTT*99"
    with pytest.raises(ValueError):
        serialize(doc)


@given(
    name=st.sampled_from(["order", "shipment", "invoice"]),
    sku=st.text(
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=1, max_size=12
    ),
    control=st.integers(min_value=0, max_value=999999999),
    separators=st.sampled_from([("*", "~"), ("|", "!"), ("^", "'")]),
    price=st.decimals(min_value="0.01", max_value="9999.99", places=2),
)
def test_generated_wires_are_stable(name, sku, control, separators, price):
    wire = example(name)
    original = wire[90:99]
    assert original.isdigit()
    wire = wire.replace(original, f"{control:09d}").replace("PAPER-BOX", sku)
    wire = (
        wire.replace("3.25", str(price))
        .replace("*", separators[0])
        .replace("~", separators[1])
    )
    assert serialize(parse(wire)) == wire


@given(
    name=st.sampled_from(["order", "shipment", "invoice"]),
    control=st.integers(min_value=0, max_value=999999999),
    shift=st.integers(min_value=1, max_value=999999999),
    separators=st.sampled_from([("*", "~"), ("|", "!"), ("^", "'")]),
)
def test_generated_trailer_mismatches_get_a_ta1_in_the_senders_syntax(
    name, control, shift, separators
):
    trailer = (control + shift) % 1_000_000_000
    wire = example(name)
    wire = wire.replace(wire[90:99], f"{control:09d}")
    wire = wire[: wire.rindex("IEA*1*")] + f"IEA*1*{trailer:09d}~"
    element, end = separators
    wire = wire.replace("*", element).replace("~", end)
    with pytest.raises(InterchangeRejected) as caught:
        receive(wire, ":memory:")
    ta1 = caught.value.ack
    assert (ta1[3], ta1[104], ta1[105]) == (element, ":", end)
    rows = [row.split(element) for row in ta1.split(end)[:-1]]
    assert rows[1] == ["TA1", f"{control:09d}", wire[70:76], wire[77:81], "R", "001"]
    assert rows[2] == ["IEA", "0", rows[0][13]] and len(rows) == 3


def test_cli_disk_round_trip_ack_and_replay(tmp_path):
    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "x12", *args],
            check=False,
            capture_output=True,
            text=True,
        )

    wire = EXAMPLES / "shipment.edi"
    decoded = run("decode", wire)
    assert decoded.returncode == 0
    mapped = tmp_path / "shipment.json"
    mapped.write_text(decoded.stdout)
    encoded = run("encode", mapped)
    assert encoded.returncode == 0 and encoded.stdout == wire.read_text()
    ledger = tmp_path / "receipts"
    reply = run("receive", wire, "--ledger", ledger)
    assert reply.returncode == 0
    assert (
        "~ST*997*0001~AK1*SH*42~AK2*856*0100~AK5*A~AK9*A*1*1*1~SE*6*0001~"
        in reply.stdout
    )
    assert reply.stdout[35:50].strip() == "LAB-RECEIVER"
    assert reply.stdout[54:69].strip() == "LAB-SENDER"
    replay = run("receive", wire, "--ledger", ledger)
    assert replay.returncode == 2
    assert replay.stdout.endswith("~TA1*000000042*260117*0935*R*025~IEA*0*000000002~")
    assert replay.stdout[35:50].strip() == "LAB-RECEIVER"
    assert "Duplicate interchange" in replay.stderr
