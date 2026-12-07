"""Citește facturile e-Factura (UBL 2.1 / CIUS-RO) din XML sau din arhivele ZIP descărcate din SPV."""
from .model import Invoice, InvoiceLine, Party
from .ubl import NotAnInvoice, TooLarge, parse_xml, read_bytes, read_path

__all__ = ["Invoice", "InvoiceLine", "Party", "NotAnInvoice", "TooLarge", "parse_xml", "read_bytes", "read_path"]
__version__ = "0.1.0"
