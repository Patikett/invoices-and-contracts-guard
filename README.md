# Invoices & Contracts Guard

Privacy-first auditing pipeline for invoices and contracts, combining local Ollama inference, a local SQLite RAG knowledge base, and optional keyless Google Cloud ADC (`Interactions API`, `store=False`) with automatic local fallback.

## Key Features

- **Local-first by default (`--mode offline`):** Documents stay on the machine unless hybrid mode is explicitly enabled.
- **PII masking (`LocalAnonymizer`):** Masks tax/VAT IDs, bank/IBAN accounts, IDs, emails, phones, addresses, and custom terms (`PII_CUSTOM_TERMS`) before external calls and restores them locally in reports.
- **Local RAG grounding:** Indexes user-supplied reference documents from `docs_rag/` (`.pdf`, `.docx`, `.txt`, `.md`) into a local SQLite vector store (`float32` BLOB) with OCR fallback (`pdftoppm` + `tesseract`).
- **Two-step contract pass:** Optional focused second local pass (`ENABLE_TWO_STEP_CONTRACT=true`) refines key clauses and red flags.
- **Outputs:** `LOW`-risk items go straight into the unified invoice ledger (`INVOICES_SUMMARY.xlsx` / `.md`); `MEDIUM`/`HIGH`-risk documents also generate individual Markdown audit reports under `output_reports/`.

## Structure

```text
invoices-and-contracts-guard/
├── src/             # main.py, analyzer.py, anonymizer.py, rag_engine.py, ledger.py, config.py
├── docs_rag/        # Local reference documents for RAG (gitignored)
├── input_docs/      # Incoming files, optional contracts/ subfolder (gitignored)
├── output_reports/  # Audit reports and XLSX/MD summaries (gitignored)
├── db/              # Local SQLite databases (gitignored)
├── .env.example
├── requirements.txt
├── LICENSE
├── USER_GUIDE_EN.md
├── USER_GUIDE_HU.md
└── modelfile.md
```

## Quick Start

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env

# 1. Place reference files in docs_rag/ and build the local RAG index
./venv/bin/python3 -u -m src.main --index

# 2. Audit a single file (offline) or all unprocessed files
./venv/bin/python3 -u -m src.main --mode offline --file "input_docs/sample.pdf"
./venv/bin/python3 -u -m src.main --mode offline --all

# 3. Rebuild invoice summaries only
./venv/bin/python3 -m src.main --report
```

## Documentation

- [English User Guide](USER_GUIDE_EN.md) | [Magyar Felhasználói Kézikönyv](USER_GUIDE_HU.md)
- [Model & ADC Guide](modelfile.md)

## License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

> **Note:** This software, its configuration templates, and documentation were AI-generated. They are provided *as is* for informational and internal review assistance only and do not constitute formal legal, tax, or accounting advice. Always verify current rules against official sources and consult a qualified professional when needed.
