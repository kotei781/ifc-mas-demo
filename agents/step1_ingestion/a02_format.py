"""A02 - Format Compliance [LIGHT]: chuẩn hóa ngày (ISO) và quy đổi mọi đơn vị tiền về tỷ VNĐ."""
from __future__ import annotations

from collections import Counter

from core.dossier import normalize as normalize_dossier
from core.state import BaseAgent
from core.utils import parse_date, unit_to_bn

TARGET = {"amount": "amount_bn_vnd", "committed_amount": "committed_bn_vnd", "disbursed_amount": "disbursed_bn_vnd"}


class A02Format(BaseAgent):
    id = "A02"

    def _convert(self, value: float, unit: str):
        k = unit_to_bn(unit)
        if k is not None:
            return round(value * k, 6), None
        return round(value, 6), ("UNIT_UNKNOWN" if unit else "UNIT_ASSUMED")  # giả định đã là tỷ VNĐ

    async def run(self) -> None:
        stats: Counter = Counter()
        for r in self.rc.records:
            iso, note = parse_date(r.date_raw)
            r.date = iso
            if note in ("missing", "invalid"):
                r.add_flag("DATE_" + note.upper(), f"Ngày '{r.date_raw}' {'trống' if note == 'missing' else 'không hợp lệ'}", self.id)
            elif note != "ok":
                r.add_flag("DATE_FORMAT", f"Ngày '{r.date_raw}' ({note}) đã chuẩn hóa → {iso}", self.id, "INFO")
            stats[note] += 1
            for f, tgt in TARGET.items():
                if (v := getattr(r, f)) is None:
                    continue
                val, bad = self._convert(v, r.units.get(f, ""))
                setattr(r, tgt, val)
                if bad:
                    r.add_flag(bad, f"Đơn vị '{r.units.get(f, '')}' của {f}: giả định tỷ VNĐ", self.id)
                    stats[bad] += 1
            r.value_bn_vnd = next((x for x in (r.amount_bn_vnd, r.disbursed_bn_vnd, r.committed_bn_vnd) if x is not None), None)
        for t in self.rc.declared_totals:
            t["value_bn_vnd"], _ = self._convert(t["value_raw"], t.get("unit", ""))
        if self.rc.dossier:  # hồ sơ dự án: ngày -> ISO, đồng/triệu/tỷ/USD -> tỷ VNĐ
            ds = normalize_dossier(self.rc.dossier)
            stats.update({"hs_" + k: v for k, v in ds.items()})
            stats["UNIT_ASSUMED"] += ds.get("unit_assumed", 0)
            stats["invalid"] += ds.get("date_invalid", 0)
            self.log("info", f"Hồ sơ dự án: {ds.get('rows', 0)} dòng, {ds.get('date_reformatted', 0)} ngày được định dạng lại, {ds.get('date_invalid', 0)} ngày lỗi", ds)
        self.log("info", "Chuẩn hóa ngày/đơn vị xong", dict(stats))
        self.in_count = self.out_count = len(self.rc.records) + len(self.rc.dossier)
        self.note = f"{stats['UNIT_ASSUMED'] + stats['UNIT_UNKNOWN']} cảnh báo đơn vị · {stats['invalid'] + stats['missing']} ngày lỗi"
