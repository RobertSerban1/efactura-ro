"""Cititor pentru facturile e-Factura (UBL 2.1 / CIUS-RO).

Acceptă:
- fișiere .xml (Invoice sau CreditNote);
- arhivele .zip descărcate din SPV/API, care conțin factura și semnătura ANAF.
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


# Limite pentru fișierele primite. O factură reală are câțiva zeci de KB; limitele sunt largi,
# dar opresc fișierele făcute anume ca să umple memoria serverului (ex. „bombe” ZIP).
MAX_XML_BYTES = 20 * 1024 * 1024          # o singură factură
MAX_UPLOAD_BYTES = 100 * 1024 * 1024      # un fișier încărcat (.xml sau .zip)
MAX_ZIP_MEMBERS = 5000                    # fișiere într-o arhivă
MAX_ZIP_TOTAL_BYTES = 300 * 1024 * 1024   # tot conținutul unei arhive, dezarhivat
MAX_AMOUNT = Decimal("1e13")              # peste atât, o sumă nu e reală
MAX_IBANS = 5                             # conturi de plată citite dintr-o factură
MAX_LINES = 10_000                        # linii într-o factură; mii de linii goale ar ține serverul ocupat degeaba


class NotAnInvoice(ValueError):
    """Fișierul nu e o factură UBL (ex. semnătura ANAF, mesaj de eroare)."""


class TooLarge(ValueError):
    """Fișierul sau arhiva depășește limitele de mai sus."""


EFACTURA_MARK = "urn:efactura.mfinante.ro:cius-ro"   # din CustomizationID (cu litere mici): „...#compliant#urn:efactura.mfinante.ro:CIUS-RO:1.0.1”


def _parser() -> etree.XMLParser:
    """Cititor XML care nu urmează nimic din afara fișierului: fără entități, fără DTD, fără rețea.
    Altfel, un XML răuvoitor ar putea face serverul să citească fișiere locale sau să consume
    toată memoria."""
    return etree.XMLParser(resolve_entities=False, load_dtd=False, dtd_validation=False,
                           no_network=True, huge_tree=False, remove_comments=True, remove_pis=True)


def _text(node, path: str) -> str | None:
    found = node.find(path, NS)
    if found is None or found.text is None:
        return None
    return found.text.strip()


def _gtin(line) -> str | None:
    """Codul de bare al produsului de pe linie (`StandardItemIdentification/ID`, schemeID 0160 = GTIN), doar dacă cifra de
    control se verifică. Alt sistem de coduri (schemeID diferit) nu e un cod de bare."""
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
        raise NotAnInvoice(f"Număr imposibil: {raw[:40]}")
    return value


def _date(node, path: str) -> date | None:
    raw = _text(node, path)
    return date.fromisoformat(raw[:10]) if raw else None


def _ibans(root) -> tuple[str, ...]:
    """Conturile în care factura cere plata (cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID), fără spații,
    cu majuscule, fără dubluri. Un IBAN are cel mult 34 de caractere; altceva decât litere și cifre nu e cont."""
    out = set()
    for node in root.findall("cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID", NS)[:MAX_IBANS]:
        value = re.sub(r"\s+", "", (node.text or "")).upper()
        if 8 <= len(value) <= 34 and value.isalnum():
            out.add(value)
    return tuple(sorted(out))


def _charges(node) -> Decimal:
    """Adaosurile minus reducerile (cac:AllowanceCharge) direct sub `node`: linie sau document."""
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
    """Citește o factură. Orice fișier care nu poate fi citit curat dă NotAnInvoice."""
    if len(data) > MAX_XML_BYTES:
        raise TooLarge(f"Factură prea mare: {source_file}")
    try:
        return _parse(data, source_file)
    except NotAnInvoice:
        raise
    except (ValueError, ArithmeticError) as exc:      # dată imposibilă, împărțire la zero etc.
        raise NotAnInvoice(f"Factură cu date invalide: {exc}") from exc


def _parse(data: bytes, source_file: str) -> Invoice:
    try:
        root = etree.fromstring(data, _parser())
    except etree.XMLSyntaxError as exc:
        raise NotAnInvoice(f"XML invalid: {exc}") from exc
    if root.getroottree().docinfo.doctype:
        # facturile e-Factura nu au DOCTYPE; unul prezent e semnul unui fișier construit cu intenție
        raise NotAnInvoice("XML cu DOCTYPE, refuzat")

    ns = etree.QName(root).namespace
    if ns == INVOICE_NS:
        doc_type, line_tag, qty_tag = "invoice", "cac:InvoiceLine", "cbc:InvoicedQuantity"
    elif ns == CREDIT_NS:
        doc_type, line_tag, qty_tag = "credit_note", "cac:CreditNoteLine", "cbc:CreditedQuantity"
    else:
        raise NotAnInvoice(f"Element rădăcină neașteptat: {root.tag}")

    # Doar facturi e-Factura: fiecare factură din SPV poartă marcajul CIUS-RO (BR-RO, validat de ANAF la încărcare). Un
    # fișier UBL fără el n-a trecut prin e-Factura (export din alt program, factură din altă țară) și nu se citește.
    if EFACTURA_MARK not in (_text(root, "cbc:CustomizationID") or "").lower():
        raise NotAnInvoice("Nu e o factură e-Factura (lipsește marcajul CIUS-RO): biblioteca citește doar facturile din SPV")

    # Nota de credit anulează: o păstrăm cu semn negativ, ca sumele lunare să iasă corect.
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

    # O factură în valută are două TaxTotal: unul în moneda facturii (cu defalcarea pe cote) și unul doar cu TVA-ul
    # în moneda TVA-ului (lei). Primul nu e mereu cel în moneda facturii, de aceea se aleg după currencyID.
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
    # motivele scutirii de TVA, pe cote: CIUS-RO le cere la scutiri, taxare inversă, export (BR-E-10, BR-AE-10...)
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
        raise NotAnInvoice("Lipsește data emiterii (cbc:IssueDate)")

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
    """Facturile dintr-o arhivă. O arhivă stricată (orice eroare a modulului zipfile, nu doar BadZipFile: un antet
    stricat poate da și ValueError sau struct.error) e refuzată ca `zipfile.BadZipFile`, nu ca eroare a serverului."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (ValueError, struct.error, KeyError, IndexError, UnicodeDecodeError) as exc:
        raise zipfile.BadZipFile(f"Arhivă stricată: {source}") from exc
    with zf:
        yield from _zip_members(zf, source)


def _zip_members(zf: zipfile.ZipFile, source: str) -> Iterator[Invoice]:
    broken = (ValueError, struct.error, KeyError, IndexError, UnicodeDecodeError)   # antet stricat (zipfile le poate da)
    try:
        members = zf.infolist()
    except broken as exc:
        raise zipfile.BadZipFile(f"Arhivă stricată: {source}") from exc
    if len(members) > MAX_ZIP_MEMBERS:
        raise TooLarge(f"Arhivă cu prea multe fișiere: {source}")
    total = 0
    for info in members:
        member = info.filename
        base = member.rsplit("/", 1)[-1].lower()
        if info.is_dir() or not base.endswith(".xml") or base.startswith("semnatura"):
            continue
        # Mărimea declarată în arhivă poate minți, așa că citim cu plafon, nu pe încredere.
        try:
            with zf.open(info) as fh:
                content = fh.read(MAX_XML_BYTES + 1)
        except broken as exc:
            raise zipfile.BadZipFile(f"Arhivă stricată: {source}") from exc
        total += len(content)
        if len(content) > MAX_XML_BYTES or total > MAX_ZIP_TOTAL_BYTES:
            raise TooLarge(f"Arhivă prea mare după dezarhivare: {source}")
        try:
            yield parse_xml(content, source_file=f"{source}!{member}")
        except NotAnInvoice:
            continue


def read_bytes(name: str, data: bytes) -> Iterator[Invoice]:
    """Citește un fișier primit ca octeți (încărcat prin aplicația web): .xml sau .zip."""
    lower = name.lower()
    if lower.endswith(".zip"):
        yield from _from_zip(data, name)
    elif lower.endswith(".xml") and not lower.rsplit("/", 1)[-1].startswith("semnatura"):
        try:
            yield parse_xml(data, source_file=name)
        except NotAnInvoice:
            return


def read_path(path: Path) -> Iterator[Invoice]:
    """Citește un fișier sau, recursiv, un folder cu .xml și .zip."""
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
