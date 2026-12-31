"""Khởi chạy MCP Host + FastAPI Web Dashboard.   python main.py [--port 8000] [--mock 8] [--no-browser]
(3 MCP server được Host tự mở bằng stdio ở mỗi lượt chạy; không cần chạy riêng.)"""
import argparse
import os
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("IFC_BASE_DIR", str(ROOT))
os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(ROOT))


def main() -> None:
    import uvicorn
    from core.utils import load_settings

    s = load_settings()["app"]
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=s["host"])
    ap.add_argument("--port", type=int, default=s["port"])
    ap.add_argument("--mock", type=int, default=0, help="sinh N file Excel mẫu nếu kho dữ liệu đang trống")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    storage = ROOT / load_settings()["paths"]["storage"]
    if a.mock and not any(p for p in storage.rglob("*.xlsx")):
        import generate_mock_excel
        generate_mock_excel.build(a.mock, 7)
    if not a.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://{a.host}:{a.port}")).start()
    uvicorn.run("web.api:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
