"""AI Router: mỗi Agent chọn 1 trong 2 -> GEMINI_API (xoay vòng 3 key) hoặc LOCAL_AI (OpenAI-compatible)."""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from core.utils import BASE_DIR, load_settings

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
AGENT_IDS = [f"A0{i}" for i in range(1, 9)]
CFG_PATH = BASE_DIR / "config" / "ai_config.local.json"
NKEYS = 3


class LLMUnavailable(Exception):
    """Không gọi được AI (chưa cấu hình, hết key khả dụng, local chưa chạy...)."""


@dataclass
class LLMResult:
    text: str
    tokens: int
    provider: str
    model: str
    key_index: Optional[int] = None


def default_cfg() -> dict:
    return {"provider": "gemini", "keys": [""] * NKEYS, "model": "gemini-2.5-flash",
            "base_url": "http://localhost:1234/v1", "local_model": ""}


def extract_json(text: str) -> Any:
    """Bóc JSON từ phản hồi LLM (chịu được ```json fences và lời dẫn thừa)."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", t):
        try:
            return dec.raw_decode(t[m.start():])[0]
        except json.JSONDecodeError:
            continue
    raise ValueError("Phản hồi AI không chứa JSON hợp lệ")


def mask_key(k: str) -> str:
    return "" if not k else (k[:4] + "…" + k[-4:] if len(k) > 10 else "…")


class LLMRouter:
    def __init__(self) -> None:
        s = load_settings()["llm"]
        self.cooldown_s: int = s["cooldown_seconds"]
        self.timeout: int = s["timeout_seconds"]
        self.local_timeout: int = s["local_timeout_seconds"]
        self.max_tokens: int = s["max_output_tokens"]
        self.cfg: dict[str, dict] = {a: default_cfg() for a in AGENT_IDS}
        self.cursor: dict[str, int] = {a: 0 for a in AGENT_IDS}
        self.cool_until: dict[str, float] = {}  # theo giá trị key: dùng chung giữa các Agent cùng key
        self.hook: Optional[Callable[[str, str, str, str, Optional[dict]], None]] = None
        self._load()

    # ---------- cấu hình ----------
    def _load(self) -> None:
        if CFG_PATH.exists():
            try:
                saved = json.loads(CFG_PATH.read_text(encoding="utf-8"))
                for a in AGENT_IDS:
                    if a in saved:
                        self.cfg[a] = {**default_cfg(), **saved[a]}
                        self.cfg[a]["keys"] = (list(saved[a].get("keys", [])) + [""] * NKEYS)[:NKEYS]
            except (OSError, json.JSONDecodeError):
                pass

    def _save(self) -> None:
        CFG_PATH.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    def public_config(self) -> dict:
        out = {}
        for a, c in self.cfg.items():
            out[a] = {**c, "keys": [mask_key(k) for k in c["keys"]], "has_keys": [bool(k) for k in c["keys"]]}
        return out

    def update_config(self, agents: list[str], patch: dict) -> None:
        for a in agents:
            if a not in self.cfg:
                continue
            c = self.cfg[a]
            for f in ("provider", "model", "base_url", "local_model"):
                if f in patch and patch[f] is not None:
                    c[f] = patch[f]
            if "keys" in patch:
                for i, nk in enumerate((patch["keys"] + [""] * NKEYS)[:NKEYS]):
                    if "…" in nk:  # giá trị đã che từ GET -> giữ nguyên key cũ
                        continue
                    c["keys"][i] = nk.strip()
        self._save()

    def label(self, agent: str) -> str:
        return "Gemini" if self.cfg[agent]["provider"] == "gemini" else "Local"

    def is_configured(self, agent: str) -> bool:
        c = self.cfg[agent]
        return any(c["keys"]) if c["provider"] == "gemini" else bool(c["base_url"])

    def key_status(self, agent: str) -> list[dict]:
        now = time.time()
        out = []
        for i, k in enumerate(self.cfg[agent]["keys"]):
            rem = max(0, int(self.cool_until.get(k, 0) - now)) if k else 0
            out.append({"key": i + 1, "state": "empty" if not k else ("cooldown" if rem else "ready"), "cooldown_left": rem})
        return out

    def _emit(self, agent: str, level: str, kind: str, msg: str, data: Optional[dict] = None) -> None:
        if self.hook:
            self.hook(agent, level, kind, msg, data)

    # ---------- gọi AI ----------
    async def complete(self, agent: str, system: str, user: str, json_mode: bool = False,
                       temperature: float = 0.2) -> LLMResult:
        c = self.cfg[agent]
        if c["provider"] == "gemini":
            return await self._gemini(agent, c, system, user, json_mode, temperature)
        return await self._local(agent, c, system, user, temperature)

    def _pick(self, agent: str, keys: list[str]) -> Optional[int]:
        now = time.time()
        for step in range(NKEYS):
            i = (self.cursor[agent] + step) % NKEYS
            if keys[i] and self.cool_until.get(keys[i], 0) <= now:
                self.cursor[agent] = (i + 1) % NKEYS  # Round-Robin: lần sau bắt đầu từ key kế tiếp
                return i
        return None

    def _cool(self, agent: str, key: str, idx: int, why: str) -> None:
        self.cool_until[key] = time.time() + self.cooldown_s
        self._emit(agent, "WARN", "key", f"Key #{idx + 1} gặp {why} → Cooldown {self.cooldown_s}s, chuyển key kế tiếp",
                   {"key_status": self.key_status(agent)})

    async def _gemini(self, agent, c, system, user, json_mode, temperature) -> LLMResult:
        keys, model = c["keys"], c["model"]
        if not any(keys):
            raise LLMUnavailable("Chưa nhập Gemini API key nào")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": self.max_tokens,
                                 **({"responseMimeType": "application/json"} if json_mode else {})},
        }
        last = "không có key khả dụng (tất cả đang Cooldown)"
        for _ in range(NKEYS):
            idx = self._pick(agent, keys)
            if idx is None:
                break
            key = keys[idx]
            self._emit(agent, "INFO", "key", f"Gemini dùng Key #{idx + 1}/{NKEYS}", {"key_status": self.key_status(agent)})
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as cli:
                    r = await cli.post(f"{GEMINI_BASE}/models/{model}:generateContent", json=body,
                                       headers={"x-goog-api-key": key})
            except httpx.HTTPError as e:
                last = f"lỗi mạng: {e.__class__.__name__}"
                self._cool(agent, key, idx, last)
                continue
            if r.status_code in (429, 503):
                last = f"HTTP {r.status_code}"
                self._cool(agent, key, idx, last)
                continue
            if r.status_code in (400, 401, 403):
                last = f"HTTP {r.status_code}: {r.text[:160]}"
                self.cool_until[key] = time.time() + 3600  # key sai: loại tạm 1 giờ
                self._emit(agent, "ERROR", "key", f"Key #{idx + 1} bị từ chối ({r.status_code}) → loại 1 giờ")
                continue
            r.raise_for_status()
            d = r.json()
            try:
                parts = d["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            except (KeyError, IndexError):
                raise LLMUnavailable(f"Gemini không trả nội dung (finishReason={d.get('candidates', [{}])[0].get('finishReason')})")
            tokens = int(d.get("usageMetadata", {}).get("totalTokenCount", 0))
            return LLMResult(text, tokens, "gemini", model, idx + 1)
        raise LLMUnavailable(f"Gemini: {last}")

    async def _local(self, agent, c, system, user, temperature) -> LLMResult:
        base = c["base_url"].rstrip("/")
        model = c["local_model"] or "local-model"
        body = {"model": model, "temperature": temperature, "max_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        try:
            async with httpx.AsyncClient(timeout=self.local_timeout) as cli:
                r = await cli.post(f"{base}/chat/completions", json=body)
            r.raise_for_status()
            d = r.json()
            text = d["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMUnavailable(f"Local AI ({base}) lỗi: {e.__class__.__name__}: {e}")
        tokens = int(d.get("usage", {}).get("total_tokens") or (len(system) + len(user) + len(text)) // 3)
        self._emit(agent, "INFO", "key", f"Local AI {model} @ {base}")
        return LLMResult(text, tokens, "local", model)

    # ---------- kiểm tra key / lấy model ----------
    async def check_keys(self, keys: list[str]) -> dict:
        results, models = [], []
        async with httpx.AsyncClient(timeout=20) as cli:
            for i, k in enumerate((keys + [""] * NKEYS)[:NKEYS]):
                if not k:
                    results.append({"key": i + 1, "status": "empty", "detail": "Chưa nhập"})
                    continue
                if "…" in k:
                    k = self._unmask(k)
                    if not k:
                        results.append({"key": i + 1, "status": "empty", "detail": "Key đã che, hãy nhập lại"})
                        continue
                try:
                    r = await cli.get(f"{GEMINI_BASE}/models", params={"pageSize": 200}, headers={"x-goog-api-key": k})
                except httpx.HTTPError as e:
                    results.append({"key": i + 1, "status": "error", "detail": f"Lỗi mạng: {e.__class__.__name__}"})
                    continue
                if r.status_code == 200:
                    results.append({"key": i + 1, "status": "live", "detail": "Hoạt động"})
                    if not models:
                        models = sorted(m["name"].removeprefix("models/") for m in r.json().get("models", [])
                                        if "generateContent" in m.get("supportedGenerationMethods", []))
                elif r.status_code == 429:
                    results.append({"key": i + 1, "status": "rate_limited", "detail": "Đang bị giới hạn (429)"})
                else:
                    results.append({"key": i + 1, "status": "dead", "detail": f"HTTP {r.status_code}"})
        return {"keys": results, "models": models}

    def _unmask(self, masked: str) -> str:
        for c in self.cfg.values():
            for k in c["keys"]:
                if k and mask_key(k) == masked:
                    return k
        return ""

    async def local_models(self, base_url: str) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=10) as cli:
                r = await cli.get(base_url.rstrip("/") + "/models")
            r.raise_for_status()
            return [m["id"] for m in r.json().get("data", [])]
        except (httpx.HTTPError, ValueError) as e:
            raise LLMUnavailable(f"Không kết nối được {base_url}: {e.__class__.__name__}")
