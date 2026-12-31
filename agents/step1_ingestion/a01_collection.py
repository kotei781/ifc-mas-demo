"""A01 - Data Collection [PRIORITY 1 / HEAVY MCP LOOP]: quét động N cơ quan, đọc đa sheet/bảng Word, ánh xạ cột đồng nghĩa.
Nhận diện 2 loại bảng: (a) giao dịch/khoản vốn -> UnifiedRawRecord; (b) HỒ SƠ DỰ ÁN (cấp vốn / cấp phép-tiến độ-việc làm / vi phạm) -> DossierRow."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from rapidfuzz import fuzz

from core.dossier import AMOUNT_FIELDS as D_AMOUNT, DATE_FIELDS as D_DATE, DossierRow, NUM_FIELDS as D_NUM, TEXT_FIELDS as D_TEXT, detect_kind, map_columns as map_dossier, norm_tax
from core.schema import UnifiedRawRecord
from core.state import BaseAgent
from core.utils import fold, to_float

AMOUNT_FIELDS = ("amount", "committed_amount", "disbursed_amount")
TEXT_FIELDS = ("entity_name", "counterparty", "project_name", "category_hint", "description", "site", "tx_id")
TOTAL_RE = re.compile(r"^(tong cong|tong|tong so|cong|total|grand total)$")
MAP_SYS = ("Bạn là chuyên gia chuẩn hóa dữ liệu báo cáo tài chính Việt Nam. Cho tên cột của một sheet và vài dòng mẫu, "
           "hãy ánh xạ MỖI cột sang đúng một trường chuẩn hoặc null. Chỉ trả JSON: {\"mapping\": {\"<tên cột>\": \"<trường|null>\"}}.")
EXTRACT_SYS = ("Trích xuất các giao dịch/khoản vốn từ văn bản báo cáo tiếng Việt thành JSON: "
               "{\"records\":[{\"entity_name\",\"counterparty\",\"description\",\"category_hint\",\"amount\"(số),\"unit\"(vd 'tỷ VNĐ'),\"date\",\"site\"}]}. "
               "Không bịa số liệu; thiếu thì để null.")


class A01Collection(BaseAgent):
    id = "A01"

    def __init__(self, rc) -> None:
        super().__init__(rc)
        self.syn: dict[str, list[str]] = rc.settings["column_synonyms"]
        self.fuzzy = rc.settings["thresholds"]["fuzzy"]
        self.n = 0
        self.nd = 0

    # ---- ánh xạ cột ----
    def _score(self, header: str) -> tuple[str, float]:
        fk = fold(re.sub(r"\([^)]*\)", " ", header))
        best = ("", 0.0)
        for field, words in self.syn.items():
            for w in words:
                if fk == w:
                    s = 1.0
                elif re.search(rf"\b{re.escape(w)}\b", fk) and len(w) >= 6:
                    s = 0.85 + min(0.1, len(w) / 200)
                else:
                    r = fuzz.ratio(fk, w) / 100
                    s = r if r >= self.fuzzy else 0.0
                if s > best[1]:
                    best = (field, s)
        return best

    def map_columns(self, cols: list[str]) -> dict[str, tuple[str, float]]:
        cand = sorted(((c, *self._score(c)) for c in cols), key=lambda x: -x[2])
        used: dict[str, tuple[str, float]] = {}
        out: dict[str, tuple[str, float]] = {}
        for col, field, sc in cand:
            if field and sc >= self.fuzzy and field not in used:
                used[field] = (col, sc)
                out[col] = (field, sc)
        return out

    async def _confirm_with_ai(self, sheet: dict, mapping: dict[str, tuple[str, float]], syn: Optional[dict] = None) -> dict[str, tuple[str, float]]:
        syn = syn or self.syn
        if not self.ai_ready():
            return mapping
        sample = sheet["rows"][:3]
        user = (f"Trường chuẩn: {', '.join(syn)}\nSheet: {sheet['name']}\nCột: {sheet['columns']}\n"
                f"Ánh xạ tạm: { {c: f for c, (f, _) in mapping.items()} }\nDòng mẫu: {sample}")
        res = await self.ask(MAP_SYS, user)
        if not isinstance(res, dict) or not isinstance(res.get("mapping"), dict):
            return mapping
        strong = {f for f, s in mapping.values() if s >= 0.95}
        for col, field in res["mapping"].items():
            if col not in sheet["columns"] or field not in syn or field in strong or (col in mapping and mapping[col][1] >= 0.95):
                continue
            if mapping.get(col, ("", 0))[0] != field:
                self.log("info", f"AI chỉnh ánh xạ cột '{col}' → {field}")
            mapping = {c: v for c, v in mapping.items() if v[0] != field and c != col}
            mapping[col] = (field, 0.9)
        return mapping

    # ---- đọc sheet ----
    @staticmethod
    def _site(agency: str, file: str, given: str) -> str:
        if given:
            return given
        f = fold(agency + " " + file)
        return "TP.HCM" if ("hcm" in f or "ho chi minh" in f) else ("Đà Nẵng" if "da nang" in f else "")

    def _sheet(self, agency: str, file: str, sh: dict, mapping: dict[str, tuple[str, float]]):
        recs, totals = [], []
        units = {c: (m.group(1) if (m := re.search(r"\(([^)]*)\)", c)) and "%" not in m.group(1) else "") for c in sh["columns"]}
        for idx, row in enumerate(sh["rows"], 1):
            texts = [fold(v) for v in row.values() if isinstance(v, str)]
            if any(TOTAL_RE.match(t) for t in texts):
                for col, (field, _) in mapping.items():
                    if field in AMOUNT_FIELDS and (v := to_float(row.get(col))) is not None:
                        totals.append({"source_agency": agency, "source_file": file, "source_sheet": sh["name"],
                                       "field": field, "value_raw": v, "unit": units.get(col, "")})
                continue
            vals = {f: row.get(c) for c, (f, _) in mapping.items()}
            if not any(vals.get(k) not in (None, "") for k in ("entity_name", "amount", "committed_amount", "disbursed_amount", "growth_pct", "jobs")):
                continue
            self.n += 1
            rec = UnifiedRawRecord(record_id=f"R{self.n:05d}", source_agency=agency, source_file=file, source_sheet=sh["name"], row_index=idx)
            for f in TEXT_FIELDS:
                setattr(rec, f, str(vals.get(f) or "").strip())
            rec.site = self._site(agency, file, rec.site)
            row_unit = str(vals.get("unit_col") or "").strip()
            for f in AMOUNT_FIELDS:
                raw = vals.get(f)
                if raw in (None, ""):
                    continue
                num = to_float(raw)
                if num is None:
                    rec.add_flag("AMOUNT_NONNUMERIC", f"Giá trị '{raw}' ở trường {f} không phải số", self.id)
                    continue
                setattr(rec, f, num)
                col = next(c for c, (ff, _) in mapping.items() if ff == f)
                rec.units[f] = row_unit or units.get(col, "")
            rec.growth_pct, rec.jobs = to_float(vals.get("growth_pct")), to_float(vals.get("jobs"))
            rec.date_raw = "" if vals.get("date") in (None, "") else str(vals["date"])
            rec.extra = {c: str(row[c])[:80] for c in sh["columns"] if c not in mapping and row.get(c) not in (None, "")}
            recs.append(rec)
        return recs, totals

    async def _from_text(self, agency: str, file: str, text: str) -> list[UnifiedRawRecord]:
        res = await self.ask(EXTRACT_SYS, text[:12000])
        rows = (res or {}).get("records", []) if isinstance(res, dict) else []
        out = []
        for i, r in enumerate(rows, 1):
            self.n += 1
            rec = UnifiedRawRecord(record_id=f"R{self.n:05d}", source_agency=agency, source_file=file, source_sheet="Văn bản", row_index=i,
                                   entity_name=str(r.get("entity_name") or ""), counterparty=str(r.get("counterparty") or ""),
                                   description=str(r.get("description") or ""), category_hint=str(r.get("category_hint") or ""),
                                   site=self._site(agency, file, str(r.get("site") or "")), date_raw=str(r.get("date") or ""))
            if (a := to_float(r.get("amount"))) is not None:
                rec.amount, rec.units["amount"] = a, str(r.get("unit") or "")
            out.append(rec)
        return out

    # ---- Hồ sơ dự án ----
    def _dossier_sheet(self, data: dict, fidx: int, sidx: int, sh: dict, mapping: dict[str, tuple[str, float]], kind: str) -> int:
        meta, file = data.get("meta") or {}, data["file"]
        provider = meta.get("provider") or data["agency"]
        title = meta.get("title") or Path(file).stem
        form_id = f"F{fidx}-T{sidx}"
        cmap = {c: f for c, (f, _) in mapping.items()}
        units = {c: (m.group(1) if (m := re.search(r"\(([^)]*)\)", c)) and "%" not in m.group(1) else "") for c in sh["columns"]}
        n = 0
        for idx, row in enumerate(sh["rows"], 1):
            if any(TOTAL_RE.match(fold(v)) for v in row.values() if isinstance(v, str)):
                continue
            vals = {f: row.get(c) for c, f in cmap.items()}
            if all(v in (None, "") for v in vals.values()):
                continue
            self.nd += 1
            r = DossierRow(record_id=f"D{self.nd:05d}", kind=kind, form_id=form_id, source_agency=provider, source_title=title,
                           source_file=file, row_index=idx, raw={c: row.get(c) for c in sh["columns"]})
            for f in D_TEXT + D_DATE:
                setattr(r, f, str(vals.get(f) or "").strip())
            r.tax_id = norm_tax(r.tax_id)
            for f in D_AMOUNT + D_NUM:
                if vals.get(f) in (None, ""):
                    continue
                num = to_float(vals[f])
                if num is None:
                    r.add_flag("AMOUNT_NONNUMERIC", f"Giá trị '{vals[f]}' ở trường {f} không phải số", self.id)
                    continue
                setattr(r, f, num)
                if f in D_AMOUNT:
                    r.units[f] = units.get(next(c for c, ff in cmap.items() if ff == f), "")
            self.rc.dossier.append(r)
            n += 1
        self.rc.forms.append({"form_id": form_id, "source_title": title, "provider": provider, "as_of": meta.get("as_of", ""), "disclaimers": meta.get("disclaimers", []),
                              "notes": meta.get("notes", []) if sidx == 1 else [], "caption": sh.get("caption") or sh["name"], "scope": sh.get("scope", ""),
                              "kind": kind, "columns": sh["columns"], "colmap": cmap, "file": file})
        return n

    async def run(self) -> None:
        listing = await self.mcp("list_sources")
        files = listing["files"]
        if only := set(self.rc.params.get("only_files") or []):
            files = [f for f in files if f["file"] in only]
        agencies = sorted({f["agency"] for f in files})
        self.log("info", f"Quét {len(files)} file từ {len(agencies)} cơ quan: {', '.join(agencies)}", {"files": [f["file"] for f in files]})
        for fidx, f in enumerate(files, 1):
            data = await self.mcp("read_source", file=f["file"])
            agency = data["agency"]
            sheets = data["sheets"]
            if not sheets and data["text"].strip():
                if len(re.findall(r"\d[\d.,]*", data["text"])) < 8:
                    self.log("info", f"{agency}: văn bản không chứa số liệu (có thể là tài liệu yêu cầu/hướng dẫn) → bỏ qua")
                    continue
                got = await self._from_text(agency, f["file"], data["text"])
                self.rc.records += got
                self.log("info", f"{agency} · văn bản tự do → {len(got)} bản ghi (AI trích xuất)")
                continue
            sidx = 0
            for sh in sheets:
                dmap = map_dossier(sh["columns"])
                kind = detect_kind({fl for fl, _ in dmap.values()})
                if kind:
                    sidx += 1
                    if len(dmap) < len(sh["columns"]):
                        dmap = await self._confirm_with_ai(sh, dmap, self.rc.settings["dossier_columns"])
                    n = self._dossier_sheet(data, fidx, sidx, sh, dmap, kind)
                    self.log("info", f"{(data.get('meta') or {}).get('provider') or agency} · {sh['name']}: HỒ SƠ DỰ ÁN ({kind}) {n} dòng, "
                             f"ánh xạ {len(dmap)}/{len(sh['columns'])} cột", {"mapping": {c: v[0] for c, v in dmap.items()}})
                    continue
                mapping = await self._confirm_with_ai(sh, self.map_columns(sh["columns"]))
                recs, totals = self._sheet(agency, f["file"], sh, mapping)
                self.rc.records += recs
                self.rc.declared_totals += totals
                unmapped = [c for c in sh["columns"] if c not in mapping]
                self.log("info", f"{agency} · {sh['name']}: {len(recs)} bản ghi, {len(totals)} dòng tổng khai báo"
                         + (f", cột chưa ánh xạ: {unmapped}" if unmapped else ""),
                         {"mapping": {c: v[0] for c, v in mapping.items()}})
        self.in_count = len(files)
        self.out_count = len(self.rc.records) + len(self.rc.dossier)
        self.note = f"{len(agencies)} cơ quan · {len(files)} file" + (f" · {len(self.rc.dossier)} dòng hồ sơ dự án" if self.rc.dossier else "")
        if not self.rc.records and not self.rc.dossier:
            raise RuntimeError("Không đọc được bản ghi nào. Hãy nạp file Excel/Word hoặc chạy generate_mock_excel.py")
