"""Mô hình dữ liệu chuẩn của toàn hệ thống (UnifiedRawRecord, RiskAlert, AgentMeta)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from pydantic import BaseModel, Field

from core.utils import load_settings

PILLARS: dict[str, str] = {k: v["label"] for k, v in load_settings()["pillars"].items()}


@dataclass(frozen=True)
class AgentMeta:
    id: str
    name: str
    step: int
    heavy: bool


AGENT_META = [
    AgentMeta("A01", "Data Collection", 1, True),
    AgentMeta("A02", "Format Compliance", 1, False),
    AgentMeta("A03", "Data Validation", 1, False),
    AgentMeta("A04", "Cross-Verification", 1, False),
    AgentMeta("A05", "Data Classification", 2, True),
    AgentMeta("A06", "Data Integration", 2, True),
    AgentMeta("A07", "AML / Risk Screening", 2, True),
    AgentMeta("A08", "Report Drafting", 3, False),
]


class Flag(BaseModel):
    code: str
    severity: str = "WARN"  # INFO | WARN | HIGH
    message: str = ""
    agent: str = ""


class UnifiedRawRecord(BaseModel):
    record_id: str
    source_agency: str
    source_file: str
    source_sheet: str = ""
    row_index: int = 0
    # --- A01: giá trị thô đã ánh xạ cột ---
    entity_name: str = ""
    counterparty: str = ""
    project_name: str = ""
    category_hint: str = ""
    description: str = ""
    site: str = ""
    tx_id: str = ""
    amount: Optional[float] = None
    committed_amount: Optional[float] = None
    disbursed_amount: Optional[float] = None
    units: dict[str, str] = Field(default_factory=dict)  # trường -> đơn vị ghi trong báo cáo
    date_raw: str = ""
    growth_pct: Optional[float] = None
    jobs: Optional[float] = None
    # --- A02: chuẩn hóa ---
    date: str = ""
    amount_bn_vnd: Optional[float] = None
    committed_bn_vnd: Optional[float] = None
    disbursed_bn_vnd: Optional[float] = None
    value_bn_vnd: Optional[float] = None  # giá trị chính = amount ?? disbursed ?? committed
    # --- A05: phân loại ---
    pillar: str = ""
    pillar_conf: float = 0.0
    canonical_entity_id: str = ""
    canonical_entity_name: str = ""
    canonical_counterparty_id: str = ""
    # --- A06: hợp nhất ---
    sources: list[str] = Field(default_factory=list)
    merged_ids: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
    flags: list[Flag] = Field(default_factory=list)

    def add_flag(self, code: str, message: str, agent: str, severity: str = "WARN") -> None:
        if not any(f.code == code and f.agent == agent for f in self.flags):
            self.flags.append(Flag(code=code, severity=severity, message=message, agent=agent))

    def has_flag(self, code: str) -> bool:
        return any(f.code == code for f in self.flags)


class RiskAlert(BaseModel):
    alert_id: str
    type: str  # STRUCTURING | CIRCULAR | OUTLIER | DISB_OVER_COMMIT
    level: str  # LOW | MEDIUM | HIGH | CRITICAL
    title: str
    entities: list[str] = Field(default_factory=list)
    record_ids: list[str] = Field(default_factory=list)
    total_bn_vnd: float = 0.0
    evidence: str = ""
    rules: list[dict] = Field(default_factory=list)  # thẻ luật khớp
    rationale: str = ""
    recommendation: str = ""
