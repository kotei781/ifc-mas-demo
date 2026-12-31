# IFC-MAS — Hệ thống Agentic AI vận hành VIFC (TP.HCM + Đà Nẵng)

8 Agent (A01→A08) điều phối qua **MCP** (3 server stdio), Dual-Engine AI (Gemini xoay vòng 3 key/Agent hoặc Local AI), nén luật + truy xuất lai, báo cáo Word, Dashboard FastAPI + Tailwind (không đăng nhập).

## Chạy nhanh

### Windows PowerShell
```powershell
# Thay đường dẫn dưới đây bằng thư mục thực tế chứa requirements.txt
$project = "C:\Users\admin\Downloads\ifc-mas (1)\ifc-mas"
Set-Location $project

# Kiểm tra trước khi cài
Test-Path .\requirements.txt
Get-Location

# Tạo lại môi trường trong đúng thư mục dự án
python -m venv .venv

# Không cần Activate.ps1:
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --mock 8
```

Nếu đã kích hoạt nhầm môi trường ở thư mục cha hoặc PowerShell vẫn trỏ sai:

```powershell
deactivate  # chỉ cần nếu terminal đang ở trong một môi trường ảo
Remove-Item Env:\VIRTUAL_ENV -ErrorAction SilentlyContinue
Set-Location "C:\duong-dan\ifc-mas (1)\ifc-mas"
.\.venv\Scripts\python.exe --version
```

Trên macOS/Linux:
```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --mock 8
```

Lưu ý: `mcp>=1.9,<2` dùng API FastMCP v1. Không chạy pipeline qua hai terminal trùng lúc nếu chúng ghi cùng thư mục dữ liệu/báo cáo.

### Đưa dashboard FastAPI lên Render
1. Đưa repository lên GitHub, không commit `.venv`, `config/ai_config.local.json`, dữ liệu hồ sơ hoặc báo cáo thật.
2. Trong Render chọn **New > Blueprint**, kết nối repository có `render.yaml` và tạo Web Service.
3. Sau khi deploy hoàn tất, mở URL `https://<ten-app>.onrender.com`. Service tạo sẵn 8 file Excel giả lập để demo.

Render blueprint dùng Docker, bind cổng do Render cấp và chạy một worker. Instance miễn phí có thể sleep khi không dùng; filesystem không bền vững, nên file upload và báo cáo có thể mất khi service restart/redeploy. App demo chạy không cần API key, bằng logic xác định; không cấu hình Local AI trên cloud.

**App cloud được mở công khai, không có đăng nhập.** Chỉ dùng dữ liệu demo; không upload hồ sơ thật, thông tin cá nhân/tài chính hay key API. Ở chế độ public demo, các API thay đổi cấu hình AI/kiểm tra key/kết nối Local AI và nạp luật bị khóa để tránh người lạ sửa cấu hình chung hoặc dùng server làm proxy.
1. **Cấu hình AI**: Gemini (nhập 3 key, "Kiểm tra 3 Key & Lấy phiên bản") hoặc Local AI (LM Studio/Ollama). Có thể bỏ qua: pipeline vẫn chạy bằng logic xác định (pandas/rapidfuzz), các Agent hiện trạng thái *Cảnh báo*.
2. **Chạy quét quy trình**: quét toàn bộ `data/local_server_storage/**`, hoặc upload nhiều file / dán bảng.
3. **Logs** (góc trên): từng tool-call MCP, key đang dùng/Cooldown, thẻ luật khớp, trước/sau khử trùng lặp, traceback.
4. Báo cáo `.docx` ở `data/outputs/` (trạng thái `PENDING_HUMAN_APPROVAL`).

Thử không cần key thật: `python tests/fake_ai.py`, chọn Local AI với Base URL `http://127.0.0.1:9101/v1`.
Kiểm thử xoay vòng key: `python tests/test_router.py`. Chạy không qua web: `python tests/run_pipeline.py --logs`.

## Chế độ HỒ SƠ DỰ ÁN (đánh giá một loại dự án VIFC phải thẩm định)
Hệ thống tự nhận diện bảng hồ sơ theo cột (không cần đặt tên file): **cấp vốn** (ngân hàng, công ty chứng khoán, nguồn khác...), **cấp phép – tiến độ – việc làm**, **vi phạm** (mỗi dòng một lần, không gộp). Dự án nối theo *Mã số dự án*; đơn vị đầu tư khóa theo *Mã số thuế*.
- Thử ngay: nạp 3 file trong `samples/ho_so_mau/` (Hồ sơ 1 Ngân hàng, 2 Công ty chứng khoán, 3 Bộ Xây dựng; số liệu giả định) → báo cáo mẫu: `samples/bao_cao_mau_tu_ho_so_1_2_3.docx`. File "2 bản báo cáo cho model 1" là **tài liệu yêu cầu** (không có số liệu) nên A01 tự bỏ qua; nội dung yêu cầu đã được cài thành cấu trúc báo cáo.
- "Dự án xanh" chỉ là ví dụ: ô **Loại dự án VIFC cần đánh giá** trên giao diện (hoặc `report_profile` trong `config/settings.yaml`) đổi tiêu đề; thêm nguồn cấp vốn mới chỉ cần thêm hồ sơ cùng cấu trúc.
- Báo cáo Word gồm: **I** thông tin chung + cách tính chỉ tiêu + ghi chú nguyên văn của đơn vị cung cấp · **II. Báo cáo 1** (số dự án/đơn vị đầu tư/ngày bắt đầu giải ngân; thời gian phê duyệt hồ sơ vốn; vốn cam kết–giải ngân từng dự án; tiến độ; việc làm tăng thêm) · **III. Báo cáo 2** (thời gian cấp phép; thời gian phê duyệt hồ sơ vốn; số lần vi phạm từng đơn vị và tỷ lệ đơn vị vi phạm) · **IV** đối chiếu giữa các hồ sơ · **V** cảnh báo rủi ro kèm thẻ luật · **VI** nhận định, kiến nghị · **Phụ lục** dựng lại đúng form Hồ sơ 1/2/3 (tiêu đề, đơn vị cung cấp, ngày số liệu, tên cột, ghi chú).
- Mọi chỉ tiêu do MCP tool `calculate_project_indicators` (pandas) tính; AI chỉ diễn đạt lại nhận xét và bị loại bản nếu có con số không khớp. **Chưa cấu hình thời hạn chuẩn (SLA)** nên báo cáo chỉ mô tả phân bố thời gian xử lý, không kết luận "đạt/không đạt"; đặt `report_profile.sla_days` để bật.

## Lưu ý quan trọng
- **Rule Card seed (`SEED_MINH_HOA`) chỉ là mẫu minh họa**, không phải trích dẫn pháp lý. Hãy nạp văn bản gốc (NQ 222/2025/QH15, NĐ 323/2025/NĐ-CP, QĐ 05/QĐ-HĐĐHTTTC, quy định AML...) qua **Nạp luật**; ngưỡng 400 triệu VNĐ trong `settings.yaml` cũng cần đối chiếu văn bản hiện hành.
- Key API lưu ở `config/ai_config.local.json` (đã .gitignore); API chỉ trả key dạng che.
- Khử trùng lặp **chỉ gộp chéo cơ quan** (cùng cơ quan lặp lại có thể là giao dịch chia nhỏ — A07 cần giữ lại).
- AI chỉ được **nâng** mức cảnh báo, không hạ thấp so với mức từ detector xác định.
- Dung sai, ngưỡng, đồng nghĩa tên cột, alias ngân hàng: chỉnh trong `config/settings.yaml`.
- `web/static/tailwind.css` đã build sẵn (chạy offline). Thêm class Tailwind mới thì build lại bằng Tailwind CLI v3.
