"""The normalized invoice model, independent of the source format."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

LUNI_RO = [
    "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie",
    "august", "septembrie", "octombrie", "noiembrie", "decembrie",
    "ian", "feb", "mar", "apr", "iun", "iul", "aug", "sep", "sept", "oct", "nov", "dec",
]
_FORME_JURIDICE = {"srl", "sa", "srl-d", "pfa", "ii", "if", "snc", "scs", "sca", "ra"}


def strip_diacritics(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    return "".join(c for c in norm if not unicodedata.combining(c))


def normalize_cui(raw: str | None) -> str:
    """'RO 12345678' -> '12345678'. Keeps only the digits; foreign codes are kept as they are."""
    if not raw:
        return ""
    s = raw.strip().upper().replace(" ", "")
    if s.startswith("RO") and s[2:].isdigit():
        return s[2:]
    return s


def cui_checks_out(cui: str) -> bool:
    """A Romanian CUI (tax ID) has a valid check digit (the last digit, using the key 753217532). One without it cannot belong
    to a real company, so ANAF is not asked about it (fictive CUIs in demos and tests are built this way)."""
    if not (cui.isdigit() and 2 <= len(cui) <= 10):
        return False
    body, control = cui[:-1].rjust(9, "0"), int(cui[-1])
    rest = sum(int(a) * int(b) for a, b in zip(body, "753217532")) * 10 % 11
    return (0 if rest == 10 else rest) == control


# GS1 prefixes for internal codes, not global ones: in-store weighed items, coupons, a retailer's own numbering
# (GTIN-13 starting with 02, 04, 20-29 and 05/98/99). The same number can be another product in another shop, so it identifies nothing.
GTIN_INTERNAL = re.compile(r"^(0[245]|2\d|9[89])")


def gtin_ok(code: str | None) -> str | None:
    """The barcode (EAN/GTIN-8, 12, 13 or 14) with a valid check digit, padded to 14 digits; otherwise None. A code with a wrong
    check digit (a mistyped digit or an internal number) does not identify the product and is never used."""
    digits = re.sub(r"\s", "", code or "")
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14) or not digits.strip("0"):
        return None
    body = [int(x) for x in digits[:-1]][::-1]
    if (10 - sum(x * (3 if i % 2 == 0 else 1) for i, x in enumerate(body)) % 10) % 10 != int(digits[-1]):
        return None
    full = digits.zfill(14)
    return None if GTIN_INTERNAL.match(full[1:]) else full


# A month written in digits next to a year: "2026-11", "2026/11", "11/2026", "11.2026", "11-2026". Without removing it,
# every month would be a different item ("Building admin 2026-10" != "... 2026-11") and no check would see the history.
MONTH_NUMBERS = re.compile(r"\b(?:(?:19|20)\d{2}[./-](?:0?[1-9]|1[0-2])|(?:0?[1-9]|1[0-2])[./-](?:19|20)\d{2})\b")


def item_key(description: str, code: str | None = None) -> str:
    """The stable key used to follow a product/service from one month to the next.

    The item code takes priority. Otherwise, the description without diacritics and without
    month/year/date, so that "Mentenanță octombrie 2026" and "Mentenanță septembrie 2026" are the same item.
    """
    if code and code.strip():
        return "cod:" + code.strip().lower()
    s = strip_diacritics(description).lower()
    s = re.sub(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b", " ", s)  # date
    s = MONTH_NUMBERS.sub(" ", s)                                  # luni scrise cu cifre: 2026-11, 11/2026, 11.2026
    s = re.sub(r"\b(19|20)\d{2}\b", " ", s)                       # ani
    s = re.sub(r"\b(" + "|".join(LUNI_RO) + r")\b\.?", " ", s)
    s = re.sub(r"\b(luna|perioada|aferent[aă]?)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return "txt:" + " ".join(s.split())


def name_tokens(name: str) -> str:
    """A company name without its legal form, for searching in descriptions."""
    s = strip_diacritics(name).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = [w for w in s.split() if w not in _FORME_JURIDICE]
    return " ".join(words)


@dataclass
class Party:
    cui: str
    name: str
    site: str = ""          # the company's website, from the email or web address on the invoice (domain only; '' = not stated)
    region: str = ""        # county from the address (CountrySubentity "RO-GJ" -> "GJ"; '' = not stated)


FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.ro", "yahoo.co.uk", "hotmail.com", "outlook.com",
             "live.com", "msn.com", "icloud.com", "me.com", "mail.com", "gmx.com", "gmx.net", "gmx.de", "protonmail.com",
             "proton.me", "aol.com", "zoho.com", "yandex.com", "mail.ru", "rdslink.ro", "clicknet.ro"}
_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)+$")


def site_of(email: str | None = None, website: str | None = None) -> str:
    """A company's website from the invoice: the web address, otherwise the email domain; not a free provider (gmail, yahoo...),
    which says nothing about the company. Only the domain is kept, not the email address (which may belong to a person)."""
    for raw, mail in ((website, False), (email, True)):
        raw = (raw or "").strip().lower()
        if mail:
            if "@" not in raw:
                continue
            raw = raw.rsplit("@", 1)[1]
        raw = re.sub(r"^[a-z]+://", "", raw).split("/")[0].split("?")[0].split(":")[0].strip(" .>")
        raw = raw.removeprefix("www.")
        if raw and len(raw) <= 100 and _DOMAIN.match(raw) and raw not in FREE_MAIL:
            return raw
    return ""


@dataclass
class InvoiceLine:
    line_no: str
    description: str
    item_code: str | None
    quantity: Decimal
    unit_code: str | None
    unit_price: Decimal
    net_amount: Decimal
    vat_rate: Decimal | None
    adjust: Decimal = Decimal(0)     # charges minus allowances on the line (AllowanceCharge), already included in net_amount
    period_start: date | None = None # billed period: the line's (InvoicePeriod on the line) or, otherwise, the invoice's
    period_end: date | None = None
    vat_category: str | None = None  # felul TVA-ului pe linie (ClassifiedTaxCategory/ID): S, Z, E, AE, K, G, O...
    gtin: str | None = None          # product barcode (StandardItemIdentification, GTIN), only with a valid check digit

    @property
    def key(self) -> str:
        return item_key(self.description, self.item_code)


@dataclass
class Invoice:
    doc_type: str                # "invoice" | "credit_note"
    number: str
    issue_date: date
    supplier: Party
    customer: Party
    currency: str
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    lines: list[InvoiceLine] = field(default_factory=list)
    period_start: date | None = None
    period_end: date | None = None
    source_file: str = ""
    file_hash: str = ""
    due_date: date | None = None     # due date, if the invoice states it
    ref_number: str = ""             # for a credit note: the number of the invoice it reverses
    ibans: tuple[str, ...] = ()      # accounts to which the supplier asks for payment (PaymentMeans), normalized
    # for checking the invoice against itself (VAT rate, arithmetic, exchange rate)
    supply_date: date | None = None  # delivery date / tax point: TaxPointDate, the delivery, or the end of the period
    lines_total: Decimal | None = None   # suma liniilor, cum o scrie factura (LineExtensionAmount)
    doc_adjust: Decimal = Decimal(0)     # adaosurile minus reducerile la nivel de document
    vat_breakdown: tuple[tuple[Decimal, Decimal, Decimal], ...] = ()   # (rate, base, VAT) for each rate
    tax_currency: str = ""               # currency in which the VAT is written (RON on a foreign-currency invoice)
    vat_tax_currency: Decimal | None = None   # the VAT in that currency
    prepaid: Decimal = Decimal(0)        # advance already paid, deducted from the total (LegalMonetaryTotal/PrepaidAmount)
    vat_exemptions: str = ""             # VAT exemption reasons written on the invoice, per rate ("E: VATEX-EU-...")
    payment_means: str = ""              # payment type (PaymentMeansCode): 10 = cash, 30/42/58 = transfer...; several separated by ","
    buyer_vat: str = ""                  # the buyer's VAT code, as written on the invoice (PartyTaxScheme), without spaces
    buyer_country: str = ""              # the buyer's country from its address (PostalAddress/Country), "RO", "DE"...; '' = not stated

    @property
    def month(self) -> str:
        return self.issue_date.strftime("%Y-%m")




_COUNTY = re.compile(r"^(?:RO-)?([A-Z]{2})$")


def region_of(subentity: str | None) -> str | None:
    """County from a company address: "RO-GJ" or "GJ" -> "GJ". Anything else (a city, free text) -> None."""
    m = _COUNTY.match((subentity or "").strip().upper())
    return m.group(1) if m else None
