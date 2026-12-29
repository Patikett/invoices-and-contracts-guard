import os
from dotenv import load_dotenv
load_dotenv()

def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")

def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default

def normalize_risk(risk: object, default: str = "LOW") -> str:
    r = str(risk or default).strip().upper()
    if any(k in r for k in ("HIGH", "MAGAS")): return "HIGH"
    if any(k in r for k in ("MED", "KÖZEP", "KOZEP")): return "MEDIUM"
    return "LOW"

def normalize_currency(curr: object, default: str = "HUF") -> str:
    c = str(curr or "").strip().upper()
    if c == "FT": return "HUF"
    return c if len(c) == 3 and c.isascii() and c.isalpha() else default

class Config:
    EXECUTION_MODE = os.getenv("EXECUTION_MODE", "offline").strip().lower()
    ENABLE_WEB_SEARCH = _env_bool("ENABLE_WEB_SEARCH", False)
    ENABLE_TWO_STEP_CONTRACT = _env_bool("ENABLE_TWO_STEP_CONTRACT", True)
    OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://172.17.0.1:11434").strip()
    OLLAMA_LOCAL_MODEL = os.getenv("OLLAMA_LOCAL_MODEL", "guard-gemma4:latest").strip()
    OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text").strip()
    OLLAMA_NUM_CTX = _env_int("OLLAMA_NUM_CTX", 4096)
    OLLAMA_NUM_THREAD = _env_int("OLLAMA_NUM_THREAD", 4)
    OLLAMA_NUM_PREDICT = _env_int("OLLAMA_NUM_PREDICT", 0)
    USE_GENAI_ADC = _env_bool("USE_GENAI_ADC", False)
    GOOGLE_GENAI_USE_ENTERPRISE = _env_bool("GOOGLE_GENAI_USE_ENTERPRISE", False)
    GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
    GOOGLE_CLOUD_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global").strip()
    ADC_INTERACTIONS_MODEL = os.getenv("ADC_INTERACTIONS_MODEL", "gemini-4-hydrogen").strip()
    ADC_TIMEOUT_SEC = _env_int("ADC_TIMEOUT_SEC", 45)
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", ADC_INTERACTIONS_MODEL).strip()
    FAST_PII = _env_bool("FAST_PII", True)
    SKIP_LLM_NER = _env_bool("SKIP_LLM_NER", True)
    PII_CUSTOM_TERMS = os.getenv("PII_CUSTOM_TERMS", "")
    RAG_DOCS_DIR = os.getenv("RAG_DOCS_DIR", "docs_rag").strip()
    VECTOR_DB_PATH = os.getenv("VECTOR_DB_PATH", "db/rag_vectors.sqlite").strip()
    LEDGER_DB_PATH = os.getenv("LEDGER_DB_PATH", "db/audit_ledger.sqlite").strip()
    INPUT_DIR = os.getenv("GUARD_INPUT_DIR", "input_docs").strip()
    OUTPUT_DIR = os.getenv("GUARD_OUTPUT_DIR", "output_reports").strip()
    OUTPUT_INVOICES_DIR = os.path.join(OUTPUT_DIR, "invoices")
    OUTPUT_CONTRACTS_DIR = os.path.join(OUTPUT_DIR, "contracts")
    @classmethod
    def is_adc_enabled(cls) -> bool:
        return cls.USE_GENAI_ADC or (cls.GOOGLE_GENAI_USE_ENTERPRISE and bool(cls.GOOGLE_CLOUD_PROJECT))
