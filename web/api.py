"""FastAPI: REST cho Dashboard (không đăng nhập). Chạy pipeline nền, trả trạng thái/log theo thời gian thực (polling)."""
from __future__ import annotations

import asyncio
import csv
import io
import os
import re
import time
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.llm_client import AGENT_IDS, LLMRouter, LLMUnavailable
from core.state import PipelineState
from core.utils import BASE_DIR, load_settings
from host.mcp_client import McpHub
from host.orchestrator import Orchestrator, compress_rules

S = load_settings()
STORAGE, OUTPUTS, KB = (BASE_DIR / S["paths"][k] for k in ("storage", "outputs", "knowledge"))
PUBLIC_DEMO = os.getenv("IFC_PUBLIC_DEMO") == "1"
STATE = PipelineState()
ROUTER = LLMRouter()
ORCH = Orchestrator(BASE_DIR, ROUTER, STATE)
app = FastAPI(title="IFC-MAS Dashboard")
_task: Optional[asyncio.Task] = None


def _safe(name: str) -> str:
    return re.sub(r"[^\w\-. ()À-ỹ]", "_", Path(name).name).strip() or "file"


@app.get("/api/state")
def get_state(since: int = 0):
    return STATE.snapshot(since)


# ---------- Cấu hình AI ----------
class AIPatch(BaseModel):
    agents: List[str] = ["A01"]
    provider: Optional[str] = None
    keys: Optional[List[str]] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    local_model: Optional[str] = None


@app.get("/api/ai-config")
def ai_config():
    return {"agents": ROUTER.public_config(), "key_status": {a: ROUTER.key_status(a) for a in AGENT_IDS},
            "read_only": PUBLIC_DEMO}


@app.post("/api/ai-config")
def ai_config_set(p: AIPatch):
    if PUBLIC_DEMO:
        raise HTTPException(403, "Cấu hình AI đã bị khóa trên bản demo công khai")
    if p.provider not in (None, "gemini", "local"):
        raise HTTPException(400, "provider phải là 'gemini' hoặc 'local'")
    patch = p.model_dump(exclude={"agents"}, exclude_none=True)
    ROUTER.update_config(p.agents, patch)
    return ai_config()


class KeyCheck(BaseModel):
    keys: List[str]


@app.post("/api/ai/check-keys")
async def check_keys(p: KeyCheck):
    if PUBLIC_DEMO:
        raise HTTPException(403, "Kiểm tra key đã bị khóa trên bản demo công khai")
    return await ROUTER.check_keys(p.keys)


class LocalCheck(BaseModel):
    base_url: str


@app.post("/api/ai/local-models")
async def local_models(p: LocalCheck):
    if PUBLIC_DEMO:
        raise HTTPException(403, "Kết nối Local AI đã bị khóa trên bản demo công khai")
    try:
        return {"models": await ROUTER.local_models(p.base_url)}
    except LLMUnavailable as e:
        raise HTTPException(502, str(e))


# ---------- Nạp dữ liệu & chạy ----------
def _pasted_to_file(text: str) -> Optional[Path]:
    """Văn bản dạng bảng (tab/;/|/,) -> CSV để MCP đọc như Excel; còn lại lưu .txt cho A01 trích xuất bằng AI."""
    d = STORAGE / "_pasted"
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    lines = [l for l in text.strip().splitlines() if l.strip()]
    for delim in ("\t", "|", ";", ","):
        if len(lines) >= 2 and all(l.count(delim) == lines[0].count(delim) for l in lines[:20]) and lines[0].count(delim) >= 1:
            buf = io.StringIO()
            csv.writer(buf).writerows([[c.strip() for c in l.strip("| ").split(delim)] for l in lines])
            p = d / f"dan_{stamp}.csv"
            p.write_text(buf.getvalue(), encoding="utf-8-sig")
            return p
    p = d / f"dan_{stamp}.txt"
    p.write_text(text, encoding="utf-8")
    return p


@app.post("/api/run")
async def run(files: List[UploadFile] = File(default=[]), text: str = Form(""), only_uploaded: bool = Form(False), project_type: str = Form("")):
    global _task
    if ORCH.running:
        raise HTTPException(409, "Pipeline đang chạy")
    only: list[str] = []
    for f in files:
        if not f.filename:
            continue
        name = _safe(f.filename)
        dest = STORAGE / Path(name).stem / name  # mỗi file = 1 cơ quan (thư mục theo tên file)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(await f.read())
        only.append(dest.relative_to(STORAGE).as_posix())
    if text.strip():
        only.append(_pasted_to_file(text).relative_to(STORAGE).as_posix())
    _task = asyncio.create_task(ORCH.run({"only_files": only if (only_uploaded and only) else [], "project_type": project_type.strip()}))
    return {"started": True, "uploaded": only, "scope": "uploaded" if (only_uploaded and only) else "all"}


@app.get("/api/sources")
def sources():
    items = [{"file": p.relative_to(STORAGE).as_posix(), "size": p.stat().st_size}
             for p in sorted(STORAGE.rglob("*")) if p.is_file() and p.name != ".gitkeep"]
    return {"count": len(items), "files": items}


@app.post("/api/reset")
def reset():
    if ORCH.running:
        raise HTTPException(409, "Pipeline đang chạy")
    STATE.reset()
    return {"ok": True}


# ---------- Luật ----------
class RuleText(BaseModel):
    text: str
    source_name: str = ""


@app.post("/api/rules/compress")
async def rules_compress(p: RuleText):
    if PUBLIC_DEMO:
        raise HTTPException(403, "Nạp hoặc thay đổi luật đã bị khóa trên bản demo công khai")
    if len(p.text.strip()) < 20:
        raise HTTPException(400, "Nội dung luật quá ngắn")
    try:
        return await compress_rules(BASE_DIR, ROUTER, STATE, p.text, p.source_name)
    except Exception as e:  # noqa: BLE001
        STATE.log("RULES", "ERROR", "error", f"Nén luật lỗi: {e}")
        raise HTTPException(500, str(e))


@app.get("/api/rules")
async def rules_list():
    import json
    f = KB / "rules_compact.json"
    if not f.exists():
        async with McpHub(BASE_DIR) as hub:  # gọi 1 lần để server tự gieo seed
            await hub.call("RULES", "list_rules", {})
    return json.loads(f.read_text(encoding="utf-8"))


# ---------- Báo cáo ----------
@app.get("/api/outputs")
def outputs():
    return [{"file": p.name, "size": p.stat().st_size, "mtime": time.strftime("%d/%m %H:%M", time.localtime(p.stat().st_mtime))}
            for p in sorted(OUTPUTS.glob("*.docx"), key=lambda x: -x.stat().st_mtime)]


@app.get("/api/outputs/{name}")
def download(name: str):
    p = (OUTPUTS / _safe(name)).resolve()
    if OUTPUTS.resolve() not in p.parents or not p.is_file():
        raise HTTPException(404, "Không có file")
    return FileResponse(p, filename=p.name, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
