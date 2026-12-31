"""A04 - Cross-Verification [LIGHT]: đối chiếu chéo giữa các bên công bố và giữa hai địa điểm TP.HCM - Đà Nẵng."""
from __future__ import annotations

from collections import defaultdict

from core.dossier import cross_check
from core.state import BaseAgent, slim
from core.utils import entity_key


class A04CrossVerify(BaseAgent):
    id = "A04"

    async def run(self) -> None:
        tol, band = self.cfg["tolerance"], self.cfg["cross_band"]
        groups: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        for r in self.rc.records:
            if r.value_bn_vnd and r.entity_name and r.date:
                groups[(entity_key(r.entity_name), r.date[:7])][r.source_agency].append(r)
        matched = 0
        for (ent, month), per in groups.items():
            if len(per) < 2:
                continue
            agencies = list(per)
            for i in range(len(agencies)):
                for j in range(i + 1, len(agencies)):
                    A, B = per[agencies[i]], per[agencies[j]]
                    if len(A) != 1 or len(B) != 1:  # nhiều dòng/bên -> mơ hồ, để A06 xử lý
                        continue
                    a, b = A[0], B[0]
                    dev = abs(a.value_bn_vnd - b.value_bn_vnd) / max(a.value_bn_vnd, b.value_bn_vnd)
                    if dev > band:  # khác quá xa -> coi là khoản khác nhau
                        continue
                    if dev <= tol:
                        matched += 1
                        continue
                    msg = (f"{agencies[i]} báo {a.value_bn_vnd:,.2f} ≠ {agencies[j]} báo {b.value_bn_vnd:,.2f} tỷ VNĐ "
                           f"(lệch {dev:.1%} > ±{tol:.0%}) cho '{a.entity_name}' tháng {month}")
                    self.rc.cross_findings.append({"kind": "SOURCE_MISMATCH", "message": msg, "record_ids": [a.record_id, b.record_id], "deviation": round(dev, 4)})
                    for x in (a, b):
                        x.add_flag("CROSS_MISMATCH", msg, self.id)
        site_m = await self.mcp("calculate_excel_metrics", records_json=slim(self.rc.records), group_by="site")
        sites = {g["group"] or "(không rõ)": round(g["sum"], 2) for g in site_m["groups"]}
        self.rc.cross_findings.append({"kind": "SITE_TOTALS", "message": "Tổng giá trị (tỷ VNĐ) theo địa điểm: " + ", ".join(f"{k}: {v:,.2f}" for k, v in sites.items()),
                                       "record_ids": [], "deviation": 0.0})
        self.log("info", f"Khớp {matched} cặp trong ±{tol:.0%}; lệch {sum(f['kind'] == 'SOURCE_MISMATCH' for f in self.rc.cross_findings)} cặp; theo địa điểm: {sites}")
        extra = ""
        if self.rc.dossier:  # đối chiếu danh tính dự án (MST, tên), độ phủ giữa các hồ sơ, thứ tự giải ngân - cấp phép
            self.rc.cross_check = cc = cross_check(self.rc.dossier)
            self.rc.validation += [{**i, "record_id": ",".join(i["record_ids"]), "agency": ""} for i in cc["issues"]]
            miss = [f"{pk}: thiếu ở {', '.join(s for s, n in cov.items() if not n)}" for pk, cov in cc["coverage"].items() if not all(cov.values())]
            self.log("info", f"Hồ sơ dự án: {len(cc['coverage'])} dự án × {len(cc['sources'])} nguồn; {len(cc['issues'])} vấn đề đối chiếu. "
                     f"Vắng mặt theo nguồn (cần xác nhận là bình thường): {'; '.join(miss) or 'không'}", {"issues": cc["issues"], "coverage": cc["coverage"]})
            extra = f" · {len(cc['issues'])} vấn đề đối chiếu hồ sơ"
        self.in_count = self.out_count = len(self.rc.records) + len(self.rc.dossier)
        self.note = f"{matched} cặp khớp · {max(0, len(self.rc.cross_findings) - 1)} lệch" + extra
