# efactura-ro

[![CI](https://github.com/RobertSerban1/efactura-ro/actions/workflows/ci.yml/badge.svg)](https://github.com/RobertSerban1/efactura-ro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

A Python reader for Romanian **e-Factura** invoices (UBL 2.1 / CIUS-RO), from XML files and from the ZIP archives downloaded from SPV, the ANAF private space.

Built for software that has to read untrusted files: anything that is not a valid e-Factura invoice is refused cleanly, never half-parsed.

## Features

- Reads `.xml` invoices (`Invoice` and `CreditNote`) and `.zip` archives, including SPV archives with the ANAF signature.
- Refuses files without the CIUS-RO mark, files with a `DOCTYPE`, and broken XML or archives.
- Hard limits on file size, number of lines and number of archive members, so crafted files cannot exhaust memory.
- No network access and no external entity resolution.
- Amounts are `Decimal`. Credit notes are negative. Barcodes (GTIN) are kept only when the check digit is valid.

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

See [CONTRIBUTING.md](CONTRIBUTING.md) to get involved and [SECURITY.md](SECURITY.md) to report a vulnerability.

## Status

Early version (0.1.0). It reads invoices. It does not yet validate them against the official UBL / CIUS-RO schemas or the BR-RO business rules. See the [changelog](CHANGELOG.md).

## License

MIT. See [LICENSE](LICENSE).
