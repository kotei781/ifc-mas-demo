"""Server AI giả lập (OpenAI-compatible + Gemini REST) để thử luồng AI không cần key thật.
Chạy:  python tests/fake_ai.py   (cổng 9101)
 - Local AI: Base URL http://127.0.0.1:9101/v1
 - Gemini:   key bắt đầu bằng 'rate' -> 429, 'dead' -> 403, còn lại -> 200 (đặt GEMINI_BASE trỏ về đây khi test)"""
import json, re, sys
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()


def answer(system: str, user: str) -> str:
    if "ánh xạ MỖI cột" in system:
        return json.dumps({"mapping": {}})
    if "phân loại bản ghi" in system:
        ids = re.findall(r"R\d{5}", user)
        return json.dumps({"items": [{"id": i, "pillar": "FDI_QUY", "confidence": 0.7} for i in ids]})
    if "cặp tên tổ chức" in system:
        n = len(re.findall(r"(?m)^\d+\.", user))
        return json.dumps({"pairs": [{"i": i, "same": False} for i in range(n)]})
    if "cùng một khoản vốn" in system:
        return json.dumps({"pairs": []})
    if "chuyên viên phòng chống rửa tiền" in system:
        return json.dumps({"items": [{"alert_id": a, "level": "CRITICAL" if i == 0 else "LOW", "rationale": f"[AI giả lập] Cảnh báo {a} cần thẩm định theo thẻ luật đã trích dẫn.",
                                      "recommendation": "Chuyên viên rà soát hồ sơ gốc."} for i, a in enumerate(dict.fromkeys(re.findall(r"AL-\d{3}", user)))]})
    if "soạn báo cáo hành chính" in system and '"draft"' in user:  # diễn đạt lại nhận xét: giữ nguyên, riêng 'overall' cố ý chèn số sai để thử bộ kiểm tra
        d = json.loads(user)["draft"]
        out = {k: [("[AI] " + t) for t in v] for k, v in d.items()}
        if "overall" in out:
            out["overall"] = ["[AI] Có 12345 cảnh báo nghiêm trọng."]
        return json.dumps(out, ensure_ascii=False)
    if "soạn báo cáo hành chính" in system:
        return json.dumps({"overview": ["[AI giả lập] Tổng quan: dữ liệu được hợp nhất từ nhiều cơ quan."], "conclusion": ["[AI giả lập] Kiến nghị rà soát các cảnh báo cấp cao."]})
    if "THẺ LUẬT JSON" in system:
        return json.dumps([{"rule_id": "TEST-D1", "topic": "Quy định thử nghiệm", "legal_terms": ["quy định thử nghiệm"], "business_synonyms": ["luật mẫu", "quy tắc test"],
                            "soft_threshold": 0.5, "description": "Thẻ luật sinh từ AI giả lập.", "source_ref": "Fake AI"}])
    return "{}"


@app.get("/v1/models")
def models():
    return {"data": [{"id": "fake-local-1"}, {"id": "fake-local-2"}]}


@app.post("/v1/chat/completions")
async def chat(req: Request):
    b = await req.json()
    sysm, usr = b["messages"][0]["content"], b["messages"][1]["content"]
    return {"choices": [{"message": {"content": answer(sysm, usr)}}], "usage": {"total_tokens": 321}}


@app.get("/v1beta/models")
def gmodels(req: Request):
    k = req.headers.get("x-goog-api-key", "")
    if k.startswith("dead"):
        return JSONResponse({"error": "invalid"}, 403)
    return {"models": [{"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                       {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]}]}


@app.post("/v1beta/models/{m}:generateContent")
async def gen(m: str, req: Request):
    k = req.headers.get("x-goog-api-key", "")
    if k.startswith("rate"):
        return JSONResponse({"error": "quota"}, 429)
    if k.startswith("dead"):
        return JSONResponse({"error": "invalid"}, 403)
    b = await req.json()
    text = answer(b["systemInstruction"]["parts"][0]["text"], b["contents"][0]["parts"][0]["text"])
    return {"candidates": [{"content": {"parts": [{"text": text}]}}], "usageMetadata": {"totalTokenCount": 123}}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 9101, log_level="warning")
