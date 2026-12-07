# Contributing

Thanks for your interest in efactura-ro. Contributions are welcome: bug reports, sample files (fictive only), tests, and code.

## Development setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

## Ground rules

- **No real invoices.** Do not attach or commit real e-Factura files, XML, ZIP archives, CUIs of real companies or personal data. Tests must use fictive data generated in `tests/conftest.py`.
- **Every behaviour change needs a test.** Parser changes come with a test that fails before the change and passes after it.
- **Keep the parser defensive.** Input is untrusted: no entity resolution, no network access, and limits on size must stay in place.
- **English** for code, comments, messages and documentation.

## Pull requests

1. Open an issue first for larger changes, so we can agree on the approach.
2. Keep pull requests focused on one change.
3. Make sure `pytest -q` passes locally.
4. Describe what changed and why in the pull request.

By contributing, you agree that your contributions are licensed under the MIT License.
