import subprocess
import sys
from pathlib import Path

from x12.report import render


def test_report_uses_one_ledger_and_actual_negative_receipts(tmp_path):
    order = Path("examples/order.edi")
    bad = tmp_path / "broken.edi"
    bad.write_text(
        order.read_text()
        .replace("000000041", "000000099")
        .replace("GE*1*41", "GE*1*17")
    )
    page = render([order, order, bad])
    assert "Duplicate interchange control number" in page
    assert "AK9*R*1*1*0*4" in page
    assert "AK9*A*1*1*1" in page
    assert "ORDER-12" in page and "PAPER-BOX" in page
    assert "<b>2</b><small>Need review</small>" in page


def test_report_command_includes_all_three_business_views():
    args = [sys.executable, "-m", "x12", "report", *(Path("examples").glob("*.edi"))]
    page = subprocess.check_output(args, text=True)
    for value in (
        "Ship notice",
        "Purchase order",
        "Invoice",
        "INV-12",
        "SHIP-12",
        "ORDER-12",
    ):
        assert value in page
    assert "<b>3</b><small>Accepted</small>" in page


def test_report_escapes_untrusted_wire_and_filename(tmp_path):
    path = tmp_path / "<payload>.edi"
    path.write_text("<script>unexpected()</script>")
    page = render([path])
    assert "<payload>" not in page and "<script>unexpected()" not in page
    assert "&lt;payload&gt;" in page and "&lt;script&gt;" in page


def test_report_rejects_a_non_ascii_file_without_dropping_the_session(tmp_path):
    order = Path("examples/order.edi")
    binary = tmp_path / "latin1.edi"
    binary.write_bytes(order.read_bytes().replace(b"PAPER-BOX", b"PAPER-B\xd6X"))
    page = render([order, binary])
    assert "Non-ASCII byte 0xD6 at offset" in page
    assert "PAPER-B\\xd6X" in page
    assert "<b>1</b><small>Accepted</small>" in page
    assert "<b>1</b><small>Need review</small>" in page


def test_report_shows_ta1_for_envelope_faults_and_duplicates(tmp_path):
    order = Path("examples/order.edi")
    mismatch = tmp_path / "mismatch.edi"
    mismatch.write_text(order.read_text().replace("IEA*1*000000041", "IEA*1*9"))
    page = render([mismatch, order, order])
    assert "TA1*000000041*260117*0935*R*001" in page
    assert "Interchange acknowledgment" in page and "Complete TA1" in page
    assert "TA1*000000041*260117*0935*R*025" in page
    assert "<dt>TA105</dt><dd>025</dd>" in page
    assert "<b>1</b><small>Accepted</small>" in page


def test_report_spells_out_control_bytes_in_the_source(tmp_path):
    path = tmp_path / "control.edi"
    path.write_bytes(b"\x00ISA\x07 bell\x7f")
    page = render([path])
    assert "\x00" not in page and "\x07" not in page and "\x7f" not in page
    assert "\\x00ISA\\x07 bell\\x7f" in page
