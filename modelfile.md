# Model & ADC Guide

## Local Ollama Models

- **Audit model:** `guard-gemma4:latest` (`OLLAMA_LOCAL_MODEL`)
- **Embedding model:** `nomic-embed-text` (`OLLAMA_EMBED_MODEL`, used for `db/rag_vectors.sqlite`)
- **Endpoint:** `OLLAMA_HOST` (`http://127.0.0.1:11434` on the same host, or typically `http://172.17.0.1:11434` from a container bridge).

## Reference `Modelfile`

```dockerfile
FROM guard-gemma4:latest

PARAMETER temperature 0.1
PARAMETER top_p 0.9
PARAMETER repeat_penalty 1.05
PARAMETER num_ctx 4096
PARAMETER num_predict 1200
PARAMETER num_thread 4

SYSTEM """
You are a strict financial and contract compliance auditor AI running locally.
- Write all output fields clearly in English unless instructed otherwise.
- Treat bracketed tokens (e.g., [TAX_ID_1], [HU_ADDRESS_1], [IBAN_1], [EMAIL_1], [CUSTOM_PII_1]) as intentionally masked PII placeholders, never as missing data.
- Ground findings strictly in the provided document and retrieved reference context; do not fabricate facts, amounts, or citations.
"""
```

```bash
ollama pull nomic-embed-text
ollama create guard-gemma4:latest -f Modelfile
```

*(If you switch `OLLAMA_EMBED_MODEL`, delete `db/rag_vectors.sqlite*` and run `./venv/bin/python3 -u -m src.main --index`.)*

## Optional Hybrid Mode (`--mode hybrid`)

- Uses keyless Google Cloud ADC via `google-genai` `client.interactions.create(..., store=False)` with `ADC_TIMEOUT_SEC` (default `45`s).
- Automatically falls back to local `guard-gemma4:latest` on errors or timeouts.
