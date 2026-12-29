# Invoices & Contracts Guard — Felhasználói Kézikönyv

> **Megjegyzés:** A program és a dokumentáció AI segítségével készült.

## 1. Telepítés és előfeltételek

- Python 3.10+ virtuális környezetben (`./venv`), függőségek: `requirements.txt`.
- Rendszereszközök: `pdftotext`, `pdftoppm`, `tesseract` (`hun` + `eng` szkennelt PDF-ekhez).
- Ollama szolgáltatás (`OLLAMA_HOST`): alapértelmezett auditmodell `guard-gemma4:latest`, embedding modell `nomic-embed-text`.
- Alapértelmezés szerint minden adat helyben marad (`EXECUTION_MODE=offline`, `ENABLE_WEB_SEARCH=false`). PII-maszkolás hibrid módban vagy `--web` mellett fut le külső hívás előtt.

## 2. Parancsok

| Kapcsoló | Leírás |
| :--- | :--- |
| `--index` | A `docs_rag/` új/módosult fájljainak indexelése és az árva vektorok törlése. |
| `--file <útvonal>` | Egyetlen dokumentum auditálása és összesítő frissítése. |
| `--all` | Összes feldolgozatlan fájl auditálása (`--source-dir` alatt). |
| `--source-dir <mappa>` | Bemeneti mappa felülírása (`GUARD_INPUT_DIR` / `input_docs`). |
| `--report` | Csak `INVOICES_SUMMARY.xlsx` és `.md` újragenerálása. |
| `--watch` | Folyamatos mappafigyelő új/áthelyezett fájlokra. |
| `--mode offline\|hybrid` | Helyi Ollama vagy Google Cloud ADC (`store=False`) helyi fallbackkel. |
| `--web` / `--no-web` | Kapcsoló a `ENABLE_WEB_SEARCH` értékéhez (maszkolást aktivál). |
| `--gm <alias\|id>` | Hibrid modell választása (`g_2.5`, `g_3.5`, `g_3.8`, `g_4`, `g_hydrogen`, `g_pro`, `g_flash`, `g_lite`). |

```bash
./venv/bin/python3 -u -m src.main --index
./venv/bin/python3 -u -m src.main --mode offline --file "input_docs/contracts/sample.pdf"
./venv/bin/python3 -u -m src.main --mode offline --watch
./venv/bin/python3 -m src.main --report
```

## 3. Főbb `.env` beállítások

- **Futás:** `EXECUTION_MODE=offline`, `ENABLE_TWO_STEP_CONTRACT=true`, `FAST_PII=true`, `SKIP_LLM_NER=true`, `PII_CUSTOM_TERMS=`.
- **Ollama:** `OLLAMA_HOST=http://172.17.0.1:11434`, `OLLAMA_LOCAL_MODEL=guard-gemma4:latest`, `OLLAMA_EMBED_MODEL=nomic-embed-text`, `OLLAMA_NUM_CTX=4096`, `OLLAMA_NUM_THREAD=4`, `OLLAMA_NUM_PREDICT=0`.
- **Opcionális ADC:** `USE_GENAI_ADC=false`, `GOOGLE_GENAI_USE_ENTERPRISE=false`, `GOOGLE_CLOUD_PROJECT=`, `GOOGLE_CLOUD_LOCATION=global`, `ADC_INTERACTIONS_MODEL=gemini-4-hydrogen`, `ADC_TIMEOUT_SEC=45`.
- **Útvonalak:** `RAG_DOCS_DIR=docs_rag`, `VECTOR_DB_PATH=db/rag_vectors.sqlite`, `LEDGER_DB_PATH=db/audit_ledger.sqlite`, `GUARD_INPUT_DIR=input_docs`, `GUARD_OUTPUT_DIR=output_reports`.

## 4. Modulok

- `src/main.py`: CLI, mappafigyelő, SHA-256 duplikációszűrés, fájlnév-szabványosítás és Markdown riportírás.
- `src/config.py`: `.env` beolvasás, kockázat- és devizanormalizálás.
- `src/anonymizer.py`: Helyi PII-maszkolás és visszafejtés (opcionális LLM-NER-rel).
- `src/rag_engine.py`: Szöveg-/OCR-kinyerés, chunkolás és helyi SQLite BLOB vektoros keresés.
- `src/analyzer.py`: Helyi Ollama és opcionális ADC `Interactions API` audit, kétlépcsős szerződéses kör.
- `src/ledger.py`: SQLite főkönyv és éves XLSX/MD számlaösszesítő export.

## 5. Adatbázis és adatvédelem

- A `docs_rag/` saját referenciaanyagokat tartalmaz (gitignored); módosítás vagy embedding-modellváltás után futtasd a `--index` parancsot.
- A `db/rag_vectors.sqlite` bármikor újraépíthető; a `db/audit_ledger.sqlite` esetén teljes törlés helyett célzott `DELETE` + `VACUUM` javasolt.
- `db/`, `docs_rag/`, `input_docs/`, `output_reports/` és `.env` fájlokat ne tölts fel publikus repóba.
