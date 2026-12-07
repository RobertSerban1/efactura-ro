"""Modelul normalizat al unei facturi, independent de formatul sursă."""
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
    """'RO 12345678' -> '12345678'. Păstrează doar cifrele; codurile străine rămân cum sunt."""
    if not raw:
        return ""
    s = raw.strip().upper().replace(" ", "")
    if s.startswith("RO") and s[2:].isdigit():
        return s[2:]
    return s


def cui_checks_out(cui: str) -> bool:
    """CUI-ul românesc are cifra de control bună (ultima cifră, după cheia 753217532). Unul care nu o are nu poate fi al
    unei firme reale: nu se întreabă ANAF despre el (CUI-urile fictive din demo și din teste sunt făcute așa)."""
    if not (cui.isdigit() and 2 <= len(cui) <= 10):
        return False
    body, control = cui[:-1].rjust(9, "0"), int(cui[-1])
    rest = sum(int(a) * int(b) for a, b in zip(body, "753217532")) * 10 % 11
    return (0 if rest == 10 else rest) == control


# Prefixe GS1 pentru coduri interne, nu globale: cântărite în magazin, cupoane, numerotarea proprie a unui comerciant
# (GTIN-13 cu 02, 04, 20-29 și 05/98/99). Același număr poate fi alt produs în alt magazin, deci nu identifică nimic.
GTIN_INTERNAL = re.compile(r"^(0[245]|2\d|9[89])")


def gtin_ok(code: str | None) -> str | None:
    """Codul de bare (EAN/GTIN-8, 12, 13 sau 14) cu cifra de control bună, adus la 14 cifre; altfel None. Un cod cu cifra
    de control greșită (o cifră scrisă greșit sau un număr intern) nu identifică produsul și nu se folosește niciodată."""
    digits = re.sub(r"\s", "", code or "")
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14) or not digits.strip("0"):
        return None
    body = [int(x) for x in digits[:-1]][::-1]
    if (10 - sum(x * (3 if i % 2 == 0 else 1) for i, x in enumerate(body)) % 10) % 10 != int(digits[-1]):
        return None
    full = digits.zfill(14)
    return None if GTIN_INTERNAL.match(full[1:]) else full


# O lună scrisă cu cifre, lângă an: „2026-11”, „2026/11”, „11/2026”, „11.2026”, „11-2026”. Fără ea scoasă, fiecare lună ar
# fi alt articol („Administrare clădire 2026-10” ≠ „... 2026-11”) și nicio verificare n-ar vedea istoricul.
MONTH_NUMBERS = re.compile(r"\b(?:(?:19|20)\d{2}[./-](?:0?[1-9]|1[0-2])|(?:0?[1-9]|1[0-2])[./-](?:19|20)\d{2})\b")


def item_key(description: str, code: str | None = None) -> str:
    """Cheia stabilă după care urmărim un produs/serviciu de la o lună la alta.

    Codul articolului are prioritate. Altfel, descrierea fără diacritice, fără
    lună/an/dată, ca „Mentenanță octombrie 2026” și „Mentenanță septembrie 2026”
    să fie același lucru.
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
    """Numele unei firme fără forma juridică, pentru căutare în descrieri."""
    s = strip_diacritics(name).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = [w for w in s.split() if w not in _FORME_JURIDICE]
    return " ".join(words)


@dataclass
class Party:
    cui: str
    name: str
    site: str = ""          # site-ul firmei, din emailul sau adresa web de pe factură (doar domeniul; '' = nespus)
    region: str = ""        # județul din adresă (CountrySubentity „RO-GJ” → „GJ”; '' = nespus)


FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.ro", "yahoo.co.uk", "hotmail.com", "outlook.com",
             "live.com", "msn.com", "icloud.com", "me.com", "mail.com", "gmx.com", "gmx.net", "gmx.de", "protonmail.com",
             "proton.me", "aol.com", "zoho.com", "yandex.com", "mail.ru", "rdslink.ro", "clicknet.ro"}
_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)+$")


def site_of(email: str | None = None, website: str | None = None) -> str:
    """Site-ul unei firme de pe factură: adresa web, altfel domeniul emailului; nu unul gratuit (gmail, yahoo...), care nu
    spune nimic despre firmă. Doar domeniul se păstrează, nu adresa de email (care poate fi a unei persoane)."""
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
    adjust: Decimal = Decimal(0)     # adaosurile minus reducerile de pe linie (AllowanceCharge), deja în net_amount
    period_start: date | None = None # perioada facturată: a liniei (InvoicePeriod pe linie) sau, altfel, a facturii
    period_end: date | None = None
    vat_category: str | None = None  # felul TVA-ului pe linie (ClassifiedTaxCategory/ID): S, Z, E, AE, K, G, O...
    gtin: str | None = None          # codul de bare al produsului (StandardItemIdentification, GTIN), doar cu cifra de control bună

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
    due_date: date | None = None     # scadența, dacă factura o spune
    ref_number: str = ""             # la o notă de credit: numărul facturii pe care o stornează
    ibans: tuple[str, ...] = ()      # conturile în care furnizorul cere plata (PaymentMeans), normalizate
    # pentru verificarea facturii cu ea însăși (cota de TVA, socotelile, cursul valutar)
    supply_date: date | None = None  # data livrării / a faptului generator: TaxPointDate, livrarea sau sfârșitul perioadei
    lines_total: Decimal | None = None   # suma liniilor, cum o scrie factura (LineExtensionAmount)
    doc_adjust: Decimal = Decimal(0)     # adaosurile minus reducerile la nivel de document
    vat_breakdown: tuple[tuple[Decimal, Decimal, Decimal], ...] = ()   # (cota, baza, TVA) pe fiecare cotă
    tax_currency: str = ""               # moneda în care e scris și TVA-ul (RON la o factură în valută)
    vat_tax_currency: Decimal | None = None   # TVA-ul în acea monedă
    prepaid: Decimal = Decimal(0)        # avansul deja plătit, scăzut din total (LegalMonetaryTotal/PrepaidAmount)
    vat_exemptions: str = ""             # motivele scutirii de TVA scrise pe factură, pe cote („E: VATEX-EU-...”)
    payment_means: str = ""              # felul plății (PaymentMeansCode): 10 = numerar, 30/42/58 = transfer...; mai multe cu „,”
    buyer_vat: str = ""                  # codul de TVA al cumpărătorului, cum e scris pe factură (PartyTaxScheme), fără spații
    buyer_country: str = ""              # țara cumpărătorului din adresa lui (PostalAddress/Country), „RO”, „DE”...; '' = nespus

    @property
    def month(self) -> str:
        return self.issue_date.strftime("%Y-%m")




_COUNTY = re.compile(r"^(?:RO-)?([A-Z]{2})$")


def region_of(subentity: str | None) -> str | None:
    """Județul din adresa firmei: „RO-GJ” sau „GJ” → „GJ”. Altceva (oraș, text liber) → None."""
    m = _COUNTY.match((subentity or "").strip().upper())
    return m.group(1) if m else None
