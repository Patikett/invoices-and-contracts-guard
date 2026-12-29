# Invoices & Contracts Guard — User Guide

> **Note:** This software and documentation were AI-generated.

## 1. Setup & Prerequisites

- Python 3.10+ inside a virtual environment (`./venv`) with packages from `requirements.txt`.
- System tools: `pdftotext`, `pdftoppm`, and `tesseract` (`hun` + `eng` packs for scanned PDFs).
- Reachable Ollama instance (`OLLAMA_HOST`) serving `guard-gemma4:latest` and `nomic-embed-text`.
- Privacy-first default (`EXECUTION_MODE=offline`, `ENABLE_WEB_SEARCH=false`). Local PII masking runs before external calls in hybrid mode or when `--web` is set.

## 2. CLI Commands

| Flag | Purpose |
| :--- | :--- |
| `--index` | Index new/changed files in `docs_rag/` and prune orphan chunks. |
| `--file <path>` | Audit one document and update the invoice summary. |
| `--all` | Process all unprocessed documents under `--source-dir`. |
| `--source-dir <dir>` | Override input folder (`GUARD_INPUT_DIR` / `input_docs`). |
| `--report` | Rebuild `INVOICES_SUMMARY.xlsx` and `.md` only. |
| `--watch` | Watch the input directory for new or moved files. |
| `--mode offline\|hybrid` | Local Ollama or Google Cloud ADC (`store=False`) with local fallback. |
| `--web` / `--no-web` | Toggle `ENABLE_WEB_SEARCH` (enables masking path). |
| `--gm <alias\|id>` | Hybrid model alias (`g_2.5`, `g_3.5`, `g_3.8`, `g_4`, `g_hydrogen`, `g_pro`, `g_flash`, `g_lite`). |

```bash
./venv/bin/python3 -u -m src.main --index
./venv/bin/python3 -u -m src.main --mode offline --file "input_docs/contracts/sample.pdf"
./venv/bin/python3 -u -m src.main --mode offline --watch
./venv/bin/python3 -m src.main --report
```

## 3. Key `.env` Variables

- **Runtime:** `EXECUTION_MODE=offline`, `ENABLE_TWO_STEP_CONTRACT=true`, `FAST_PII=true`, `SKIP_LLM_NER=true`, `PII_CUSTOM_TERMS=`.
- **Ollama:** `OLLAMA_HOST=http://172.17.0.1:11434`, `OLLAMA_LOCAL_MODEL=guard-gemma4:latest`, `OLLAMA_EMBED_MODEL=nomic-embed-text`, `OLLAMA_NUM_CTX=4096`, `OLLAMA_NUM_THREAD=4`, `OLLAMA_NUM_PREDICT=0`.
- **Optional ADC:** `USE_GENAI_ADC=false`, `GOOGLE_GENAI_USE_ENTERPRISE=false`, `GOOGLE_CLOUD_PROJECT=`, `GOOGLE_CLOUD_LOCATION=global`, `ADC_INTERACTIONS_MODEL=gemini-4-hydrogen`, `ADC_TIMEOUT_SEC=45`.
- **Paths:** `RAG_DOCS_DIR=docs_rag`, `VECTOR_DB_PATH=db/rag_vectors.sqlite`, `LEDGER_DB_PATH=db/audit_ledger.sqlite`, `GUARD_INPUT_DIR=input_docs`, `GUARD_OUTPUT_DIR=output_reports`.

## 4. Modules

- `src/main.py`: CLI, folder watcher, SHA-256 deduplication, filename standardization, and Markdown reports.
- `src/config.py`: `.env` loading, risk/currency normalization.
- `src/anonymizer.py`: Local PII vault and restoration (optional LLM NER).
- `src/rag_engine.py`: Text/OCR extraction, chunking, and local SQLite BLOB vector search.
- `src/analyzer.py`: Local Ollama and optional ADC `Interactions API` audit with two-step contract pass.
- `src/ledger.py`: SQLite audit ledger and yearly XLSX/MD invoice summaries.

## 5. Databases & Privacy

- `docs_rag/` holds user-supplied reference documents (gitignored); re-run `--index` after changes or embedding model switches.
- `db/rag_vectors.sqlite` can be deleted and rebuilt anytime; for `db/audit_ledger.sqlite`, prefer targeted `DELETE` + `VACUUM` over a full wipe.
- Keep `db/`, `docs_rag/`, `input_docs/`, `output_reports/`, and `.env` out of public repositories.
