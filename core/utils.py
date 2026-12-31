"""Tiện ích dùng chung: chuẩn hóa tiếng Việt, số, ngày, đơn vị tiền, embedding nhẹ."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import unicodedata
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
import yaml
from unidecode import unidecode

BASE_DIR = Path(os.environ.get("IFC_BASE_DIR") or Path(__file__).resolve().parents[1])


@lru_cache(maxsize=1)
def load_settings() -> dict:
    with open(BASE_DIR / "config" / "settings.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def nfc(s: Any) -> str:
    return unicodedata.normalize("NFC", str(s)) if s is not None else ""


def fold(s: Any) -> str:
    """Bỏ dấu, chữ thường, chỉ giữ a-z0-9 và % -> khóa đối sánh."""
    t = unidecode(nfc(s)).lower()
    t = re.sub(r"[^a-z0-9%\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_LEGAL = [
    "cong ty trach nhiem huu han", "cong ty co phan", "cong ty tnhh", "cong ty cp", "cty tnhh", "cty cp",
    "thuong mai co phan", "joint stock company", "co ltd", "cong ty", "cty", "ctcp", "tnhh", "jsc", "ltd",
    "tmcp", "company", "corp", "inc",
]
_LEGAL_RE = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, _LEGAL), key=len, reverse=True)) + r")\b")


def entity_key(name: Any) -> str:
    """Khóa thực thể: bỏ dấu + bỏ hậu tố pháp lý (Công ty CP/TNHH/JSC...)."""
    return re.sub(r"\s+", " ", _LEGAL_RE.sub(" ", fold(name))).strip()


def short_hash(s: str) -> str:
    return f"{zlib.crc32(s.encode('utf-8')) & 0xFFFFFFFF:08x}"


def chunks(seq: list, n: int) -> Iterable[list]:
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


# ---------- số & đơn vị ----------
def to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, np.integer, np.floating)):
        f = float(v)
        return None if np.isnan(f) else f
    s = str(v).strip().replace("\u00a0", "").replace(" ", "").replace("%", "")
    if not s or not re.search(r"\d", s):
        return None
    s = re.sub(r"[^\d,.\-]", "", s)
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        s = s.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    elif "." in s and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def unit_to_bn(unit: str, fx: Optional[float] = None) -> Optional[float]:
    """Hệ số quy đổi từ đơn vị ghi trong báo cáo sang tỷ VNĐ. None nếu không nhận ra."""
    fx = fx or load_settings()["currency"]["fx_usd_vnd"]
    f = fold(unit)
    if not f or "%" in f:
        return None
    toks = f.split()
    usd = "usd" in toks or "do la" in f or "us" in toks
    if "nghin ty" in f or "ngan ty" in f:
        scale = 1e12
    elif "ty" in toks or "billion" in toks or "bn" in toks:
        scale = 1e9
    elif "trieu" in toks or "million" in toks or "mn" in toks:
        scale = 1e6
    elif "nghin" in toks or "ngan" in toks or "thousand" in toks:
        scale = 1e3
    elif usd or any(t in toks for t in ("vnd", "dong", "d", "vn")):
        scale = 1.0
    else:
        return None
    return scale * (fx if usd else 1.0) / 1e9


def parse_date(v: Any) -> tuple[str, str]:
    """Trả (ISO yyyy-mm-dd | '', ghi chú định dạng)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return "", "missing"
    if isinstance(v, dt.datetime):
        return v.date().isoformat(), "ok"
    if isinstance(v, dt.date):
        return v.isoformat(), "ok"
    if isinstance(v, (int, float)):
        if 20000 < v < 80000:
            return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat(), "excel_serial"
        return "", "invalid"
    s = str(v).strip()

    def mk(y, m, d, note):
        try:
            return dt.date(int(y), int(m), int(d)).isoformat(), note
        except ValueError:
            return "", "invalid"

    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?", s):
        return mk(m[1], m[2], m[3], "ok")
    if m := re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})", s):
        return mk(m[3], m[2], m[1], "dmy")
    if m := re.fullmatch(r"(\d{1,2})[/\-.](\d{4})", s):
        return mk(m[2], m[1], 1, "month_only")
    f = fold(s)
    if m := re.fullmatch(r"(?:q|quy)\s*([1-4])\s*[/\-. ]\s*(\d{4})", f):
        return mk(m[2], (int(m[1]) - 1) * 3 + 1, 1, "quarter")
    if m := re.fullmatch(r"(?:t|thang)\s*(\d{1,2})\s*[/\-. ]\s*(\d{4})", f):
        return mk(m[2], m[1], 1, "month_only")
    return "", "invalid"


# ---------- embedding nhẹ (feature hashing, cosine) ----------
def hash_embed(text: str, dim: int = 512) -> np.ndarray:
    f = fold(text)
    words = f.split()
    vec = np.zeros(dim, dtype=np.float32)
    feats = [(w, 1.0) for w in words] + [(a + "_" + b, 0.8) for a, b in zip(words, words[1:])]
    padded = f" {f} "
    feats += [(padded[i:i + 3], 0.35) for i in range(max(0, len(padded) - 2))]
    for tok, w in feats:
        vec[zlib.crc32(tok.encode()) % dim] += w
    n = np.linalg.norm(vec)
    return vec / n if n else vec


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))  # đã L2-normalize


def jdump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def vn_num(x, d: int = 1) -> str:
    """Định dạng số kiểu Việt Nam: 1.234,5"""
    if x is None:
        return "—"
    return f"{x:,.{d}f}".replace(",", "§").replace(".", ",").replace("§", ".")


def vn_date(iso: str) -> str:
    """yyyy-mm-dd -> dd/mm/yyyy (rỗng nếu không hợp lệ)."""
    try:
        return dt.date.fromisoformat(iso).strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return iso or ""
