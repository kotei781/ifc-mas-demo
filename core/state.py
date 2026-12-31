"""Trạng thái pipeline (cho Dashboard), ngữ cảnh một lần chạy và lớp cơ sở của Agent."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from core.llm_client import LLMRouter, LLMUnavailable, extract_json
from core.schema import AGENT_META, RiskAlert, UnifiedRawRecord

MAX_LOGS = 8000


class PipelineState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.agents = {m.id: {"id": m.id, "name": m.name, "step": m.step, "heavy": m.heavy, "status": "Idle",
                                  "ai": "-", "records_in": 0, "records_out": 0, "message": "", "tokens": 0,
                                  "t0": None, "elapsed": 0.0} for m in AGENT_META}
            self.logs: list[dict] = []
            self.seq = 0
            self.mcp = {"local_data": "idle", "vifc_knowledge": "idle", "office_export": "idle"}
            self.run: dict[str, Any] = {"id": None, "status": "idle", "started": None, "finished": None,
                                        "error": None, "report": None, "summary": {}}

    def set_agent(self, aid: str, **kw: Any) -> None:
        with self.lock:
            a = self.agents[aid]
            a.update(kw)
            if kw.get("status") == "Running":
                a["t0"] = time.time()
            if kw.get("status") in ("Completed", "Warning", "Error") and a["t0"]:
                a["elapsed"] = round(time.time() - a["t0"], 1)

    def add_tokens(self, aid: str, n: int) -> None:
        with self.lock:
            self.agents[aid]["tokens"] += n

    def log(self, agent: str, level: str, kind: str, msg: str, data: Optional[dict] = None) -> None:
        with self.lock:
            self.seq += 1
            self.logs.append({"i": self.seq, "ts": time.strftime("%H:%M:%S"), "agent": agent, "level": level,
                              "kind": kind, "msg": msg, "data": data})
            if len(self.logs) > MAX_LOGS:
                del self.logs[:1000]

    def snapshot(self, since: int = 0) -> dict:
        with self.lock:
            agents = []
            for a in self.agents.values():
                b = {k: v for k, v in a.items() if k != "t0"}
                if a["status"] == "Running" and a["t0"]:
                    b["elapsed"] = round(time.time() - a["t0"], 1)
                agents.append(b)
            return {"agents": agents, "mcp": dict(self.mcp), "run": dict(self.run),
                    "logs": [l for l in self.logs if l["i"] > since], "last": self.seq}


@dataclass
class RunContext:
    run_id: str
    params: dict
    settings: dict
    state: PipelineState
    router: LLMRouter
    hub: Any = None  # McpHub
    records: list[UnifiedRawRecord] = field(default_factory=list)
    declared_totals: list[dict] = field(default_factory=list)
    validation: list[dict] = field(default_factory=list)
    reconciliation: list[dict] = field(default_factory=list)
    cross_findings: list[dict] = field(default_factory=list)
    master: list[UnifiedRawRecord] = field(default_factory=list)
    dedupe_stats: dict = field(default_factory=dict)
    alerts: list[RiskAlert] = field(default_factory=list)
    dossier: list = field(default_factory=list)       # list[DossierRow]
    forms: list = field(default_factory=list)         # mỗi bảng nguồn: tiêu đề, đơn vị cung cấp, cột gốc, ghi chú...
    cross_check: dict = field(default_factory=dict)
    indicators: dict = field(default_factory=dict)    # kết quả calculate_project_indicators
    report_path: str = ""


class BaseAgent:
    id = ""

    def __init__(self, rc: RunContext) -> None:
        self.rc = rc
        self.degraded = False   # True nếu phải rơi về logic xác định vì AI không khả dụng
        self.in_count = 0
        self.out_count = 0
        self.note = ""
        self._warned = False
        self._fails = 0

    @property
    def cfg(self) -> dict:
        return self.rc.settings["thresholds"]

    def log(self, kind: str, msg: str, data: Optional[dict] = None, level: str = "INFO") -> None:
        self.rc.state.log(self.id, level, kind, msg, data)

    async def mcp(self, tool: str, **args: Any) -> Any:
        return await self.rc.hub.call(self.id, tool, args)

    def ai_ready(self) -> bool:
        """False nếu chưa cấu hình AI hoặc AI đã lỗi liên tiếp -> Agent chạy logic xác định (không treo pipeline)."""
        if self._fails >= 2:
            return False
        if not self.rc.router.is_configured(self.id):
            if not self._warned:
                self._warned, self.degraded = True, True
                self.log("llm", "Chưa cấu hình AI cho Agent này → chạy logic xác định (pandas/rapidfuzz)", level="WARN")
            return False
        return True

    async def ask(self, system: str, user: str, json_mode: bool = True) -> Any:
        """Gọi AI của Agent này. Trả None (và đánh dấu degraded) nếu AI không dùng được."""
        if not self.ai_ready():
            return None
        try:
            res = await self.rc.router.complete(self.id, system, user, json_mode=json_mode)
        except LLMUnavailable as e:
            self.degraded, self._fails = True, self._fails + 1
            self.log("llm", f"AI không khả dụng → dùng logic xác định: {e}", level="WARN")
            return None
        self.rc.state.add_tokens(self.id, res.tokens)
        self.log("tokens", f"+{res.tokens} token ({res.provider}/{res.model})", {"tokens": res.tokens})
        if not json_mode:
            return res.text
        try:
            return extract_json(res.text)
        except ValueError as e:
            self.degraded, self._fails = True, self._fails + 1
            self.log("llm", f"AI trả JSON không hợp lệ ({e}) → dùng logic xác định", {"raw": res.text[:300]}, "WARN")
            return None

    async def run(self) -> None:  # pragma: no cover
        raise NotImplementedError


SLIM_FIELDS = {"record_id", "source_agency", "source_file", "source_sheet", "site", "pillar", "value_bn_vnd",
               "amount_bn_vnd", "committed_bn_vnd", "disbursed_bn_vnd"}


def slim(records: list, extra: set | None = None) -> str:
    """JSON gọn của bản ghi để gửi cho MCP tool tính toán."""
    import json
    fields = SLIM_FIELDS | (extra or set())
    return json.dumps([r.model_dump(include=fields) for r in records], ensure_ascii=False)
