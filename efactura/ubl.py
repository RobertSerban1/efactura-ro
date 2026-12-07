"""Reader for Romanian e-Factura invoices (UBL 2.1 / CIUS-RO).

Accepts:
- .xml files (Invoice or CreditNote);
- .zip archives downloaded from SPV/API, containing the invoice and the ANAF signature.
"""
from __future__ import annotations

import hashlib
import io
import re
import struct
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator

from lxml import etree

from .model import Invoice, InvoiceLine, Party, gtin_ok, normalize_cui, site_of, region_of

NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
CREDIT_NS = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"


# Limits for incoming files. A real invoice is a few tens of KB; the limits are generous,
# but they stop files built on purpose to fill the server's memory (e.g. ZIP bombs).
MAX_XML_BYTES = 20 * 1024 * 1024          # a single invoice
MAX_UPLOAD_BYTES = 100 * 1024 * 1024      # one uploaded file (.xml or .zip)
MAX_ZIP_MEMBERS = 5000                    # files in one archive
MAX_ZIP_TOTAL_BYTES = 300 * 1024 * 1024   # total uncompressed content of one archive
MAX_AMOUNT = Decimal("1e13")              # above this, an amount is not real
MAX_IBANS = 5                             # payment accounts read from one invoice
MAX_LINES = 10_000                        # lines in one invoice; thousands of empty lines would keep the server busy for nothing


class NotAnInvoice(ValueError):
    """The file is not a UBL invoice (e.g. the ANAF signature, an error message)."""


class TooLarge(ValueError):
    """The file or archive exceeds the limits above."""


EFACTURA_MARK = "urn:efactura.mfinante.ro:cius-ro"   # din CustomizationID (cu litere mici): „...#compliant#urn:efactura.mfinante.ro:CIUS-RO:1.0.1”


def _parser() -> etree.XMLParser:
    """XML parser that follows nothing outside the file: no entities, no DTD, no network.
    Otherwise a malicious XML could make the server read local files or consume all memory."""
    return etree.XMLParser(resolve_entities=False, load_dtd=False, dtd_validation=False,
                           no_network=True, huge_tree=False, remove_comments=True, remove_pis=True)


def _text(node, path: str) -> str | None:
    found = node.find(path, NS)
    if found is None or found.text is None:
        return None
    return found.text.strip()


def _gtin(line) -> str | None:
    """The product barcode on the line (`StandardItemIdentification/ID`, schemeID 0160 = GTIN), only if its check digit
    is valid. Another coding scheme (different schemeID) is not a barcode."""
    node = line.find("cac:Item/cac:StandardItemIdentification/cbc:ID", NS)
    if node is None or node.text is None or (node.get("schemeID") or "0160").strip() != "0160":
        return None
    return gtin_ok(node.text.strip()[:20])


def _dec(node, path: str, default: str | None = "0") -> Decimal | None:
    raw = _text(node, path)
    if raw is None:
        return Decimal(default) if default is not None else None
    try:
        value = Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return Decimal(default) if default is not None else None
    if not value.is_finite() or abs(value) > MAX_AMOUNT:      # NaN, Infinity, 1e999999
        raise NotAnInvoice(f"Impossible number: {raw[:40]}")
    return value


def _date(node, path: str) -> date | None:
    raw = _text(node, path)
    return date.fromisoformat(raw[:10]) if raw else None


def _ibans(root) -> tuple[str, ...]:
    """Accounts to which the invoice asks for payment (cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID), without spaces,
    upper-cased, without duplicates. An IBAN has at most 34 characters; anything but letters and digits is not an account."""
    out = set()
    for node in root.findall("cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID", NS)[:MAX_IBANS]:
        value = re.sub(r"\s+", "", (node.text or "")).upper()
        if 8 <= len(value) <= 34 and value.isalnum():
            out.add(value)
    return tuple(sorted(out))


def _charges(node) -> Decimal:
    """Charges minus allowances (cac:AllowanceCharge) directly under `node`: a line or a document."""
    total = Decimal(0)
    for ac in node.findall("cac:AllowanceCharge", NS):
        amount = _dec(ac, "cbc:Amount")
        total += amount if (_text(ac, "cbc:ChargeIndicator") or "").lower() == "true" else -amount
    return total


def _party(node, role: str) -> Party:
    party = node.find(f"cac:{role}/cac:Party", NS)
    if party is None:
        return Party(cui="", name="")
    cui = (
        _text(party, "cac:PartyTaxScheme/cbc:CompanyID")
        or _text(party, "cac:PartyLegalEntity/cbc:CompanyID")
        or _text(party, "cac:PartyIdentification/cbc:ID")
        or ""
    )
    name = (
        _text(party, "cac:PartyLegalEntity/cbc:RegistrationName")
        or _text(party, "cac:PartyName/cbc:Name")
        or ""
    )
    site = site_of(_text(party, "cac:Contact/cbc:ElectronicMail"), _text(party, "cbc:WebsiteURI"))
    region = region_of(_text(party, "cac:PostalAddress/cbc:CountrySubentity")) or ""
    return Party(cui=normalize_cui(cui), name=name, site=site, region=region)


def parse_xml(data: bytes, source_file: str = "") -> Invoice:
    """Read one invoice. Any file that cannot be read cleanly raises NotAnInvoice."""
    if len(data) > MAX_XML_BYTES:
        raise TooLarge(f"Invoice too large: {source_file}")
    try:
        return _parse(data, source_file)
    except NotAnInvoice:
        raise
    except (ValueError, ArithmeticError) as exc:      # impossible date, division by zero, etc.
        raise NotAnInvoice(f"Invoice with invalid data: {exc}") from exc


def _parse(data: bytes, source_file: str) -> Invoice:
    try:
        root = etree.fromstring(data, _parser())
    except etree.XMLSyntaxError as exc:
        raise NotAnInvoice(f"XML invalid: {exc}") from exc
    if root.getroottree().docinfo.doctype:
        # e-Factura invoices have no DOCTYPE; one present is a sign of a deliberately crafted file
        raise NotAnInvoice("XML with DOCTYPE, refused")

    ns = etree.QName(root).namespace
    if ns == INVOICE_NS:
        doc_type, line_tag, qty_tag = "invoice", "cac:InvoiceLine", "cbc:InvoicedQuantity"
    elif ns == CREDIT_NS:
        doc_type, line_tag, qty_tag = "credit_note", "cac:CreditNoteLine", "cbc:CreditedQuantity"
    else:
        raise NotAnInvoice(f"Unexpected root element: {root.tag}")

    # Only e-Factura invoices: every invoice from SPV carries the CIUS-RO mark (BR-RO, validated by ANAF on upload). A
    # UBL file without it did not go through e-Factura (export from another program, invoice from another country) and is not read.
    if EFACTURA_MARK not in (_text(root, "cbc:CustomizationID") or "").lower():
        raise NotAnInvoice("Not an e-Factura invoice (the CIUS-RO mark is missing): only invoices from SPV are read")

    # A credit note cancels: we keep it with a negative sign so that monthly totals come out right.
    sign = Decimal(-1) if doc_type == "credit_note" else Decimal(1)

    doc_start, doc_end = _date(root, "cac:InvoicePeriod/cbc:StartDate"), _date(root, "cac:InvoicePeriod/cbc:EndDate")
    lines: list[InvoiceLine] = []
    nodes = root.findall(line_tag, NS)
    if len(nodes) > MAX_LINES:
        raise TooLarge(f"{source_file}: peste {MAX_LINES} de linii")
    for i, ln in enumerate(nodes, start=1):
        qty_node = ln.find(qty_tag, NS)
        qty = _dec(ln, qty_tag)
        price = _dec(ln, "cac:Price/cbc:PriceAmount")
        base_qty = _dec(ln, "cac:Price/cbc:BaseQuantity", default="1") or Decimal(1)
        unit_price = price / base_qty if base_qty else price
        name = _text(ln, "cac:Item/cbc:Name") or _text(ln, "cac:Item/cbc:Description") or ""
        lines.append(
            InvoiceLine(
                line_no=_text(ln, "cbc:ID") or str(i),
                description=name,
                item_code=_text(ln, "cac:Item/cac:SellersItemIdentification/cbc:ID"),
                quantity=qty * sign,
                unit_code=qty_node.get("unitCode") if qty_node is not None else None,
                unit_price=unit_price,
                net_amount=_dec(ln, "cbc:LineExtensionAmount") * sign,
                vat_rate=_dec(ln, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", default=None),
                adjust=_charges(ln) * sign,
                period_start=_date(ln, "cac:InvoicePeriod/cbc:StartDate") or doc_start,
                period_end=_date(ln, "cac:InvoicePeriod/cbc:EndDate") or doc_end,
                vat_category=(_text(ln, "cac:Item/cac:ClassifiedTaxCategory/cbc:ID") or "").upper()[:4] or None,
                gtin=_gtin(ln),
            )
        )

    totals = root.find("cac:LegalMonetaryTotal", NS)
    net = _dec(totals, "cbc:TaxExclusiveAmount") if totals is not None else Decimal(0)
    gross = _dec(totals, "cbc:TaxInclusiveAmount") if totals is not None else Decimal(0)
    lines_total = _dec(totals, "cbc:LineExtensionAmount", default=None) if totals is not None else None
    doc_adjust = (_dec(totals, "cbc:ChargeTotalAmount") - _dec(totals, "cbc:AllowanceTotalAmount")
                  if totals is not None else Decimal(0))

    # A foreign-currency invoice has two TaxTotal elements: one in the invoice currency (with the breakdown per rate) and one
    # with only the VAT in the VAT currency (lei). The first is not always the one in the invoice currency, so pick by currencyID.
    currency = _text(root, "cbc:DocumentCurrencyCode") or "RON"
    tax_currency = (_text(root, "cbc:TaxCurrencyCode") or "").upper()
    tax_totals = root.findall("cac:TaxTotal", NS)
    def _cur(tt) -> str:
        node = tt.find("cbc:TaxAmount", NS)
        return (node.get("currencyID") or currency).upper() if node is not None else currency
    main = next((tt for tt in tax_totals if tt.find("cac:TaxSubtotal", NS) is not None), None)
    if main is None:
        main = next((tt for tt in tax_totals if _cur(tt) == currency.upper()), None)
    vat = _dec(main, "cbc:TaxAmount") if main is not None else Decimal(0)
    breakdown = tuple(
        (_dec(st, "cac:TaxCategory/cbc:Percent"), _dec(st, "cbc:TaxableAmount") * sign, _dec(st, "cbc:TaxAmount") * sign)
        for st in (main.findall("cac:TaxSubtotal", NS) if main is not None else [])
    )
    # VAT exemption reasons, per rate: CIUS-RO requires them for exemptions, reverse charge, export (BR-E-10, BR-AE-10...)
    reasons = []
    for st in (main.findall("cac:TaxSubtotal", NS) if main is not None else []):
        why = " ".join(x for x in (_text(st, "cac:TaxCategory/cbc:TaxExemptionReasonCode"),
                                   _text(st, "cac:TaxCategory/cbc:TaxExemptionReason")) if x)
        if why:
            reasons.append(f"{(_text(st, 'cac:TaxCategory/cbc:ID') or '').upper()[:4]}: {why}"[:300])
    prepaid = _dec(totals, "cbc:PrepaidAmount") if totals is not None else Decimal(0)
    vat_tax_currency = None
    if tax_currency and tax_currency != currency.upper():
        other = next((tt for tt in tax_totals if tt is not main and _cur(tt) == tax_currency), None)
        if other is not None:
            vat_tax_currency = _dec(other, "cbc:TaxAmount") * sign

    issue = _date(root, "cbc:IssueDate")
    if issue is None:
        raise NotAnInvoice("Missing issue date (cbc:IssueDate)")

    return Invoice(
        doc_type=doc_type,
        number=_text(root, "cbc:ID") or "",
        issue_date=issue,
        supplier=_party(root, "AccountingSupplierParty"),
        customer=_party(root, "AccountingCustomerParty"),
        currency=currency,
        net_total=net * sign,
        vat_total=vat * sign,
        gross_total=gross * sign,
        lines=lines,
        period_start=_date(root, "cac:InvoicePeriod/cbc:StartDate"),
        period_end=_date(root, "cac:InvoicePeriod/cbc:EndDate"),
        source_file=source_file,
        file_hash=hashlib.sha256(data).hexdigest(),
        due_date=_date(root, "cbc:DueDate") or _date(root, "cac:PaymentMeans/cbc:PaymentDueDate"),
        ref_number=(_text(root, "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID") or "")[:200],
        ibans=_ibans(root),
        supply_date=(_date(root, "cbc:TaxPointDate") or _date(root, "cac:Delivery/cbc:ActualDeliveryDate")
                     or _date(root, "cac:InvoicePeriod/cbc:EndDate")),
        lines_total=lines_total * sign if lines_total is not None else None,
        doc_adjust=doc_adjust * sign,
        vat_breakdown=breakdown,
        tax_currency=tax_currency,
        vat_tax_currency=vat_tax_currency,
        prepaid=(prepaid or Decimal(0)) * sign,
        payment_means=",".join(sorted({(n.text or "").strip()[:4] for n in root.findall("cac:PaymentMeans/cbc:PaymentMeansCode", NS)
                                        if (n.text or "").strip()}))[:40],
        buyer_vat=re.sub(r"\s+", "", _text(root, "cac:AccountingCustomerParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID") or "").upper()[:30],
        vat_exemptions="; ".join(reasons)[:1000],
        buyer_country=re.sub(r"[^A-Z]", "", (_text(root, "cac:AccountingCustomerParty/cac:Party/cac:PostalAddress/cac:Country/cbc:IdentificationCode") or "").upper())[:2],
    )


def _from_zip(data: bytes, source: str) -> Iterator[Invoice]:
    """The invoices in an archive. A corrupt archive (any error from the zipfile module, not only BadZipFile: a broken
    header can also raise ValueError or struct.error) is refused as `zipfile.BadZipFile`, not as a server error."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (ValueError, struct.error, KeyError, IndexError, UnicodeDecodeError) as exc:
        raise zipfile.BadZipFile(f"Corrupt archive: {source}") from exc
    with zf:
        yield from _zip_members(zf, source)


def _zip_members(zf: zipfile.ZipFile, source: str) -> Iterator[Invoice]:
    broken = (ValueError, struct.error, KeyError, IndexError, UnicodeDecodeError)   # broken header (zipfile may raise these)
    try:
        members = zf.infolist()
    except broken as exc:
        raise zipfile.BadZipFile(f"Corrupt archive: {source}") from exc
    if len(members) > MAX_ZIP_MEMBERS:
        raise TooLarge(f"Archive with too many files: {source}")
    total = 0
    for info in members:
        member = info.filename
        base = member.rsplit("/", 1)[-1].lower()
        if info.is_dir() or not base.endswith(".xml") or base.startswith("semnatura"):
            continue
        # The size declared in the archive can lie, so we read with a cap instead of trusting it.
        try:
            with zf.open(info) as fh:
                content = fh.read(MAX_XML_BYTES + 1)
        except broken as exc:
            raise zipfile.BadZipFile(f"Corrupt archive: {source}") from exc
        total += len(content)
        if len(content) > MAX_XML_BYTES or total > MAX_ZIP_TOTAL_BYTES:
            raise TooLarge(f"Archive too large after extraction: {source}")
        try:
            yield parse_xml(content, source_file=f"{source}!{member}")
        except NotAnInvoice:
            continue


def read_bytes(name: str, data: bytes) -> Iterator[Invoice]:
    """Read a file received as bytes (e.g. uploaded through a web application): .xml or .zip."""
    lower = name.lower()
    if lower.endswith(".zip"):
        yield from _from_zip(data, name)
    elif lower.endswith(".xml") and not lower.rsplit("/", 1)[-1].startswith("semnatura"):
        try:
            yield parse_xml(data, source_file=name)
        except NotAnInvoice:
            return


def read_path(path: Path) -> Iterator[Invoice]:
    """Read a file, or recursively a folder of .xml and .zip files."""
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    for f in files:
        suffix = f.suffix.lower()
        if suffix == ".zip":
            yield from _from_zip(f.read_bytes(), str(f))
        elif suffix == ".xml" and not f.name.lower().startswith("semnatura"):
            try:
                yield parse_xml(f.read_bytes(), source_file=str(f))
            except NotAnInvoice:
                continue
