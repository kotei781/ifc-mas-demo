"""Sinh dữ liệu mẫu động N file Excel tiếng Việt (mỗi cơ quan một thư mục/file), có cài cắm:
trùng lặp chéo cơ quan, giao dịch chia nhỏ né ngưỡng, luân chuyển vòng tròn, tổng lệch, giải ngân vượt cam kết, ngoại lai.
Toàn bộ số liệu/tên doanh nghiệp là GIẢ LẬP phục vụ kiểm thử.   Dùng:  python generate_mock_excel.py --n 8 [--seed 7]"""
from __future__ import annotations

import argparse
import datetime as dt
import random
from pathlib import Path

from openpyxl import Workbook

OUT = Path(__file__).parent / "data" / "local_server_storage"
FX = 25500

COMPANIES = [
    ("Công ty Cổ phần Đầu tư Hạ tầng Sông Hàn", ["Công ty CP Đầu tư Hạ tầng Sông Hàn", "CTCP Đầu tư Hạ tầng Sông Hàn"]),
    ("Công ty TNHH Phát triển Công nghệ Bình Minh", ["Công ty TNHH PT Công nghệ Bình Minh", "Cty TNHH Phát triển Công nghệ Bình Minh"]),
    ("Công ty TNHH Phát triển Công nghệ Bình An", ["Cty TNHH Phát triển Công nghệ Bình An"]),
    ("Công ty Cổ phần Logistics Cảng Xanh", ["CTCP Logistics Cảng Xanh"]),
    ("Công ty Cổ phần Fintech Việt Pay", ["CTCP Fintech Việt Pay", "Cty CP Fintech Viet Pay"]),
    ("Công ty TNHH Năng lượng Gió Biển Đông", ["Cty TNHH Năng lượng Gió Biển Đông"]),
    ("Công ty Cổ phần Bất động sản Hải Châu", ["CTCP Bất động sản Hải Châu"]),
    ("Công ty Cổ phần Dược phẩm Tân Phát", ["CTCP Dược phẩm Tân Phát"]),
    ("Công ty TNHH Dữ liệu Thông minh DataViet", ["Cty TNHH Dữ liệu Thông minh DataViet"]),
    ("Công ty Cổ phần Du lịch Sinh thái Bà Nà", ["CTCP Du lịch Sinh thái Bà Nà"]),
    ("Công ty Cổ phần Thép Hòa Phú", ["CTCP Thép Hòa Phú"]),
    ("Công ty TNHH Đầu tư Quốc tế Hoàng Gia", ["Hoang Gia International Investment Co., Ltd"]),
]
A_, B_, C_ = ("Công ty Cổ phần Phát triển Nhà Biển Xanh", "Công ty TNHH Bến Thành Capital", "Công ty Cổ phần Năng lượng Mặt Trời Mới")
STRUCT = "Công ty TNHH Thương mại Hải Long"
BIG = "Tập đoàn Đại Dương Holdings"
VAR = {c: v for c, v in COMPANIES}

AGENCIES = [  # (tên, địa điểm, [(loại sheet, style)])
    ("Sở Tài chính TP.HCM", "TP.HCM", [("fdi", 0), ("loan", 0), ("disb", 0), ("growth", 0), ("project", 0)]),
    ("Sở Tài chính Đà Nẵng", "Đà Nẵng", [("fdi", 0), ("loan", 0), ("disb", 0), ("growth", 0), ("project", 0)]),
    ("Ngân hàng Vietcombank - Chi nhánh TP.HCM", "TP.HCM", [("loan", 0), ("disb", 2)]),
    ("Ngân hàng BIDV - Chi nhánh Đà Nẵng", "Đà Nẵng", [("loan", 1), ("disb", 2)]),
    ("Quỹ Đầu tư Mặt Trời Mới", "TP.HCM", [("fdi", 2)]),
    ("Công ty Chứng khoán Sao Việt", "TP.HCM", [("fdi", 1), ("disb", 2)]),
    ("Ban Quản lý Khu Công nghệ cao", "TP.HCM", [("project", 0), ("fdi", 1)]),
    ("Cục Thống kê", "Đà Nẵng", [("growth", 0)]),
]
SHEET = {"fdi": "Thu hút đầu tư", "loan": "Vay vốn", "disb": "Giải ngân", "growth": "Tăng trưởng", "project": "Dự án - Việc làm"}
COLS = {
    ("fdi", 0): ["STT", "Tên nhà đầu tư", "Doanh nghiệp nhận vốn", "Vốn đăng ký (tỷ VNĐ)", "Ngày cấp phép", "Địa bàn", "Nội dung"],
    ("fdi", 1): ["Tên đơn vị", "Đối tác", "Tổng vốn đầu tư (triệu USD)", "Thời gian", "Ghi chú"],
    ("fdi", 2): ["Nhà đầu tư", "Bên nhận", "Giá trị (triệu VNĐ)", "Ngày", "Lĩnh vực"],
    ("loan", 0): ["Tên khách hàng", "Ngân hàng cho vay", "Số tiền vay (triệu VNĐ)", "Ngày giải ngân", "Mục đích"],
    ("loan", 1): ["Khách hàng", "Ngân hàng cho vay", "Số tiền vay (tỷ đồng)", "Ngày", "Nội dung"],
    ("disb", 0): ["Tên đơn vị", "Vốn cam kết (tỷ VNĐ)", "Đã giải ngân (tỷ VNĐ)", "Ngày", "Dự án"],
    ("disb", 2): ["Tên đơn vị", "Đối tác", "Số tiền (triệu VNĐ)", "Ngày giao dịch", "Nội dung"],
    ("growth", 0): ["Chỉ tiêu", "Giá trị (tỷ VNĐ)", "Tăng trưởng (%)", "Kỳ báo cáo"],
    ("project", 0): ["Tên dự án", "Chủ đầu tư", "Vốn đầu tư (tỷ VNĐ)", "Số lao động tạo ra", "Ngày khởi công"],
}
BANK = {"TP.HCM": "Vietcombank", "Đà Nẵng": "BIDV"}
PURPOSE = ["Đầu tư hạ tầng số", "Mở rộng nhà xưởng", "Bổ sung vốn lưu động", "Đầu tư trung tâm dữ liệu", "Dự án năng lượng tái tạo", "Phát triển khu đô thị"]


def fmt_date(d: dt.datetime, style: int, rnd: random.Random):
    return [d, d.strftime("%d/%m/%Y"), d.strftime("%d/%m/%Y"), f"Q{(d.month - 1) // 3 + 1}/{d.year}" if rnd.random() < 0.15 else d.strftime("%d/%m/%Y")][style % 4]


def conv(bn: float, col: str):
    if "triệu USD" in col:
        return round(bn * 1e9 / FX / 1e6, 2)
    if "triệu VNĐ" in col:
        return round(bn * 1000, 1)
    return round(bn, 3)


def build(n: int, seed: int) -> None:
    rnd = random.Random(seed)
    agencies = list(AGENCIES[:n]) + [(f"Cơ quan mẫu {i:02d}", rnd.choice(["TP.HCM", "Đà Nẵng"]), [(rnd.choice(["fdi", "loan", "disb"]), 0)])
                                     for i in range(len(AGENCIES) + 1, n + 1)]
    rows = {(a[0], k): [] for a in agencies for k, _ in a[2]}  # (agency, kind) -> list[dict]
    totals_off = ("Ngân hàng BIDV - Chi nhánh Đà Nẵng", "loan")
    cap = {k: [a for a in agencies if any(kk == k for kk, _ in a[2])] for k in SHEET}

    def name(ent: str) -> str:
        return rnd.choice([ent] + VAR.get(ent, []))

    def put(ag, kind, **kw):
        rows[(ag[0], kind)].append(kw)

    def date(m1=1, m2=9):
        return dt.datetime(2025, rnd.randint(m1, m2), rnd.randint(1, 28))

    # 1) Các thương vụ gốc + báo cáo chéo ~35%
    for k in range(40):
        kind = rnd.choice(["fdi", "fdi", "loan"])
        if not cap[kind]:
            continue
        ent, cp = rnd.sample([c for c, _ in COMPANIES], 2)
        amt, d = round(rnd.lognormvariate(3.8, 0.7), 2), date()
        prim = rnd.choice(cap[kind])
        agencies_for = [(prim, 1.0, 0)]
        others = [a for a in cap[kind] if a is not prim]
        if others and rnd.random() < 0.35:
            agencies_for.append((rnd.choice(others), rnd.choice([1.01, 0.985, 1.0, 1.02, 1.12 if k % 13 == 0 else 1.0]), rnd.randint(0, 4)))
        for ag, mult, dd in agencies_for:
            tgt = f"{BANK[ag[1]]}" if kind == "loan" and ag[0].startswith("Ngân hàng") else cp
            if kind == "loan" and not ag[0].startswith("Ngân hàng"):
                tgt = BANK[ent and ag[1]]
            put(ag, kind, ent=name(ent), cp=tgt, amt=amt * mult, d=d + dt.timedelta(days=dd), desc=rnd.choice(PURPOSE) + f" - {cp.split()[-2]} {cp.split()[-1]}", site=ag[1])
    # 2) Giải ngân (một dòng vượt cam kết)
    for ag in cap["disb"]:
        for k in range(8):
            ent = rnd.choice(COMPANIES)[0]
            com = round(rnd.uniform(20, 200), 2)
            put(ag, "disb", ent=name(ent), cp="", amt=com, com=com, dis=round(com * rnd.uniform(0.2, 0.95), 2), d=date(), desc=rnd.choice(PURPOSE), site=ag[1], style="commit")
    ag0 = cap["disb"][0] if cap["disb"] else None
    if ag0:
        put(ag0, "disb", ent=COMPANIES[3][0], cp="", amt=80, com=80, dis=101.5, d=dt.datetime(2025, 7, 9), desc="Giải ngân đợt cuối", site=ag0[1], style="commit")
    # 3) Chia nhỏ né ngưỡng 400 triệu (cùng chủ thể, 2 ngày)
    bank_disb = next((a for a in cap["disb"] if a[0].startswith("Ngân hàng")), None)
    if bank_disb:
        for i, v in enumerate([389, 392.5, 396, 398.2, 394.1]):
            put(bank_disb, "disb", ent=STRUCT, cp="Cá nhân Nguyễn Văn A", amt=v / 1000, d=dt.datetime(2025, 5, 12 + i // 3), desc="Chuyển khoản giải ngân", site=bank_disb[1], style="tx")
    # 4) Luân chuyển vòng tròn A→B→C→A
    fdis = cap["fdi"]
    if len(fdis) >= 2:
        put(fdis[0], "fdi", ent=A_, cp=B_, amt=120.0, d=dt.datetime(2025, 6, 3), desc="Góp vốn tăng vốn điều lệ", site=fdis[0][1])
        put(fdis[1 % len(fdis)] if len(fdis) < 5 else fdis[4], "fdi", ent=B_, cp=C_, amt=118.5, d=dt.datetime(2025, 6, 9), desc="Góp vốn mua cổ phần", site="TP.HCM")
        put(fdis[1], "fdi", ent=C_, cp=A_, amt=121.2, d=dt.datetime(2025, 6, 14), desc="Vốn góp liên doanh", site=fdis[1][1])
        put(fdis[1], "fdi", ent=BIG, cp=COMPANIES[0][0], amt=5200.0, d=dt.datetime(2025, 8, 20), desc="Đăng ký đầu tư tổ hợp tài chính", site=fdis[1][1])
    # 5) Tăng trưởng + dự án việc làm
    for ag in cap["growth"]:
        for q in range(1, 4):
            for ind in ["GRDP khu vực dịch vụ tài chính", "Giá trị gia tăng ngành ngân hàng"]:
                put(ag, "growth", ind=ind, amt=round(rnd.uniform(800, 3000), 1), g=round(rnd.uniform(4, 11), 2), p=f"Q{q}/2025")
    for ag in cap["project"]:
        for k in range(8):
            ent = rnd.choice(COMPANIES)[0]
            put(ag, "project", ent=name(ent), pj=f"Dự án {rnd.choice(['Trung tâm dữ liệu', 'Khu logistics', 'Nhà máy', 'Tòa nhà văn phòng'])} {k + 1}",
                amt=round(rnd.uniform(30, 400), 1), jobs=rnd.randint(80, 1500), d=date(), site=ag[1])

    # --- ghi Excel ---
    for ag in agencies:
        folder = OUT / ag[0]
        folder.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        wb.remove(wb.active)
        for kind, style in ag[2]:
            data = rows[(ag[0], kind)]
            if not data:
                continue
            st = 2 if any(r.get("style") == "tx" for r in data) and kind == "disb" else style
            cols = COLS.get((kind, st), COLS[(kind, 0)])
            ws = wb.create_sheet(SHEET[kind])
            ws.append([f"BÁO CÁO {SHEET[kind].upper()} - {ag[0]}"])
            ws.append([])
            ws.append(cols)
            acol = next((c for c in cols if any(w in c for w in ("Vốn đăng ký", "Tổng vốn", "Giá trị", "Số tiền", "Vốn đầu tư"))), None)
            tot = 0.0
            for i, r in enumerate(data, 1):
                d = r.get("d")
                if kind == "fdi":
                    vals = {"STT": i, "Tên nhà đầu tư": r["ent"], "Doanh nghiệp nhận vốn": r["cp"], "Tên đơn vị": r["ent"], "Đối tác": r["cp"], "Nhà đầu tư": r["ent"], "Bên nhận": r["cp"]}
                elif kind == "loan":
                    vals = {"Tên khách hàng": r["ent"], "Khách hàng": r["ent"], "Ngân hàng cho vay": r["cp"]}
                elif kind == "disb":
                    vals = {"Tên đơn vị": r["ent"], "Đối tác": r["cp"]}
                elif kind == "growth":
                    vals = {"Chỉ tiêu": r["ind"], "Tăng trưởng (%)": r["g"], "Kỳ báo cáo": r["p"], "Giá trị (tỷ VNĐ)": r["amt"]}
                else:
                    vals = {"Tên dự án": r["pj"], "Chủ đầu tư": r["ent"], "Vốn đầu tư (tỷ VNĐ)": r["amt"], "Số lao động tạo ra": r["jobs"], "Ngày khởi công": d}
                if kind in ("fdi", "loan", "disb"):
                    for c in cols:
                        if c in ("Vốn cam kết (tỷ VNĐ)",):
                            vals[c] = r["com"]
                        elif c == "Đã giải ngân (tỷ VNĐ)":
                            vals[c] = r["dis"]
                        elif c == acol:
                            vals[c] = conv(r["amt"], c)
                        elif c in ("Ngày cấp phép", "Ngày giải ngân", "Ngày", "Thời gian", "Ngày giao dịch"):
                            vals[c] = fmt_date(d, ["Ngày cấp phép", "Ngày giải ngân", "Ngày", "Thời gian", "Ngày giao dịch"].index(c) % 3, rnd)
                        elif c == "Địa bàn":
                            vals[c] = r["site"]
                        elif c in ("Nội dung", "Ghi chú", "Dự án", "Mục đích", "Lĩnh vực"):
                            vals[c] = r["desc"]
                ws.append([vals.get(c) for c in cols])
                if acol and acol in vals and isinstance(vals[acol], (int, float)):
                    tot += vals[acol]
            if acol:
                if (ag[0], kind) == totals_off:
                    tot *= 1.08  # cài cắm: tổng khai báo lệch 8%
                row = [None] * len(cols)
                row[1 if cols[0] == "STT" else 0] = "Tổng cộng"
                row[cols.index(acol)] = round(tot, 2)
                ws.append(row)
        wb.save(folder / f"Bao_cao_{ag[0].replace(' ', '_').replace('/', '-')}.xlsx")
    print(f"Đã sinh {len(agencies)} cơ quan vào {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    build(a.n, a.seed)
