# efactura-ro

Citește facturile **e-Factura** românești (UBL 2.1 / CIUS-RO) din fișiere XML și din arhivele ZIP descărcate din SPV.

- Refuză curat fișierele care nu sunt facturi e-Factura (fără marcajul CIUS-RO, cu DOCTYPE, XML stricat).
- Limite împotriva fișierelor făcute să consume memoria (ZIP-bombe, prea multe linii sau fișiere).
- Nu face apeluri de rețea și nu urmează entități externe.
- Dă sumele ca `Decimal`, notele de credit cu semn negativ, codul de bare (GTIN) doar cu cifra de control corectă.

## Instalare

```bash
pip install efactura-ro
```

## Exemplu

```python
from pathlib import Path
from efactura import read_path, read_bytes

for inv in read_path(Path("facturi-luna")):      # XML și ZIP, recursiv
    print(inv.number, inv.issue_date, inv.supplier.name, inv.gross_total)
    for line in inv.lines:
        print("   ", line.description, line.quantity, line.unit_price)

# din bytes (de ex. un fișier încărcat într-o aplicație web)
invoices = list(read_bytes("arhiva.zip", open("arhiva.zip", "rb").read()))
```

## Dezvoltare

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Testele folosesc doar facturi fictive generate în `tests/conftest.py`.

## Licență

MIT, vezi [LICENSE](LICENSE).
