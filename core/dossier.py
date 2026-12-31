"""Chế độ HỒ SƠ DỰ ÁN: mô hình dòng hồ sơ + ánh xạ cột + chuẩn hóa + kiểm định + đối chiếu chéo.
Hoàn toàn tổng quát: 'dự án xanh' chỉ là ví dụ, mọi loại dự án có hồ sơ cùng cấu trúc (cấp vốn / cấp phép-tiến độ-việc làm / vi phạm) đều dùng được."""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any, Optional

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from core.schema import Flag
from core.utils import entity_key, fold, load_settings, parse_date, short_hash, unit_to_bn

DATE_FIELDS = ("filing_date", "approval_date", "first_disb_date", "permit_filing_date", "permit_date", "progress_date", "detected_date")
AMOUNT_FIELDS = ("committed", "disbursed")
NUM_FIELDS = ("progress_pct", "jobs_before", "jobs_now")
TEXT_FIELDS = ("project_id", "project_name", "investor_name", "tax_id", "funder_name", "tranche", "status",
               "violation_content", "penalty", "remedy_status")
KIND_LABEL = {"funding": "Cấp vốn", "permit": "Cấp phép – tiến độ – việc làm", "violation": "Vi phạm"}


class DossierRow(BaseModel):
    record_id: str
    kind: str  # funding | permit | violation
    form_id: str
    source_agency: str
    source_title: str = ""
    source_file: str = ""
    row_index: int = 0
    project_id: str = ""
    project_name: str = ""
    investor_name: str = ""
    tax_id: str = ""
    funder_name: str = ""
    tranche: str = ""
    status: str = ""
    filing_date: str = ""
    approval_date: str = ""
    first_disb_date: str = ""
    permit_filing_date: str = ""
    permit_date: str = ""
    progress_date: str = ""
    detected_date: str = ""
    violation_content: str = ""
    penalty: str = ""
    remedy_status: str = ""
    committed: Optional[float] = None
    disbursed: Optional[float] = None
    committed_bn_vnd: Optional[float] = None
    disbursed_bn_vnd: Optional[float] = None
    value_bn_vnd: Optional[float] = None
    progress_pct: Optional[float] = None
    jobs_before: Optional[float] = None
    jobs_now: Optional[float] = None
    units: dict[str, str] = Field(default_factory=dict)
    channel: str = ""            # credit | capital_market | other (A05)
    pillar: str = ""
    canonical_entity_id: str = ""
    project_key: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)
    flags: list[Flag] = Field(default_factory=list)

    def add_flag(self, code: str, message: str, agent: str, severity: str = "WARN") -> None:
        if not any(f.code == code and f.agent == agent for f in self.flags):
            self.flags.append(Flag(code=code, severity=severity, message=message, agent=agent))

    def signature(self) -> tuple:
        skip = {"record_id", "row_index", "flags", "raw", "project_key", "canonical_entity_id", "channel", "pillar"}
        return tuple((k, str(v)) for k, v in sorted(self.model_dump().items()) if k not in skip and not isinstance(v, (dict, list)))


# ---------- ánh xạ cột & nhận diện loại bảng ----------
def _base(header: str) -> str:
    return fold(re.sub(r"\([^)]*\)", " ", header))


def map_columns(columns: list[str], thr: float = 0.85) -> dict[str, tuple[str, float]]:
    syn = load_settings()["dossier_columns"]
    cand = []
    for c in columns:
        b = _base(c)
        best = ("", 0.0)
        for field, words in syn.items():
            for w in words:
                s = 1.0 if b == w else (fuzz.ratio(b, w) / 100)
                if s > best[1]:
                    best = (field, s)
        cand.append((c, *best))
    used, out = set(), {}
    for c, f, s in sorted(cand, key=lambda x: -x[2]):
        if f and s >= thr and f not in used:
            used.add(f)
            out[c] = (f, s)
    return out


def detect_kind(fields: set[str]) -> Optional[str]:
    if not fields & {"project_id", "project_name", "tax_id"}:
        return None
    if "violation_content" in fields or ({"detected_date"} <= fields and fields & {"penalty", "remedy_status"}):
        return "violation"
    if fields & {"permit_date", "progress_pct", "jobs_now", "jobs_before"}:
        return "permit"
    if fields & {"committed", "disbursed"}:
        return "funding"
    return None


def norm_tax(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(10) if len(s) == 9 else s


def project_key(r: DossierRow) -> str:
    return r.project_id.strip().upper() or (f"MST:{r.tax_id}" if r.tax_id else "NAME:" + entity_key(r.project_name))


# ---------- A02: chuẩn hóa ----------
def normalize(rows: list[DossierRow]) -> dict:
    stats: dict[str, int] = defaultdict(int)
    for r in rows:
        for f in DATE_FIELDS:
            raw = getattr(r, f)
            if not raw:
                continue
            iso, note = parse_date(raw)
            setattr(r, f, iso)
            if note == "invalid":
                r.add_flag("DATE_INVALID", f"Ngày '{raw}' ({f}) không hợp lệ", "A02")
                stats["date_invalid"] += 1
            elif note != "ok":
                r.add_flag("DATE_FORMAT", f"Ngày '{raw}' ({f}) chuẩn hóa → {iso}", "A02", "INFO")
                stats["date_reformatted"] += 1
        for f in AMOUNT_FIELDS:
            v = getattr(r, f)
            if v is None:
                continue
            k = unit_to_bn(r.units.get(f, ""))
            if k is None:
                k = 1.0
                r.add_flag("UNIT_ASSUMED", f"Không rõ đơn vị của {f}: giả định tỷ VNĐ", "A02")
                stats["unit_assumed"] += 1
            setattr(r, f + "_bn_vnd", round(v * k, 6))
        r.value_bn_vnd = r.committed_bn_vnd if r.committed_bn_vnd is not None else r.disbursed_bn_vnd
        r.project_key = project_key(r)
        stats["rows"] += 1
    return dict(stats)


# ---------- A03: kiểm định từng dòng ----------
def _d(s: str) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(s) if s else None
    except ValueError:
        return None


def validate(rows: list[DossierRow], tol: float) -> list[dict]:
    out: list[dict] = []

    def add(r, code, sev, msg):
        out.append({"code": code, "severity": sev, "message": msg, "record_id": r.record_id, "agency": r.source_agency, "project_id": r.project_id})
        r.add_flag(code, msg, "A03", sev)

    for r in rows:
        pid = r.project_id or r.project_name
        if not (r.project_id or r.tax_id or r.project_name):
            add(r, "MISSING_KEY", "HIGH", "Dòng không có mã dự án/MST/tên dự án")
        if r.kind == "funding":
            f, a, fd = _d(r.filing_date), _d(r.approval_date), _d(r.first_disb_date)
            if f and a and a < f:
                add(r, "DATE_ORDER", "HIGH", f"{pid}: ngày phê duyệt trước ngày nộp hồ sơ đầy đủ")
            if a and fd and fd < a:
                add(r, "DISB_BEFORE_APPROVAL", "HIGH", f"{pid}: giải ngân trước ngày phê duyệt")
            c, d = r.committed_bn_vnd, r.disbursed_bn_vnd
            if (c is not None and c < 0) or (d is not None and d < 0):
                add(r, "NEGATIVE_AMOUNT", "HIGH", f"{pid}: số vốn âm")
            if c and d is not None and d > c * (1 + tol):
                add(r, "DISB_GT_COMMIT", "HIGH", f"{pid}: giải ngân {d:,.2f} vượt cam kết {c:,.2f} tỷ VNĐ")
            if d and not r.first_disb_date:
                add(r, "MISSING_DISB_DATE", "WARN", f"{pid}: có số đã giải ngân nhưng thiếu ngày giải ngân")
            st = fold(r.status)
            if c and d is not None:
                ratio = d / c
                if any(k in st for k in ("xong", "hoan tat", "hoan thanh")) and ratio < 1 - tol:
                    add(r, "STATUS_MISMATCH", "WARN", f"{pid}: trạng thái '{r.status}' nhưng mới giải ngân {ratio:.0%} cam kết")
                if "dang giai ngan" in st and ratio >= 1 - 1e-6:
                    add(r, "STATUS_MISMATCH", "WARN", f"{pid}: đã giải ngân 100% cam kết nhưng trạng thái ghi '{r.status}' – cần xác nhận")
        elif r.kind == "permit":
            pf, pd_, pg = _d(r.permit_filing_date), _d(r.permit_date), _d(r.progress_date)
            if pf and pd_ and pd_ < pf:
                add(r, "DATE_ORDER", "HIGH", f"{pid}: ngày cấp phép trước ngày nộp hồ sơ đầy đủ")
            if r.progress_pct is not None and not 0 <= r.progress_pct <= 100:
                add(r, "PROGRESS_RANGE", "HIGH", f"{pid}: tiến độ {r.progress_pct}% ngoài khoảng 0–100")
            if r.jobs_before is not None and r.jobs_now is not None and r.jobs_now < r.jobs_before:
                add(r, "JOBS_DECLINE", "WARN", f"{pid}: số lao động giảm ({r.jobs_before:g} → {r.jobs_now:g})")
            if pd_ and pg and pg < pd_ and (r.progress_pct or 0) > 0:
                add(r, "PROGRESS_BEFORE_PERMIT", "WARN", f"{pid}: có tiến độ trước ngày cấp phép")
        elif r.kind == "violation" and not r.detected_date:
            add(r, "MISSING_DATE", "WARN", f"{pid}: lần vi phạm không có ngày phát hiện")
    return out


# ---------- A04: đối chiếu chéo giữa các hồ sơ ----------
def cross_check(rows: list[DossierRow]) -> dict:
    by_p: dict[str, list[DossierRow]] = defaultdict(list)
    for r in rows:
        by_p[r.project_key].append(r)
    sources = sorted({r.source_agency for r in rows})
    issues: list[dict] = []
    coverage: dict[str, dict[str, int]] = {}

    def add(rs, code, sev, msg):
        issues.append({"code": code, "severity": sev, "message": msg, "record_ids": [x.record_id for x in rs], "project_id": rs[0].project_id})
        for x in rs:
            x.add_flag(code, msg, "A04", sev)

    has_permit = any(r.kind == "permit" for r in rows)
    for pk, rs in sorted(by_p.items()):
        coverage[pk] = {s: sum(r.source_agency == s for r in rs) for s in sources}
        pid = rs[0].project_id or pk
        taxes = {r.tax_id for r in rs if r.tax_id}
        if len(taxes) > 1:
            add(rs, "IDENTITY_TAX_MISMATCH", "HIGH", f"{pid}: mã số thuế không thống nhất giữa các hồ sơ ({', '.join(sorted(taxes))})")
        for fld, label in (("investor_name", "tên đơn vị đầu tư"), ("project_name", "tên dự án")):
            names = {entity_key(getattr(r, fld)): getattr(r, fld) for r in rs if getattr(r, fld)}
            ks = list(names)
            if len(ks) > 1 and min(fuzz.token_sort_ratio(a, b) for i, a in enumerate(ks) for b in ks[i + 1:]) < 85:
                add(rs, f"{fld.upper()}_MISMATCH", "WARN", f"{pid}: {label} khác nhau giữa các hồ sơ ({' / '.join(names.values())})")
        permit = next((r for r in rs if r.kind == "permit" and r.permit_date), None)
        if permit:
            pdate = _d(permit.permit_date)
            early = [r for r in rs if r.kind == "funding" and _d(r.first_disb_date) and pdate and _d(r.first_disb_date) < pdate]
            if early:
                add(early, "DISB_BEFORE_PERMIT", "HIGH", f"{pid}: giải ngân trước ngày cấp phép {permit.permit_date}")
            vio = [r for r in rs if r.kind == "violation" and _d(r.detected_date) and pdate and _d(r.detected_date) < pdate]
            if vio:
                add(vio, "VIOLATION_BEFORE_PERMIT", "WARN", f"{pid}: vi phạm được ghi nhận trước ngày cấp phép")
        elif has_permit and any(r.kind == "violation" for r in rs):
            add([r for r in rs if r.kind == "violation"], "VIOLATION_NO_PROJECT", "WARN", f"{pid}: có vi phạm nhưng không có trong hồ sơ cấp phép")
    return {"issues": issues, "coverage": coverage, "sources": sources}


def channel_of(r: DossierRow) -> str:
    """Phân loại kênh vốn từ cấu trúc hồ sơ (không phụ thuộc loại dự án)."""
    txt = fold(r.funder_name + " " + r.source_agency + " " + r.source_title)
    if r.tranche or any(k in txt for k in ("chung khoan", "trai phieu", "phat hanh")):
        return "capital_market"
    if any(k in txt for k in ("ngan hang", "tin dung", "vay von")):
        return "credit"
    return ""


def entity_id(r: DossierRow) -> str:
    return "ENT-" + short_hash(r.tax_id or entity_key(r.investor_name))[:6].upper() if (r.tax_id or r.investor_name) else ""
