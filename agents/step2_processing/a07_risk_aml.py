"""A07 - AML / Risk Screening [PRIORITY 4 / HEAVY MCP LOOP]: phát hiện chia nhỏ né ngưỡng, luân chuyển vòng tròn, ngoại lai;
bốc thẻ luật bằng Hybrid Rule Retrieval; gắn cờ phân cấp kèm mã luật."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from core.schema import PILLARS, RiskAlert, UnifiedRawRecord
from core.state import BaseAgent, slim
from core.utils import chunks, fold

LEVELS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ASSESS_SYS = ("Bạn là chuyên viên phòng chống rửa tiền (AML/CFT) tại Trung tâm tài chính quốc tế Việt Nam. Với mỗi cảnh báo, dựa CHỈ trên bằng chứng "
              "và các thẻ luật được cung cấp, hãy: (1) đánh giá level (LOW|MEDIUM|HIGH|CRITICAL), (2) rationale 2-3 câu tiếng Việt hành chính, "
              "nêu rõ mã luật áp dụng, (3) recommendation 1 câu. Không bịa số liệu/điều luật ngoài thẻ. "
              "Trả JSON: {\"items\":[{\"alert_id\",\"level\",\"rationale\",\"recommendation\"}]}.")
QUERY = {"STRUCTURING": "chia nhỏ giao dịch để né ngưỡng báo cáo tiền mặt, nhiều giao dịch dưới ngưỡng liên tiếp, tách lệnh",
         "CIRCULAR": "luân chuyển vốn vòng tròn, chuyển tiền qua lại giữa các công ty, dòng tiền quay vòng, không có mục đích kinh tế rõ ràng",
         "OUTLIER": "giao dịch bất thường quy mô lớn vượt xa thông lệ, giá trị đột biến, không phù hợp hoạt động kinh doanh",
         "DISB_OVER_COMMIT": "giải ngân vượt cam kết, tỷ lệ giải ngân vượt vốn phê duyệt, đúng mục đích và tiến độ",
         "UNRESOLVED_VIOLATION": "vi phạm chưa khắc phục, xử phạt, tuân thủ quy định của dự án đầu tư và an toàn lao động",
         "REPEAT_VIOLATION": "dự án vi phạm nhiều lần, tuân thủ quy định, chế độ báo cáo tiến độ",
         "DISB_AHEAD_OF_PROGRESS": "giải ngân vượt tiến độ thực hiện dự án, giải ngân đúng mục đích và tiến độ, sử dụng vốn",
         "DISB_BEFORE_PERMIT": "giải ngân trước khi được cấp phép, thủ tục cấp phép dự án, điều kiện giải ngân",
         "DISB_BEFORE_APPROVAL": "giải ngân trước khi phê duyệt hồ sơ cấp vốn, điều kiện giải ngân",
         "DISB_GT_COMMIT": "giải ngân vượt cam kết, tỷ lệ giải ngân vượt vốn phê duyệt",
         "IDENTITY_TAX_MISMATCH": "mã số thuế không thống nhất, nhận biết khách hàng, chủ sở hữu hưởng lợi, đối chiếu thông tin",
         "JOBS_DECLINE": "số lao động giảm sau khi triển khai dự án, hiệu quả tác động việc làm"}
FALLBACK = {"STRUCTURING": ("HIGH", "Nhiều giao dịch sát dưới ngưỡng báo cáo trong thời gian ngắn của cùng chủ thể, có dấu hiệu chia nhỏ để né báo cáo.",
                            "Rà soát hồ sơ, xem xét báo cáo giao dịch đáng ngờ."),
            "CIRCULAR": ("HIGH", "Dòng vốn có giá trị xấp xỉ nhau quay về chủ thể ban đầu qua các bên trung gian trong thời gian ngắn.",
                         "Xác minh mục đích kinh tế và chủ sở hữu hưởng lợi của các bên."),
            "OUTLIER": ("MEDIUM", "Giá trị vượt xa mặt bằng chung cùng trụ cột dữ liệu.", "Đối chiếu hồ sơ gốc với cơ quan báo cáo."),
            "DISB_OVER_COMMIT": ("MEDIUM", "Số giải ngân vượt vốn cam kết quá dung sai cho phép.", "Yêu cầu cơ quan báo cáo giải trình, hiệu chỉnh số liệu."),
            "UNRESOLVED_VIOLATION": ("HIGH", "Dự án còn vi phạm chưa được khắc phục.", "Yêu cầu chủ đầu tư khắc phục theo lộ trình; cân nhắc tạm dừng giải ngân đợt tiếp theo."),
            "REPEAT_VIOLATION": ("LOW", "Dự án có nhiều lần vi phạm (đã/chưa khắc phục).", "Theo dõi tuân thủ của chủ đầu tư trong các kỳ tiếp theo."),
            "DISB_AHEAD_OF_PROGRESS": ("MEDIUM", "Tỷ lệ giải ngân vượt đáng kể tiến độ thi công/triển khai; cần xác minh mục đích sử dụng vốn.", "Đối chiếu khối lượng nghiệm thu với số vốn đã giải ngân."),
            "DISB_BEFORE_PERMIT": ("HIGH", "Có giải ngân trước ngày cấp phép dự án.", "Xác minh thủ tục và điều kiện giải ngân với đơn vị cấp vốn."),
            "DISB_BEFORE_APPROVAL": ("HIGH", "Có giải ngân trước ngày phê duyệt hồ sơ cấp vốn.", "Yêu cầu đơn vị cấp vốn giải trình."),
            "DISB_GT_COMMIT": ("HIGH", "Số giải ngân vượt vốn cam kết.", "Yêu cầu hiệu chỉnh/giải trình số liệu."),
            "IDENTITY_TAX_MISMATCH": ("HIGH", "Mã số thuế của cùng một dự án không thống nhất giữa các hồ sơ.", "Xác minh lại danh tính pháp nhân với các đơn vị cung cấp."),
            "JOBS_DECLINE": ("LOW", "Số lao động của dự án giảm so với trước khi triển khai.", "Làm rõ nguyên nhân với đơn vị cung cấp số liệu.")}


class A07RiskAML(BaseAgent):
    id = "A07"

    def __init__(self, rc) -> None:
        super().__init__(rc)
        self.alerts: list[RiskAlert] = []

    def _add(self, typ, level, title, recs: list[UnifiedRawRecord], evidence) -> None:
        a = RiskAlert(alert_id=f"AL-{len(self.alerts) + 1:03d}", type=typ, level=level, title=title,
                      entities=sorted({r.canonical_entity_name or r.entity_name for r in recs}),
                      record_ids=[r.record_id for r in recs], total_bn_vnd=round(sum(r.value_bn_vnd or 0 for r in recs), 4), evidence=evidence)
        self.alerts.append(a)
        for r in recs:
            r.add_flag("RISK_" + typ, title, self.id, "HIGH" if level in ("HIGH", "CRITICAL") else "WARN")

    # ---- Detector 1: chia nhỏ né ngưỡng ----
    def structuring(self, master) -> None:
        T, ratio, W, K = (self.cfg[k] for k in ("cash_report_bn", "structuring_ratio", "structuring_window_days", "structuring_min_count"))
        by_ent = defaultdict(list)
        for r in master:
            if r.canonical_entity_id and r.date and r.value_bn_vnd and ratio * T <= r.value_bn_vnd < T:
                by_ent[r.canonical_entity_id].append(r)
        for rs in by_ent.values():
            rs.sort(key=lambda r: r.date)
            seen: list[frozenset] = []
            for i, a in enumerate(rs):
                d0 = dt.date.fromisoformat(a.date)
                win = [b for b in rs[i:] if (dt.date.fromisoformat(b.date) - d0).days <= W]
                ids = frozenset(b.record_id for b in win)
                if len(win) >= K and not any(ids <= s for s in seen):
                    seen = [s for s in seen if not s <= ids] + [ids]
            for ids in seen:
                grp = [r for r in rs if r.record_id in ids]
                tot = sum(r.value_bn_vnd for r in grp)
                self._add("STRUCTURING", "CRITICAL" if tot >= 5 * T else "HIGH",
                          f"{len(grp)} giao dịch sát dưới ngưỡng {T * 1000:,.0f} triệu VNĐ trong {W} ngày", grp,
                          f"{grp[0].canonical_entity_name}: {len(grp)} giao dịch {min(r.value_bn_vnd for r in grp) * 1000:,.0f}–"
                          f"{max(r.value_bn_vnd for r in grp) * 1000:,.0f} triệu VNĐ (tổng {tot * 1000:,.0f} triệu) từ {grp[0].date} đến {grp[-1].date}.")

    # ---- Detector 2: luân chuyển vòng tròn ----
    def circular(self, master) -> None:
        maxlen, tol, win = self.cfg["cycle_max_len"], self.cfg["cycle_amount_tol"], self.cfg["cycle_window_days"]
        adj = defaultdict(list)
        for r in master:
            a, b = r.canonical_entity_id, r.canonical_counterparty_id
            if a and b and a != b and r.value_bn_vnd and r.value_bn_vnd > 0:
                adj[a].append((b, r))
        found: set[frozenset] = set()

        def dfs(start, node, path):
            for nxt, rec in adj.get(node, []):
                if rec in path:
                    continue
                if nxt == start and len(path) + 1 >= 3:
                    cyc = path + [rec]
                    vals = [x.value_bn_vnd for x in cyc]
                    mean = sum(vals) / len(vals)
                    ds = [dt.date.fromisoformat(x.date) for x in cyc if x.date]
                    if max(abs(v - mean) / mean for v in vals) <= tol and (not ds or (max(ds) - min(ds)).days <= win):
                        key = frozenset(x.record_id for x in cyc)
                        if key not in found:
                            found.add(key)
                            names = " → ".join([x.canonical_entity_name or x.entity_name for x in cyc] + [cyc[0].canonical_entity_name or cyc[0].entity_name])
                            self._add("CIRCULAR", "HIGH", f"Vòng luân chuyển vốn {len(cyc)} chặng", cyc,
                                      f"{names}; mỗi chặng ≈ {mean:,.2f} tỷ VNĐ (lệch ≤ {tol:.0%}); nguồn: {', '.join(sorted({x.source_agency for x in cyc}))}.")
                elif len(path) + 1 < maxlen and nxt != start:
                    dfs(start, nxt, path + [rec])
        for s in list(adj):
            dfs(s, s, [])

    async def outliers(self, master) -> None:
        m = await self.mcp("calculate_excel_metrics", records_json=slim(master), group_by="pillar")
        by_id = {r.record_id: r for r in master}
        for g in m["groups"]:
            for rid in g["outlier_ids"]:
                r = by_id[rid]
                self._add("OUTLIER", "MEDIUM", f"Giá trị ngoại lai trong trụ cột {PILLARS.get(g['group'], g['group'])}", [r],
                          f"{r.canonical_entity_name}: {r.value_bn_vnd:,.2f} tỷ VNĐ, vượt xa mặt bằng chung ({g['n']} dòng, TB {g['mean']:,.2f}).")

    def disbursement(self, master) -> None:
        for r in master:
            if r.has_flag("DISB_GT_COMMIT"):
                self._add("DISB_OVER_COMMIT", "MEDIUM", "Giải ngân vượt vốn cam kết", [r],
                          f"{r.canonical_entity_name}: giải ngân {r.disbursed_bn_vnd:,.2f} > cam kết {r.committed_bn_vnd:,.2f} tỷ VNĐ.")

    async def _retrieve(self) -> None:
        for a in self.alerts:
            amt = max((r.value_bn_vnd or 0) for r in self.rc.master if r.record_id in set(a.record_ids)) if a.type == "STRUCTURING" else 0.0
            hits = await self.mcp("search_rules", query=f"{QUERY[a.type]}. {a.evidence}", amount_bn_vnd=amt, top_k=3)
            a.rules = [{"rule_id": h["rule_id"], "topic": h["topic"], "score": h["score"], "description": h["description"], "matched": h["matched_terms"]} for h in hits]
            self.log("rule", f"{a.alert_id} [{a.type}] bản ghi {', '.join(a.record_ids[:8])} ⇢ thẻ luật: "
                     + ", ".join(f"{h['rule_id']}({h['score']:.2f})" for h in hits), {"alert": a.alert_id, "records": a.record_ids, "rules": hits})

    async def _assess(self) -> None:
        by_id = {a.alert_id: a for a in self.alerts}
        for batch in chunks(self.alerts, 5):
            res = await self.ask(ASSESS_SYS, str([{"alert_id": a.alert_id, "type": a.type, "baseline_level": a.level, "evidence": a.evidence,
                                                   "rules": [{"rule_id": r["rule_id"], "topic": r["topic"], "mo_ta": r["description"]} for r in a.rules]} for a in batch]))
            for it in (res or {}).get("items", []) if isinstance(res, dict) else []:
                a = by_id.get(it.get("alert_id"))
                if a and it.get("rationale"):
                    a.rationale, a.recommendation = str(it["rationale"]), str(it.get("recommendation") or "")
                    if it.get("level") in LEVELS and LEVELS.index(it["level"]) > LEVELS.index(a.level):  # AI chỉ được nâng cấp, không hạ cấp
                        a.level = it["level"]
        for a in self.alerts:
            if not a.rationale:
                _, why, rec = FALLBACK[a.type]
                ids = ", ".join(r["rule_id"] for r in a.rules[:2])
                a.rationale, a.recommendation = f"{why} (Thẻ luật tham chiếu: {ids}.)", rec

    def _add_project(self, typ, level, title, p, rows, evidence) -> None:
        a = RiskAlert(alert_id=f"AL-{len(self.alerts) + 1:03d}", type=typ, level=level, title=f"{p['project_id'] or p['project_key']}: {title}",
                      entities=[p["investor_name"]], record_ids=[r.record_id for r in rows], total_bn_vnd=round(p["committed_bn"], 4), evidence=evidence)
        self.alerts.append(a)
        for r in rows:
            r.add_flag("RISK_" + typ, title, self.id, "HIGH" if level in ("HIGH", "CRITICAL") else "WARN")

    # ---- Detector hồ sơ dự án ----
    def project_risks(self) -> None:
        gap_t = self.cfg["disb_progress_gap"]
        rows = {r.record_id: r for r in self.rc.dossier}
        pk_rows: dict[str, list] = defaultdict(list)
        for r in self.rc.dossier:
            pk_rows[r.project_key].append(r)
        for p in self.rc.indicators["projects"]:
            rs = pk_rows[p["project_key"]]
            name = p["project_name"]
            vio = [rows[v["record_id"]] for v in p["violations"] if v["record_id"] in rows]
            if p["unresolved_violations"]:
                bad = [v for v in p["violations"] if "chua khac phuc" in fold(v["remedy"])]
                pen = any("phat tien" in fold(v["penalty"]) for v in bad)
                self._add_project("UNRESOLVED_VIOLATION", "HIGH" if pen or p["unresolved_violations"] > 1 else "MEDIUM", "vi phạm chưa khắc phục", p,
                                  [rows[v["record_id"]] for v in bad if v["record_id"] in rows],
                                  f"{name}: " + "; ".join(f"{v['content']} ({v['date']}, {v['penalty']}, {v['remedy']})" for v in bad))
            if p["violations_count"] >= 2:
                self._add_project("REPEAT_VIOLATION", "LOW", f"{p['violations_count']} lần vi phạm", p, vio,
                                  f"{name}: " + "; ".join(f"{v['content']} ({v['date']}, {v['remedy']})" for v in p["violations"]))
            g = p["gap_disb_vs_progress"]
            if g is not None and g >= gap_t:
                self._add_project("DISB_AHEAD_OF_PROGRESS", "HIGH" if g >= 0.30 else "MEDIUM", f"giải ngân vượt tiến độ {g * 100:.1f} điểm %", p, [r for r in rs if r.kind in ("funding", "permit")],
                                  f"{name}: đã giải ngân {p['disb_rate'] * 100:.1f}% vốn cam kết ({p['disbursed_bn']:,.1f}/{p['committed_bn']:,.1f} tỷ VNĐ) trong khi tiến độ hoàn thành {p['progress_pct']:g}% (cập nhật {p['progress_date']}).")
            if p["jobs_added"] is not None and p["jobs_added"] < 0:
                self._add_project("JOBS_DECLINE", "LOW", "lao động giảm", p, [r for r in rs if r.kind == "permit"], f"{name}: {p['jobs_before']:g} → {p['jobs_now']:g} lao động.")
        seen = set()
        for iss in self.rc.validation:  # cờ HIGH cấp dự án từ A03/A04
            code = iss.get("code")
            if code in ("DISB_BEFORE_PERMIT", "DISB_BEFORE_APPROVAL", "DISB_GT_COMMIT", "IDENTITY_TAX_MISMATCH") and iss.get("severity") == "HIGH":
                ids = iss.get("record_ids") or [x for x in str(iss.get("record_id", "")).split(",") if x]
                key = (code, tuple(ids))
                if key in seen or not ids or ids[0] not in rows:
                    continue
                seen.add(key)
                first = rows[ids[0]]
                p = next((x for x in self.rc.indicators["projects"] if x["project_key"] == first.project_key), None)
                if p:
                    self._add_project(code, "HIGH", {"DISB_BEFORE_PERMIT": "giải ngân trước cấp phép", "DISB_BEFORE_APPROVAL": "giải ngân trước phê duyệt", "DISB_GT_COMMIT": "giải ngân vượt cam kết",
                                                     "IDENTITY_TAX_MISMATCH": "MST không thống nhất"}[code], p, [rows[i] for i in ids if i in rows], iss["message"])

    async def run(self) -> None:
        master = self.rc.master
        self.structuring(master)
        self.circular(master)
        await self.outliers(master)
        self.disbursement(master)
        if self.rc.dossier and self.rc.indicators:
            self.project_risks()
        self.log("info", f"Phát hiện {len(self.alerts)} cảnh báo: " + ", ".join(f"{t}={sum(a.type == t for a in self.alerts)}" for t in QUERY))
        await self._retrieve()
        await self._assess()
        self.alerts.sort(key=lambda a: (-LEVELS.index(a.level), a.alert_id))
        self.rc.alerts = self.alerts
        self.in_count, self.out_count = len(master) + len(self.rc.dossier), len(self.alerts)
        self.note = f"{len(self.alerts)} cảnh báo ({sum(a.level in ('HIGH', 'CRITICAL') for a in self.alerts)} cấp cao)"
