"""MCP Server 1 - local_data: quét thư mục server local, đọc Excel/CSV/Word, tính toán số liệu bằng pandas/numpy."""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import sys
from pathlib import Path

BASE = Path(os.environ.get("IFC_BASE_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(BASE))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from core.utils import fold, load_settings, nfc  # noqa: E402

mcp = FastMCP("local_data", log_level="WARNING")
EXTS = {".xlsx", ".xlsm", ".csv", ".docx", ".txt"}
FIELD_MAP = {"amount": "amount_bn_vnd", "committed_amount": "committed_bn_vnd", "disbursed_amount": "disbursed_bn_vnd"}


def _root() -> Path:
    return (BASE / load_settings()["paths"]["storage"]).resolve()


def _agency(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    if len(rel.parts) > 1:
        name = rel.parts[0]
        return "Văn bản dán trực tiếp" if name == "_pasted" else nfc(name.lstrip("_").replace("_", " ")).strip()
    return nfc(path.stem.replace("_", " ")).strip()


def _js(v):
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp,)) or hasattr(v, "isoformat"):
        return None if v is pd.NaT else v.isoformat()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if math.isnan(v) else float(v)
    return nfc(v).strip() if isinstance(v, str) else v


def _frame(raw: pd.DataFrame):
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty:
        return None
    hdr = 0
    for i in range(min(10, len(raw))):
        n_text = sum(1 for v in raw.iloc[i].tolist() if isinstance(v, str) and v.strip())
        if n_text >= max(2, int(0.6 * raw.shape[1])):
            hdr = i
            break
    cols, seen = [], {}
    for j, c in enumerate(raw.iloc[hdr].tolist()):
        name = nfc(c).strip() if isinstance(c, str) and c.strip() else f"Cột {j + 1}"
        seen[name] = seen.get(name, 0) + 1
        cols.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    df = raw.iloc[hdr + 1:].copy()
    df.columns = cols
    return df.dropna(how="all")


def _sheet(name: str, df: pd.DataFrame) -> dict:
    rows = [{k: _js(v) for k, v in r.items()} for r in df.to_dict(orient="records")]
    return {"name": nfc(name), "columns": list(df.columns), "n_rows": len(rows), "rows": rows}


def _num(df: pd.DataFrame, col: str) -> pd.Series:
    return pd.to_numeric(df[col], errors="coerce") if col in df else pd.Series(np.nan, index=df.index)


def _read_docx(p: Path):
    """Đọc Word theo thứ tự thân văn bản: tiêu đề hồ sơ, đơn vị cung cấp, ngày số liệu, lưu ý, ghi chú, chú thích + nội dung từng bảng."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(str(p))
    meta = {"title": "", "provider": "", "as_of": "", "disclaimers": [], "notes": []}
    sheets, cap, in_notes = [], "", False
    for ch in doc.element.body.iterchildren():
        tag = ch.tag.rsplit("}", 1)[-1]
        if tag == "p":
            t = nfc(Paragraph(ch, doc).text).strip()
            if not t:
                continue
            ft = fold(t)
            if re.match(r"^ho so( so)? \d+", ft) and not meta["title"]:
                meta["title"], in_notes = t, False
            elif ft.startswith("don vi cung cap"):
                meta["provider"] = t.split(":", 1)[-1].strip()
            elif ft.startswith("so lieu tinh den"):
                meta["as_of"] = t.split(":", 1)[-1].strip().rstrip(".")
            elif ft.startswith("luu y"):
                meta["disclaimers"].append(re.sub(r"^Lưu ý:\s*", "", t))
            elif ft == "ghi chu":
                in_notes = True
            elif in_notes:
                meta["notes"].append(re.sub(r"^[-•\u2022]\s*", "", t))
            elif ft.startswith("bang "):
                cap = t
        elif tag == "tbl":
            in_notes = False
            t = Table(ch, doc)
            raw = pd.DataFrame([[c.text.strip() or None for c in r.cells] for r in t.rows])
            if (df := _frame(raw)) is not None:
                short = re.match(r"(?i)(bảng\s*\w+)", cap)
                sh = _sheet(short.group(1) if short else f"Bảng {len(sheets) + 1}", df)
                sh["caption"] = cap
                sh["scope"] = (re.search(r"\((mỗi dòng[^)]*)\)", cap).group(1) if re.search(r"\((mỗi dòng[^)]*)\)", cap) else "")
                sheets.append(sh)
    return sheets, meta


@mcp.tool()
def list_sources() -> str:
    """Quét đệ quy TOÀN BỘ file (.xlsx/.xlsm/.csv/.docx/.txt) trong thư mục server local. Số cơ quan là động."""
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith(("~$", ".")):
            out.append({"file": p.relative_to(root).as_posix(), "agency": _agency(p, root), "size": p.stat().st_size})
    return json.dumps({"root": str(root), "count": len(out), "files": out}, ensure_ascii=False)


@mcp.tool()
def read_source(file: str) -> str:
    """Đọc 1 file: mọi sheet Excel (Unicode NFC), bảng trong Word, CSV hoặc văn bản thô."""
    root = _root()
    p = (root / file).resolve()
    if root not in p.parents or not p.is_file():
        raise ValueError(f"File không hợp lệ: {file}")
    ext, sheets, text, meta = p.suffix.lower(), [], "", {}
    if ext in (".xlsx", ".xlsm"):
        for name, raw in pd.read_excel(p, sheet_name=None, header=None).items():
            if (df := _frame(raw)) is not None:
                sheets.append(_sheet(name, df))
    elif ext == ".csv":
        for enc in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
            try:
                raw = pd.read_csv(p, header=None, dtype=object, encoding=enc, sep=None, engine="python")
                break
            except (UnicodeError, pd.errors.ParserError):
                continue
        if (df := _frame(raw)) is not None:
            sheets.append(_sheet(p.stem, df))
    elif ext == ".docx":
        sheets, meta = _read_docx(p)
        if not sheets:
            from docx import Document
            text = "\n".join(par.text for par in Document(str(p)).paragraphs)
    else:
        text = p.read_text(encoding="utf-8-sig", errors="replace")
    return json.dumps({"file": file, "agency": _agency(p, root), "meta": meta, "sheets": sheets, "text": nfc(text)[:20000]},
                      ensure_ascii=False)


@mcp.tool()
def calculate_excel_metrics(records_json: str, group_by: str = "source_agency", value_field: str = "value_bn_vnd") -> str:
    """Tính bằng pandas/numpy (không để LLM tính nhẩm): tổng, trung bình, tỷ lệ giải ngân, ngoại lai theo nhóm."""
    df = pd.DataFrame(json.loads(records_json))
    if df.empty or group_by not in df:
        return json.dumps({"groups": [], "total": 0, "n": 0})
    df["_v"], df["_c"], df["_d"] = _num(df, value_field), _num(df, "committed_bn_vnd"), _num(df, "disbursed_bn_vnd")
    thr, groups = load_settings()["thresholds"]["outlier_mz"], []
    for key, g in df.groupby(group_by, dropna=False):
        v = g["_v"].dropna()
        com, dis = g["_c"].sum(min_count=1), g["_d"].sum(min_count=1)
        outliers = []
        pos = g[g["_v"] > 0]
        if len(pos) >= 6:
            lg = np.log10(pos["_v"])
            med, mad = lg.median(), (lg - lg.median()).abs().median()
            if mad > 0:
                mz = 0.6745 * (lg - med) / mad
                outliers = pos.loc[mz > thr, "record_id"].tolist() if "record_id" in pos else []
        groups.append({"group": _js(key) if key == key else "", "n": int(len(g)), "sum": round(float(v.sum()), 4),
                       "mean": round(float(v.mean()), 4) if len(v) else 0.0, "max": float(v.max()) if len(v) else 0.0,
                       "committed": None if pd.isna(com) else round(float(com), 4),
                       "disbursed": None if pd.isna(dis) else round(float(dis), 4),
                       "disbursement_rate": round(float(dis / com), 4) if pd.notna(com) and pd.notna(dis) and com > 0 else None,
                       "outlier_ids": outliers})
    return json.dumps({"group_by": group_by, "n": int(len(df)), "total": round(float(df["_v"].sum()), 4),
                       "groups": groups}, ensure_ascii=False)


@mcp.tool()
def reconcile_excel_totals(records_json: str, totals_json: str, tolerance: float = 0.03) -> str:
    """Đối chiếu dòng 'Tổng cộng' khai báo trong từng sheet với tổng các dòng chi tiết (độ chính xác tuyệt đối)."""
    df = pd.DataFrame(json.loads(records_json))
    out = []
    for t in json.loads(totals_json):
        col = FIELD_MAP.get(t.get("field", "amount"), "amount_bn_vnd")
        sub = df[(df.get("source_file") == t["source_file"]) & (df.get("source_sheet") == t["source_sheet"])] if not df.empty else df
        computed = float(_num(sub, col).sum()) if len(sub) else 0.0
        declared = t.get("value_bn_vnd")
        if declared is None:
            continue
        diff = computed - declared
        pct = abs(diff) / abs(declared) if declared else (0.0 if computed == 0 else 1.0)
        out.append({"source_agency": t.get("source_agency"), "source_file": t["source_file"], "source_sheet": t["source_sheet"],
                    "field": t.get("field"), "declared_bn": round(declared, 4), "computed_bn": round(computed, 4),
                    "diff_bn": round(diff, 4), "diff_pct": round(pct, 4), "n_rows": int(len(sub)),
                    "status": "OK" if pct <= tolerance else "MISMATCH"})
    return json.dumps({"tolerance": tolerance, "results": out}, ensure_ascii=False)


def _stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {"n": len(vals), "mean": round(statistics.mean(vals), 2), "median": round(statistics.median(vals), 2), "min": min(vals), "max": max(vals)}


def _days(a: str, b: str):
    import datetime as dt
    try:
        return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days if a and b else None
    except ValueError:
        return None


@mcp.tool()
def calculate_project_indicators(rows_json: str, sla_json: str = "{}") -> str:
    """Tính chính xác (không để LLM tính nhẩm) các chỉ tiêu cấp dự án và tổng hợp: số dự án theo kênh vốn, vốn cam kết/giải ngân,
    thời gian cấp phép, thời gian phê duyệt hồ sơ vốn, tiến độ, việc làm tăng thêm, số lần vi phạm và tỷ lệ đơn vị vi phạm."""
    rows, sla = json.loads(rows_json), json.loads(sla_json or "{}")
    by_p: dict[str, list[dict]] = {}
    for r in rows:
        by_p.setdefault(r["project_key"], []).append(r)

    def top(rs, f):
        vals = [x[f] for x in rs if x.get(f)]
        return max(set(vals), key=vals.count) if vals else ""

    projects = []
    for pk, rs in sorted(by_p.items()):
        fund = [x for x in rs if x["kind"] == "funding"]
        permit = sorted([x for x in rs if x["kind"] == "permit"], key=lambda x: x.get("progress_date") or "")
        vio = sorted([x for x in rs if x["kind"] == "violation"], key=lambda x: x.get("detected_date") or "")
        com = sum(x.get("committed_bn_vnd") or 0 for x in fund)
        dis = sum(x.get("disbursed_bn_vnd") or 0 for x in fund)
        fd_by = {}
        for x in fund:
            if x.get("first_disb_date"):
                a = x["source_agency"]
                fd_by[a] = min(fd_by.get(a, "9999"), x["first_disb_date"])
        pm = permit[-1] if permit else {}
        funding = [{"source": x["source_agency"], "funder": x.get("funder_name", ""), "tranche": x.get("tranche", ""), "status": x.get("status", ""),
                    "filing_date": x.get("filing_date", ""), "approval_date": x.get("approval_date", ""),
                    "approval_days": _days(x.get("filing_date", ""), x.get("approval_date", "")),
                    "committed_bn": x.get("committed_bn_vnd"), "first_disb_date": x.get("first_disb_date", ""), "disbursed_bn": x.get("disbursed_bn_vnd")} for x in fund]
        com_by = {}
        for x in fund:
            com_by[x["source_agency"]] = round(com_by.get(x["source_agency"], 0) + (x.get("committed_bn_vnd") or 0), 6)
        jb, jn = pm.get("jobs_before"), pm.get("jobs_now")
        prog = pm.get("progress_pct")
        rate = round(dis / com, 4) if com else None
        projects.append({
            "project_key": pk, "project_id": top(rs, "project_id"), "project_name": top(rs, "project_name"), "investor_name": top(rs, "investor_name"),
            "tax_id": top(rs, "tax_id"), "sources": sorted({x["source_agency"] for x in rs}), "funding_sources": sorted({x["source_agency"] for x in fund}),
            "funding": funding, "committed_by_source_bn": com_by, "committed_bn": round(com, 6), "disbursed_bn": round(dis, 6), "disb_rate": rate,
            "first_disb_date": min(fd_by.values()) if fd_by else "", "first_disb_by_source": fd_by,
            "approval_days": [f["approval_days"] for f in funding if f["approval_days"] is not None],
            "permit_filing_date": pm.get("permit_filing_date", ""), "permit_date": pm.get("permit_date", ""),
            "permit_days": _days(pm.get("permit_filing_date", ""), pm.get("permit_date", "")),
            "progress_pct": prog, "progress_date": pm.get("progress_date", ""), "jobs_before": jb, "jobs_now": jn,
            "jobs_added": (jn - jb) if jb is not None and jn is not None else None,
            "gap_disb_vs_progress": round(rate - prog / 100, 4) if rate is not None and prog is not None else None,
            "has_permit_row": bool(permit), "violations_count": len(vio),
            "unresolved_violations": sum("chua khac phuc" in fold(v.get("remedy_status", "")) for v in vio),
            "violations": [{"record_id": v["record_id"], "date": v.get("detected_date", ""), "content": v.get("violation_content", ""),
                            "penalty": v.get("penalty", ""), "remedy": v.get("remedy_status", "")} for v in vio]})
    permit_days = [p["permit_days"] for p in projects if p["permit_days"] is not None]
    appr = [d for p in projects for d in p["approval_days"]]
    denom = [p for p in projects if p["has_permit_row"]] or projects
    inv = lambda ps: {p["tax_id"] or fold(p["investor_name"]) for p in ps}
    vp = [p for p in denom if p["violations_count"]]
    srcs = sorted({s for p in projects for s in p["funding_sources"]})
    overlap: dict[str, list[str]] = {}
    for p in projects:
        if p["funding_sources"]:
            k = " + ".join(p["funding_sources"]) if len(p["funding_sources"]) > 1 else "Chỉ " + p["funding_sources"][0]
            overlap.setdefault(k, []).append(p["project_id"] or p["project_key"])
    com_t, dis_t = sum(p["committed_bn"] for p in projects), sum(p["disbursed_bn"] for p in projects)
    pr = [p["progress_pct"] for p in projects if p["progress_pct"] is not None]

    def lim(vals, key, limit):
        return None if limit is None or not vals else {"limit_days": limit, "within": sum(v <= limit for v in vals), "n": len(vals)}

    summary = {
        "n_projects": len(projects), "n_investors": len(inv(projects)), "funding_sources": srcs, "overlap": overlap,
        "n_by_source": {s: sum(s in p["funding_sources"] for p in projects) for s in srcs},
        "committed_bn": round(com_t, 4), "disbursed_bn": round(dis_t, 4), "disb_rate": round(dis_t / com_t, 4) if com_t else None,
        "permit_days": _stats(permit_days), "approval_days": _stats(appr),
        "permit_sla": lim(permit_days, "permit", sla.get("permit")), "approval_sla": lim(appr, "funding_approval", sla.get("funding_approval")),
        "progress": _stats(pr), "jobs_before_total": sum(p["jobs_before"] or 0 for p in projects), "jobs_now_total": sum(p["jobs_now"] or 0 for p in projects),
        "jobs_added_total": sum(p["jobs_added"] or 0 for p in projects),
        "violations_total": sum(p["violations_count"] for p in projects), "violations_unresolved": sum(p["unresolved_violations"] for p in projects),
        "denominator_projects": len(denom), "projects_with_violation": len(vp), "violation_rate_projects": round(len(vp) / len(denom), 4) if denom else None,
        "denominator_investors": len(inv(denom)), "investors_with_violation": len(inv(vp)),
        "violation_rate_investors": round(len(inv(vp)) / len(inv(denom)), 4) if denom else None}
    return json.dumps({"projects": projects, "summary": summary}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
