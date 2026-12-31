"""Dựng nội dung báo cáo Word từ số liệu đã kiểm chứng.
- Chế độ HỒ SƠ DỰ ÁN: Báo cáo 1 (tín dụng & hiệu quả) + Báo cáo 2 (hiệu quả thời gian xử lý thủ tục của VIFC) + phụ lục theo form Hồ sơ 1/2/3.
- Chế độ GIAO DỊCH: báo cáo tổng hợp như trước.
Chỉ tiêu do MCP/pandas tính (calculate_project_indicators); phần chữ do AI (tùy chọn) chỉ được diễn đạt lại, mọi con số phải khớp số liệu gốc."""
from __future__ import annotations

import json
import re
import time
from collections import Counter

from core.dossier import AMOUNT_FIELDS, DATE_FIELDS, KIND_LABEL, NUM_FIELDS
from core.schema import PILLARS
from core.state import RunContext
from core.utils import fold, vn_date, vn_num

H1 = lambda t: {"t": "h1", "text": t}
H2 = lambda t: {"t": "h2", "text": t}
P = lambda t: {"t": "p", "text": t}
NOTE = lambda t: {"t": "note", "text": t}
CAP = lambda t: {"t": "caption", "text": t}
BUL = lambda items: {"t": "bullets", "items": items}


def TBL(header, rows, **kw):
    return {"t": "table", "header": header, "rows": rows or [["—"] * len(header)], **kw}


def n0(x):
    return vn_num(x, 0)


def n1(x):
    return vn_num(x, 1)


def pct(x, d=1):
    return "—" if x is None else vn_num(x * 100, d) + "%"


def pname(p):
    return p["project_id"] or p["project_key"]


def _stat_line(label, st, unit="ngày"):
    if not st or not st["n"]:
        return f"{label}: chưa có đủ dữ liệu."
    return f"{label}: trung bình {vn_num(st['mean'], 1)} {unit}, trung vị {vn_num(st['median'], 1)} {unit}, ngắn nhất {n0(st['min'])} {unit}, dài nhất {n0(st['max'])} {unit} (n = {st['n']})."


def _sla_line(sla, st, what):
    if sla:
        return f"Theo thời hạn chuẩn cấu hình ({sla['limit_days']} ngày), {sla['within']}/{sla['n']} {what} đạt thời hạn."
    return f"Chưa cấu hình thời hạn chuẩn cho {what} nên báo cáo chỉ mô tả phân bố, không kết luận đạt/không đạt."


# ======================= Nhận xét xác định =======================
def _dossier_notes(rc: RunContext) -> dict[str, list[str]]:
    S, PR = rc.indicators["summary"], rc.indicators["projects"]
    thr = rc.settings["thresholds"]["disb_progress_gap"]
    notes: dict[str, list[str]] = {}
    d = sorted((p for p in PR if p["first_disb_date"]), key=lambda p: p["first_disb_date"])
    ov = "; ".join(f"{k}: {len(v)} dự án ({', '.join(v)})" for k, v in S["overlap"].items())
    notes["p1_count"] = [f"Có {S['n_projects']} dự án của {S['n_investors']} đơn vị đầu tư nhận vốn từ các nguồn cấp vốn ({', '.join(S['funding_sources']) or 'chưa có'}). Phân bổ theo nguồn: {ov}."
                         + (f" Dự án bắt đầu giải ngân sớm nhất là {pname(d[0])} ({vn_date(d[0]['first_disb_date'])}), muộn nhất là {pname(d[-1])} ({vn_date(d[-1]['first_disb_date'])})." if d else "")]
    ap = sorted((p for p in PR if p["approval_days"]), key=lambda p: max(p["approval_days"]))
    notes["p1_approval"] = [_stat_line("Thời gian phê duyệt hồ sơ cấp vốn", S["approval_days"]) + (f" Dài nhất: {pname(ap[-1])} ({n0(max(ap[-1]['approval_days']))} ngày); ngắn nhất: {pname(ap[0])} ({n0(min(ap[0]['approval_days']))} ngày)." if ap else ""),
                            _sla_line(S["approval_sla"], S["approval_days"], "hồ sơ")]
    fr = sorted((p for p in PR if p["disb_rate"] is not None), key=lambda p: p["disb_rate"])
    big = max(PR, key=lambda p: p["committed_bn"]) if PR else None
    notes["p1_commit"] = [f"Tổng vốn cam kết {n1(S['committed_bn'])} tỷ VNĐ, đã giải ngân {n1(S['disbursed_bn'])} tỷ VNĐ, đạt {pct(S['disb_rate'])}."
                          + (f" Dự án cam kết lớn nhất: {pname(big)} ({n1(big['committed_bn'])} tỷ VNĐ). Tỷ lệ giải ngân cao nhất: {pname(fr[-1])} ({pct(fr[-1]['disb_rate'])}); thấp nhất: {pname(fr[0])} ({pct(fr[0]['disb_rate'])})." if fr and big else "")]
    ahead = [p for p in PR if p["gap_disb_vs_progress"] is not None and p["gap_disb_vs_progress"] >= thr]
    pr_ = sorted((p for p in PR if p["progress_pct"] is not None), key=lambda p: p["progress_pct"])
    notes["p1_progress"] = [(f"Tiến độ hoàn thành trung bình {n1(S['progress']['mean'])}%; chậm nhất: {pname(pr_[0])} ({n0(pr_[0]['progress_pct'])}%), nhanh nhất: {pname(pr_[-1])} ({n0(pr_[-1]['progress_pct'])}%)." if pr_ else "Chưa có dữ liệu tiến độ.")
                            + (f" {len(ahead)} dự án có tỷ lệ giải ngân vượt tiến độ từ {n0(thr * 100)} điểm % trở lên: " + "; ".join(f"{pname(p)} (+{n1(p['gap_disb_vs_progress'] * 100)} điểm %)" for p in ahead) + "." if ahead else "")]
    jb = sorted((p for p in PR if p["jobs_added"] is not None), key=lambda p: p["jobs_added"])
    per = S["disbursed_bn"] / S["jobs_added_total"] if S["jobs_added_total"] else None
    notes["p1_jobs"] = [f"Các dự án tạo thêm {n0(S['jobs_added_total'])} lao động (từ {n0(S['jobs_before_total'])} lên {n0(S['jobs_now_total'])})."
                        + (f" Nhiều nhất: {pname(jb[-1])} (+{n0(jb[-1]['jobs_added'])}); ít nhất: {pname(jb[0])} (+{n0(jb[0]['jobs_added'])})." if jb else "")
                        + (f" Vốn đã giải ngân bình quân khoảng {vn_num(per, 2)} tỷ VNĐ cho mỗi lao động tăng thêm (chỉ số tham khảo)." if per else "")]
    pm = sorted((p for p in PR if p["permit_days"] is not None), key=lambda p: p["permit_days"])
    notes["p2_permit"] = [_stat_line("Thời gian cấp phép dự án", S["permit_days"]) + (f" Dài nhất: {pname(pm[-1])} ({n0(pm[-1]['permit_days'])} ngày); ngắn nhất: {pname(pm[0])} ({n0(pm[0]['permit_days'])} ngày)." if pm else ""),
                          _sla_line(S["permit_sla"], S["permit_days"], "dự án")]
    notes["p2_approval"] = [notes["p1_approval"][0], notes["p1_approval"][1]]
    vio = [p for p in PR if p["violations_count"]]
    notes["p2_violation"] = [f"Ghi nhận {S['violations_total']} lần vi phạm tại {S['projects_with_violation']}/{S['denominator_projects']} dự án; tỷ lệ dự án vi phạm {pct(S['violation_rate_projects'])}, "
                             f"tỷ lệ đơn vị đầu tư vi phạm {pct(S['violation_rate_investors'])} ({S['investors_with_violation']}/{S['denominator_investors']}). Còn {S['violations_unresolved']} lần chưa khắc phục."
                             + (" Số lần vi phạm theo dự án: " + "; ".join(f"{pname(p)}: {p['violations_count']} lần" for p in vio) + "." if vio else "")]
    lv = Counter(a.level for a in rc.alerts)
    notes["overall"] = [f"Dữ liệu được hợp nhất theo mã số dự án từ {len(rc.cross_check.get('sources', []))} nguồn; {len(rc.validation)} cảnh báo chất lượng/đối chiếu và {len(rc.alerts)} cảnh báo rủi ro "
                        f"({', '.join(f'{k}: {v}' for k, v in lv.items()) or 'không có'})."]
    notes["recs"] = []
    for a in rc.alerts[:8]:
        if a.recommendation:
            notes["recs"].append(f"{a.alert_id} – {a.title}: {a.recommendation}")
    if not S["permit_sla"] and not S["approval_sla"]:
        notes["recs"].append("Đề nghị VIFC ban hành/cấu hình thời hạn chuẩn xử lý thủ tục (cấp phép, phê duyệt hồ sơ vốn) để có thể kết luận mức độ hiệu quả.")
    return notes


def _legacy_notes(rc: RunContext) -> dict[str, list[str]]:
    d = rc.dedupe_stats
    hi = sum(a.level in ("HIGH", "CRITICAL") for a in rc.alerts)
    return {"overview": [f"Hệ thống đã thu thập dữ liệu từ {len(d.get('by_agency', {}))} cơ quan với {d.get('before', 0)} bản ghi gốc; sau khi chuẩn hóa đơn vị và khử trùng lặp còn {d.get('after', 0)} bản ghi duy nhất (loại {d.get('removed', 0)} bản ghi trùng).",
                         f"Tổng giá trị trước/sau hợp nhất lần lượt là {vn_num(d.get('total_before_bn', 0), 2)} và {vn_num(d.get('total_after_bn', 0), 2)} tỷ VNĐ."],
            "conclusion": [f"Phát hiện {len(rc.alerts)} cảnh báo rủi ro, trong đó {hi} cảnh báo cấp cao cần chuyên viên thẩm định trước khi kết luận.",
                           "Đề nghị các cơ quan có số liệu lệch/không khớp tổng rà soát, giải trình và hiệu chỉnh trong kỳ báo cáo tới."]}


def commentary(rc: RunContext) -> dict[str, list[str]]:
    return _dossier_notes(rc) if rc.indicators else _legacy_notes(rc)


# ======================= Kiểm tra số liệu trong văn bản AI =======================
def _nums(text: str) -> set[float]:
    out = set()
    for tok in re.findall(r"\d+(?:[.,]\d+)*", text):
        if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", tok):
            tok = tok.replace(".", "").replace(",", ".")
        else:
            tok = tok.replace(",", ".")
        try:
            out.add(round(float(tok), 2))
        except ValueError:
            pass
    return out


def numbers_consistent(candidate: list[str], allowed_text: str) -> bool:
    allowed = _nums(allowed_text)
    allowed |= {round(a * 100, 2) for a in list(allowed) if 0 < a <= 1}
    for x in _nums(" ".join(candidate)):
        if x == int(x) and x <= 9:
            continue
        if not any(abs(x - a) <= max(0.051, 0.006 * abs(a)) for a in allowed):
            return False
    return True


# ======================= Dựng báo cáo =======================
def _sources_table(rc):
    cnt = Counter((r.form_id) for r in rc.dossier)
    rows = []
    for f in rc.forms:
        rows.append([f["source_title"] or f["file"], f["provider"], f["caption"].split("(")[0].strip(), KIND_LABEL.get(f["kind"], f["kind"]), vn_date(_iso(f["as_of"])) or f["as_of"], str(cnt[f["form_id"]])])
    return TBL(["Hồ sơ", "Đơn vị cung cấp", "Bảng", "Loại dữ liệu", "Số liệu đến ngày", "Số dòng"], rows, font=10)


def _iso(s: str) -> str:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" if m else ""


def _cellval(row, col, field):
    if field in DATE_FIELDS:
        return vn_date(getattr(row, field))
    if field in AMOUNT_FIELDS or field in NUM_FIELDS:
        v = getattr(row, field)
        return "" if v is None else vn_num(v, 0 if float(v).is_integer() else 2)
    if field:
        return str(getattr(row, field) or "")
    return str(row.raw.get(col) or "")


def _appendix_forms(rc) -> list[dict]:
    B = [{"t": "orient", "landscape": True}, H1("PHỤ LỤC. DỮ LIỆU CHUẨN HÓA THEO FORM CÁC HỒ SƠ NGUỒN"),
         NOTE("Mỗi hồ sơ được dựng lại đúng cấu trúc đơn vị cung cấp đã gửi (tiêu đề, đơn vị cung cấp, ngày số liệu, tên cột, thứ tự dòng); giá trị đã được chuẩn hóa: ngày dd/mm/yyyy, số tiền theo đơn vị gốc, các dòng trùng y hệt đã loại.")]
    seen_head = set()
    by_form = {}
    for r in rc.dossier:
        by_form.setdefault(r.form_id, []).append(r)
    last_file = None
    forms = rc.forms
    for i, f in enumerate(forms):
        if f["file"] not in seen_head:
            seen_head.add(f["file"])
            B.append({"t": "dossier_head", "title": f["source_title"], "provider": f["provider"], "as_of": f["as_of"], "disclaimers": f["disclaimers"], "newpage": len(seen_head) > 1})
        B.append(CAP(f["caption"]))
        rows = [[_cellval(r, c, f["colmap"].get(c)) for c in f["columns"]] for r in sorted(by_form.get(f["form_id"], []), key=lambda r: r.row_index)]
        B.append(TBL(f["columns"], rows, font=9 if len(f["columns"]) > 9 else 10))
        last = i + 1 == len(forms) or forms[i + 1]["file"] != f["file"]
        if last:
            kinds = [x for x in forms if x["file"] == f["file"]]
            projs = sorted({r.project_id for k in kinds for r in by_form.get(k["form_id"], [])})
            B.append(CAP("Ghi chú"))
            B.append(BUL(list(f["notes"] or []) + [f"Ghi chú của hệ thống: hồ sơ có {sum(len(by_form.get(k['form_id'], [])) for k in kinds)} dòng, thuộc {len(projs)} dự án ({', '.join(p for p in projs if p)})."]))
    return B


def _dossier_blocks(rc, notes) -> tuple[str, str, list[dict]]:
    prof = rc.settings["report_profile"]
    pt = (rc.params.get("project_type") or prof["project_type_label"]).strip()
    ind = rc.indicators
    S, PR = ind["summary"], ind["projects"]
    srcs = S["funding_sources"]
    as_ofs = sorted({f["as_of"] for f in rc.forms if f["as_of"]})
    kinds = lambda k: sorted({r.source_agency for r in rc.dossier if r.kind == k})
    auth = ", ".join(kinds("permit")) or "—"
    fund = ", ".join(srcs) or "—"
    credit_src = sorted({f["source"] for p in PR for f in p["funding"] if f["approval_days"] is not None})
    credit_txt = ", ".join(credit_src) or "—"
    sla = rc.settings["report_profile"]["sla_days"]
    B: list[dict] = []
    # ---- I. Thông tin chung
    B += [H1("I. THÔNG TIN CHUNG VÀ NGUỒN DỮ LIỆU"),
          P(f"Báo cáo đánh giá {pt} được lập trên cơ sở {len(rc.forms)} bảng dữ liệu của {len({f['file'] for f in rc.forms})} hồ sơ do {len({f['provider'] for f in rc.forms})} đơn vị cung cấp, "
            f"số liệu tính đến ngày {', '.join(as_ofs) or 'chưa rõ'}. Phạm vi: {S['n_projects']} dự án, {S['n_investors']} đơn vị đầu tư. Loại dự án ({pt}) chỉ là đối tượng đánh giá cụ thể; cấu trúc báo cáo áp dụng cho mọi loại dự án có hồ sơ tương tự."),
          _sources_table(rc)]
    disc = sorted({d for f in rc.forms for d in f["disclaimers"]})
    if disc:
        B += [CAP("Lưu ý của đơn vị cung cấp (nguyên văn)"), BUL(disc)]
    B += [CAP("Cách tính các chỉ tiêu"),
          BUL(["Số ngày lấy theo ngày lịch. Thời gian phê duyệt hồ sơ cấp vốn = Ngày phê duyệt − Ngày nộp hồ sơ đầy đủ; thời gian cấp phép = Ngày cấp phép − Ngày nộp hồ sơ xin cấp phép đầy đủ (mốc là ngày cơ quan nhận ĐỦ giấy tờ, không phải ngày nộp lần đầu).",
               "Tổng vốn cam kết/giải ngân của một dự án = tổng các hồ sơ cấp vốn và các đợt phát hành của dự án ở mọi nguồn; thời gian bắt đầu giải ngân của dự án = ngày sớm nhất giữa các nguồn.",
               "Việc làm tăng thêm = số lao động hiện tại − số lao động trước khi triển khai dự án. Tỷ lệ giải ngân = đã giải ngân / cam kết.",
               "Tỷ lệ đơn vị vi phạm = số đơn vị (dự án) có ít nhất một lần vi phạm / tổng số đơn vị (dự án) trong hồ sơ cấp phép; mỗi dòng vi phạm là một lần vi phạm, không gộp.",
               "Đơn vị tiền tệ trong phần phân tích: tỷ VNĐ (quy đổi từ đồng); phụ lục giữ nguyên đơn vị của hồ sơ nguồn."])]
    nts = [f"{f['source_title'].split(':')[0]} – " + n for f in rc.forms if f["notes"] for n in f["notes"]]
    if nts:
        B += [CAP("Ghi chú của các đơn vị cung cấp về phạm vi dữ liệu (nguyên văn)"), BUL(nts)]

    # ---- II. Báo cáo 1
    t1 = prof["report1_title"].format(project_type=pt)
    B.append(H1("II. BÁO CÁO 1: " + t1.upper()))
    B += [H2(f"1. Số lượng dự án (tên đơn vị đầu tư, thời gian bắt đầu giải ngân) — nguồn: {fund}")]
    B += [P(x) for x in notes["p1_count"]]
    rows = []
    for p in PR:
        fb = "\n".join(f"{s}: {vn_date(d)}" for s, d in p["first_disb_by_source"].items())
        rows.append([pname(p), p["project_name"], p["investor_name"], ", ".join(p["funding_sources"]) or "—", fb or "—", vn_date(p["first_disb_date"]) or "—"])
    B.append(TBL(["Mã số dự án", "Tên dự án", "Tên đơn vị đầu tư", "Nguồn vốn", "Bắt đầu giải ngân (theo nguồn)", "Bắt đầu sớm nhất"], rows))
    B += [H2(f"2. Thời gian phê duyệt hồ sơ cấp vốn dự án — nguồn: {credit_txt}")]
    rows = [[pname(p), p["investor_name"], f["funder"] or f["source"], vn_date(f["filing_date"]), vn_date(f["approval_date"]), n0(f["approval_days"])] for p in PR for f in p["funding"] if f["approval_days"] is not None]
    B.append(TBL(["Mã số dự án", "Tên đơn vị đầu tư", "Đơn vị cấp vốn", "Ngày nộp hồ sơ đầy đủ", "Ngày phê duyệt", "Số ngày"], rows))
    B += [P(x) for x in notes["p1_approval"]]
    B += [H2(f"3. Tổng số vốn cam kết giải ngân cho từng dự án — nguồn: {fund}")]
    rows = [[pname(p), p["project_name"]] + [n1(p["committed_by_source_bn"].get(s)) if s in p["committed_by_source_bn"] else "—" for s in srcs] + [n1(p["committed_bn"]), n1(p["disbursed_bn"]), pct(p["disb_rate"])] for p in PR]
    rows.append(["Tổng", ""] + [n1(sum(p["committed_by_source_bn"].get(s, 0) for p in PR)) for s in srcs] + [n1(S["committed_bn"]), n1(S["disbursed_bn"]), pct(S["disb_rate"])])
    B.append(CAP("Đơn vị: tỷ VNĐ"))
    B.append(TBL(["Mã số dự án", "Tên dự án"] + [f"Cam kết – {s}" for s in srcs] + ["Tổng cam kết", "Đã giải ngân", "Tỷ lệ giải ngân"], rows, bold_last=True))
    B += [P(x) for x in notes["p1_commit"]]
    B += [H2(f"4. Tiến độ triển khai dự án — nguồn: {auth}")]
    rows = [[pname(p), p["project_name"], n0(p["progress_pct"]) if p["progress_pct"] is not None else "—", vn_date(p["progress_date"]), pct(p["disb_rate"]),
             "—" if p["gap_disb_vs_progress"] is None else ("+" if p["gap_disb_vs_progress"] > 0 else "") + n1(p["gap_disb_vs_progress"] * 100)] for p in PR]
    B.append(TBL(["Mã số dự án", "Tên dự án", "Tiến độ hoàn thành (%)", "Ngày cập nhật", "Tỷ lệ giải ngân", "Giải ngân − tiến độ (điểm %)"], rows))
    B += [P(x) for x in notes["p1_progress"]]
    B += [H2(f"5. Tác động tới số lượng việc làm tăng thêm — nguồn: {auth}")]
    rows = [[pname(p), p["project_name"], n0(p["jobs_before"]), n0(p["jobs_now"]), n0(p["jobs_added"]),
             "—" if not p["jobs_added"] else vn_num(p["disbursed_bn"] / p["jobs_added"], 2)] for p in PR]
    rows.append(["Tổng", "", n0(S["jobs_before_total"]), n0(S["jobs_now_total"]), n0(S["jobs_added_total"]), vn_num(S["disbursed_bn"] / S["jobs_added_total"], 2) if S["jobs_added_total"] else "—"])
    B.append(TBL(["Mã số dự án", "Tên dự án", "Lao động trước triển khai", "Lao động hiện tại", "Tăng thêm", "Giải ngân / lao động tăng thêm (tỷ VNĐ)"], rows, bold_last=True))
    B += [P(x) for x in notes["p1_jobs"]]

    # ---- III. Báo cáo 2
    B.append(H1("III. BÁO CÁO 2: " + prof["report2_title"].upper()))
    st = lambda k: S[k]
    rows = [[lab, n0(x["n"]), vn_num(x["mean"], 1), vn_num(x["median"], 1), n0(x["min"]), n0(x["max"])] for lab, x in (("Thời gian cấp phép dự án", st("permit_days")), ("Thời gian phê duyệt hồ sơ cấp vốn", st("approval_days"))) if x["n"]]
    B += [CAP("Tổng hợp thời gian xử lý (số ngày)"), TBL(["Chỉ tiêu", "Số mẫu", "Trung bình", "Trung vị", "Ngắn nhất", "Dài nhất"], rows)]
    B += [H2(f"1. Thời gian cấp phép dự án — nguồn: {auth}")]
    rows = [[pname(p), p["investor_name"], vn_date(p["permit_filing_date"]), vn_date(p["permit_date"]), n0(p["permit_days"])] for p in PR if p["permit_days"] is not None]
    B.append(TBL(["Mã số dự án", "Tên đơn vị đầu tư", "Ngày nộp hồ sơ xin cấp phép đầy đủ", "Ngày cấp phép", "Số ngày"], rows))
    B += [P(x) for x in notes["p2_permit"]]
    B += [H2(f"2. Thời gian phê duyệt hồ sơ cấp vốn dự án — nguồn: {credit_txt}")]
    rows = [[pname(p), f["funder"] or f["source"], vn_date(f["filing_date"]), vn_date(f["approval_date"]), n0(f["approval_days"])] for p in PR for f in p["funding"] if f["approval_days"] is not None]
    B.append(TBL(["Mã số dự án", "Đơn vị cấp vốn", "Ngày nộp hồ sơ đầy đủ", "Ngày phê duyệt", "Số ngày"], rows))
    B += [P(x) for x in notes["p2_approval"]]
    B += [H2(f"3. Tỷ lệ vi phạm phát hiện được — nguồn: {auth}")]
    vrows = [[str(i), pname(p), p["investor_name"], vn_date(v["date"]), v["content"], v["penalty"], v["remedy"]] for i, (p, v) in enumerate(((p, v) for p in PR for v in p["violations"]), 1)]
    B += [CAP("Danh sách từng lần vi phạm (mỗi dòng một lần, không gộp)"), TBL(["STT", "Mã số dự án", "Tên đơn vị đầu tư", "Ngày phát hiện", "Nội dung vi phạm", "Mức xử lý", "Tình trạng khắc phục"], vrows, font=10)]
    prow = [[pname(p), p["investor_name"], str(p["violations_count"]), str(p["violations_count"] - p["unresolved_violations"]), str(p["unresolved_violations"])] for p in PR]
    prow.append(["Tổng", f"{S['projects_with_violation']}/{S['denominator_projects']} dự án vi phạm ({pct(S['violation_rate_projects'])})", str(S["violations_total"]), str(S["violations_total"] - S["violations_unresolved"]), str(S["violations_unresolved"])])
    B += [CAP("Số lần vi phạm của từng đơn vị dự án và tỷ lệ đơn vị vi phạm"), TBL(["Mã số dự án", "Tên đơn vị đầu tư", "Số lần vi phạm", "Đã khắc phục", "Chưa khắc phục"], prow, bold_last=True)]
    B += [P(x) for x in notes["p2_violation"]]

    # ---- IV. Kiểm định
    B.append(H1("IV. KIỂM ĐỊNH VÀ ĐỐI CHIẾU DỮ LIỆU GIỮA CÁC HỒ SƠ"))
    cc = rc.cross_check or {"coverage": {}, "sources": []}
    cov_rows = [[pk] + [("Có (" + str(n) + " dòng)") if n else "Không có" for n in cov.values()] for pk, cov in cc["coverage"].items()]
    B += [CAP("Độ phủ dự án theo từng đơn vị cung cấp (dự án vắng mặt ở một nguồn cần được xác nhận là bình thường hay thiếu số liệu)"), TBL(["Dự án"] + cc["sources"], cov_rows)]
    iss = sorted(rc.validation, key=lambda i: {"HIGH": 0, "WARN": 1}.get(i.get("severity"), 2))
    rows = [[i.get("severity", ""), i.get("code", ""), i.get("project_id") or i.get("agency", ""), i.get("message", "")] for i in iss if i.get("severity") != "INFO"][:30]
    B += [CAP(f"Cảnh báo kiểm định dữ liệu ({len(iss)} mục; hiển thị tối đa 30)"), TBL(["Mức", "Mã", "Dự án/Nguồn", "Nội dung"], rows, font=10)]

    # ---- V. Rủi ro
    B.append(H1("V. CẢNH BÁO RỦI RO VÀ LƯU Ý"))
    rows = [[a.alert_id, a.level, a.title, "; ".join(a.entities), ", ".join(r["rule_id"] for r in a.rules[:2])] for a in rc.alerts]
    B += [TBL(["Mã", "Mức", "Nội dung cảnh báo", "Đơn vị", "Thẻ luật tham chiếu"], rows, font=10)]
    B += [BUL([f"{a.alert_id} ({a.level}): {a.rationale}" for a in rc.alerts[:10]])] if rc.alerts else []
    # ---- VI. Kết luận
    B += [H1("VI. NHẬN ĐỊNH CHUNG VÀ KIẾN NGHỊ")] + [P(x) for x in notes["overall"]]
    if notes["recs"]:
        B += [CAP("Kiến nghị"), BUL(notes["recs"])]
    B += _appendix_forms(rc)
    return pt, "Loại dự án đánh giá: " + pt, B


def _legacy_blocks(rc, notes) -> list[dict]:
    d = rc.dedupe_stats
    pil: dict[str, list] = {}
    for r in rc.master:
        x = pil.setdefault(r.pillar, [0, 0.0])
        x[0] += 1
        x[1] += r.value_bn_vnd or 0
    flagged = {a: sum(a in r.sources and any(f.severity == "HIGH" for f in r.flags) for r in rc.master) for a in d.get("by_agency", {})}
    B = [H1("I. TỔNG QUAN")] + [P(x) for x in notes["overview"]]
    B += [H1("II. KẾT QUẢ THEO 5 TRỤ CỘT DỮ LIỆU KINH TẾ THỰC"), TBL(["Trụ cột", "Số bản ghi", "Tổng giá trị (tỷ VNĐ)"], [[PILLARS.get(k, "Chưa phân loại"), v[0], vn_num(v[1], 2)] for k, v in sorted(pil.items())])]
    B += [H1("III. KHỬ TRÙNG LẶP THEO TỪNG CƠ QUAN THAM GIA"),
          P(f"Khử trùng lặp lai 2 tầng (khóa chính xác/mờ, dung sai ±{rc.settings['thresholds']['tolerance']:.0%}, tương đồng ngữ nghĩa): {d.get('exact', 0)} cặp chính xác, {d.get('fuzzy', 0)} cặp mờ, {d.get('llm', 0)} cặp do AI xác nhận."),
          TBL(["Cơ quan", "Bản ghi gốc", "Trùng đã loại", "Bản ghi duy nhất", "Cờ HIGH"], [[a, v["raw"], v["dup_removed"], v["unique"], flagged.get(a, 0)] for a, v in sorted(d.get("by_agency", {}).items())])]
    recon = [[x["source_agency"], x["source_sheet"], vn_num(x["declared_bn"], 2), vn_num(x["computed_bn"], 2), pct(x["diff_pct"])] for x in rc.reconciliation if x["status"] != "OK"]
    B += [H1("IV. ĐỐI CHIẾU VÀ KIỂM ĐỊNH SỐ LIỆU")] + [P(f["message"]) for f in rc.cross_findings[:6]] + [P("Các sheet có tổng khai báo không khớp tổng chi tiết:"), TBL(["Cơ quan", "Sheet", "Tổng khai báo", "Tổng chi tiết", "Lệch"], recon)]
    B += [H1("V. CẢNH BÁO RỦI RO AML/CFT")] + [P(f"{a.alert_id} ({a.level}): {a.rationale}") for a in rc.alerts[:8]]
    B += [TBL(["Mã", "Mức", "Loại", "Đối tượng", "Giá trị (tỷ)", "Thẻ luật"], [[a.alert_id, a.level, a.type, "; ".join(a.entities)[:90], vn_num(a.total_bn_vnd, 2), ", ".join(r["rule_id"] for r in a.rules[:2])] for a in rc.alerts])]
    B += [H1("VI. NHẬN ĐỊNH VÀ KIẾN NGHỊ")] + [P(x) for x in notes["conclusion"]]
    return B


def assemble(rc: RunContext, notes: dict[str, list[str]]) -> dict:
    gen = time.strftime("%d/%m/%Y %H:%M")
    if rc.indicators:
        pt, sub, blocks = _dossier_blocks(rc, notes)
        title = f"Báo cáo đánh giá {pt}"
        if rc.master:  # chạy hỗn hợp: kèm phụ lục dữ liệu giao dịch
            blocks += [{"t": "orient", "landscape": False}, H1("PHỤ LỤC B. DỮ LIỆU GIAO DỊCH TỔNG HỢP (CHẾ ĐỘ GIAO DỊCH)")] + _legacy_blocks(rc, _legacy_notes(rc))
    else:
        title, sub, blocks = "Báo cáo tổng hợp dữ liệu kinh tế thực VIFC", "", _legacy_blocks(rc, notes)
    return {"title": title, "subtitle": sub, "run_id": rc.run_id, "generated_at": gen, "blocks": blocks}
