import concurrent.futures, json, re
from pathlib import Path
from typing import List, Optional, Tuple
import ollama
from pydantic import BaseModel, Field
from src.config import Config, normalize_currency, normalize_risk

class AuditResult(BaseModel):
    document_type: str = Field(description="'invoice', 'contract', 'agreement', or 'other'")
    partner_name: str = Field(description="Counterparty/vendor/employer/institution name")
    issue_date: str = Field(description="Issue, signing, or effective date in YYYY-MM-DD")
    due_date: str = Field(description="Payment due date, deadline, or brief text")
    net_amount: float = Field(description="Net amount (0.0 if non-monetary)")
    vat_amount: float = Field(description="VAT amount (0.0 if N/A)")
    gross_amount: float = Field(description="Gross amount (0.0 if non-monetary)")
    currency: str = Field(description="ISO currency code, e.g. HUF, EUR, USD")
    risk_level: str = Field(description="LOW, MEDIUM, or HIGH")
    rag_compliance_notes: List[str] = Field(description="Legal/policy notes with [Law | §]")
    contract_red_flags: List[str] = Field(description="Issues/clauses to inspect with location")
    web_grounding_notes: Optional[str] = Field(description="External reference note")
    summary: str = Field(description="Concise audit summary")

_PURE_BOILERPLATE_RE = re.compile(r"\b(ifrs|residential lease|contract terms|contract duration|termination conditions|exchange rate|banknotes and checks|ad hoc vat|felmondási záradék|szerződés időtartama|bérleti szerződés|árfolyam|készpénzátutalás)\b", re.I)
_DOMESTIC_HUF_FALSE_POS_RE = re.compile(r"(?:(?:mandat|requir|must|obligat)\w*.*?\b(?:eur|euro|euros|iban)\b|\b(?:does not|doesn't|lacks?|missing)\b.*?\b(?:eur|euro|euros|iban)\b|\bno iban\b.*?\b(?:law|eur|euro|required|mandatory)\b|\bin eur(?:o|os)?\b.*?\b(?:law|vat|áfa|mandatory|required)\b)", re.I)

def _clean_legal(v: str) -> str:
    return re.sub(r"\bMontana Employment Act\b", "Hungarian Labor Code (Mt.)", v)

def _detect_doc_mode(text: str, hint: str) -> str:
    p = Path((hint or "").replace("\\", "/"))
    head = (text or "")[:1200].lower()
    if (p.parent.name or "").lower() == "contracts" or "contract" in p.name.lower() or "agreement" in p.name.lower():
        return "contract"
    if any(k in head for k in ("munkaszerződés", "megállapodás", "bérleti szerződés", "vállalkozási szerződés", "szerződő felek")) and "számlaszám" not in head[:120] and "invoice" not in head[:120]:
        return "contract"
    return "invoice"

def _extract_org(text: str) -> Optional[str]:
    if not text: return None
    m = re.search(r"(?:Munkáltató|Szállító|Eladó|Megbízó|Szolgáltató)\s*:\s*([^\n\r,(]{3,80})", text, re.I)
    if m and "[" not in m.group(1) and len(m.group(1).split()) >= 2: return m.group(1).strip(" .;-")
    m2 = re.search(r"([A-ZÁÉÍÓÖŐÚÜŰ][A-Za-zÁÉÍÓÖŐÚÜŰ0-9 .&-]{2,65}(?:Nonprofit Kft\.|Kft\.|Zrt\.|Nyrt\.|Bt\.|Nkft\.|Intézet))", text)
    return m2.group(1).strip(" .;-") if m2 and "[" not in m2.group(1) else None

def _parse_hu_num(raw: str) -> Optional[float]:
    s = re.sub(r"[\s\u00a0]", "", (raw or "").strip())
    if not s: return None
    s = s.replace(".", "").replace(",", ".") if ("," in s and "." in s and s.rfind(",") > s.rfind(".")) else (s.replace(",", "") if "," in s and "." in s else s.replace(",", "."))
    try: return float(s)
    except ValueError: return None

def _extract_vat(text: str, net: float, gross: float) -> float:
    if not text or net <= 0 or gross <= net: return 0.0
    for pat in (r"(?i)áfa\s*(?:27|18|5)\s*%\s*:\s*([\d\s\u00a0.,]+)", r"(?i)áfaérték\s*[:|]\s*([\d\s\u00a0.,]+)"):
        for m in re.finditer(pat, text):
            v = _parse_hu_num(m.group(1))
            if v is not None and abs((net + v) - gross) <= 2.0: return round(v, 2)
    return 0.0

def _extract_dates(text: str) -> Tuple[str, str]:
    if not text: return "", ""
    dp = r"(20\d{2})[.\-]\s*(0[1-9]|1[0-2])[.\-]\s*(0[1-9]|[12]\d|3[01])\.?"
    def f(lp):
        m = re.search(rf"(?i:{lp})[^\d\n]{{0,25}}{dp}", text)
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""
    found = [f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" for m in re.finditer(dp, text)]
    return f(r"kiállítás\s+dátuma|kelt|issue\s+date") or (found[0] if found else ""), f(r"fizetési\s+határidő|megszűnés|due\s+date") or (found[-1] if len(found) >= 2 else "")

def _extract_json(raw: str) -> Optional[dict]:
    c = (raw or "").strip()
    if c.startswith("```"): c = c.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    for cand in (c, (re.search(r"\{.*\}", c, re.S).group(0) if re.search(r"\{.*\}", c, re.S) else "")):
        if not cand: continue
        try:
            p = json.loads(cand)
            if isinstance(p, dict): return p
            if isinstance(p, list) and p and isinstance(p[0], dict): return p[0]
        except Exception: pass
    fx = c.rstrip(", \n\r\t") + ('"' if c.count('"') % 2 else "")
    fx += "]" * max(0, fx.count("[") - fx.count("]")) + "}" * max(0, fx.count("{") - fx.count("}"))
    try: return json.loads(fx) if isinstance(json.loads(fx), dict) else None
    except Exception: return None

def _call_adc(model_name: str, prompt_text: str) -> str:
    if not Config.is_adc_enabled(): raise RuntimeError("ADC Interactions mode not enabled")
    eff = (model_name or "").strip() or Config.ADC_INTERACTIONS_MODEL
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    def run():
        from google import genai
        resp = genai.Client().interactions.create(model=eff, input=prompt_text, store=False)
        return (getattr(resp, "output_text", None) or str(resp)).strip()
    try: return pool.submit(run).result(timeout=Config.ADC_TIMEOUT_SEC)
    except concurrent.futures.TimeoutError as e: raise TimeoutError(f"ADC exceeded {Config.ADC_TIMEOUT_SEC}s") from e
    finally: pool.shutdown(wait=False, cancel_futures=True)

def _refine_contract(client, model: str, text: str, flags: list) -> list:
    if not Config.ENABLE_TWO_STEP_CONTRACT or client is None: return flags
    try:
        res = client.chat(model=model, messages=[{"role": "user", "content": "Extract up to 5 concise contract red flags as JSON list, keep [TOKEN_N]:\n" + text[:6000]}], think=False, keep_alive="15m", options={"temperature": 0.1, "num_ctx": min(Config.OLLAMA_NUM_CTX, 4096), "num_thread": Config.OLLAMA_NUM_THREAD, "num_predict": 400})
        m = re.search(r"\[.*\]", (res.get("message", {}).get("content") or ""), re.S)
        if m:
            cleaned = [str(x).strip() for x in json.loads(m.group(0)) if str(x).strip()]
            cleaned = _clean_contract_flags(cleaned)
            if cleaned: return cleaned[:6]
    except Exception: pass
    return flags


def _clean_contract_flags(flags: list) -> list:
    out, seen = [], set()
    for x in flags or []:
        s = str(x).strip()
        if not s: continue
        if re.match(r"^[\s,;:\-•]*\[[A-Z_]+_\d+\][\s,;:\-•.]*$", s) or re.match(r"^[\s\d\-/.()+]+$", s): continue
        if len(s.split()) <= 3 and not re.search(r"(?:§|clause|point|pont|probation|próba|notice|felmond|wage|bér|salary|deduct|levon|waiver|lemond|liability|felel|non-compete|verseny|terminat|megszünt)", s, re.I): continue
        k = re.sub(r"\s+", " ", s.lower())
        if k not in seen: seen.add(k); out.append(s)
    return out

def _post_fix_invoice(res: dict, doc_mode: str, source_text: str) -> dict:
    if not isinstance(res, dict): return res
    src, src_l = source_text or "", (source_text or "").lower()
    cr = str(res.get("currency") or "").strip().upper()
    res["currency"] = "HUF" if cr == "FT" else (cr if len(cr) == 3 and cr.isascii() and cr.isalpha() else "HUF")
    wgn = str(res.get("web_grounding_notes") or "").strip()
    if wgn and (not Config.ENABLE_WEB_SEARCH or re.search(r"\bwhere to look\b", wgn, re.I) or wgn.lower() in ("none", "n/a")):
        res["web_grounding_notes"] = None
    if doc_mode == "contract":
        cl = _clean_contract_flags(res.get("contract_red_flags") or [])
        if res.get("risk_level") in ("MEDIUM", "HIGH") and not cl:
            cl = ["Contract flagged for manual review; inspect probation, salary change, termination, and waiver clauses."]
        res["contract_red_flags"] = cl
        return res
    if doc_mode != "invoice": return res

    dt = str(res.get("document_type") or "").lower()
    if "invoice" not in dt and "számla" not in dt: return res
    net, vat, gross = float(res.get("net_amount") or 0.0), float(res.get("vat_amount") or 0.0), float(res.get("gross_amount") or 0.0)
    if gross > 0 and vat > 0 and abs(net - gross) <= 1.0 and vat < gross:
        cn = round(gross - vat, 2)
        if re.search(r"(?<!\d)" + re.escape(str(int(round(cn)))) + r"(?!\d)", src): net = cn
    if net > gross > 0 and vat == 0.0:
        for _r in (0.27, 0.18, 0.05):
            if abs(gross * (1 + _r) - net) <= 5.0: net, gross = gross, net; vat = round(gross - net, 2); break
    res["net_amount"], res["vat_amount"], res["gross_amount"] = net, vat, gross
    math_ok = gross > 0 and abs((net + vat) - gross) <= 5.0
    vat_ok = net > 0 and any(abs((vat / net) - _r) <= 0.015 for _r in (0.0, 0.05, 0.18, 0.27))
    is_sp = any(k in src_l for k in ("díjbekérő", "proforma", "előleg", "utalvány"))
    if res["currency"] == "HUF" and math_ok:
        def _fp(s: str) -> bool:
            if re.search(r"\b(?:iban|hu_bank|eur|euro|euros|incorrect currency)\b", s, re.I) and re.search(r"(?:missing|lacks?|\bno\b|does not|doesn't|mandat|requir|must|obligat|incorrect)", s, re.I): return True
            if vat_ok and re.search(r"\b(?:mismatched? amounts?|incorrect vat rate|math mismatch|math(?:\s+and\s+vat)?\s+mismatch(?:es)?|vat\s+mismatch(?:es)?)\b", s, re.I): return True
            return bool(not is_sp and re.search(r"\bpotential\s+proforma/advance\s+document\b", s, re.I))
        of = list(res.get("contract_red_flags") or [])
        fl = [f for f in of if not _fp(str(f))]
        nt = [n for n in (res.get("rag_compliance_notes") or []) if not _fp(str(n))]
        res["contract_red_flags"], res["rag_compliance_notes"] = fl, nt
        sm = str(res.get("summary") or ""); sm_fp = _fp(sm)
        if not fl and not is_sp and (of or sm_fp): res["risk_level"] = "LOW"
        if sm_fp and not fl:
            sfx = " (intermediate service)" if "közvetített szolgáltatás" in src_l else ""
            res["summary"] = f"Domestic HUF invoice ({net:,.0f} + {vat:,.0f} VAT = {gross:,.0f} HUF); totals consistent{sfx}."
    return res


class DocumentAnalyzer:
    def __init__(self):
        self.ollama_client = ollama.Client(host=Config.OLLAMA_HOST)
        self.local_model = Config.OLLAMA_LOCAL_MODEL

    @staticmethod
    def _normalize(data, doc_mode: str = "invoice", source_text: str = "") -> dict:
        if isinstance(data, list) and data and isinstance(data[0], dict): data = data[0]
        if not isinstance(data, dict): data = {}
        risk = normalize_risk(data.get("risk_level"), default="MEDIUM" if doc_mode == "contract" else "LOW")
        tf = lambda v: (lambda x: float(x or 0.0))(v) if not isinstance(v, (dict, list)) else 0.0
        try: net, vat, gross = float(data.get("net_amount") or 0), float(data.get("vat_amount") or 0), float(data.get("gross_amount") or 0)
        except Exception: net = vat = gross = 0.0
        if doc_mode == "invoice" and vat == 0.0 and net > 0.0 and gross > net:
            gv = _extract_vat(source_text, net, gross)
            if gv > 0.0: vat = gv
        curr = normalize_currency(data.get("currency"))
        doc_type = str(data.get("document_type") or ("contract" if doc_mode == "contract" else "invoice")).strip().lower()
        rf = data.get("contract_red_flags") or []; rf = [rf] if isinstance(rf, str) else rf
        flags = [_clean_legal(str(x).strip()) for x in rf if str(x).strip() and str(x).strip().lower() not in ("none", "n/a", "-", "nincs")]
        rn = data.get("rag_compliance_notes") or []; rn = [rn] if isinstance(rn, str) else rn
        notes = [_clean_legal(str(x).strip()) for x in rn if str(x).strip()]
        src_l = (source_text or "").lower()
        if doc_mode == "invoice" and risk == "MEDIUM" and doc_type in ("invoice", "számla") and gross > 0 and abs((net + vat) - gross) <= 5.0:
            ff = [f for f in flags if not _PURE_BOILERPLATE_RE.search(f)]
            if curr == "HUF":
                ff = [f for f in ff if not _DOMESTIC_HUF_FALSE_POS_RE.search(f)]
                notes = [n for n in notes if not _DOMESTIC_HUF_FALSE_POS_RE.search(n)]
            if flags and not ff: risk, flags = "LOW", []
            else: flags = ff
        if doc_mode == "contract" and "munkaviszony" in src_l and "megszüntet" in src_l and not re.search(r"\b(?:havi\s+bruttó|alapbér|munkabér|összesen|fizetendő)\b", src_l):
            net = vat = gross = 0.0
            flags = [f for f in flags if not re.search(r"\b(net vs gross|math mismatch|mathematical discrepancy|advance payment clause)\b", f, re.I)]
        if risk in ("MEDIUM", "HIGH") and not flags:
            flags = ["Contract flagged for review; inspect key clauses."] if doc_mode == "contract" else [f"Flagged as {risk} risk; manual review required."]
        partner = str(data.get("partner_name") or "Unknown").strip()
        if doc_mode == "contract":
            oc = _extract_org(source_text)
            if oc and (partner in ("Unknown", "") or len(partner.split()) <= 2): partner = oc
        summary = _clean_legal(str(data.get("summary") or "").strip())
        if summary.startswith("{") and '"contract_red_flags"' in summary: summary = "Audit output was truncated; manual review recommended."
        if doc_mode == "invoice" and risk == "LOW" and curr == "HUF" and _DOMESTIC_HUF_FALSE_POS_RE.search(summary):
            summary = f"Domestic HUF invoice ({net:,.0f} + {vat:,.0f} VAT = {gross:,.0f} HUF); totals consistent."
        lim = 115 if risk == "LOW" else 195
        if len(summary) > lim: summary = summary[:lim - 3].rsplit(" ", 1)[0].rstrip(".,;:") + "..."
        idt, ddt = str(data.get("issue_date") or "").strip(), str(data.get("due_date") or "").strip()
        if not idt or not ddt:
            fi, fd = _extract_dates(source_text); idt, ddt = idt or fi, ddt or fd
        wn = data.get("web_grounding_notes")
        return _post_fix_invoice({"document_type": doc_type, "partner_name": partner, "issue_date": idt, "due_date": ddt, "net_amount": net, "vat_amount": vat, "gross_amount": gross, "currency": curr, "risk_level": risk, "rag_compliance_notes": notes, "contract_red_flags": flags, "web_grounding_notes": _clean_legal(wn.strip()) or None if isinstance(wn, str) else None, "summary": summary}, doc_mode, source_text)

    def analyze(self, masked_text: str, rag_context: str, filename_hint: str = "") -> Tuple[dict, str]:
        doc_mode = _detect_doc_mode(masked_text, filename_hint)
        if doc_mode == "contract":
            sys_prompt = (
                "Strict Hungarian contract & labor compliance auditor. Write ALL text fields in English. "
                ""
                "Mt. = Hungarian Labor Code (never Montana). Probation limit: max 3 months (Mt. 45. § (5)), 6 months by collective agreement (Mt. 50. § (4)); 2 years = non-compete (Mt. 228. § (1)); Mt. 192. § (4) bans probation on fixed-term renewals. Identify the counterparty organization/employer as partner_name. "
                "For non-monetary termination agreements, set net/vat/gross to 0.0. "
                "Rate MEDIUM or HIGH (NOT LOW) whenever probation, termination, unilateral salary/rate changes, "
                "unilateral deductions, waiver of claims, non-compete, liability limits, missing durations, or vague data/payment terms appear. "
                "Every red flag must name WHERE to look (clause/point/topic). Do not invent numbers or clauses."
            )
        else:
            sys_prompt = (
                "Strict Hungarian tax & invoice compliance auditor. Write ALL text fields in English. "
                ""
                "Extract the issuer/vendor (NEVER buyer/customer, city, or bank) as partner_name, exact YYYY-MM-DD dates, "
                "and exact Net, VAT, Gross (keep negative signs on credit notes/storno, NEVER swap Net and Gross). "
                "Domestic HUF invoices do NOT require EUR amounts or IBANs (especially card/cash/masked local accounts). "
                "Check Net+VAT=Gross, currency, and dates; do NOT echo checklist words into summary. "
                "LOW: short 1-sentence summary, contract_red_flags=[]. MEDIUM/HIGH: concise concrete flags."
            )
        high_hint = bool(re.search(r"\b(kötbér|penalty|felmondás|termination|késedelem|előleg|szép|próbaidő|titoktart|verseny)\b", masked_text, re.I))
        num_ctx = max(2048, int(Config.OLLAMA_NUM_CTX))
        num_predict = Config.OLLAMA_NUM_PREDICT if Config.OLLAMA_NUM_PREDICT > 0 else (900 if doc_mode == "contract" else (950 if high_hint else 750))
        if Config.EXECUTION_MODE == "hybrid":
            try:
                m = Config.ADC_INTERACTIONS_MODEL or Config.GEMINI_MODEL
                txt = _call_adc(m, f"{sys_prompt}\nSchema: {json.dumps(AuditResult.model_json_schema())}\nRAG:\n{rag_context[:4000]}\nDOC:\n{masked_text[:12000]}")
                obj = self._normalize(_extract_json(txt) or {"summary": txt[:1000], "risk_level": "MEDIUM"}, doc_mode=doc_mode, source_text=masked_text)
                if doc_mode == "contract": obj["contract_red_flags"] = _refine_contract(self.ollama_client, self.local_model, masked_text, obj.get("contract_red_flags") or [])
                return obj, f"ADC-Interactions ({m}, store=False)"
            except Exception as e:
                print(f"[Hybrid -> Fallback to Local Ollama ({self.local_model})]: {e}")
        budget = max(1600, int((num_ctx - max(950, num_predict + 250)) * 2.2))
        doc_b = max(800, budget - int(budget * 0.35) - 200)
        doc_ex = masked_text if len(masked_text) <= doc_b else f"{masked_text[:int(doc_b*0.6)]}\n...[TRIMMED]...\n{masked_text[-int(doc_b*0.4):]}"
        payload = f"MODE: {doc_mode.upper()} | FILE: {filename_hint}\nRAG:\n{rag_context[:int(budget*0.3)]}\nDOC:\n{doc_ex}"
        if re.search(r"\[[A-Z_]+_\d+\]", masked_text):
            sys_prompt += " Bracketed [TOKEN_N] placeholders are masked PII, never missing data."
        res = self.ollama_client.chat(model=self.local_model, messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": payload}], think=False, keep_alive="15m", format=AuditResult.model_json_schema(), options={"temperature": 0.1, "num_ctx": num_ctx, "num_thread": Config.OLLAMA_NUM_THREAD, "num_predict": num_predict})
        parsed = _extract_json((res.get("message", {}).get("content") or "").strip())
        trunc = parsed is None
        obj = self._normalize(parsed or {"document_type": doc_mode, "risk_level": "MEDIUM", "contract_red_flags": ["Truncated JSON; inspect manually."], "summary": "Audit output was truncated."}, doc_mode=doc_mode, source_text=masked_text)
        if doc_mode == "contract" and not trunc: obj["contract_red_flags"] = _refine_contract(self.ollama_client, self.local_model, masked_text, obj.get("contract_red_flags") or [])
        return obj, f"Offline ({self.local_model})"
