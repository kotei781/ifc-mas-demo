"""Kiểm thử xoay vòng 3 key + cooldown (cần bật tests/fake_ai.py trước):  python tests/test_router.py"""
import asyncio, sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core.llm_client as L

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

L.CFG_PATH = Path(tempfile.gettempdir()) / "ifc_mas_ai_cfg_test.json"
L.GEMINI_BASE = "http://127.0.0.1:9101/v1beta"


async def main():
    r = L.LLMRouter(); ev = []
    r.hook = lambda a, lv, k, m, d=None: ev.append(m)
    r.update_config(["A01"], {"provider": "gemini", "keys": ["rate-1", "good-2", "good-3"], "model": "gemini-2.5-flash"})
    used = []
    for _ in range(5):
        res = await r.complete("A01", "Hệ thống soạn báo cáo hành chính", "x", json_mode=True)
        used.append(res.key_index)
    print("Key dùng lần lượt:", used)
    print("Trạng thái:", r.key_status("A01"))
    assert all(u in (2, 3) for u in used), "key 1 phải bị cooldown sau 429"
    assert any("Cooldown" in m for m in ev)
    print("Kiểm tra key:", (await r.check_keys(["rate-1", "dead-2", "good-3"]))["keys"])
    print("OK")

asyncio.run(main())
