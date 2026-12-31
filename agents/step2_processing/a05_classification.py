"""A05 - Data Classification [PRIORITY 2 / HEAVY MCP LOOP]: gắn nhãn 5 trụ cột + chuẩn hóa thực thể (canonical_entity_id).\nHồ sơ dự án: phân kênh vốn (tín dụng / thị trường vốn) từ cấu trúc hồ sơ, khóa đơn vị đầu tư theo mã số thuế."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from rapidfuzz import fuzz, process

from core.dossier import channel_of, entity_id
from core.state import BaseAgent, slim
from core.utils import chunks, entity_key, fold, short_hash

PILLAR_SYS = ("Bạn phân loại bản ghi dữ liệu kinh tế thực của Trung tâm tài chính quốc tế Việt Nam vào đúng 1 trong 5 trụ cột: {pillars}. "
              "Trả JSON: {{\"items\":[{{\"id\":\"<record_id>\",\"pillar\":\"<mã trụ cột>\",\"confidence\":0-1}}]}}.")
ENTITY_SYS = ("Cho các cặp tên tổ chức tại Việt Nam, xác định hai tên có chỉ CÙNG MỘT pháp nhân không (viết tắt, bỏ dấu, tiếng Anh/Việt, "
              "khác hậu tố CTCP/TNHH). Tên khác nhau ở từ định danh (vd Bình Minh ≠ Bình An) là KHÁC. "
              "Trả JSON: {\"pairs\":[{\"i\":<số thứ tự>,\"same\":true|false}]}.")


class _UF:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        self.p[self.find(a)] = self.find(b)


class A05Classification(BaseAgent):
    id = "A05"

    # ---------- Trụ cột ----------
    def _score(self, r) -> dict[str, float]:
        P = self.rc.settings["pillars"]
        sheet, cat, desc = (f" {fold(x)} " for x in (r.source_sheet, r.category_hint, r.description + " " + r.project_name))
        sc = {k: 0.0 for k in P}
        for k, v in P.items():
            for kw in v["keywords"]:
                sc[k] += 3 * (f" {kw} " in sheet) + 2 * (f" {kw} " in cat) + 1 * (f" {kw} " in desc)
        sc["TANG_TRUONG"] += 3 * (r.growth_pct is not None)
        sc["DU_AN_VIEC_LAM"] += 3 * (r.jobs is not None)
        sc["GIAI_NGAN"] += 3 * (r.disbursed_amount is not None)
        return sc

    async def _pillars(self) -> None:
        P = self.rc.settings["pillars"]
        weak = []
        for r in self.rc.records:
            sc = self._score(r)
            (k1, v1), (_, v2) = sorted(sc.items(), key=lambda x: -x[1])[:2]
            r.pillar, r.pillar_conf = (k1, round(v1 / (v1 + v2), 2)) if v1 > 0 else ("UNCLASSIFIED", 0.0)
            if v1 < 3 or r.pillar_conf < 0.6:
                weak.append(r)
        self.log("info", f"Phân loại luật từ khóa: {len(self.rc.records) - len(weak)} chắc chắn, {len(weak)} cần AI xác nhận")
        if not weak:
            return
        by_id, fixed = {r.record_id: r for r in weak}, 0
        sys_p = PILLAR_SYS.format(pillars="; ".join(f"{k} = {v['label']}" for k, v in P.items()))
        for batch in chunks(weak, 20):
            res = await self.ask(sys_p, str([{"id": r.record_id, "sheet": r.source_sheet, "loai": r.category_hint, "noi_dung": r.description,
                                              "du_an": r.project_name, "don_vi": r.entity_name} for r in batch]))
            for it in (res or {}).get("items", []) if isinstance(res, dict) else []:
                r = by_id.get(str(it.get("id")))
                if r and it.get("pillar") in P:
                    r.pillar, r.pillar_conf, fixed = it["pillar"], float(it.get("confidence") or 0.7), fixed + 1
        for r in weak:
            if r.pillar == "UNCLASSIFIED" or r.pillar_conf < 0.6:
                r.add_flag("LOW_CONF_PILLAR", f"Phân loại trụ cột độ tin cậy thấp ({r.pillar}, {r.pillar_conf})", self.id, "INFO")
        self.log("info", f"AI xác nhận/sửa {fixed} bản ghi")

    # ---------- Thực thể ----------
    async def _entities(self) -> None:
        aliases = self.rc.settings["entity_aliases"]
        names = Counter(n for r in self.rc.records for n in (r.entity_name, r.counterparty) if n)
        key_of, canon_alias = {}, {}
        for n in names:
            f = fold(n)
            hit = next((c for c, al in aliases.items() if any(re.search(rf"\b{re.escape(a)}\b", f) for a in al)), None)
            key_of[n] = fold(hit) if hit else (entity_key(n) or f)
            if hit:
                canon_alias[key_of[n]] = hit
        freq = Counter()
        for n, c in names.items():
            freq[key_of[n]] += c
        keys, uf, ambiguous = [k for k, _ in freq.most_common()], _UF(), []
        for k in keys:
            uf.find(k)
            for other, score, _ in process.extract(k, keys, scorer=fuzz.token_sort_ratio, score_cutoff=self.cfg["fuzzy"] * 100, limit=6):
                if other == k or k in canon_alias or other in canon_alias:
                    continue
                if score >= self.cfg["entity_merge"] * 100:
                    uf.union(k, other)
                elif (other, k) not in ambiguous:
                    ambiguous.append((k, other))
        llm_merged = 0
        if ambiguous and self.ai_ready():
            for batch in chunks(ambiguous, 15):
                res = await self.ask(ENTITY_SYS, "\n".join(f"{i}. «{a}» ~ «{b}»" for i, (a, b) in enumerate(batch)))
                for p in (res or {}).get("pairs", []) if isinstance(res, dict) else []:
                    if p.get("same") is True and isinstance(p.get("i"), int) and 0 <= p["i"] < len(batch):
                        uf.union(*batch[p["i"]])
                        llm_merged += 1
        members: dict[str, Counter] = defaultdict(Counter)
        for n, c in names.items():
            members[uf.find(key_of[n])][n] += c
        cid, cname = {}, {}
        for root, cnt in members.items():
            alias_name = next((canon_alias[k] for k in {key_of[n] for n in cnt} if k in canon_alias), None)
            for n in cnt:
                cid[n], cname[n] = "ENT-" + short_hash(root)[:6].upper(), alias_name or cnt.most_common(1)[0][0]
        for r in self.rc.records:
            r.canonical_entity_id, r.canonical_entity_name = cid.get(r.entity_name, ""), cname.get(r.entity_name, r.entity_name)
            r.canonical_counterparty_id = cid.get(r.counterparty, "")
        merged = {r: c for r, c in members.items() if len(c) > 1}
        self.log("info", f"Chuẩn hóa thực thể: {len(names)} tên → {len(members)} canonical_entity_id "
                 f"({len(merged)} cụm gộp; {len(ambiguous)} cặp mơ hồ, AI gộp {llm_merged})",
                 {"examples": [list(c)[:4] for c in list(merged.values())[:6]]})

    async def _dossier(self) -> None:
        rows = self.rc.dossier
        amb = []
        for r in rows:
            r.canonical_entity_id = entity_id(r)
            if r.kind == "funding":
                r.channel = channel_of(r)
                if not r.channel:
                    amb.append(r)
        if amb:
            res = await self.ask("Phân loại kênh cấp vốn của từng dòng hồ sơ: credit (tín dụng ngân hàng) | capital_market (trái phiếu/cổ phiếu/chứng khoán) | other. "
                                 'Trả JSON: {"items":[{"id":"<record_id>","channel":"..."}]}.',
                                 str([{"id": r.record_id, "don_vi_cap_von": r.funder_name, "nguon": r.source_agency, "bang": r.source_title} for r in amb]))
            ch = {str(i.get("id")): i.get("channel") for i in (res or {}).get("items", [])} if isinstance(res, dict) else {}
            for r in amb:
                r.channel = ch.get(r.record_id) if ch.get(r.record_id) in ("credit", "capital_market", "other") else "other"
                r.add_flag("LOW_CONF_CHANNEL", f"Kênh vốn suy luận: {r.channel}", self.id, "INFO")
        for r in rows:
            r.pillar = {"credit": "VAY_VON", "capital_market": "FDI_QUY"}.get(r.channel, "GIAI_NGAN") if r.kind == "funding" else "DU_AN_VIEC_LAM"
        ents: dict[str, set] = defaultdict(set)
        for r in rows:
            if r.canonical_entity_id and r.investor_name:
                ents[r.canonical_entity_id].add(r.investor_name)
        self.log("info", f"Hồ sơ dự án: {len(rows)} dòng → kênh vốn {dict(Counter(r.channel for r in rows if r.kind == 'funding'))}; "
                 f"{len(ents)} đơn vị đầu tư (khóa theo MST), tên gọi khác nhau: {sum(len(v) > 1 for v in ents.values())}", {"pillars": dict(Counter(r.pillar for r in rows))})

    async def run(self) -> None:
        if self.rc.dossier:
            await self._dossier()
        if self.rc.records:
            await self._pillars()
            await self._entities()
            m = await self.mcp("calculate_excel_metrics", records_json=slim(self.rc.records), group_by="pillar")
            self.log("info", "Tổng theo trụ cột (MCP/pandas): " + "; ".join(f"{g['group']}: {g['n']} dòng, {g['sum']:,.2f} tỷ" for g in m["groups"]))
        self.in_count = self.out_count = len(self.rc.records) + len(self.rc.dossier)
        self.note = f"{len({r.pillar for r in self.rc.records} | {r.pillar for r in self.rc.dossier})} trụ cột · {len({r.canonical_entity_id for r in [*self.rc.records, *self.rc.dossier] if r.canonical_entity_id})} thực thể"
