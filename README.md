# ShortVideo 9:16 Automation System — Affiliate Edition (100% Local AI)

Hệ thống **Local-First** tự động hóa sản xuất video ngắn dọc **9:16 (`<= 60s`)** chuyên **TikTok Affiliate / Bán hàng** trên Windows — **không bắt buộc API key trả phí**.

Tích hợp sẵn **AI local miễn phí qua Ollama** (`qwen2.5:1.5b` Text + `qwen3-vl:2b-instruct` Vision) kết hợp `faster-whisper`, `RapidOCR`, giọng đọc tiếng Việt offline **VieNeu** và **FFmpeg** chạy trực tiếp trên CPU:

1. **Stage 1 — Tìm kiếm đa nền tảng & lọc video Affiliate**:
   - Hỗ trợ: **YouTube Shorts, Douyin (抖音), Bilibili (B站), Facebook Ads Library, Coverr, Mixkit, PeerTube, Pinterest, Pexels, Pixabay** và dán link trực tiếp (**TikTok, Xiaohongshu, IG Reels, FB Reels, Vimeo, X/Twitter**).
   - **Phân tích ảnh sản phẩm bằng Vision AI local** (`qwen3-vl:2b-instruct`) khi không có `GEMINI_API_KEY`.
   - **Chế độ Affiliate BẬT sẵn**: tự mở rộng từ khóa sang hướng bán hàng/đập hộp, dùng `qwen2.5:1.5b` chấm điểm loại bỏ meme/hài/hướng dẫn Windows Settings/gameplay thuần.
   - Có tuỳ chọn **`Kết quả / nguồn: 1 (Test)`** để tải và kiểm tra đúng 1 video trước khi chạy hàng loạt.
2. **Stage 2 — Dịch, Đa người nói Nam/Nữ & Kịch bản chốt đơn Affiliate**:
   - Tự tách nhạc nền/giọng sạch (`audio-separator`/`demucs`/FFmpeg fallback) trước khi phân tích giọng nói (`ASR`) và phân biệt giới tính **Nam / Nữ** theo cao độ `F0`.
   - Dịch ngữ cảnh tự nhiên bằng **`qwen2.5:1.5b`** (quy trình 2 bước Draft + Polish chống ảo giác/lặp câu).
   - Với **clip ít thoại/chỉ quay sản phẩm**: `qwen3-vl:2b-instruct` nhìn 3 khung hình đại diện rồi `qwen2.5:1.5b` tự viết kịch bản chốt đơn **Hook → USP → Giá/Ưu đãi → CTA giỏ hàng**.
   - Với **clip review có thoại**: giữ nguyên lượt nói, lọc từ cấm quảng cáo TikTok (`claim_validator.py`) và tự gắn câu CTA cuối video.
   - Hỗ trợ giọng đọc tiếng Việt offline miễn phí (**VieNeu**: `Ngọc Huyền`, `Hải Đăng`...) và `edge-tts` / `ElevenLabs` (tuỳ chọn).
3. **Stage 3 — Quét OCR & Chống che sai bằng Vision AI local**:
   - Quét khung hình bằng `RapidOCR` + phát hiện logo tĩnh, sau đó gửi từng vùng nghi ngờ (ảnh toàn khung + ảnh phóng to) cho **`qwen3-vl:2b-instruct`** kiểm tra trực tiếp trước khi che.
   - Giữ đúng watermark nền tảng (TikTok, Bilibili, Douyin...) và phụ đề ngoại ngữ ở đáy; tự **bỏ che** giao diện Windows/app chuột/HUD game, chữ in trên sản phẩm, tiêu đề tiếng Việt và nhiễu nền (lá cây, tường...).
   - Tự động cắt gọn logo sát mép (**Smart Edge Crop**), xóa nền mượt (**Inpaint**), và gắn **phụ đề TikTok Pop + nhãn Giá/CTA giỏ hàng**.
4. **Stage 4 — Hoàn thành ngay hoặc Hậu kỳ OpenCut**:
   - Chốt ngay bản `master.mp4` sang Stage 5 hoặc mở **OpenCut** (`localhost:3000`) nếu có cài local.
5. **Stage 5 — Xuất thành phẩm & Bộ kit đăng TikTok**:
   - Video ngắn (`<= 65s`) xuất **1 bản `variant_01.mp4` đầy đủ thời lượng gốc** (không cắt vụn), chuẩn `H.264 / AAC / yuv420p / faststart`, kèm phụ đề & nhãn sắc nét không bị crop.
   - Video dài (`> 65s`) tự tách cảnh bằng `PySceneDetect` và nhân bản nhiều biến thể.
   - Tự sinh **caption, hashtags chuẩn ngành + `#tiktokshop #reviewchanthuc`**, điểm nguyên bản (**Originality Score**) và gom theo chủ đề trong mục **Thành quả & Đăng TikTok**.

---

## Hướng dẫn cài đặt tự động (dành cho AI Agent & người mới)

> **Dành cho AI Agent (Antigravity / Cursor / Claude Code / Codex)**: hãy thực hiện lần lượt đúng **7 bước** dưới đây bằng **Windows PowerShell**, kiểm tra mỗi bước thành công rồi mới chuyển sang bước tiếp theo. Không cần yêu cầu người dùng nhập API key trả phí — hệ thống chạy mặc định 100% bằng AI local qua Ollama.

### Yêu cầu hệ thống
- **OS**: Windows 10 / 11 (64-bit)
- **Python**: `3.11+`
- **Node.js**: `18+` (kèm `npm`)
- **Git**
- **RAM**: khuyến nghị **16 GB** (hệ thống tự động xả RAM giữa `qwen2.5:1.5b` và `qwen3-vl:2b-instruct` để không chạy song song 2 model)
- **Ổ cứng trống**: tối thiểu **6–8 GB** (cho `.venv`, `node_modules`, FFmpeg và 2 model Ollama)

### Bước 1: Clone repository
```powershell
git clone <URL_REPO_GITHUB>
cd PRD_ShortVideo_Automation_System
```

### Bước 2: Cài đặt Backend Python (`backend\.venv`)
```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install --upgrade pip
.\backend\.venv\Scripts\pip.exe install -r backend\requirements.txt
.\backend\.venv\Scripts\python.exe -m playwright install chromium
```
*(Tuỳ chọn nâng cao nếu muốn tách lời/nhạc bằng UVR MDX-Net trên CPU)*:
```powershell
.\backend\.venv\Scripts\pip.exe install audio-separator
```

### Bước 3: Cài đặt & Build Frontend (`React + Vite + TypeScript`)
```powershell
Set-Location frontend
npm install
npm run build
Set-Location ..
```
Đảm bảo lệnh `npm run build` hoàn tất với **0 lỗi TypeScript**.

### Bước 4: Cài đặt FFmpeg & FFprobe
Thư mục `bin/` không được đẩy lên GitHub vì dung lượng > 100 MB. Hãy cài FFmpeg vào `PATH` (hoặc đặt `ffmpeg.exe` và `ffprobe.exe` vào thư mục `bin\`):
```powershell
winget install Gyan.FFmpeg
```
Kiểm tra lại (có thể cần mở cửa sổ PowerShell mới):
```powershell
ffmpeg -version
ffprobe -version
```

### Bước 5: Cài đặt Ollama & Tải đúng 2 model AI local (bắt buộc cho chế độ không API key)
1. Cài Ollama (qua `winget` hoặc tải trực tiếp từ https://ollama.com):
```powershell
winget install Ollama.Ollama
```
2. Đảm bảo dịch vụ Ollama đang chạy tại `http://127.0.0.1:11434`, sau đó tải **2 model gọn nhẹ duy nhất** (~2.8 GB tổng):
```powershell
ollama pull qwen2.5:1.5b
ollama pull qwen3-vl:2b-instruct
```
- **`qwen2.5:1.5b`** (~986 MB): dịch ngữ cảnh, chấm điểm lọc video Affiliate, viết kịch bản bán hàng, kiểm duyệt câu từ quảng cáo, lập storyboard.
- **`qwen3-vl:2b-instruct`** (~1.84 GB): soi khung hình chống che sai ở Stage 3, phân tích ảnh sản phẩm ở Stage 1, mô tả hình ảnh sản phẩm cho clip ít thoại ở Stage 2.

3. Kiểm tra cả 2 model đã sẵn sàng:
```powershell
Invoke-RestMethod http://127.0.0.1:11434/api/tags | Select-Object -ExpandProperty models | Select-Object name
```
Phải thấy đủ cả `qwen2.5:1.5b` và `qwen3-vl:2b-instruct`.

### Bước 6: Tạo file cấu hình `.env`
```powershell
Copy-Item .env.example .env
```
Mặc định **không cần điền API key nào** — app tự chạy bằng Ollama local + VieNeu TTS offline.

Các biến cấu hình chính trong `.env`:

| Biến môi trường | Mặc định | Bắt buộc? | Mô tả |
| :--- | :--- | :--- | :--- |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Có (cho AI local) | Địa chỉ server Ollama local. |
| `OLLAMA_MODEL` | `qwen2.5:1.5b` | Có (cho AI local) | Model Text AI (dịch, lọc Affiliate, viết kịch bản). |
| `OLLAMA_VISION_MODEL` | `qwen3-vl:2b-instruct` | Có (cho AI local) | Model Vision AI (chống che sai, phân tích ảnh, mô tả clip). Để trống để tắt Vision AI. |
| `WHISPER_MODEL` | `small` | Tuỳ chọn | Model `faster-whisper` chạy CPU (`tiny`, `base`, `small`, `medium`). |
| `FFMPEG_PATH` / `FFPROBE_PATH` | *(trống)* | Tuỳ chọn | Để trống sẽ tự tìm trong `bin\` rồi đến `PATH`. |
| `GEMINI_API_KEY` | *(trống)* | Tuỳ chọn | Chỉ điền nếu muốn dùng cloud Gemini thay Ollama. |
| `GROQ_API_KEY` | *(trống)* | Tuỳ chọn | Fallback cloud LLM (Llama). |
| `ELEVENLABS_API_KEY` | *(trống)* | Tuỳ chọn | Giọng đọc AI trả phí (mặc định dùng VieNeu offline miễn phí). |
| `META_AD_ACCESS_TOKEN` | *(trống)* | Tuỳ chọn | Token Meta Ad Library (mặc định dùng Playwright fallback). |
| `DOUYIN_COOKIE` / `BILIBILI_COOKIE` | *(trống)* | Tuỳ chọn | Cookie trình duyệt nếu muốn tăng độ ổn định tìm kiếm nguồn Trung. |
| `HF_TOKEN` | *(trống)* | Tuỳ chọn | Chỉ cần nếu bật `pyannote/speaker-diarization-3.1`. |
| `OPENCUT_URL` / `OPENCUT_DIR` | `http://localhost:3000` | Tuỳ chọn | Cầu nối hậu kỳ OpenCut ở Stage 4. |

### Bước 7: Khởi chạy & Xác minh hệ thống
**Cách 1 — Mở Desktop App (khuyên dùng cho người dùng cuối)**:
- Double-click **`ShortVideo_Studio.vbs`** hoặc **`Chay_App_Desktop.bat`** (hoặc chạy `.\backend\.venv\Scripts\python.exe desktop_app.py`).

**Cách 2 — Chế độ Dev (2 cửa sổ Web UI)**:
```powershell
.\run_dev.ps1
```
Hoặc chạy thủ công ở 2 terminal PowerShell riêng:
```powershell
# Terminal 1 (Backend FastAPI)
Set-Location backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 (Frontend Vite)
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5173
```
Xác minh sức khỏe hệ thống:
- Backend health: `http://127.0.0.1:8000/api/health` → `{"status":"ok","ffmpeg_ok":true,"ffprobe_ok":true,...}`
- API Docs: `http://127.0.0.1:8000/docs`
- Giao diện Web UI: `http://127.0.0.1:5173`

---

## Hướng dẫn sử dụng nhanh (Chế độ Affiliate)

1. Mở **`http://127.0.0.1:5173`** (hoặc mở Desktop App).
2. Giữ **`Chế độ Affiliate BẬT`** (mặc định đã bật sẵn).
3. Điền nhanh thông tin sản phẩm (tuỳ chọn, giúp kịch bản chốt đơn sát sản phẩm hơn):
   - **Tên sản phẩm** (VD: *Tai nghe Bluetooth không dây U39*)
   - **Giá / Ưu đãi** (VD: *Chỉ 199K, Freeship*)
   - **Điểm ăn tiền (USP)** (VD: *Âm bass căng, pin trâu 20 giờ*)
4. Nhập từ khóa tìm kiếm (hoặc vào tab **Phân tích ảnh AI** tải thẳng ảnh sản phẩm cần gắn link).
5. Lần đầu chạy, nên chọn **`Kết quả / nguồn: 1 (Test)`** rồi bấm **`Tìm, Tải hết & Xử lý`** để kiểm tra chất lượng 1 video hoàn chỉnh trước khi chạy hàng loạt (`5 / 10 / 20`).
6. Chuyển sang mục **Thành quả & Đăng TikTok** để xem trước video (`1080×1920`), copy caption/hashtag chuẩn `#tiktokshop` và tải file MP4 về đăng lên TikTok.

---

## Cấu trúc dữ liệu theo từng Job (`data/jobs/<job_id>/`)

```text
data/jobs/<job_id>/
├── job.json                  # Trạng thái pipeline & mapping artifacts
├── source.mp4                # Video gốc chuẩn 9:16 H.264/AAC/yuv420p/faststart
├── bgm.wav / vocals.wav      # Cache tách nhạc nền & giọng gốc
├── asr.json                  # Transcript, ngôn ngữ gốc, speakers & cao độ F0
├── translations/<lang>.json  # Cache bản dịch / kịch bản Affiliate
├── dub_config.json           # Cấu hình lồng tiếng & giọng đọc Nam/Nữ
├── audio_final.wav           # Audio hoàn chỉnh sau ghép TTS + BGM
├── dubbed.mp4                # Video sau Stage 2
├── mask_regions.json         # Toạ độ vùng che & log kiểm tra của Vision AI
├── master_subtitles.ass      # Phụ đề TikTok Pop đã định dạng
├── master_nosub.mp4          # Video đã che sạch (chưa gắn overlay/phụ đề)
├── master.mp4                # Video Master sau Stage 3
├── scenes.json               # Danh sách cảnh tách bởi PySceneDetect
└── variants/
    ├── manifest.json         # Caption, hashtags, điểm nguyên bản từng video
    └── variant_01.mp4        # Thành phẩm MP4 cuối cùng sẵn sàng đăng TikTok
```

---

## Kiểm thử tự động

- **Chạy toàn bộ bộ test Backend (`30 file`, `147 test cases`)**:
```powershell
.\backend\.venv\Scripts\pytest.exe backend\app\tests -q
```
- **Kiểm tra Build Frontend**:
```powershell
Set-Location frontend; npm run build
```

---

## Xử lý sự cố thường gặp

- **Lỗi `ffmpeg executable not found`**: cài lại `winget install Gyan.FFmpeg` rồi mở PowerShell mới (hoặc đặt `ffmpeg.exe` & `ffprobe.exe` vào `bin\`).
- **Tốc độ xử lý chậm**: do chạy 100% AI local trên CPU (không GPU/API trả phí), mỗi video trọn gói **Stage 1 → 5** thường mất khoảng **5–12 phút**. Nên test 1 video bằng **`1 (Test)`** trước.
- **Vision AI không chạy / rơi về bộ lọc quy tắc**: kiểm tra Ollama đang chạy và `ollama list` có đủ cả `qwen2.5:1.5b` và `qwen3-vl:2b-instruct`.
- **Lỗi `POST /api/search/analyze-image` timeout**: đảm bảo đã tải `qwen3-vl:2b-instruct` và đóng các ứng dụng ngốn RAM khác.
- **Video cũ không bị xoá khi chạy lại**: đóng tab preview trên trình duyệt trước khi render đè file `.mp4`.
