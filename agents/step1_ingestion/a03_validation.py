"""A03 - Data Validation [LIGHT]: dùng tool tính toán trên MCP (pandas/numpy) để kiểm tính hợp lý và gắn cờ."""
from __future__ import annotations

import json

from core.dossier import validate as validate_dossier
from core.state import BaseAgent, slim


class A03Validation(BaseAgent):
    id = "A03"

    def _issue(self, code: str, sev: str, msg: str, rec=None, agency: str = "") -> None:
        self.rc.validation.append({"code": code, "severity": sev, "message": msg, "record_id": rec.record_id if rec else "",
                                   "agency": rec.source_agency if rec else agency})
        if rec:
            rec.add_flag(code, msg, self.id, sev)

    async def run(self) -> None:
        recs, tol = self.rc.records, self.cfg["tolerance"]
        by_id = {r.record_id: r for r in recs}
        metrics = await self.mcp("calculate_excel_metrics", records_json=slim(recs), group_by="source_agency")
        recon = await self.mcp("reconcile_excel_totals", records_json=slim(recs), tolerance=tol,
                               totals_json=json.dumps(self.rc.declared_totals, ensure_ascii=False))
        self.rc.reconciliation = recon["results"]
        for g in metrics["groups"]:
            for rid in g["outlier_ids"]:
                self._issue("OUTLIER_AGENCY", "WARN", f"Giá trị vượt xa mặt bằng chung của {g['group']}", by_id.get(rid))
        for x in recon["results"]:
            if x["status"] == "MISMATCH":
                self._issue("TOTAL_MISMATCH", "HIGH", f"{x['source_agency']} · {x['source_sheet']}: tổng khai báo {x['declared_bn']:,.2f} ≠ tổng chi tiết "
                            f"{x['computed_bn']:,.2f} tỷ VNĐ (lệch {x['diff_pct']:.1%} > ±{tol:.0%})", agency=x["source_agency"])
        for r in recs:
            if not r.entity_name:
                self._issue("MISSING_ENTITY", "WARN", "Thiếu tên đơn vị/thực thể", r)
            if r.value_bn_vnd is not None and r.value_bn_vnd < 0:
                self._issue("NEGATIVE_AMOUNT", "HIGH", f"Giá trị âm {r.value_bn_vnd}", r)
            if r.committed_bn_vnd and r.disbursed_bn_vnd and r.disbursed_bn_vnd > r.committed_bn_vnd * (1 + tol):
                self._issue("DISB_GT_COMMIT", "HIGH", f"Giải ngân {r.disbursed_bn_vnd:,.2f} vượt cam kết {r.committed_bn_vnd:,.2f} tỷ VNĐ", r)
        if recs:
          self.log("info", f"Đối chiếu {len(recon['results'])} dòng tổng: {sum(x['status'] != 'OK' for x in recon['results'])} lệch; "
                 f"tổng {len(self.rc.validation)} cảnh báo", {"by_agency": [(g["group"], g["n"], g["sum"], g["disbursement_rate"]) for g in metrics["groups"]]})
        if self.rc.dossier:  # hồ sơ dự án: thứ tự ngày, giải ngân ≤ cam kết, tiến độ 0–100, trạng thái, lao động...
            d_funding = [r for r in self.rc.dossier if r.kind == "funding"]
            m = await self.mcp("calculate_excel_metrics", records_json=slim(d_funding, {"project_id"}), group_by="project_id")
            iss = validate_dossier(self.rc.dossier, tol)
            self.rc.validation += iss
            self.log("info", f"Hồ sơ dự án: {len(self.rc.dossier)} dòng → {len(iss)} cảnh báo "
                     f"({sum(i['severity'] == 'HIGH' for i in iss)} mức HIGH); tổng vốn cam kết theo dự án (MCP/pandas): "
                     + "; ".join(f"{g['group']}: {g['committed']:,.1f}/{g['disbursed']:,.1f} tỷ" for g in m["groups"] if g["committed"] is not None),
                     {"issues": iss[:20]})
        self.in_count = self.out_count = len(recs) + len(self.rc.dossier)
        self.note = f"{len(self.rc.validation)} cảnh báo"
