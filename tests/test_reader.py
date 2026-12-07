from decimal import Decimal
from pathlib import Path
import zipfile

import pytest

from efactura import NotAnInvoice, parse_xml, read_bytes, read_path
from efactura.model import gtin_ok, item_key, normalize_cui, region_of, site_of
from tests.conftest import invoice_xml, line, party, zip_of


def test_reads_a_plain_invoice():
    inv = parse_xml(invoice_xml(number="SRV-0001", issue="2026-10-05"), "f.xml")
    assert inv.doc_type == "invoice"
    assert inv.number == "SRV-0001"
    assert inv.issue_date.isoformat() == "2026-10-05"
    assert inv.month == "2026-10"
    assert inv.supplier.cui == "12345674"          # without the "RO" prefix
    assert inv.supplier.name == "Furnizor Test SRL"
    assert inv.supplier.site == "furnizor.test"     # domeniul emailului, nu adresa
    assert inv.supplier.region == "GJ"
    assert len(inv.lines) == 1
    assert inv.lines[0].quantity == Decimal("1")
    assert inv.lines[0].unit_price == Decimal("500")
    assert inv.lines[0].vat_rate == Decimal("21")
    assert len(inv.file_hash) == 64


def test_credit_note_is_negative():
    xml = invoice_xml(number="SRV-S1", credit=True, lines=[line(1, "Maintenance", 1, 500)])
    inv = parse_xml(xml, "nc.xml")
    assert inv.doc_type == "credit_note"
    assert inv.lines[0].quantity == Decimal("-1")
    assert inv.lines[0].net_amount == Decimal("-500")


def test_a_line_with_a_valid_barcode_keeps_it():
    xml = invoice_xml(lines=[line(1, "Toner", 2, 40, gtin="4006381333931")])
    inv = parse_xml(xml, "f.xml")
    assert inv.lines[0].gtin == "04006381333931"   # adus la 14 cifre


def test_a_barcode_with_a_wrong_check_digit_is_ignored():
    xml = invoice_xml(lines=[line(1, "Toner", 2, 40, gtin="4006381333932")])
    assert parse_xml(xml, "f.xml").lines[0].gtin is None


def test_file_without_efactura_mark_is_refused():
    with pytest.raises(NotAnInvoice, match="CIUS-RO"):
        parse_xml(invoice_xml(customization="urn:altceva:1.0"), "f.xml")


def test_doctype_is_refused():
    xml = invoice_xml(doctype_line='<!DOCTYPE Invoice [<!ENTITY x SYSTEM "file:///etc/passwd">]>')
    with pytest.raises(NotAnInvoice):
        parse_xml(xml, "evil.xml")


def test_broken_xml_is_refused_not_crashing():
    with pytest.raises(NotAnInvoice):
        parse_xml(b"<Invoice><cbc:ID>", "broken.xml")


def test_zip_from_spv_reads_the_invoice_and_skips_the_signature():
    data = zip_of({
        "factura.xml": invoice_xml(number="A-1"),
        "semnatura.xml": b"<semnatura/>",
        "readme.txt": b"nu e factura",
    })
    invoices = list(read_bytes("arhiva.zip", data))
    assert [i.number for i in invoices] == ["A-1"]


def test_corrupt_zip_is_refused_as_bad_zip():
    with pytest.raises(zipfile.BadZipFile):
        list(read_bytes("arhiva.zip", b"nu e o arhiva"))


def test_read_path_walks_a_folder(tmp_path: Path):
    (tmp_path / "a.xml").write_bytes(invoice_xml(number="X-1"))
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.xml").write_bytes(invoice_xml(number="X-2"))
    (tmp_path / "sub" / "altceva.xml").write_bytes(b"<nu-e-factura/>")
    assert sorted(i.number for i in read_path(tmp_path)) == ["X-1", "X-2"]


def test_helpers():
    assert normalize_cui("RO 12345678") == "12345678"
    assert gtin_ok("4006381333931") == "04006381333931"
    assert gtin_ok("0400638133393") is None            # internal GS1 code (prefix 04) or wrong check digit
    assert region_of("RO-GJ") == "GJ" and region_of("Targu Jiu") is None
    assert site_of("ana@gmail.com") == ""             # free provider: says nothing about the company
    assert item_key("Mentenanță octombrie 2026") == item_key("Mentenanță septembrie 2026")  # months are ignored
