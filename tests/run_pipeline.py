"""Chạy pipeline không qua web (kiểm thử nhanh):  python tests/run_pipeline.py"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.llm_client import LLMRouter
from core.state import PipelineState
from host.orchestrator import Orchestrator

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

async def main():
    st = PipelineState(); router = LLMRouter()
    orch = Orchestrator(Path(__file__).resolve().parents[1], router, st)
    await orch.run({})
    snap = st.snapshot()
    for a in snap["agents"]:
        print(f"{a['id']} {a['status']:9} in={a['records_in']:<4} out={a['records_out']:<4} {a['message']}")
    print("RUN:", snap["run"]["status"], snap["run"]["error"])
    if "--logs" in sys.argv:
        for l in snap["logs"]:
            print(l["ts"], l["agent"], l["level"], l["kind"], l["msg"][:230])
    s = snap["run"]["summary"]
    print(json.dumps({k: s[k] for k in ("raw_records","master_records","agencies","dedupe","alert_levels","validation_issues","cross_findings","report")}, ensure_ascii=False, indent=1)[:1800])
    for a in s.get("alerts", [])[:12]:
        print(a["alert_id"], a["level"], a["type"], a["title"], "|", a["evidence"][:140], "|", [r["rule_id"] for r in a["rules"]])
    errs = [l for l in snap["logs"] if l["level"] == "ERROR"]
    for l in errs: print("ERR", l["agent"], l["msg"], (l.get("data") or {}).get("traceback", "")[-1500:])
asyncio.run(main())
