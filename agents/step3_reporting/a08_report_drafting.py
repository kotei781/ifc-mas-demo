"""A08 - Report Drafting [LIGHT - MCP LOOP]: soạn báo cáo (Báo cáo 1 + Báo cáo 2 theo form hồ sơ) và gọi office_export_server xuất .docx."""
from __future__ import annotations

import json

from core.state import BaseAgent
from host.report_builder import assemble, commentary, numbers_consistent

SYS = ("Bạn soạn báo cáo hành chính tiếng Việt cho Trung tâm tài chính quốc tế Việt Nam. Diễn đạt lại các đoạn nhận xét trong 'draft' cho mạch lạc, văn phong hành chính, "
       "GIỮ NGUYÊN mọi con số, ngày, mã dự án, tên đơn vị; không thêm số liệu hay kết luận mới. Trả JSON có đúng các khóa của 'draft', mỗi khóa là mảng chuỗi.")


class A08ReportDrafting(BaseAgent):
    id = "A08"

    async def run(self) -> None:
        rc = self.rc
        notes = commentary(rc)  # văn bản xác định, dựa trên số liệu MCP/pandas
        facts = json.dumps(rc.indicators or rc.dedupe_stats, ensure_ascii=False, default=str)
        ai = await self.ask(SYS, json.dumps({"draft": notes}, ensure_ascii=False))
        if isinstance(ai, dict):
            used = 0
            for k, v in notes.items():
                cand = ai.get(k)
                if isinstance(cand, list) and cand and all(isinstance(x, str) for x in cand):
                    if numbers_consistent(cand, " ".join(v) + facts):
                        notes[k], used = cand, used + 1
                    else:
                        self.log("llm", f"Bỏ bản AI của mục '{k}' vì có con số không khớp số liệu gốc → giữ bản xác định", level="WARN")
            self.log("info", f"AI diễn đạt lại {used}/{len(notes)} mục nhận xét (đã kiểm tra khớp số liệu)")
        report = assemble(rc, notes)
        out = await self.mcp("export_report_docx", report_json=json.dumps(report, ensure_ascii=False))
        rc.report_path = out["path"]
        self.log("info", f"Đã xuất {out['filename']} ({out['blocks']} khối) · trạng thái {out['status']}")
        self.in_count, self.out_count = len(rc.master) + len(rc.dossier), 1
        self.note = f"{out['filename']} · {out['status']}"
