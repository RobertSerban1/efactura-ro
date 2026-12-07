# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.0]

### Added
- Reader for Romanian e-Factura invoices (UBL 2.1 / CIUS-RO) from XML files and SPV ZIP archives.
- `read_path`, `read_bytes` and `parse_xml` entry points.
- Normalized `Invoice`, `InvoiceLine` and `Party` models with `Decimal` amounts, credit notes as negative amounts, and GTIN barcodes accepted only with a valid check digit.
- Defences against untrusted input: no DOCTYPE, no entity resolution, no network access, and limits on file size, line count and archive members.
- Test suite built on fictive invoices.
