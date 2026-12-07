"""Fictive invoices, generated here: no real invoice is stored in the repository."""
import io
import zipfile

MARK = "urn:efactura.mfinante.ro:CIUS-RO:1.0.1"
NS = ('xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
      'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
      'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"')


def party(tag, cui, name, email="", region="GJ"):
    mail = f"<cac:Contact><cbc:ElectronicMail>{email}</cbc:ElectronicMail></cac:Contact>" if email else ""
    return (f"<cac:{tag}><cac:Party>"
            f"<cac:PartyTaxScheme><cbc:CompanyID>{cui}</cbc:CompanyID></cac:PartyTaxScheme>"
            f"<cac:PartyLegalEntity><cbc:RegistrationName>{name}</cbc:RegistrationName></cac:PartyLegalEntity>"
            f"{mail}"
            f"<cac:PostalAddress><cbc:CountrySubentity>RO-{region}</cbc:CountrySubentity>"
            f"<cac:Country><cbc:IdentificationCode>RO</cbc:IdentificationCode></cac:Country></cac:PostalAddress>"
            f"</cac:Party></cac:{tag}>")


def line(n, name, qty, price, vat=21, code=None, gtin=None, unit="H87"):
    net = round(qty * price, 2)
    code_xml = f"<cac:SellersItemIdentification><cbc:ID>{code}</cbc:ID></cac:SellersItemIdentification>" if code else ""
    gtin_xml = (f'<cac:StandardItemIdentification><cbc:ID schemeID="0160">{gtin}</cbc:ID>'
                f"</cac:StandardItemIdentification>") if gtin else ""
    return (f"<cac:{{tag}}><cbc:ID>{n}</cbc:ID>"
            f'<cbc:{{qty}} unitCode="{unit}">{qty}</cbc:{{qty}}>'
            f'<cbc:LineExtensionAmount currencyID="RON">{net}</cbc:LineExtensionAmount>'
            f"<cac:Item><cbc:Name>{name}</cbc:Name>{code_xml}{gtin_xml}"
            f"<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{vat}</cbc:Percent>"
            f"</cac:ClassifiedTaxCategory></cac:Item>"
            f"<cac:Price><cbc:PriceAmount>{price}</cbc:PriceAmount></cac:Price></cac:{{tag}}>")


def invoice_xml(number="SRV-0001", issue="2026-10-05", lines=None, customization=MARK,
                supplier=None, customer=None, credit=False, doctype_line=""):
    lines = lines if lines is not None else [line(1, "Monthly maintenance", 1, 500)]
    body = "".join(lines)
    supplier = supplier or party("AccountingSupplierParty", "RO12345674", "Furnizor Test SRL", "contact@furnizor.test")
    customer = customer or party("AccountingCustomerParty", "RO10000008", "Client Test SRL")
    root, ln_tag, qty_tag = (("CreditNote", "CreditNoteLine", "CreditedQuantity") if credit
                             else ("Invoice", "InvoiceLine", "InvoicedQuantity"))
    body = body.replace("{tag}", ln_tag).replace("{qty}", qty_tag)
    return (f'<?xml version="1.0" encoding="UTF-8"?>{doctype_line}'
            f'<{root} {NS.replace("Invoice-2", "CreditNote-2" if credit else "Invoice-2")}>'
            f"<cbc:CustomizationID>urn:cen.eu:en16931:2017#compliant#{customization}</cbc:CustomizationID>"
            f"<cbc:ID>{number}</cbc:ID><cbc:IssueDate>{issue}</cbc:IssueDate>"
            f"<cbc:DocumentCurrencyCode>RON</cbc:DocumentCurrencyCode>"
            f"{supplier}{customer}"
            f"<cac:TaxTotal><cbc:TaxAmount currencyID=\"RON\">0</cbc:TaxAmount></cac:TaxTotal>"
            f"<cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID=\"RON\">0</cbc:LineExtensionAmount>"
            f"<cbc:TaxExclusiveAmount currencyID=\"RON\">0</cbc:TaxExclusiveAmount>"
            f"<cbc:TaxInclusiveAmount currencyID=\"RON\">0</cbc:TaxInclusiveAmount></cac:LegalMonetaryTotal>"
            f"{body}</{root}>").encode("utf-8")


def zip_of(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()
