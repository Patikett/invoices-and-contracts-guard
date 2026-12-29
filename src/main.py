import argparse, hashlib, os, re, threading, time, unicodedata
from pathlib import Path
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from src.analyzer import DocumentAnalyzer
from src.anonymizer import LocalAnonymizer
from src.config import Config, normalize_currency
from src.ledger import FinancialLedger
from src.rag_engine import SUPPORTED_EXTS, LocalRAGEngine

STD_FILENAME_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}_.*_[A-Z]{2,3}(?:_\d+)?\.")
GEMINI_MODEL_ALIASES = {"g_2.5": "gemini-2.5-flash", "g_3.5": "gemini-3.5-flash", "g_3.8": "gemini-3.8-flash", "g_4": "gemini-4-hydrogen", "g_hydrogen": "gemini-4-hydrogen", "g_pro": "gemini-2.5-pro", "g_flash": "gemini-2.5-flash", "g_lite": "gemini-2.5-flash-lite"}

def _slug(text: str, max_len: int = 30, lower: bool = False, fallback: str = "Unknown") -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", unicodedata.normalize("NFKD", str(text or fallback)).encode("ascii", "ignore").decode("ascii")).strip("_")
    s = s.lower() if lower else s
    return (s[:max_len] if max_len > 0 else s) or fallback

def _sha256(fp: str) -> str:
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for b in iter(lambda: f.read(65536), b""): h.update(b)
    return h.hexdigest()

def _resolve_gemini_model(raw: str) -> str:
    v = (raw or "").strip()
    return GEMINI_MODEL_ALIASES.get(v.lower(), v) if v else Config.ADC_INTERACTIONS_MODEL

class AuditPipeline:
    def __init__(self):
        self.rag, self.anonymizer, self.analyzer = LocalRAGEngine(), LocalAnonymizer(), DocumentAnalyzer()
        self.ledger = FinancialLedger(Config.LEDGER_DB_PATH)
        self._recently_renamed: set[str] = set()

    def close(self): self.rag.close(); self.ledger.close()

    def _target_path(self, src: str, desired: str) -> tuple[str, str, bool]:
        d, tp = os.path.dirname(src), os.path.join(os.path.dirname(src), desired)
        if os.path.abspath(src) == os.path.abspath(tp) or not os.path.exists(tp): return desired, tp, False
        sh = _sha256(src)
        if sh == _sha256(tp): return desired, tp, True
        stem, ext, n = *os.path.splitext(desired), 2
        while True:
            cn, cp = f"{stem}_{n}{ext}", os.path.join(d, f"{stem}_{n}{ext}")
            if not os.path.exists(cp): return cn, cp, False
            if sh == _sha256(cp): return cn, cp, True
            n += 1

    def process_file(self, filepath: str) -> bool:
        fn = os.path.basename(filepath)
        if fn.startswith(".") or not os.path.isfile(filepath): return False
        t0 = time.time()
        raw = self.rag.extract_text(filepath)
        if not raw.strip(): print(f"[Error] Empty document: {fn}"); return False
        if Config.EXECUTION_MODE == "offline" and not Config.ENABLE_WEB_SEARCH:
            masked, vault, hint = raw, {}, fn
        else:
            masked, vault = self.anonymizer.anonymize(raw)
            hint = fn
            for tok, orig in vault.items(): hint = hint.replace(orig, tok).replace(orig.replace(" ", "_"), tok)
        in_c = "contracts" in [p.lower() for p in Path(filepath).parent.parts]
        rag_ctx = self.rag.retrieve_context(masked, top_k=2 if Config.OLLAMA_NUM_CTX <= 4096 else 4, doc_mode="contract" if in_c else "invoice")
        res_d, mode = self.analyzer.analyze(masked, rag_ctx, filename_hint=hint)
        data = self.anonymizer.deanonymize_data(res_d, vault)
        curr = normalize_currency(data.get("currency")); data["currency"] = curr
        dt_l = (data.get("document_type") or "").lower()
        is_c = in_c or any(k in dt_l for k in ("szerz", "megall", "megáll", "contract", "agreement"))
        if in_c and not any(k in dt_l for k in ("szerz", "megall", "megáll", "contract", "agreement")): data["document_type"] = "contract"
        dt_s = re.sub(r"[^0-9-]", "", str(data.get("issue_date") or ""))[:10]
        desired = f"{dt_s if len(dt_s)==10 else time.strftime('%Y-%m-%d')}_{_slug(data.get('partner_name', 'Unknown'))}_{int(round(float(data.get('gross_amount') or 0)))}_{re.sub(r'[^A-Z]', '', curr) or 'HUF'}{os.path.splitext(fn)[1].lower()}"
        valid = data.get("partner_name") not in (None, "", "Unknown", "Ismeretlen") and float(data.get("gross_amount") or 0) != 0
        if STD_FILENAME_RE.match(fn) or not valid: rec_name = fn
        else:
            rec_name, new_fp, dup = self._target_path(filepath, desired)
            if dup: os.remove(filepath); print(f"[Duplicate removed] {rec_name}: removed {fn}."); return False
            if os.path.abspath(filepath) != os.path.abspath(new_fp):
                self._recently_renamed.add(os.path.abspath(new_fp)); os.rename(filepath, new_fp)
        el = round(time.time() - t0, 2)
        self.ledger.upsert_record(rec_name, data)
        cat_dir = Config.OUTPUT_CONTRACTS_DIR if is_c else Config.OUTPUT_INVOICES_DIR
        stem = Path(rec_name).stem
        kind = "employment_contract" if "munkaszerz" in raw[:1500].lower() else ("termination_agreement" if "megszüntet" in raw[:1500].lower() else "contract")
        out_base = str(Path(cat_dir) / f"{stem}_{kind}") if is_c else os.path.join(cat_dir, stem)
        if data.get("risk_level") not in ("MEDIUM", "HIGH"):
            stale = f"{out_base}_audit.md"
            if os.path.exists(stale): os.remove(stale)
            print(f"[OK - LOW] {rec_name} ({el}s)"); return True
        os.makedirs(cat_dir, exist_ok=True)
        md = f"# Audit Report ({data.get('risk_level')} Risk): {rec_name}\n\n- **Engine:** `{mode}` | **Elapsed:** {el}s | **Masked PII:** {len(vault)}\n- **Type:** {data.get('document_type')} | **Partner:** {data.get('partner_name')} | **Risk:** **{data.get('risk_level')}**\n- **Issue Date:** {data.get('issue_date')} | **Due Date:** {data.get('due_date')}\n- **Amounts:** Net {float(data.get('net_amount') or 0):,.2f} | VAT {float(data.get('vat_amount') or 0):,.2f} | Gross **{float(data.get('gross_amount') or 0):,.2f} {curr}**\n\n## Executive Summary\n{data.get('summary')}\n\n## Legal / Policy Reference (RAG) Notes\n" + ("\n".join(f"- {x}" for x in data.get("rag_compliance_notes", [])) or "- None") + "\n\n## Identified Issues & Red Flags\n" + ("\n".join(f"- {x}" for x in data.get("contract_red_flags", [])) or "- None") + f"\n\n## External Web Reference\n{data.get('web_grounding_notes') or 'None'}\n"
        open(f"{out_base}_audit.md", "w", encoding="utf-8").write(md)
        print(f"[FLAGGED - {data.get('risk_level')}] {rec_name} -> {out_base}_audit.md ({el}s)")
        return True

class Watcher(FileSystemEventHandler):
    def __init__(self, pipe: AuditPipeline): self.pipe, self._lock = pipe, threading.Lock()
    def _handle(self, path: str):
        ap, fn = os.path.abspath(path), os.path.basename(path)
        if fn.startswith(".") or os.path.splitext(fn)[1].lower() not in SUPPORTED_EXTS: return
        with self._lock:
            if ap in self.pipe._recently_renamed: self.pipe._recently_renamed.discard(ap); return
            if self.pipe.ledger.is_processed(fn): return
            time.sleep(1.5)
            if os.path.exists(ap) and not self.pipe.ledger.is_processed(os.path.basename(ap)) and self.pipe.process_file(ap):
                print(f"[Summary updated] {self.pipe.ledger.generate_analytics_report(Config.OUTPUT_DIR)}")
    def on_created(self, e):
        if not e.is_directory: self._handle(e.src_path)
    def on_moved(self, e):
        if not e.is_directory: self._handle(e.dest_path)

def main():
    p = argparse.ArgumentParser(description="ARM64 Local Invoice & Contract Auditor")
    p.add_argument("--index", action="store_true"); p.add_argument("--file", type=str); p.add_argument("--all", action="store_true")
    p.add_argument("--source-dir", type=str, default=Config.INPUT_DIR); p.add_argument("--report", action="store_true"); p.add_argument("--watch", action="store_true")
    p.add_argument("--mode", choices=["offline", "hybrid"], default=None); p.add_argument("--web", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--gemini-model", "--gm", type=str, default=None)
    a = p.parse_args()
    if a.mode: Config.EXECUTION_MODE = a.mode
    if a.web is not None: Config.ENABLE_WEB_SEARCH = a.web
    if a.gemini_model:
        r = _resolve_gemini_model(a.gemini_model); Config.GEMINI_MODEL = Config.ADC_INTERACTIONS_MODEL = r
    pipe, indexed = AuditPipeline(), False
    try:
        if a.index: pipe.rag.index_reference_docs(); indexed = True
        if a.file: pipe.process_file(a.file); print(f"[Summary updated] {pipe.ledger.generate_analytics_report(Config.OUTPUT_DIR)}")
        if a.all:
            if not indexed: pipe.rag.index_reference_docs()
            done = {r[0] for r in pipe.ledger.conn.execute("SELECT filename FROM records").fetchall()}
            changed = False
            try:
                for root, _, files in os.walk(a.source_dir):
                    for fn in sorted(files):
                        if not fn.startswith(".") and os.path.splitext(fn)[1].lower() in SUPPORTED_EXTS and fn not in done:
                            changed = pipe.process_file(os.path.join(root, fn)) or changed
            finally:
                print(f"[Summary updated] {pipe.ledger.generate_analytics_report(Config.OUTPUT_DIR)}" if changed else "[OK] No new documents.")
        if a.report: print(f"[Summary ready] {pipe.ledger.generate_analytics_report(Config.OUTPUT_DIR)}")
        if a.watch:
            if not indexed: pipe.rag.index_reference_docs()
            obs = Observer(); obs.schedule(Watcher(pipe), a.source_dir, recursive=True); obs.start()
            try:
                while True: time.sleep(2)
            except KeyboardInterrupt: obs.stop()
            obs.join()
    finally: pipe.close()

if __name__ == "__main__": main()
