# efactura-ro

A Python reader for Romanian **e-Factura** invoices (UBL 2.1 / CIUS-RO), from XML files and from the ZIP archives downloaded from SPV (the ANAF private space).

- Refuses cleanly any file that is not an e-Factura invoice (no CIUS-RO mark, contains a DOCTYPE, broken XML).
- Limits on size, number of lines and number of archive members, so that crafted files cannot exhaust memory (ZIP bombs and similar).
- No network access and no external entity resolution.
- Amounts are `Decimal`; credit notes are negative; barcodes (GTIN) are kept only when the check digit is valid.

## Install

```bash
pip install efactura-ro
```

## Example

```python
from pathlib import Path
from efactura import read_path, read_bytes

for inv in read_path(Path("invoices-october")):      # XML and ZIP, recursively
    print(inv.number, inv.issue_date, inv.supplier.name, inv.gross_total)
    for line in inv.lines:
        print("   ", line.description, line.quantity, line.unit_price)

# from bytes, e.g. a file uploaded to a web application
with open("archive.zip", "rb") as fh:
    invoices = list(read_bytes("archive.zip", fh.read()))
```

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

The tests use only fictive invoices generated in `tests/conftest.py`. No real invoice is stored in this repository.

## Status

Early version (0.1.0). It reads invoices; it does not yet validate them against the official UBL / CIUS-RO schemas or the BR-RO business rules.

## License

MIT. See [LICENSE](LICENSE).
