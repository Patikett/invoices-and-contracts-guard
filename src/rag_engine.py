import glob, hashlib, json, os, re, shutil, sqlite3, subprocess, tempfile
from typing import List, Optional
import numpy as np, ollama
from docx import Document
from src.config import Config

SUPPORTED_EXTS = {".pdf", ".docx", ".txt", ".md"}

class LocalRAGEngine:
    def __init__(self):
        self.ollama_client = ollama.Client(host=Config.OLLAMA_HOST)
        os.makedirs(os.path.dirname(Config.VECTOR_DB_PATH) or ".", exist_ok=True)
        self.conn = sqlite3.connect(Config.VECTOR_DB_PATH, timeout=30.0, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("CREATE TABLE IF NOT EXISTS chunks (id TEXT PRIMARY KEY, source TEXT, file_hash TEXT, content TEXT, embedding BLOB)")
        self.conn.commit()
        self._cache_sources = self._cache_contents = self._cache_matrix = None

    def close(self):
        if self.conn: self.conn.close(); self.conn = None
    def __enter__(self): return self
    def __exit__(self, *args): self.close()
    def _invalidate_cache(self): self._cache_sources = self._cache_contents = self._cache_matrix = None

    @staticmethod
    def _decode_embedding(raw) -> Optional[np.ndarray]:
        if isinstance(raw, (bytes, bytearray, memoryview)): return np.frombuffer(raw, dtype=np.float32).copy()
        if isinstance(raw, str):
            try: return np.asarray(json.loads(raw), dtype=np.float32)
            except Exception: return None
        return None

    def _load_cache(self):
        if self._cache_matrix is not None: return
        rows = self.conn.execute("SELECT source, content, embedding FROM chunks").fetchall()
        sources, contents, vecs, expected_dim, skipped = [], [], [], None, 0
        for s, c, raw in rows:
            vec = self._decode_embedding(raw)
            if vec is None or vec.size == 0: skipped += 1; continue
            if expected_dim is None: expected_dim = vec.size
            elif vec.size != expected_dim: skipped += 1; continue
            sources.append(s); contents.append(c); vecs.append(vec)
        if skipped: print(f"[RAG warning] Skipped {skipped} incompatible/corrupt embeddings.")
        if not vecs:
            self._cache_sources, self._cache_contents, self._cache_matrix = [], [], np.empty((0, 0), dtype=np.float32); return
        mat = np.vstack(vecs).astype(np.float32, copy=False)
        self._cache_sources, self._cache_contents = sources, contents
        self._cache_matrix = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)

    @staticmethod
    def _hash_file(filepath: str) -> str:
        h = hashlib.sha256()
        with open(filepath, "rb") as f:
            for b in iter(lambda: f.read(65536), b""): h.update(b)
        return h.hexdigest()[:24]

    def _ocr_pdf(self, filepath: str) -> str:
        if not shutil.which("pdftoppm") or not shutil.which("tesseract"): return ""
        texts = []
        with tempfile.TemporaryDirectory() as td:
            pfx = os.path.join(td, "page")
            subprocess.run(["pdftoppm", "-png", "-r", "200", filepath, pfx], check=False, timeout=300, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for img in sorted(glob.glob(f"{pfx}-*.png")):
                r = subprocess.run(["tesseract", img, "stdout", "-l", "hun+eng", "--psm", "6"], capture_output=True, text=True, check=False, timeout=300)
                if r.stdout: texts.append(r.stdout.strip())
        return "\n".join(texts).strip()

    def extract_text(self, filepath: str) -> str:
        ext = os.path.splitext(filepath)[1].lower()
        try:
            if ext == ".pdf":
                text = ""
                if shutil.which("pdftotext"):
                    r = subprocess.run(["pdftotext", "-layout", filepath, "-"], capture_output=True, text=True, check=False, timeout=60)
                    text = (r.stdout or "").strip()
                return text if len(text) >= 30 else self._ocr_pdf(filepath)
            if ext == ".docx": return "\n".join(p.text for p in Document(filepath).paragraphs)
            if ext in (".txt", ".md"): return open(filepath, "r", encoding="utf-8", errors="replace").read()
        except Exception as e:
            print(f"[Extract error] {os.path.basename(filepath)}: {e}")
        return ""

    def _embed(self, text: str) -> List[float]:
        return self.ollama_client.embeddings(model=Config.OLLAMA_EMBED_MODEL, prompt=text[:4000])["embedding"]

    @staticmethod
    def _smart_chunk(text: str, max_len: int = 1100) -> List[str]:
        chunks = []
        for sec in re.split(r"(?=\n\[[^\]]+\|[^\]]+\])", text):
            sec = sec.strip()
            if not sec: continue
            hm = re.match(r"^(\[[^\]]+\|[^\]]+\])", sec)
            hdr = hm.group(1) + " " if hm else ""
            if len(sec) <= max_len: chunks.append(sec); continue
            paras, buf, sc = [p.strip() for p in re.split(r"\n{2,}", sec) if p.strip()], "", []
            for para in paras:
                cand = f"{buf}\n\n{para}".strip() if buf else para
                if len(cand) <= max_len: buf = cand; continue
                if buf: sc.append(buf); buf = ""
                if len(para) <= max_len: buf = para
                else:
                    step = max(400, max_len - len(hdr) - 100)
                    for i in range(0, len(para), step):
                        part = para[i:i + max_len - len(hdr)].strip()
                        if part: sc.append(part if (i == 0 and not sc) else f"{hdr}(cont.) {part}")
            if buf: sc.append(buf)
            chunks.extend(item if (i == 0 or not hdr or item.startswith(hdr)) else f"{hdr}(cont.) {item}" for i, item in enumerate(sc))
        return chunks

    def index_reference_docs(self):
        os.makedirs(Config.RAG_DOCS_DIR, exist_ok=True)
        indexed, active = 0, set()
        for fn in sorted(os.listdir(Config.RAG_DOCS_DIR)):
            fp = os.path.join(Config.RAG_DOCS_DIR, fn)
            if fn.startswith(".") or not os.path.isfile(fp) or os.path.splitext(fn)[1].lower() not in SUPPORTED_EXTS: continue
            active.add(fn)
            fh = self._hash_file(fp)
            ex = self.conn.execute("SELECT file_hash FROM chunks WHERE source = ? LIMIT 1", (fn,)).fetchone()
            if ex and ex[0] == fh: continue
            txt = self.extract_text(fp)
            if not txt.strip(): continue
            try:
                rows = [(f"{fn}_{i}", fn, fh, ch, np.asarray(self._embed(ch), dtype=np.float32).tobytes()) for i, ch in enumerate(self._smart_chunk(txt, 1100))]
            except Exception as e:
                print(f"[RAG error] {fn}: {e}"); continue
            with self.conn:
                self.conn.execute("DELETE FROM chunks WHERE source = ?", (fn,))
                self.conn.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?)", rows)
            indexed += 1
        with self.conn:
            if active:
                ph = ",".join("?" for _ in active)
                cur = self.conn.execute("DELETE FROM chunks WHERE source NOT IN (" + ph + ")", tuple(sorted(active)))
            else:
                cur = self.conn.execute("DELETE FROM chunks")
            removed = cur.rowcount or 0
        if indexed or removed: self._invalidate_cache()
        total = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        print(f"[RAG] Updated ({indexed} files, {removed} orphans removed, {total} total chunks).")

    def retrieve_context(self, query_text: str, top_k: int = 4, doc_mode: Optional[str] = None) -> str:
        self._load_cache()
        if self._cache_matrix is None or self._cache_matrix.size == 0:
            return "No reference statutes or policy documents indexed in docs_rag."
        sample = f"{query_text[:1200]}\n{query_text[-800:]}" if len(query_text) > 2000 else query_text
        qv = np.asarray(self._embed(sample), dtype=np.float32)
        if qv.shape[0] != self._cache_matrix.shape[1]:
            return f"RAG embedding dimension mismatch ({qv.shape[0]} vs {self._cache_matrix.shape[1]})."
        sims = self._cache_matrix @ (qv / (np.linalg.norm(qv) + 1e-9))
        terms = ("afa", "áfa", "szamvit", "számvit", "art", "invoice") if doc_mode == "invoice" else ("mt", "ptk", "munka", "contract", "szerz", "gdpr")
        scores = sims + (np.array([0.05 if any(t in s.lower() for t in terms) else 0.0 for s in self._cache_sources], dtype=np.float32) if doc_mode in ("invoice", "contract") else 0.0)
        return "\n\n---\n\n".join("[Source: " + str(self._cache_sources[i]) + " | Relevance: " + f"{float(sims[i]):.2f}" + "]\n" + str(self._cache_contents[i]) for i in np.argsort(scores)[::-1][:top_k])
