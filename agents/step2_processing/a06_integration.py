"""A06 - Data Integration [PRIORITY 3 / HEAVY MCP LOOP]: hợp nhất N cơ quan -> Unique Master Dataset (khử trùng lặp lai 2 tầng).\nHồ sơ dự án: nối theo mã dự án (không gộp các dòng hợp lệ: đợt phát hành, lần vi phạm...), chỉ loại dòng trùng y hệt; chỉ tiêu tính bằng MCP/pandas."""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
from itertools import combinations

from rapidfuzz import fuzz

from core.state import BaseAgent, slim
from core.utils import cosine, fold, hash_embed

PAIR_SYS = ("Hai bản ghi do hai cơ quan khác nhau báo cáo có cùng một khoản vốn/giao dịch thực tế không? Chỉ ghép khi cùng chủ thể, "
            "cùng đối tác/nội dung và số tiền gần nhau. Trả JSON: {\"pairs\":[{\"i\":<số thứ tự>,\"same\":true|false}]}.")
FILL = ("description", "site", "counterparty", "project_name", "category_hint", "tx_id", "canonical_counterparty_id", "date", "jobs", "growth_pct")


class A06Integration(BaseAgent):
    id = "A06"

    @staticmethod
    def _days(a: str, b: str) -> int:
        try:
            return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)
        except ValueError:
            return 0

    def _priority(self, agency: str) -> int:
        f, order = fold(agency), self.rc.settings["source_priority"]
        return next((i for i, k in enumerate(order) if k in f), len(order))

    def _compare(self, a, b):
        """Trả (tier, độ lệch) hoặc ('LLM', độ lệch) hoặc None."""
        if a.tx_id and a.tx_id == b.tx_id:
            return "exact", 0.0
        if a.source_agency == b.source_agency or not a.value_bn_vnd or not b.value_bn_vnd:
            return None  # chỉ gộp CHÉO cơ quan: cùng cơ quan lặp lại có thể là giao dịch chia nhỏ (cần giữ cho A07)
        dv = abs(a.value_bn_vnd - b.value_bn_vnd) / max(a.value_bn_vnd, b.value_bn_vnd)
        dd = self._days(a.date, b.date) if a.date and b.date else 0
        if dv > self.cfg["tolerance"] or dd > self.cfg["dedupe_days"]:
            return None
        if dv < 1e-9 and a.date == b.date:
            return "exact", dv
        da, db = a.description + " " + a.project_name, b.description + " " + b.project_name
        if not da.strip() or not db.strip():
            return ("fuzzy", dv) if dd <= 7 else ("LLM", dv)
        sem = max(fuzz.token_set_ratio(fold(da), fold(db)) / 100, cosine(hash_embed(da), hash_embed(db)))
        cp_same = bool(a.canonical_counterparty_id) and a.canonical_counterparty_id == b.canonical_counterparty_id
        if cp_same or sem >= self.cfg["semantic_dedupe"]:
            return "fuzzy", dv
        return ("LLM", dv) if sem >= 0.5 else None

    DUMP = {"record_id", "kind", "source_agency", "project_key", "project_id", "project_name", "investor_name", "tax_id", "funder_name", "tranche",
            "status", "filing_date", "approval_date", "first_disb_date", "committed_bn_vnd", "disbursed_bn_vnd", "permit_filing_date", "permit_date",
            "progress_pct", "progress_date", "jobs_before", "jobs_now", "detected_date", "violation_content", "penalty", "remedy_status"}

    async def _dossier(self) -> None:
        seen, keep, dups = {}, [], []
        for r in self.rc.dossier:
            sig = (r.source_agency, r.kind, r.signature())
            if sig in seen:
                dups.append((r, seen[sig]))
                continue
            seen[sig] = r
            keep.append(r)
        for r, first in dups:
            self.rc.validation.append({"code": "DUPLICATE_ROW", "severity": "WARN", "record_id": r.record_id, "agency": r.source_agency, "project_id": r.project_id,
                                       "message": f"Dòng {r.record_id} trùng y hệt {first.record_id} (cùng nguồn) → đã loại"})
        by_src: dict[str, Counter] = defaultdict(Counter)
        for r in self.rc.dossier:
            by_src[r.source_agency]["raw"] += 1
        for r, _ in dups:
            by_src[r.source_agency]["dup_removed"] += 1
        self.rc.dossier = keep
        sla = {"permit": self.rc.settings["report_profile"]["sla_days"].get("permit"), "funding_approval": self.rc.settings["report_profile"]["sla_days"].get("funding_approval")}
        ind = await self.mcp("calculate_project_indicators", rows_json=json.dumps([r.model_dump(include=self.DUMP) for r in keep], ensure_ascii=False),
                             sla_json=json.dumps(sla))
        self.rc.indicators = ind
        sm = ind["summary"]
        self.rc.dedupe_stats["dossier"] = {"before": len(keep) + len(dups), "after": len(keep), "removed": len(dups),
                                           "by_source": {a: {"raw": c["raw"], "dup_removed": c["dup_removed"], "unique": c["raw"] - c["dup_removed"]} for a, c in by_src.items()}}
        self.log("dedupe", f"Hồ sơ dự án: {len(keep) + len(dups)} → {len(keep)} dòng (loại {len(dups)} dòng trùng y hệt; các đợt phát hành/lần vi phạm khác nhau được GIỮ NGUYÊN); "
                 f"hợp nhất {sm['n_projects']} dự án, {sm['n_investors']} đơn vị đầu tư; vốn cam kết {sm['committed_bn']:,.2f} / giải ngân {sm['disbursed_bn']:,.2f} tỷ VNĐ",
                 {"overlap": sm["overlap"], "summary": sm})

    async def run(self) -> None:
        recs, tol = self.rc.records, self.cfg["tolerance"]
        if not recs:  # chỉ có hồ sơ dự án
            self.rc.dedupe_stats = {"before": 0, "after": 0, "removed": 0, "exact": 0, "fuzzy": 0, "llm": 0, "total_before_bn": 0, "total_after_bn": 0, "by_agency": {}}
            await self._dossier()
            self.in_count = self.out_count = len(self.rc.dossier)
            self.note = f"{len(self.rc.indicators['projects'])} dự án hợp nhất"
            return
        before = await self.mcp("calculate_excel_metrics", records_json=slim(recs), group_by="pillar")
        parent = list(range(len(recs)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        groups: dict[tuple, list[int]] = defaultdict(list)
        for i, r in enumerate(recs):
            if r.canonical_entity_id:
                groups[(r.canonical_entity_id, r.pillar)].append(i)
        stats, pending, samples = Counter(), [], []
        for idxs in groups.values():
            for i, j in combinations(idxs, 2):
                if find(i) == find(j):
                    continue
                res = self._compare(recs[i], recs[j])
                if not res:
                    continue
                if res[0] == "LLM":
                    pending.append((i, j, res[1]))
                    continue
                parent[find(i)] = find(j)
                stats[res[0]] += 1
                samples.append(f"{recs[i].record_id} ({recs[i].source_agency}, {recs[i].value_bn_vnd:,.2f}) ≈ {recs[j].record_id} "
                               f"({recs[j].source_agency}, {recs[j].value_bn_vnd:,.2f}) · Δ{res[1]:.1%} · tầng={res[0]}")
        for k in range(0, len(pending), 10):
            batch = pending[k:k + 10]
            txt = "\n".join(f"{n}. A: {recs[i].source_agency} | {recs[i].entity_name} → {recs[i].counterparty} | {recs[i].description} | {recs[i].value_bn_vnd} tỷ | {recs[i].date}\n"
                            f"   B: {recs[j].source_agency} | {recs[j].entity_name} → {recs[j].counterparty} | {recs[j].description} | {recs[j].value_bn_vnd} tỷ | {recs[j].date}"
                            for n, (i, j, _) in enumerate(batch))
            ans = await self.ask(PAIR_SYS, txt)
            for p in (ans or {}).get("pairs", []) if isinstance(ans, dict) else []:
                if p.get("same") is True and isinstance(p.get("i"), int) and 0 <= p["i"] < len(batch):
                    i, j, dv = batch[p["i"]]
                    if find(i) != find(j):
                        parent[find(i)] = find(j)
                        stats["llm"] += 1
                        samples.append(f"{recs[i].record_id} ≈ {recs[j].record_id} · Δ{dv:.1%} · tầng=AI")
        clusters: dict[int, list[int]] = defaultdict(list)
        for i in range(len(recs)):
            clusters[find(i)].append(i)
        master, per_agency = [], defaultdict(lambda: Counter())
        for idxs in clusters.values():
            for i in idxs:
                per_agency[recs[i].source_agency]["raw"] += 1
            prim_i = min(idxs, key=lambda i: (self._priority(recs[i].source_agency), -sum(bool(getattr(recs[i], f)) for f in FILL), i))
            p = recs[prim_i].model_copy(deep=True)
            p.sources = sorted({recs[i].source_agency for i in idxs})
            for i in idxs:
                if i == prim_i:
                    continue
                o = recs[i]
                p.merged_ids.append(o.record_id)
                per_agency[o.source_agency]["dup_removed"] += 1
                for f in FILL:
                    if not getattr(p, f) and getattr(o, f):
                        setattr(p, f, getattr(o, f))
                p.flags += [f for f in o.flags if f.code not in {x.code for x in p.flags}]
            if len(idxs) > 1:
                p.extra["amounts_by_source"] = {recs[i].source_agency: recs[i].value_bn_vnd for i in idxs}
                p.add_flag("MERGED", f"Gộp {len(idxs)} bản ghi từ {', '.join(p.sources)}", self.id, "INFO")
            master.append(p)
        master.sort(key=lambda r: r.record_id)
        self.rc.master = master
        after = await self.mcp("calculate_excel_metrics", records_json=slim(master), group_by="pillar")
        self.rc.dedupe_stats = {"before": len(recs), "after": len(master), "removed": len(recs) - len(master), "exact": stats["exact"],
                                "fuzzy": stats["fuzzy"], "llm": stats["llm"], "total_before_bn": before["total"], "total_after_bn": after["total"],
                                "by_agency": {a: {"raw": c["raw"], "dup_removed": c["dup_removed"], "unique": c["raw"] - c["dup_removed"]} for a, c in per_agency.items()}}
        self.log("dedupe", f"Khử trùng lặp: {len(recs)} → {len(master)} bản ghi (exact {stats['exact']}, fuzzy±{tol:.0%} {stats['fuzzy']}, AI {stats['llm']}); "
                 f"tổng giá trị {before['total']:,.2f} → {after['total']:,.2f} tỷ VNĐ", {"samples": samples[:12], **self.rc.dedupe_stats})
        if self.rc.dossier:
            await self._dossier()
        n_d = len(self.rc.dossier)
        self.in_count, self.out_count = len(recs) + n_d, len(master) + n_d
        self.note = (f"{len(recs)} → {len(master)} bản ghi duy nhất" if recs else "") + (f"{' · ' if recs else ''}{len(self.rc.indicators['projects'])} dự án hợp nhất" if self.rc.indicators else "")
