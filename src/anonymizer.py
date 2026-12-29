import json, os, re
from typing import Any, Dict, List, Tuple
import ollama
from src.config import Config

class LocalAnonymizer:
    def __init__(self):
        self._client = None
        self._patterns: List[Tuple[str, re.Pattern[str], int]] = [
            ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), 0),
            ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,3})?\b"), 0),
            ("HU_BANK", re.compile(r"\b\d{8}-\d{8}(?:-\d{8})?\b"), 0),
            ("TAX_ID", re.compile(r"\b\d{8}-\d-\d{2}\b"), 0),
            ("EU_VAT", re.compile(r"\bHU\d{8}\b"), 0),
            ("COMP_REG", re.compile(r"\b\d{2}-\d{2}-\d{6}\b"), 0),
            ("PHONE", re.compile(r"(?:\+36|06)[ \t/-]?(?:\(?20\)?|\(?30\)?|\(?31\)?|\(?50\)?|\(?70\)?|\(?1\)?)[ \t/-]?\d{3}[ \t-]?\d{3,4}\b"), 0),
            ("TAJ", re.compile(r"\b\d{3}[-\s]\d{3}[-\s]\d{3}\b"), 0),
            ("TAX_PERSON", re.compile(r"\b8\d{9}\b"), 0),
            ("ID_CARD", re.compile(r"\b(?:\d{6}[A-Z]{2}|[A-Z]{2}\d{6})\b"), 0),
            ("MOTHERS_NAME", re.compile(r"(?i:anyja\s+neve)\s*:\s*([A-ZÁÉÍÓÖŐÚÜŰ][a-záéíóöőúüű]+(?:\s+[A-ZÁÉÍÓÖŐÚÜŰ][a-záéíóöőúüű]+){1,2})"), 1),
            ("BIRTH_INFO", re.compile(r"(?i:születési\s+hely\s*,?\s*idő)\s*:\s*([^,;\n]+(?:,\s*\d{4}\.\s*\d{2}\.\s*\d{2}\.?)?)"), 1),
            ("HU_ADDRESS", re.compile(r"\b[1-9]\d{3}[ \t]+(?!Ft\b|HUF\b|EUR\b|USD\b|GBP\b|CHF\b|Db\b|Darab\b|Forint\b|Nettó\b|Bruttó\b|Áfa\b|Összesen\b)[A-ZÁÉÍÓÖŐÚÜŰ][a-záéíóöőúüű]{2,}(?:(?:,[ \t]+|[ \t]+)[A-ZÁÉÍÓÖŐÚÜŰa-záéíóöőúüű0-9.\- ]{2,35})?"), 0),
        ]

    def anonymize(self, text: str) -> Tuple[str, Dict[str, str]]:
        vault: Dict[str, str] = {}
        masked = text
        for label, rx, g in self._patterns:
            matches = sorted({m.group(g).strip() for m in rx.finditer(masked) if m.group(g).strip()}, key=len, reverse=True)
            for i, m in enumerate(matches, 1):
                tok = f"[{label}_{i}]"; vault[tok] = m; masked = masked.replace(m, tok)
        terms = sorted({t.strip() for t in os.getenv("PII_CUSTOM_TERMS", Config.PII_CUSTOM_TERMS).split(",") if t.strip()}, key=len, reverse=True)
        for i, term in enumerate(terms, 1):
            rx = re.compile(re.escape(term), re.IGNORECASE)
            if rx.search(masked):
                tok = f"[CUSTOM_PII_{i}]"; vault[tok] = term; masked = rx.sub(lambda _: tok, masked)
        if Config.FAST_PII or Config.SKIP_LLM_NER:
            return masked, vault
        try:
            self._client = self._client or ollama.Client(host=Config.OLLAMA_HOST)
            prompt_txt = 'Extract company names, person names, and addresses as JSON {"entities": [...]}.\n\n' + masked[:3500]
            res = self._client.chat(model=Config.OLLAMA_LOCAL_MODEL, messages=[{"role": "user", "content": prompt_txt}], think=False, format="json", options={"temperature": 0.0, "num_ctx": min(Config.OLLAMA_NUM_CTX, 4096), "num_thread": Config.OLLAMA_NUM_THREAD, "num_predict": 300})
            data = json.loads(res["message"]["content"])
            ents = data.get("entities", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
            for i, ent in enumerate(sorted({e.strip() for e in ents if isinstance(e, str) and len(e.strip()) > 3 and not e.startswith("[")}, key=len, reverse=True), 1):
                if ent in masked:
                    tok = f"[ENTITY_{i}]"; vault[tok] = ent; masked = masked.replace(ent, tok)
        except Exception as e:
            print(f"[NER warning] Local LLM NER skipped: {e}")
        return masked, vault

    def deanonymize(self, text: str, vault: Dict[str, str]) -> str:
        for tok in sorted(vault.keys(), key=len, reverse=True):
            text = text.replace(tok, vault[tok])
        return text

    def deanonymize_data(self, obj: Any, vault: Dict[str, str]) -> Any:
        if isinstance(obj, str): return self.deanonymize(obj, vault)
        if isinstance(obj, list): return [self.deanonymize_data(x, vault) for x in obj]
        if isinstance(obj, dict): return {k: self.deanonymize_data(v, vault) for k, v in obj.items()}
        return obj
