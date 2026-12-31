"""Orchestrator: vòng lặp điều phối 8 Agent (LLM + Memory/Planning) qua MCP; nén luật thành Rule Card."""
from __future__ import annotations

import asyncio
import json
import re
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from agents.step1_ingestion.a01_collection import A01Collection
from agents.step1_ingestion.a02_format import A02Format
from agents.step1_ingestion.a03_validation import A03Validation
from agents.step1_ingestion.a04_cross_verify import A04CrossVerify
from agents.step2_processing.a05_classification import A05Classification
from agents.step2_processing.a06_integration import A06Integration
from agents.step2_processing.a07_risk_aml import A07RiskAML
from agents.step3_reporting.a08_report_drafting import A08ReportDrafting
from core.llm_client import LLMRouter, extract_json
from core.schema import PILLARS
from core.state import PipelineState, RunContext
from core.utils import chunks, fold, load_settings, nfc, to_float
from host.mcp_client import McpHub

SEQUENCE = [A01Collection, A02Format, A03Validation, A04CrossVerify, A05Classification, A06Integration, A07RiskAML,
            A08ReportDrafting]
AGENT_IDS = ["A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"]


def build_summary(rc: RunContext) -> dict:
    master = rc.master
    by_pillar: dict[str, dict] = {}
    for r in master:
        p = by_pillar.setdefault(r.pillar or "?", {"label": PILLARS.get(r.pillar, "Chưa phân loại"), "n": 0, "sum_bn": 0.0})
        p["n"] += 1
        p["sum_bn"] = round(p["sum_bn"] + (r.value_bn_vnd or 0.0), 3)
    levels: dict[str, int] = {}
    for a in rc.alerts:
        levels[a.level] = levels.get(a.level, 0) + 1
    ev = None
    if rc.indicators:
        S, PR = rc.indicators["summary"], rc.indicators["projects"]
        ev = {"project_type": rc.params.get("project_type") or rc.settings["report_profile"]["project_type_label"], "summary": S,
              "projects": [{k: p[k] for k in ("project_id", "project_name", "investor_name", "funding_sources", "committed_bn", "disbursed_bn", "disb_rate", "first_disb_date",
                                              "permit_days", "approval_days", "progress_pct", "jobs_added", "violations_count", "unresolved_violations")} for p in PR]}
    return {"raw_records": len(rc.records) + len(rc.dossier), "master_records": len(master) + len(rc.dossier), "evaluation": ev,
            "agencies": len({r.source_agency for r in [*rc.records, *rc.dossier]}),
            "dedupe": {**rc.dedupe_stats, "removed": rc.dedupe_stats.get("removed", 0) + rc.dedupe_stats.get("dossier", {}).get("removed", 0), "by_agency": {**rc.dedupe_stats.get("by_agency", {}), **rc.dedupe_stats.get("dossier", {}).get("by_source", {})}}, "pillars": by_pillar, "alert_levels": levels,
            "alerts": [a.model_dump() for a in rc.alerts], "validation_issues": len(rc.validation),
            "cross_findings": len(rc.cross_findings), "report": Path(rc.report_path).name if rc.report_path else ""}


class Orchestrator:
    def __init__(self, base_dir: Path, router: LLMRouter, state: PipelineState) -> None:
        self.base, self.router, self.state = base_dir, router, state
        self.settings = load_settings()
        self.running = False
        router.hook = state.log  # log xoay vòng key / cooldown

    async def run(self, params: dict) -> None:
        st = self.state
        self.running = True
        st.reset()
        rid = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
        st.run.update(id=rid, status="running", started=time.strftime("%H:%M:%S"))
        rc = RunContext(run_id=rid, params=params, settings=self.settings, state=st, router=self.router)
        st.log("HOST", "INFO", "info", f"Bắt đầu lượt chạy {rid}")
        current = None
        try:
            async with McpHub(self.base, st) as hub:
                rc.hub = hub
                for cls in SEQUENCE:
                    ag = cls(rc)
                    current = ag.id
                    st.set_agent(ag.id, status="Running", ai=self.router.label(ag.id), message="Đang xử lý…")
                    await ag.run()
                    st.set_agent(ag.id, status="Warning" if ag.degraded else "Completed", records_in=ag.in_count,
                                 records_out=ag.out_count, message=ag.note + (" · AI không khả dụng, dùng logic xác định" if ag.degraded else ""))
                    st.run["summary"] = build_summary(rc)
                    st.run["report"] = Path(rc.report_path).name if rc.report_path else None
            st.run.update(status="done", finished=time.strftime("%H:%M:%S"))
            st.log("HOST", "INFO", "info", "Hoàn tất. Báo cáo đang chờ PENDING_HUMAN_APPROVAL.")
        except Exception as e:  # noqa: BLE001
            tb = traceback.format_exc()
            if current:
                st.set_agent(current, status="Error", message=str(e)[:160])
            st.run.update(status="error", error=f"{current or 'HOST'}: {e}", finished=time.strftime("%H:%M:%S"))
            st.log(current or "HOST", "ERROR", "error", f"{current or 'HOST'} gặp sự cố: {e}", {"traceback": tb})
        finally:
            self.running = False


# ---------------- Nén luật -> Rule Card ----------------
CARD_SYS = ("Bạn là chuyên gia pháp chế ngân hàng - tài chính Việt Nam. Bóc tách văn bản luật thành các THẺ LUẬT JSON siêu gọn. "
            "Mỗi thẻ: rule_id (ví dụ 'ND323-D5'), topic (≤ 15 từ), legal_terms (3-6 thuật ngữ pháp lý đúng văn bản), "
            "business_synonyms (4-8 cách nói của kế toán/ngân hàng/doanh nghiệp cho cùng nghiệp vụ), soft_threshold "
            "(số tiền ngưỡng quy đổi ra TỶ VNĐ, null nếu không có), description (≤ 60 từ, giữ nguyên số liệu/điều kiện), "
            "source_ref (tên văn bản + Điều/Khoản). Chỉ trả về MẢNG JSON, không giải thích.")


def _heuristic_cards(block: str, source: str) -> list[dict]:
    first = next((ln.strip() for ln in block.splitlines() if ln.strip()), "Quy định")
    topic = re.sub(r"^Điều\s+\d+[a-z]?\s*[.:]\s*", "", first)[:120] or first[:120]
    m = re.search(r"(\d[\d.,]*)\s*(tỷ|triệu)\s*đồng", block)
    thr = None
    if m and (v := to_float(m.group(1))) is not None:
        thr = v if m.group(2) == "tỷ" else v / 1000
    num = re.match(r"\s*Điều\s+(\d+)", first)
    return [{"rule_id": f"RULE-D{num.group(1)}" if num else None, "topic": topic, "legal_terms": [topic],
             "business_synonyms": [], "soft_threshold": thr, "description": " ".join(block.split())[:400], "source_ref": source}]


async def compress_rules(base: Path, router: LLMRouter, state: PipelineState, raw_text: str, source_name: str) -> dict:
    state.log("RULES", "INFO", "info", f"Nén luật '{source_name or 'văn bản dán'}' ({len(raw_text):,} ký tự)")
    cards: list[dict] = []
    used_ai = 0
    async with McpHub(base, state) as hub:
        blocks = (await hub.call("RULES", "split_legal_text", {"raw_text": raw_text}))["blocks"]
        for i, blk in enumerate(blocks, 1):
            got = None
            try:
                res = await router.complete("A07", CARD_SYS, f"Văn bản (khối {i}/{len(blocks)}):\n{blk}", json_mode=True)
                got = extract_json(res.text)
                state.add_tokens("A07", res.tokens)
                state.log("RULES", "INFO", "tokens", f"+{res.tokens} token (khối {i})")
                got = got if isinstance(got, list) else got.get("cards") or got.get("rules") or [got]
                used_ai += 1
            except Exception as e:  # noqa: BLE001
                state.log("RULES", "WARN", "llm", f"Khối {i}: AI không dùng được ({str(e)[:120]}) → nén heuristic")
            cards += got if got else _heuristic_cards(blk, source_name)
        res = await hub.call("RULES", "upsert_rule_cards", {"cards_json": json.dumps(cards, ensure_ascii=False), "source_name": source_name})
    state.log("RULES", "INFO", "rule", f"Đã lưu Rule Card: +{res['added']} mới, {res['replaced']} ghi đè, tổng {res['total']}")
    return {"blocks": len(blocks), "cards": len(cards), "ai_blocks": used_ai, **res}
