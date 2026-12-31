"""MCP Server 2 - vifc_knowledge: kho Rule Card nén + Hybrid Rule Retrieval (vector nhẹ + fuzzy mờ + dung sai ±3%)."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

BASE = Path(os.environ.get("IFC_BASE_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(BASE))

import numpy as np  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402
from rapidfuzz import fuzz  # noqa: E402

from core.utils import cosine, fold, hash_embed, load_settings, nfc, short_hash  # noqa: E402

mcp = FastMCP("vifc_knowledge", log_level="WARNING")
SEED_NOTE = "SEED_MINH_HOA - cần đối chiếu/thay bằng văn bản gốc qua Ô Nạp Luật"


def _card(rid, topic, terms, syn, thr, desc, ref=SEED_NOTE):
    return {"rule_id": rid, "topic": topic, "legal_terms": terms, "business_synonyms": syn,
            "soft_threshold": thr, "description": desc, "source_ref": ref}


SEED_RULES = [
    _card("AML-CASH-REPORT", "Báo cáo giao dịch tiền mặt giá trị lớn",
          ["giao dịch có giá trị lớn", "báo cáo giao dịch", "tiền mặt", "ngưỡng báo cáo"],
          ["thu chi tiền mặt", "nộp rút tiền mặt", "giao dịch quỹ", "tiền mặt lớn"], 0.4,
          "Giao dịch tiền mặt đạt/vượt ngưỡng phải báo cáo cơ quan chức năng. Ngưỡng 0,4 tỷ VNĐ chỉ là giá trị minh họa."),
    _card("AML-STRUCTURING", "Chia nhỏ giao dịch để tránh ngưỡng báo cáo",
          ["giao dịch đáng ngờ", "né tránh báo cáo", "chia nhỏ giao dịch"],
          ["tách lệnh", "giao dịch nhỏ lẻ liên tiếp", "dưới ngưỡng", "smurfing", "chia nhỏ dòng vốn"], 0.4,
          "Nhiều giao dịch sát dưới ngưỡng trong thời gian ngắn của cùng đối tượng là dấu hiệu đáng ngờ cần báo cáo."),
    _card("AML-CIRCULAR", "Luân chuyển vốn vòng tròn không có mục đích kinh tế rõ ràng",
          ["giao dịch đáng ngờ", "không có mục đích kinh tế rõ ràng", "dòng tiền quay vòng"],
          ["chuyển tiền qua lại", "vốn góp quay vòng", "round-tripping", "công ty sân sau", "chuyển vốn vòng tròn"], None,
          "Dòng vốn quay về chủ thể ban đầu qua các bên trung gian với giá trị xấp xỉ nhau cần được rà soát."),
    _card("AML-CDD", "Nhận biết khách hàng và chủ sở hữu hưởng lợi",
          ["nhận biết khách hàng", "chủ sở hữu hưởng lợi", "cập nhật thông tin khách hàng"],
          ["KYC", "xác minh danh tính", "chủ sở hữu thực sự", "hồ sơ khách hàng"], None,
          "Tổ chức báo cáo phải nhận biết, xác minh khách hàng và chủ sở hữu hưởng lợi; tăng cường với đối tượng rủi ro cao."),
    _card("AML-OUTLIER", "Giao dịch bất thường so với hồ sơ hoạt động",
          ["giao dịch bất thường", "phù hợp với hoạt động kinh doanh"],
          ["quy mô lớn bất thường", "giá trị đột biến", "vượt xa thông lệ", "ngoại lai"], None,
          "Giao dịch có quy mô vượt xa mặt bằng chung hoặc không phù hợp hồ sơ hoạt động cần được giám sát tăng cường."),
    _card("VIFC-REPORT", "Chế độ báo cáo số liệu của thành viên Trung tâm tài chính quốc tế",
          ["chế độ báo cáo", "thành viên trung tâm tài chính quốc tế", "cung cấp thông tin"],
          ["báo cáo định kỳ", "nộp số liệu", "đối chiếu số liệu giữa hai địa điểm", "TP.HCM Đà Nẵng"], None,
          "Số liệu báo cáo phải đầy đủ, thống nhất đơn vị và đối chiếu được giữa các bên công bố tại hai địa điểm."),
    _card("VIFC-DISB", "Giải ngân vốn đúng mục đích và tiến độ",
          ["giải ngân", "đúng mục đích", "tiến độ giải ngân"],
          ["giải ngân vượt cam kết", "tỷ lệ giải ngân", "thanh toán vốn", "vốn cam kết"], None,
          "Số vốn giải ngân không được vượt vốn đã cam kết/phê duyệt và phải đúng mục đích sử dụng."),
    _card("VIFC-PROJECT-COMPLIANCE", "Tuân thủ pháp luật và khắc phục vi phạm của dự án đầu tư",
          ["vi phạm", "xử lý vi phạm", "khắc phục vi phạm", "an toàn lao động", "chế độ báo cáo tiến độ"],
          ["chưa khắc phục", "vi phạm nhiều lần", "bị phạt tiền", "thi công sai thiết kế", "chậm báo cáo tiến độ", "tuân thủ"], None,
          "Chủ đầu tư phải tuân thủ quy định khi triển khai dự án và khắc phục vi phạm đúng hạn; vi phạm lặp lại hoặc chưa khắc phục cần được giám sát tăng cường."),
    _card("VIFC-PROCEDURE-TIME", "Thời hạn giải quyết thủ tục hành chính: cấp phép dự án và phê duyệt hồ sơ cấp vốn",
          ["thời hạn giải quyết", "thủ tục hành chính", "cấp phép đầu tư", "hồ sơ đầy đủ", "phê duyệt hồ sơ"],
          ["thời gian cấp phép", "thời gian phê duyệt", "số ngày xử lý hồ sơ", "hiệu quả quản lý thủ tục"], None,
          "Thời hạn tính từ ngày cơ quan nhận đủ hồ sơ hợp lệ đến ngày có kết quả; thời hạn cụ thể cần đối chiếu văn bản hiện hành."),
    _card("VIFC-PROJECT-DISB-CONDITION", "Điều kiện giải ngân theo tiến độ và giấy phép dự án",
          ["điều kiện giải ngân", "giải ngân theo tiến độ", "giấy phép đầu tư", "sử dụng vốn đúng mục đích"],
          ["giải ngân trước cấp phép", "giải ngân vượt tiến độ", "nghiệm thu khối lượng", "giải ngân sớm"], None,
          "Việc giải ngân phải gắn với giấy phép, khối lượng thực hiện/tiến độ và đúng mục đích; giải ngân vượt tiến độ cần được xác minh."),
    _card("VIFC-FX", "Giao dịch ngoại hối và dòng vốn đầu tư nước ngoài",
          ["ngoại hối", "vốn đầu tư nước ngoài", "chuyển vốn"],
          ["USD", "FDI", "vốn ngoại", "góp vốn nước ngoài", "ngoại tệ"], None,
          "Dòng vốn ngoại tệ/FDI phải minh bạch nguồn gốc, đúng quy định quản lý ngoại hối."),
]

_cache: dict = {"mtime": 0.0, "rules": [], "emb": None, "texts": []}


def _path() -> Path:
    return BASE / load_settings()["paths"]["knowledge"] / "rules_compact.json"


def _load() -> list[dict]:
    p = _path()
    if not p.exists():
        _save(SEED_RULES)
    else:  # bổ sung thẻ seed mới (nếu bản cũ chưa có), không ghi đè thẻ người dùng đã sửa
        cur = json.loads(p.read_text(encoding="utf-8"))["rules"]
        have = {r["rule_id"] for r in cur}
        add = [r for r in SEED_RULES if r["rule_id"] not in have]
        if add:
            _save(cur + add)
    if p.stat().st_mtime != _cache["mtime"]:
        rules = json.loads(p.read_text(encoding="utf-8"))["rules"]
        texts = [" ".join([r["topic"], *r["legal_terms"], *r["business_synonyms"], r.get("description", "")]) for r in rules]
        _cache.update(mtime=p.stat().st_mtime, rules=rules, texts=texts,
                      emb=np.vstack([hash_embed(t) for t in texts]) if rules else None)
    return _cache["rules"]


def _save(rules: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "rules": rules}, ensure_ascii=False, indent=1),
                 encoding="utf-8")


@mcp.tool()
def split_legal_text(raw_text: str, max_chars: int = 3500) -> str:
    """Tách văn bản luật thô theo Điều/Khoản (không cắt vụn giữa điều khoản) thành các khối để AI nén."""
    text = nfc(raw_text).replace("\r", "")
    parts = re.split(r"(?m)^(?=\s*Điều\s+\d+[a-z]?\s*[.:])", text)
    blocks: list[str] = []
    for part in (p.strip() for p in parts if p.strip()):
        if len(part) <= max_chars:
            blocks.append(part)
            continue
        cur = ""
        for seg in re.split(r"(?m)^(?=\s*\d+\.\s)", part):  # tách theo Khoản
            if cur and len(cur) + len(seg) > max_chars:
                blocks.append(cur.strip())
                cur = ""
            cur += seg
        if cur.strip():
            blocks.append(cur.strip())
    merged: list[str] = []
    for b in blocks:  # gom các điều ngắn liền kề
        if merged and len(merged[-1]) + len(b) < max_chars // 2:
            merged[-1] += "\n" + b
        else:
            merged.append(b)
    return json.dumps({"n_chars": len(text), "blocks": merged}, ensure_ascii=False)


@mcp.tool()
def upsert_rule_cards(cards_json: str, source_name: str = "") -> str:
    """Lưu/ghi đè Rule Card (rule_id trùng sẽ được thay) vào rules_compact.json và làm mới chỉ mục lai."""
    rules = {r["rule_id"]: r for r in _load()}
    added = replaced = 0
    for c in json.loads(cards_json):
        topic = nfc(c.get("topic", "")).strip()
        if not topic:
            continue
        rid = str(c.get("rule_id") or f"R-{short_hash(topic)[:6].upper()}").strip()
        thr = c.get("soft_threshold")
        card = {"rule_id": rid, "topic": topic,
                "legal_terms": [nfc(x) for x in c.get("legal_terms", []) if x],
                "business_synonyms": [nfc(x) for x in c.get("business_synonyms", []) if x],
                "soft_threshold": float(thr) if isinstance(thr, (int, float)) else None,
                "description": nfc(c.get("description", ""))[:600],
                "source_ref": nfc(c.get("source_ref") or source_name)}
        replaced += rid in rules
        added += rid not in rules
        rules[rid] = card
    _save(list(rules.values()))
    _load()
    return json.dumps({"added": added, "replaced": replaced, "total": len(rules)})


@mcp.tool()
def list_rules() -> str:
    """Liệt kê gọn các Rule Card hiện có."""
    return json.dumps([{"rule_id": r["rule_id"], "topic": r["topic"], "soft_threshold": r["soft_threshold"],
                        "source_ref": r.get("source_ref", "")} for r in _load()], ensure_ascii=False)


@mcp.tool()
def search_rules(query: str, amount_bn_vnd: float = 0.0, top_k: int = 3) -> str:
    """Hybrid Rule Retrieval: 0.45·cosine(vector nhẹ) + 0.40·fuzzy(unidecode+rapidfuzz≥0,75) + 0.15·dung sai số học ±3%."""
    rules = _load()
    if not rules:
        return json.dumps([])
    st = load_settings()["thresholds"]
    thr_f, tol = st["fuzzy"], st["tolerance"]
    q_fold, q_emb = fold(query), hash_embed(query)
    cos = np.clip(_cache["emb"] @ q_emb / 0.5, 0, 1)  # chuẩn hóa: cosine 0,5 ≈ khớp mạnh
    out = []
    for i, r in enumerate(rules):
        hits = []
        for kw in [*r["legal_terms"], *r["business_synonyms"], r["topic"]]:
            fk = fold(kw)
            if len(fk) >= 4 and (s := fuzz.partial_token_set_ratio(q_fold, fk) / 100) >= thr_f:
                hits.append((s, kw))
        fz = 0.0
        if hits:
            fz = min(1.0, max(h[0] for h in hits) * 0.85 + 0.05 * min(3, len(hits)))
        num, T = 0.0, r.get("soft_threshold")
        if T and amount_bn_vnd > 0:
            ratio = amount_bn_vnd / T
            num = 1.0 if abs(ratio - 1) <= tol else (0.6 if 1 - 0.20 <= ratio < 1 - tol else 0.0)
        score = 0.45 * float(cos[i]) + 0.40 * fz + 0.15 * num
        out.append({"rule_id": r["rule_id"], "topic": r["topic"], "score": round(score, 4), "cosine": round(float(cos[i]), 3),
                    "fuzzy": round(fz, 3), "numeric": num, "matched_terms": [h[1] for h in sorted(hits, reverse=True)[:4]],
                    "soft_threshold": T, "description": r["description"], "source_ref": r.get("source_ref", "")})
    out.sort(key=lambda x: -x["score"])
    top = out[:max(2, top_k)][:top_k] if top_k >= 2 else out[:top_k]
    for t in top:
        t["low_confidence"] = t["score"] < 0.15
    return json.dumps(top, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
