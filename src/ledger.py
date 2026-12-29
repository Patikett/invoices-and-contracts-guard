import os, sqlite3
from datetime import datetime
from typing import Optional
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from src.config import Config, normalize_currency, normalize_risk

def _safe_excel_text(val: object) -> str:
    s = str(val or "")
    return f"'{s}" if s and s[0] in ("=", "+", "-", "@", "\t", "\r") else s

class FinancialLedger:
    def __init__(self, db_path: Optional[str] = None):
        target = db_path or Config.LEDGER_DB_PATH
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        self.conn = sqlite3.connect(target, timeout=30.0, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("CREATE TABLE IF NOT EXISTS records (filename TEXT PRIMARY KEY, doc_type TEXT, partner_name TEXT, issue_date TEXT, due_date TEXT, net_amount REAL, vat_amount REAL, gross_amount REAL, currency TEXT, risk_level TEXT, summary TEXT, processed_at TEXT)")
        self.conn.commit()

    def close(self):
        if self.conn: self.conn.close(); self.conn = None
    def __enter__(self): return self
    def __exit__(self, *args): self.close()
    def is_processed(self, filename: str) -> bool:
        return self.conn.execute("SELECT 1 FROM records WHERE filename = ? LIMIT 1", (filename,)).fetchone() is not None

    def upsert_record(self, filename: str, data: dict):
        with self.conn:
            self.conn.execute("INSERT INTO records (filename, doc_type, partner_name, issue_date, due_date, net_amount, vat_amount, gross_amount, currency, risk_level, summary, processed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(filename) DO UPDATE SET doc_type=excluded.doc_type, partner_name=excluded.partner_name, issue_date=excluded.issue_date, due_date=excluded.due_date, net_amount=excluded.net_amount, vat_amount=excluded.vat_amount, gross_amount=excluded.gross_amount, currency=excluded.currency, risk_level=excluded.risk_level, summary=excluded.summary, processed_at=excluded.processed_at", (filename, data.get("document_type", "other"), data.get("partner_name", "Unknown"), data.get("issue_date", ""), data.get("due_date", ""), float(data.get("net_amount") or 0.0), float(data.get("vat_amount") or 0.0), float(data.get("gross_amount") or 0.0), normalize_currency(data.get("currency")), normalize_risk(data.get("risk_level", "LOW")), data.get("summary", ""), datetime.now().isoformat(timespec="seconds")))

    def generate_analytics_report(self, output_dir: str) -> str:
        invoices_dir = os.path.join(output_dir, "invoices")
        os.makedirs(invoices_dir, exist_ok=True)
        rows = self.conn.execute("SELECT filename, doc_type, partner_name, issue_date, due_date, net_amount, vat_amount, gross_amount, currency, risk_level, summary FROM records WHERE LOWER(COALESCE(doc_type, '')) NOT LIKE '%szerz%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%megall%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%megáll%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%contract%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%agreement%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%lease%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%bérlet%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%munkaviszony%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%nda%' AND LOWER(COALESCE(doc_type, '')) NOT LIKE '%addendum%' ORDER BY issue_date ASC, partner_name ASC, filename ASC").fetchall()
        by_year = {}
        for fn, _dt, partner, idate, ddate, net, vat, gross, curr, risk, summ in rows:
            cd = (idate or "").strip()
            yr = cd[:4] if len(cd) >= 4 and cd[:4].isdigit() else (fn[:4] if len(fn) >= 4 and fn[:4].isdigit() else "Other")
            if yr != "Other" and len(cd) < 4: cd = fn[:10]
            by_year.setdefault(yr, []).append((fn, (partner or "Unknown").strip(), cd, (ddate or "").strip(), float(net or 0.0), float(vat or 0.0), float(gross or 0.0), normalize_currency(curr), normalize_risk(risk), (summ or "").replace("\r", " ").replace("\n", " ").replace("|", "/").strip()))
        wb = Workbook(); wb.remove(wb.active)
        hdr_font, hdr_fill = Font(bold=True, color="FFFFFF"), PatternFill(start_color="2F5597", end_color="2F5597", fill_type="solid")
        sub_font, sub_fill = Font(bold=True, color="1F4E78"), PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
        tot_font, tot_fill = Font(bold=True, color="000000"), PatternFill(start_color="B4C6E7", end_color="B4C6E7", fill_type="solid")
        headers = ["Month", "Issue Date", "Due Date", "Partner", "Net", "VAT", "Gross", "Currency", "Partner Yearly Total", "Risk", "Audit Evaluation / Summary", "Filename"]
        money_cols = {5, 6, 7, 9}
        md_lines = [f"# Unified Invoices Summary ({datetime.now().strftime('%Y-%m-%d %H:%M')})", ""]
        if not by_year:
            wb.create_sheet("No_Data").append(["No processed invoices in database."]); md_lines.append("No processed invoices in database.")
        for yr in sorted(by_year.keys()):
            items = by_year[yr]; ws = wb.create_sheet(str(yr)[:31]); ws.append(headers)
            for c_i in range(1, len(headers) + 1):
                c = ws.cell(row=1, column=c_i); c.font, c.fill = hdr_font, hdr_fill; c.alignment = Alignment(horizontal="right" if c_i in money_cols else "left")
            pt_map, by_m, yt_map = {}, {}, {}
            for it in items:
                pt = pt_map.setdefault((it[1], it[7]), [0, 0.0]); pt[0] += 1; pt[1] += it[6]
                by_m.setdefault(it[2][:7] if len(it[2]) >= 7 else f"{yr}-??", []).append(it)
                yt = yt_map.setdefault(it[7], [0, 0.0, 0.0, 0.0]); yt[0] += 1; yt[1] += it[4]; yt[2] += it[5]; yt[3] += it[6]
            md_lines.extend([f"## Year {yr}", "", "| Month | Issue Date | Due Date | Partner | Net | VAT | Gross | Currency | Partner Yearly Total | Risk | Audit Evaluation / Summary | Filename |", "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :---: | ---: | :---: | :--- | |"])
            for ym in sorted(by_m.keys()):
                mt_map = {}
                for fn, partner, idate, ddate, net, vat, gross, curr, risk, summ in by_m[ym]:
                    pc, pg = pt_map[(partner, curr)]; pl = f"{partner} ({pc})"
                    ws.append([ym, idate, ddate, _safe_excel_text(pl), round(net, 2), round(vat, 2), round(gross, 2), curr, round(pg, 2), risk, _safe_excel_text(summ), _safe_excel_text(fn)])
                    for c_i in money_cols: c = ws.cell(row=ws.max_row, column=c_i); c.number_format = "#,##0.00"; c.alignment = Alignment(horizontal="right")
                    md_lines.append(f"| {ym} | {idate} | {ddate} | {pl} | {net:,.2f} | {vat:,.2f} | {gross:,.2f} | {curr} | {pg:,.2f} | {risk} | {summ} | `{fn}` |")
                    mt = mt_map.setdefault(curr, [0, 0.0, 0.0, 0.0]); mt[0] += 1; mt[1] += net; mt[2] += vat; mt[3] += gross
                for curr, (mc, mn, mv, mg) in sorted(mt_map.items()):
                    ws.append([ym, "", "", f"MONTHLY TOTAL ({ym} - {mc})", round(mn, 2), round(mv, 2), round(mg, 2), curr, None, "", "", ""])
                    for c_i in range(1, len(headers) + 1): c = ws.cell(row=ws.max_row, column=c_i); c.font, c.fill = sub_font, sub_fill
                    md_lines.append(f"| **{ym}** | | | **MONTHLY TOTAL ({mc})** | **{mn:,.2f}** | **{mv:,.2f}** | **{mg:,.2f}** | **{curr}** | | | | |")
            for curr, (yc, yn, yv, yg) in sorted(yt_map.items()):
                ws.append([yr, "", "", f"YEARLY TOTAL ({yr} - {yc})", round(yn, 2), round(yv, 2), round(yg, 2), curr, None, "", "", ""])
                for c_i in range(1, len(headers) + 1): c = ws.cell(row=ws.max_row, column=c_i); c.font, c.fill = tot_font, tot_fill
                md_lines.append(f"| **{yr}** | | | **YEARLY TOTAL ({yc})** | **{yn:,.2f}** | **{yv:,.2f}** | **{yg:,.2f}** | **{curr}** | | | | |")
            md_lines.append("")
            for col in ws.columns: ws.column_dimensions[col[0].column_letter].width = min(max(max((len(str(c.value or "")) for c in col), default=10) + 3, 12), 50)
        xlsx_p, md_p = os.path.join(invoices_dir, "INVOICES_SUMMARY.xlsx"), os.path.join(invoices_dir, "INVOICES_SUMMARY.md")
        wb.save(xlsx_p); open(md_p, "w", encoding="utf-8").write("\n".join(md_lines) + "\n")
        return f"{xlsx_p} + {md_p}"
