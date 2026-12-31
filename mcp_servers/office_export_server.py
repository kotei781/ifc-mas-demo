"""MCP Server 3 - office_export: xuất báo cáo Word (.docx) tiếng Việt chuẩn hành chính (Times New Roman).
Nhận danh sách 'blocks' (h1/h2/h3/p/bullets/caption/table/note/dossier_head/orient/pagebreak) -> dựng đúng form hồ sơ + báo cáo phân tích."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

BASE = Path(os.environ.get("IFC_BASE_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(BASE))

from docx import Document  # noqa: E402
from docx.enum.section import WD_ORIENT, WD_SECTION  # noqa: E402
from docx.enum.table import WD_TABLE_ALIGNMENT  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Cm, Pt, RGBColor  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from core.utils import load_settings, nfc  # noqa: E402

mcp = FastMCP("office_export", log_level="WARNING")
FONT = "Times New Roman"
NUM_RE = re.compile(r"^[\d.,\s%+\-–—]+$")
DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def _font(run, size=13, bold=False, italic=False, color=None):
    run.font.name, run.font.size, run.bold, run.italic = FONT, Pt(size), bold, italic
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def _para(doc, text="", size=13, bold=False, italic=False, align=None, indent=False, after=6, before=0, keep_next=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_after, pf.space_before, pf.line_spacing, pf.keep_with_next = Pt(after), Pt(before), 1.25, keep_next
    if align is not None:
        p.alignment = align
    elif indent:
        pf.first_line_indent = Cm(1)
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    _font(p.add_run(nfc(text)), size, bold, italic)
    return p


def _style_headings(doc):
    for name, size in (("Heading 1", 14), ("Heading 2", 13), ("Heading 3", 13)):
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.bold, st.font.italic = FONT, Pt(size), True, name == "Heading 3"
        st.font.color.rgb = RGBColor(0, 0, 0)
        st.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
        st.element.get_or_add_rPr().rFonts.set(qn("w:ascii"), FONT)
        st.element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), FONT)
        st.paragraph_format.space_before, st.paragraph_format.space_after, st.paragraph_format.keep_with_next = Pt(12 if name == "Heading 1" else 8), Pt(6), True


def _heading(doc, text, level):
    h = doc.add_heading(nfc(text), level=level)
    for r in h.runs:
        _font(r, 14 if level == 1 else 13, True, level == 3, "000000")


def _shade(cell, fill):
    tcPr = cell._element.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _page_number(section):
    p = section.footer.paragraphs[0] if section.footer.paragraphs else section.footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p.add_run("Trang "), 10)
    run = p.add_run()
    _font(run, 10)
    for t, txt in (("begin", None), (None, "PAGE"), ("end", None)):
        if t:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), t)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = txt
        run._r.append(el)


def _usable(section) -> float:
    return (section.page_width - section.left_margin - section.right_margin) / 360000  # EMU -> cm


def _table(doc, header, rows, usable_cm, size=11, bold_last=False, widths=None):
    ncol = len(header)
    t = doc.add_table(rows=1, cols=ncol)
    t.style, t.alignment, t.autofit = "Table Grid", WD_TABLE_ALIGNMENT.CENTER, False
    cols = list(zip(*([header] + rows))) if rows else [[h] for h in header]
    aligns = []
    for c in cols:
        body = [str(x) for x in c[1:] if str(x).strip() not in ("", "—")]
        if body and sum(bool(NUM_RE.match(x)) for x in body) >= 0.8 * len(body):
            aligns.append(WD_ALIGN_PARAGRAPH.RIGHT)
        elif body and sum(bool(DATE_RE.match(x)) for x in body) >= 0.8 * len(body):
            aligns.append(WD_ALIGN_PARAGRAPH.CENTER)
        else:
            aligns.append(WD_ALIGN_PARAGRAPH.LEFT)
    char_cm = size * 0.0185  # bề rộng ký tự trung bình (cm) theo cỡ chữ
    mins, base = [], []
    for c in cols:
        txt = [str(v) for v in c]
        words = max((len(x) for v in txt for x in v.replace("\n", " ").split()), default=1)
        lens = [max((len(x) for x in v.split("\n")), default=0) for v in txt]
        mins.append(min(words, 22) * char_cm + 0.35)
        base.append(min(40, max(5, 0.4 * (sum(lens) / len(lens)) + 0.6 * max(lens))))
    if widths:
        base = list(widths)
    if sum(mins) >= usable_cm:
        w = [usable_cm * m / sum(mins) for m in mins]
    else:
        free = usable_cm - sum(mins)
        w = [m + free * b / sum(base) for m, b in zip(mins, base)]
    trPr = t.rows[0]._tr.get_or_add_trPr()
    hdr = OxmlElement("w:tblHeader")
    hdr.set(qn("w:val"), "true")
    trPr.append(hdr)
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        _shade(c, "D9E2EC")
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        _font(c.paragraphs[0].add_run(nfc(h)), size, True)
    for ri, r in enumerate(rows):
        cells = t.add_row().cells
        cant = OxmlElement("w:cantSplit")
        t.rows[-1]._tr.get_or_add_trPr().append(cant)
        last = bold_last and ri == len(rows) - 1
        for i, v in enumerate(r):
            cells[i].text = ""
            if last:
                _shade(cells[i], "EEF2F5")
            p = cells[i].paragraphs[0]
            p.alignment = aligns[i]
            _font(p.add_run(nfc(v)), size, last)
    for i, wi in enumerate(w):  # cả tblGrid (LibreOffice/Word dùng) lẫn độ rộng từng ô
        t.columns[i].width = Cm(wi)
    for row in t.rows:
        for i, wi in enumerate(w):
            row.cells[i].width = Cm(wi)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_after = Pt(4)


def _orient(doc, landscape: bool):
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    if landscape:
        sec.orientation, sec.page_width, sec.page_height = WD_ORIENT.LANDSCAPE, Cm(29.7), Cm(21)
        sec.left_margin = sec.right_margin = Cm(2)
    else:
        sec.orientation, sec.page_width, sec.page_height = WD_ORIENT.PORTRAIT, Cm(21), Cm(29.7)
        sec.left_margin, sec.right_margin = Cm(3), Cm(2)
    sec.top_margin = sec.bottom_margin = Cm(2)


def _legacy_to_blocks(sections: list[dict]) -> list[dict]:
    out = []
    for s in sections:
        out.append({"t": "h1", "text": s["heading"]})
        out += [{"t": "p", "text": x} for x in s.get("paragraphs", [])]
        if s.get("table"):
            out.append({"t": "table", **s["table"]})
    return out


@mcp.tool()
def export_report_docx(report_json: str, filename: str = "") -> str:
    """Xuất báo cáo .docx (trạng thái PENDING_HUMAN_APPROVAL). report_json = {title, subtitle, run_id, generated_at, blocks[]}
    (hoặc dạng cũ có 'sections'). Hỗ trợ khối 'dossier_head' để dựng đúng form HỒ SƠ SỐ n (đơn vị cung cấp, số liệu đến ngày, lưu ý)."""
    rp = json.loads(report_json)
    blocks = rp.get("blocks") or _legacy_to_blocks(rp.get("sections", []))
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Cm(3), Cm(2), Cm(2), Cm(2)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = FONT, Pt(13)
    st.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
    _style_headings(doc)
    _page_number(sec)

    head = doc.add_table(rows=1, cols=2)
    for cell, lines in zip(head.rows[0].cells, [["TRUNG TÂM TÀI CHÍNH QUỐC TẾ VIỆT NAM", "Hệ thống IFC-MAS (bản nháp)"],
                                                 ["CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "Độc lập – Tự do – Hạnh phúc"]]):
        cell.text = ""
        for k, ln in enumerate(lines):
            p = cell.paragraphs[0] if k == 0 else cell.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _font(p.add_run(ln), 12, bold=(k == 0))
    _para(doc, "", after=2)
    _para(doc, rp.get("title", "BÁO CÁO TỔNG HỢP").upper(), 14, True, align=WD_ALIGN_PARAGRAPH.CENTER)
    if rp.get("subtitle"):
        _para(doc, rp["subtitle"], 13, False, True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _para(doc, f"Mã lượt chạy: {rp.get('run_id', '')} · Thời điểm lập: {rp.get('generated_at', time.strftime('%d/%m/%Y %H:%M'))}", 12, italic=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _para(doc, "Trạng thái: PENDING_HUMAN_APPROVAL – chờ người có thẩm quyền kiểm duyệt trước khi ban hành.", 12, True, align=WD_ALIGN_PARAGRAPH.CENTER)

    landscape = False
    for b in blocks:
        t = b.get("t")
        usable = _usable(doc.sections[-1])
        if t == "h1":
            _heading(doc, b["text"], 1)
        elif t == "h2":
            _heading(doc, b["text"], 2)
        elif t == "h3":
            _heading(doc, b["text"], 3)
        elif t == "p":
            _para(doc, b["text"], b.get("size", 13), b.get("bold", False), indent=True)
        elif t == "bullets":
            for it in b["items"]:
                p = doc.add_paragraph(style="List Bullet")
                p.paragraph_format.space_after = Pt(3)
                _font(p.add_run(nfc(it)), b.get("size", 12))
        elif t == "caption":
            _para(doc, b["text"], 12, True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4, before=4, keep_next=True)
        elif t == "note":
            _para(doc, b["text"], 11, italic=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4)
        elif t == "dossier_head":
            if b.get("newpage"):
                doc.add_page_break()
            _para(doc, b["title"], 14, True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4, keep_next=True)
            _para(doc, "Đơn vị cung cấp: " + b.get("provider", ""), 13, True, align=WD_ALIGN_PARAGRAPH.LEFT, after=2, keep_next=True)
            _para(doc, "Số liệu tính đến ngày: " + b.get("as_of", ""), 13, True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4, keep_next=True)
            for d in b.get("disclaimers", []):
                _para(doc, "Lưu ý: " + d, 12, italic=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=6, keep_next=True)
        elif t == "table":
            _table(doc, b["header"], b["rows"], usable, b.get("font", 10 if len(b["header"]) > 6 else 11), b.get("bold_last", False), b.get("widths"))
        elif t == "orient":
            if bool(b.get("landscape")) != landscape:
                landscape = bool(b.get("landscape"))
                _orient(doc, landscape)
        elif t == "pagebreak":
            doc.add_page_break()
    _para(doc, "Ghi chú: các nhận định rủi ro và đánh giá mang tính sàng lọc tự động từ số liệu do các đơn vị cung cấp, cần thẩm định bởi chuyên viên trước khi sử dụng.",
          11, italic=True, align=WD_ALIGN_PARAGRAPH.LEFT)

    out_dir = BASE / load_settings()["paths"]["outputs"]
    out_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w\-.]", "_", filename or f"bao_cao_{rp.get('run_id', time.strftime('%Y%m%d_%H%M%S'))}.docx")
    if not name.endswith(".docx"):
        name += ".docx"
    path = out_dir / name
    doc.save(path)
    return json.dumps({"path": str(path), "filename": name, "status": "PENDING_HUMAN_APPROVAL", "blocks": len(blocks)}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
