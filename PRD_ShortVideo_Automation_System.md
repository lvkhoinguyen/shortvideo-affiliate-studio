# PRD v2.0: Hệ Thống Tự Động Tìm Kiếm, Lồng Tiếng Đa Ngôn Ngữ & Nhân Bản Video Ngắn 9:16

> **Phiên bản**: 2.0 (Tích hợp đối chiếu hệ thống hiện có) | **Mục tiêu**: Tài liệu súc tích để đội Dev nắm trọn luồng, biết rõ **phần nào tái sử dụng từ hệ thống cũ** và **phần nào cần xây mới / tham khảo thư viện ngoài**.

---

## 1. Mục Tiêu & Tổng Quan Hệ Thống

Nâng cấp hệ thống Local-First hiện tại (**TubeCrawler Pro + Hybrid Zero-Cost Video Pipeline + OpenCut**) thành quy trình 5 bước khép kín:

1. **Tìm kiếm đa nền tảng & Xem trước**: Nhập **từ khóa** hoặc **tải ảnh sản phẩm** → tìm video dọc **9:16 (`<= 60s`)** trên **Douyin, Bilibili, Facebook Ads Library, YouTube** (hỗ trợ tùy chọn crop `9:16` cho video ngang Bilibili) → xem trước (preview) trước khi tải.
2. **Dịch & Lồng tiếng thông minh**: Tải video → nhận diện ngôn ngữ gốc → dịch sang **bất kỳ ngôn ngữ nào** → phân tích **1 hoặc nhiều người nói (Nam/Nữ)** (cho phép tự tick chỉnh tay) → chọn giọng đọc → chọn **tách lời giữ nhạc nền** hoặc **tắt hẳn âm thanh gốc**.
3. **Tự động phát hiện & Che chữ**: Tự tìm vị trí **phụ đề gốc (hardsub)** và **tên kênh/watermark** (nếu có) để che sạch.
4. **Hoàn thành hoặc Sửa thêm**: Chốt bản Master hoặc đẩy thẳng sang **OpenCut Timeline** (`localhost:3000`) chỉnh sửa thủ công.
5. **Xuất file hoặc Nhân bản biến thể**: Tải về ngay hoặc **nhân bản thành N video mới** (đảo thứ tự cảnh quay + viết lại & lồng tiếng lại nhưng vẫn giữ mạch logic, có nghĩa) → tick chọn các bản ưng ý để tải về.

---

## 2. Sơ Đồ Workflow Hệ Thống (Phối Màu Pastel Chuẩn Studio)

![Kiến trúc luồng tự động hóa video ngắn 9:16 — Pastel Architecture Diagram](C:/Users/ACER/.gemini/antigravity/brain/9172236c-4dd3-4452-8e95-18afa84083fe/workflow_diagram_pastel.png)

> [!TIP]
> **Bản tương tác & In PDF sắc nét**: Mở trực tiếp [Workflow_Diagram_Pastel.html](file:///d:/ADS/Workflow_Diagram_Pastel.html) trên trình duyệt (hoặc tải ảnh độ phân giải cao [workflow_diagram_pastel.png](file:///d:/ADS/workflow_diagram_pastel.png)) để gửi cho đội Dev.

---

## 3. Bản Đồ Tái Sử Dụng & Gợi Ý Tham Khảo Cho Dev (Quan Trọng)

> [!IMPORTANT]
> Hệ thống hiện có tại `d:\ADS` **đã xây dựng sẵn ~70% hạ tầng lõi**. Dev nên kế thừa trực tiếp các module dưới đây và chỉ tập trung xây mới/nâng cấp ở các phần đánh dấu **[Xây mới / Nâng cấp]**.

| Giai đoạn | Có sẵn trong hệ thống `d:\ADS` (Tái sử dụng ngay) | Cần xây mới / Nâng cấp | Gợi ý thư viện & nguồn tham khảo cho Dev |
| :--- | :--- | :--- | :--- |
| **Stage 1: Tìm kiếm 9:16 & Preview** | - `crawVideoYoutube/core/youtube_engine.py`: Lọc cứng YouTube Shorts `9:16` (`<= 60s`) + hậu kiểm `ffprobe`.<br>- `pipeline/core/product_intelligence.py`: Hàm `identify_product_from_image()` (Gemini Vision nhận diện sản phẩm & sinh keyword từ ảnh).<br>- `pipeline/core/tiktok_scraper.py`: Cào TikTok miễn phí qua `yt-dlp`.<br>- `pipeline/core/ad_library_client.py`: `MetaAdLibraryClient` kết nối Meta Ad Library API. | - Hợp nhất 3 nguồn (YouTube, TikTok, FB Ads Library) về cùng 1 chuẩn JSON + bộ lọc 9:16 chung.<br>- Thêm **FB Ads Library Web Scraper** (Playwright) làm fallback khi không có `META_AD_ACCESS_TOKEN`.<br>- Thêm **Video Preview Modal** (`<video>` stream) trên giao diện trước khi tải. | - **TikTok / YouTube**: `yt-dlp` (đã cài sẵn).<br>- **FB Ads Library (không cần token)**: Playwright headless intercept GraphQL/DOM từ URL `facebook.com/ads/library`.<br>- **Image → Keyword**: `google-genai` (Gemini Vision — đã có trong `gemini_pool.py`). |
| **Stage 2: Đa ngôn ngữ, Đa người nói & Tách nhạc** | - `pipeline/core/language_resolver.py`: Đã map sẵn 11+ ngôn ngữ (`vi, en, km, th, id, zh, ms, tl, hi, ko, ja`) sang giọng Edge-TTS miễn phí.<br>- `pipeline/modes/auto_dub_mask/auto_dub_mask_pipeline.py`: Luồng trích xuất 3 tầng (`youtube-transcript-api` → `faster-whisper` → fallback tiêu đề), đồng bộ thời lượng `_build_voice_timeline`, tắt 100% âm thanh gốc.<br>- `pipeline/core/tts_engine.py`: Tổng hợp giọng `edge-tts`. | - **Tách nhiều người nói (Speaker Diarization)**.<br>- **Phân biệt giọng Nam / Nữ** trong video gốc + **UI Manual Override** cho user tự tick.<br>- **Chế độ tách lời & giữ nhạc nền (Vocal Separation)** song song với chế độ tắt hẳn âm gốc.<br>- Mở rộng dropdown chọn **mọi ngôn ngữ đích** trên GUI. | - **Diarization**: `pyannote.audio` (`pyannote/speaker-diarization-3.1`) hoặc `whisperX` (kết hợp Whisper + Pyannote + word-level alignment rất chuẩn).<br>- **Phân biệt Nam/Nữ**: Phân tích tần số cơ bản `F0 / pitch` bằng `librosa` / `parselmouth` (nhẹ, chạy CPU nhanh: Nam ~85–180Hz, Nữ ~165–255Hz) hoặc model `wav2vec2-gender`.<br>- **Tách lời & giữ nhạc nền**: `demucs` (`htdemucs` của Meta) hoặc `audio-separator` (UVR MDX-Net — rất nhẹ và sạch). |
| **Stage 3: Tự động phát hiện & Che Phụ đề / Tên kênh** | - `pipeline/core/logo_remover.py`: Xóa/làm mờ logo, watermark, ID TikTok/Douyin bằng FFmpeg `delogo` & `boxblur`.<br>- `pipeline/modes/full_remix/text_mask_overlay.py` & `auto_dub_mask_pipeline.py`: Bộ lọc FFmpeg `crop + boxblur + overlay` và `drawbox`.<br>- `pipeline/vendors/remove-logo-from-video/`: Tài liệu kỹ thuật xóa logo có sẵn. | - Thay vì che dải cố định ở đáy, thêm bước **quét frame tự động tìm tọa độ Bounding Box** của phụ đề cứng & tên kênh/logo.<br>- Gom vùng box ổn định theo thời gian (tránh nhấp nháy) + cho phép user bật/tắt vùng che trên UI. | - **OCR tìm vị trí chữ**: `PaddleOCR` (nhanh, nhẹ, hỗ trợ đa ngôn ngữ CJK/Việt/Anh rất tốt) hoặc `RapidOCR` (ONNX, không cần cài Paddle/PyTorch nặng).<br>- **Xóa chữ mịn (tùy chọn nâng cao)**: `FFmpeg delogo` / `boxblur` (nhanh, ưu tiên mặc định) hoặc `LaMa Inpainting` / `ProPainter` (nếu có GPU). |
| **Stage 4: Hậu kỳ OpenCut** | - `crawVideoYoutube/core/opencut_bridge.py`: Tự kiểm tra `/api/health`, tự bật OpenCut local `:3000`, tự chuyển mã sidecar H.264/AAC.<br>- `OpenCut/apps/web/src/app/api/local-media/route.ts` & `editor-provider.tsx`: Stream loopback an toàn (`HTTP 206`) & nạp thẳng clip lên Main Track Timeline qua `?importPath=...`. | - **Tái sử dụng 100%**. Chỉ cần thêm nút **"Chuyển tiếp sang bước Tải/Nhân bản"** sau khi user sửa xong trên OpenCut (hoặc chọn file vừa export từ OpenCut). | - Giữ nguyên kiến trúc cầu nối hiện tại trong `crawVideoYoutube/core/opencut_bridge.py`. |
| **Stage 5: Xuất file & Nhân bản biến thể có nghĩa** | - `pipeline/core/multi_variant_engine.py`: Đã có sẵn khung tạo nhiều biến thể theo chiến lược ABCDs (cảm hứng từ Google ViGenAiR).<br>- `pipeline/core/variation_engine.py`: Biến thể hình ảnh (zoom, LUT, grain) tránh trùng lặp.<br>- `pipeline/modes/full_remix/remix_cut_generator.py`: Cắt ghép lại đoạn video khớp thời lượng audio. | - **Tách cảnh tự động (Scene Detection)** thành các shot độc lập + mô tả từng shot.<br>- **LLM Storyboard Planner**: Đảo thứ tự cảnh (Hook/Body/CTA) + viết lại kịch bản & lồng tiếng mới đảm bảo **có ý nghĩa, mạch lạc**.<br>- **UI Danh sách biến thể**: Xem trước từng bản + checkbox cho user tick chọn tải hàng loạt. | - **Tách cảnh**: `PySceneDetect` (`scenedetect` — ContentDetector, chạy cực nhanh trên CPU).<br>- **Lập kịch bản đảo cảnh có nghĩa**: Gemini 2.5 Flash / Llama-3.3-70B (đã có sẵn trong `gemini_pool.py` & `groq_client.py`), trả về JSON chuẩn gồm `scene_order[]` và `script_segments[]`. |

---

## 4. Yêu Cầu Chi Tiết & Tiêu Chí Nghiệm Thu (Acceptance Criteria)

### Stage 1 — Tìm kiếm đa nền tảng 9:16 & Preview
- [ ] Nhập từ khóa **hoặc** upload ảnh sản phẩm đều trả về kết quả từ **Douyin, Bilibili, Facebook Ads Library, YouTube** (tự dịch từ khóa tiếng Trung cho Douyin/Bilibili).
- [ ] 100% video hiển thị ở dạng dọc `9:16` (`height > width`) và ngắn (`<= 60s`) (hoặc video ngang Bilibili khi bật tùy chọn tự crop `9:16`).
- [ ] Bấm vào thẻ video mở trình phát **Preview** trực tiếp trước khi tải; bấm **Chọn/Tải** thì tải về máy và xác thực `ffprobe`.

### Stage 2 — Dịch, Đa người nói & Tách âm
- [ ] Tự động nhận diện ngôn ngữ gốc; người dùng chọn được **ngôn ngữ đích bất kỳ** để dịch và lồng tiếng.
- [ ] Phát hiện được 1 hoặc nhiều người nói + phân biệt **Nam/Nữ**; UI cho phép **tự tick chỉnh sửa số người nói, giới tính và chọn giọng đọc TTS** cho từng người.
- [ ] Có nút chuyển rõ ràng giữa **Tách lời & giữ nhạc nền** vs **Tắt hẳn 100% âm thanh gốc**.
- [ ] Giọng lồng tiếng mới đồng bộ khớp thời lượng video gốc.

### Stage 3 — Tự động phát hiện & Che phụ đề gốc / Tên kênh
- [ ] Tự động quét khung hình tìm vùng phụ đề cứng và tên kênh/logo (nếu có) và áp lớp che sạch sẽ trước khi xuất bản Master.

### Stage 4 — Hoàn thành hoặc Mở OpenCut
- [ ] Sau bước xử lý tự động có đúng 2 hướng đi: **Hoàn thành ngay** (sang Stage 5) hoặc **Mở OpenCut** (tự bật `localhost:3000` và nạp sẵn video lên Timeline).

### Stage 5 — Tải về hoặc Nhân bản biến thể có nghĩa
- [ ] Có 2 nút: **Tải về máy** và **Nhân bản video** (nhập số lượng `N` bản muốn tạo).
- [ ] Các video nhân bản có thứ tự cảnh được sắp xếp lại và lời thoại/lồng tiếng mới khác bản gốc nhưng **vẫn mạch lạc, có ý nghĩa**.
- [ ] Hiển thị lưới các video nhân bản có xem trước và **checkbox để người dùng tick chọn tải về**.

---

## 5. Lộ Trình Triển Khai Đề Xuất Cho Dev (Chia Pha)

1. **Phase 1 (Nâng cấp nền tảng tìm kiếm & UX)**: Tích hợp `product_intelligence.py` (ảnh → keyword), gộp `tiktok_scraper.py` + `ad_library_client.py` (+ Playwright fallback) + `youtube_engine.py`, thêm Modal Preview trên UI.
2. **Phase 2 (Âm thanh nâng cao & Auto Masking)**: Thêm `demucs`/`audio-separator` (tách nhạc), `whisperX`/`pyannote` + pitch gender (đa người nói + UI tick tay), và `RapidOCR`/`PaddleOCR` quét tọa độ phụ đề/tên kênh.
3. **Phase 3 (Nhân bản thông minh & Xuất hàng loạt)**: Kết hợp `PySceneDetect` + LLM Storyboard Planner + `multi_variant_engine.py` tạo `N` biến thể có nghĩa, kèm lưới Preview & Checkbox tải hàng loạt.

> [!TIP]
> **Nguyên tắc vàng cho Dev**: Lưu toàn bộ kết quả trung gian (`source.mp4`, `asr.json`, `bgm.wav`, `mask_regions.json`, `scenes.json`) theo `job_id` để người dùng chỉnh lại giọng đọc, đổi ngôn ngữ hoặc nhân bản thêm video mà **không phải chạy lại từ đầu**. Mọi video xuất ra bắt buộc chuẩn `.mp4` (`H.264 + AAC + yuv420p + faststart`).
