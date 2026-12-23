import { useEffect, useRef, useState } from "react";
import type { MouseEvent } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  EyeOff,
  Loader2,
  Plus,
  RefreshCw,
  ScanText,
  SkipForward,
  Sparkles,
  Subtitles,
  Tag,
  Trash2,
} from "lucide-react";
import {
  detectMaskRegions,
  getStage3State,
  renderMaskedMaster,
  saveMaskRegions,
  skipJobStage,
} from "../api/client";
import type {
  CenterPosition,
  CornerPosition,
  JobRecord,
  MaskMethod,
  MaskRegion,
  SubtitlePosition,
  SubtitleStyle,
  VideoMeta,
} from "../types/api";

interface Stage3MaskingPanelProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onProceedStage4?: () => void;
}

const KIND_STYLE: Record<MaskRegion["kind"], { badge: string; border: string; label: string }> = {
  hardsub: {
    badge: "bg-amber-500/20 text-amber-300",
    border: "border-amber-400 bg-amber-400/20",
    label: "Phụ đề",
  },
  watermark: {
    badge: "bg-rose-500/20 text-rose-300",
    border: "border-rose-400 bg-rose-400/20",
    label: "Logo / Kênh",
  },
  manual: {
    badge: "bg-cyan-500/20 text-cyan-300",
    border: "border-cyan-400 bg-cyan-400/20",
    label: "Thủ công",
  },
};

export function Stage3MaskingPanel({ job, onJobUpdated, onProceedStage4 }: Stage3MaskingPanelProps) {
  const [videoWidth, setVideoWidth] = useState(720);
  const [videoHeight, setVideoHeight] = useState(1280);
  const [duration, setDuration] = useState(0);
  const [previewFrameUrl, setPreviewFrameUrl] = useState<string | null>(null);
  const [regions, setRegions] = useState<MaskRegion[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [sampleFps, setSampleFps] = useState(2.0);
  const [paddingPx, setPaddingPx] = useState(10);
  const [useStage2Audio, setUseStage2Audio] = useState(true);
  const [hasStage2Audio, setHasStage2Audio] = useState(false);
  const [smartCropEdgeWatermarks, setSmartCropEdgeWatermarks] = useState(true);

  const [masterVideoUrl, setMasterVideoUrl] = useState<string | null>(null);
  const [masterMeta, setMasterMeta] = useState<VideoMeta | null>(null);
  const [detectInfo, setDetectInfo] = useState<string | null>(null);
  const [renderInfo, setRenderInfo] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [detecting, setDetecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Stage 3.2b: Styled Hardsub (ASS) & Marketing Overlays
  const [availableSubLangs, setAvailableSubLangs] = useState<string[]>([]);
  const [burnSubtitles, setBurnSubtitles] = useState(false);
  const [subStyle, setSubStyle] = useState<SubtitleStyle>("karaoke_highlight");
  const [subPosition, setSubPosition] = useState<SubtitlePosition>("bottom");
  const [subLanguage, setSubLanguage] = useState("");
  const [showOverlayPanel, setShowOverlayPanel] = useState(false);
  const [watermarkText, setWatermarkText] = useState("");
  const [watermarkPos, setWatermarkPos] = useState<CornerPosition>("top_right");
  const [priceBadgeText, setPriceBadgeText] = useState("");
  const [priceBadgePos, setPriceBadgePos] = useState<CornerPosition>("top_left");
  const [socialProofText, setSocialProofText] = useState("");
  const [socialProofPos, setSocialProofPos] = useState<CenterPosition>("top_center");

  // Interactive rectangle drawing on preview frame
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurrent, setDragCurrent] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setDetectInfo(null);
    setRenderInfo(null);
    void getStage3State(job.job_id)
      .then((st) => {
        if (cancelled) return;
        setVideoWidth(st.video_width || 720);
        setVideoHeight(st.video_height || 1280);
        setDuration(st.duration || 0);
        setPreviewFrameUrl(st.preview_frame_url ? `${st.preview_frame_url}?t=${Date.now()}` : null);
        setRegions(st.regions || []);
        setSelectedId(st.regions?.[0]?.id ?? null);
        setHasStage2Audio(st.has_stage2_audio);
        setUseStage2Audio(st.has_stage2_audio);
        setMasterVideoUrl(st.master_video_url ? `${st.master_video_url}?t=${Date.now()}` : null);
        setMasterMeta(st.master_meta);
        const langs = st.available_subtitle_languages || [];
        setAvailableSubLangs(langs);
        if (langs.length > 0 && !subLanguage) {
          setSubLanguage(langs[0]);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Không tải được trạng thái Stage 3.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [job.job_id]);

  const handleDetect = async (force = false) => {
    setDetecting(true);
    setError(null);
    try {
      const res = await detectMaskRegions(job.job_id, {
        force_redetect: force,
        sample_fps: sampleFps,
        padding_px: paddingPx,
      });
      setVideoWidth(res.video_width);
      setVideoHeight(res.video_height);
      setDuration(res.duration);
      setPreviewFrameUrl(`${res.preview_frame_url}?t=${Date.now()}`);
      setRegions(res.regions);
      setSelectedId(res.regions[0]?.id ?? null);
      setDetectInfo(
        `Đã quét ${res.frames_scanned} frame (${res.ocr_engine}) → tìm thấy ${res.regions.length} vùng che${
          res.cached ? " (Cached mask_regions.json)" : ""
        }`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi quét OCR tìm phụ đề/logo.");
    } finally {
      setDetecting(false);
    }
  };

  const updateRegion = (id: string, patch: Partial<MaskRegion>) => {
    setRegions((prev) =>
      prev.map((r) => {
        if (r.id !== id) return r;
        const next = { ...r, ...patch };
        next.x = Math.max(0, Math.min(Math.round(next.x), Math.max(0, videoWidth - 8)));
        next.y = Math.max(0, Math.min(Math.round(next.y), Math.max(0, videoHeight - 8)));
        next.w = Math.max(8, Math.min(Math.round(next.w), videoWidth - next.x));
        next.h = Math.max(8, Math.min(Math.round(next.h), videoHeight - next.y));
        next.norm_x = videoWidth > 0 ? Number((next.x / videoWidth).toFixed(4)) : 0;
        next.norm_y = videoHeight > 0 ? Number((next.y / videoHeight).toFixed(4)) : 0;
        next.norm_w = videoWidth > 0 ? Number((next.w / videoWidth).toFixed(4)) : 0;
        next.norm_h = videoHeight > 0 ? Number((next.h / videoHeight).toFixed(4)) : 0;
        return next;
      })
    );
  };

  const addManualRegion = (box?: { x: number; y: number; w: number; h: number }) => {
    const idx = regions.length + 1;
    const x = box ? box.x : Math.round(videoWidth * 0.1);
    const y = box ? box.y : Math.round(videoHeight * 0.72);
    const w = box ? box.w : Math.round(videoWidth * 0.8);
    const h = box ? box.h : Math.round(videoHeight * 0.12);
    const id = `manual_${Date.now().toString().slice(-4)}_${idx}`;
    const newReg: MaskRegion = {
      id,
      kind: "manual",
      label: `Vùng che thủ công #${idx}`,
      x,
      y,
      w,
      h,
      norm_x: Number((x / videoWidth).toFixed(4)),
      norm_y: Number((y / videoHeight).toFixed(4)),
      norm_w: Number((w / videoWidth).toFixed(4)),
      norm_h: Number((h / videoHeight).toFixed(4)),
      always_on: true,
      start_time: 0,
      end_time: duration,
      method: "boxblur",
      blur_strength: 18,
      fill_color: "black@0.85",
      enabled: true,
      sample_texts: [],
      hit_count: 0,
      confidence: 1.0,
    };
    setRegions((prev) => [...prev, newReg]);
    setSelectedId(id);
  };

  const handleSaveRegions = async () => {
    setSaving(true);
    setError(null);
    try {
      const saved = await saveMaskRegions(job.job_id, regions);
      setRegions(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không lưu được vùng che.");
    } finally {
      setSaving(false);
    }
  };

  const handleSkipStage3 = async () => {
    setSkipping(true);
    setError(null);
    try {
      const updated = await skipJobStage(job.job_id, "stage3");
      onJobUpdated(updated);
      onProceedStage4?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể bỏ qua Stage 3.");
    } finally {
      setSkipping(false);
    }
  };

  const handleRenderMaster = async () => {
    setRendering(true);
    setError(null);
    try {
      const hasOverlay =
        watermarkText.trim().length > 0 ||
        priceBadgeText.trim().length > 0 ||
        socialProofText.trim().length > 0;
      const res = await renderMaskedMaster(job.job_id, {
        regions,
        use_stage2_audio: useStage2Audio,
        smart_crop_edge_watermarks: smartCropEdgeWatermarks,
        subtitle: burnSubtitles
          ? {
              enabled: true,
              style: subStyle,
              position: subPosition,
              target_language: subLanguage,
              font_scale: 1.0,
            }
          : undefined,
        overlay: hasOverlay
          ? {
              watermark_text: watermarkText.trim(),
              watermark_position: watermarkPos,
              price_badge_text: priceBadgeText.trim(),
              price_badge_position: priceBadgePos,
              social_proof_text: socialProofText.trim(),
              social_proof_position: socialProofPos,
            }
          : undefined,
      });
      setMasterVideoUrl(`${res.master_video_url}?t=${Date.now()}`);
      setMasterMeta(res.probe_meta);
      const extras: string[] = [];
      if (res.subtitle_burned) extras.push(`Phụ đề mới (${subStyle})`);
      if (res.overlays_applied && res.overlays_applied > 0) {
        extras.push(`${res.overlays_applied} nhãn overlay`);
      }
      setRenderInfo(
        `Đã áp dụng ${res.regions_applied} vùng che • Âm thanh: ${
          res.audio_source === "stage2_audio_final" ? "Lồng tiếng Stage 2" : "Âm thanh gốc"
        }${extras.length > 0 ? ` • ${extras.join(" • ")}` : ""}`
      );
      onJobUpdated(res.job);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi xuất bản Master.");
    } finally {
      setRendering(false);
    }
  };

  // Mouse handlers for drawing a box directly on the 9:16 preview frame
  const getRelativePct = (e: MouseEvent<HTMLDivElement>) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return null;
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    return { x, y };
  };

  const onCanvasMouseDown = (e: MouseEvent<HTMLDivElement>) => {
    const pt = getRelativePct(e);
    if (!pt) return;
    setDragStart(pt);
    setDragCurrent(pt);
  };

  const onCanvasMouseMove = (e: MouseEvent<HTMLDivElement>) => {
    if (!dragStart) return;
    const pt = getRelativePct(e);
    if (pt) setDragCurrent(pt);
  };

  const onCanvasMouseUp = () => {
    if (dragStart && dragCurrent) {
      const x1 = Math.min(dragStart.x, dragCurrent.x);
      const y1 = Math.min(dragStart.y, dragCurrent.y);
      const wPct = Math.abs(dragCurrent.x - dragStart.x);
      const hPct = Math.abs(dragCurrent.y - dragStart.y);
      if (wPct >= 0.03 && hPct >= 0.02) {
        addManualRegion({
          x: Math.round(x1 * videoWidth),
          y: Math.round(y1 * videoHeight),
          w: Math.max(16, Math.round(wPct * videoWidth)),
          h: Math.max(12, Math.round(hPct * videoHeight)),
        });
      }
    }
    setDragStart(null);
    setDragCurrent(null);
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center rounded-2xl border border-white/[0.08] bg-[#14161B] p-12 text-sm text-[#8E95A5]">
        <Loader2 className="mr-2 h-5 w-5 animate-spin text-[#FF5A36]" />
        Đang tải dữ liệu Stage 3 của job {job.job_id}...
      </div>
    );
  }

  const draftRect =
    dragStart && dragCurrent
      ? {
          left: `${Math.min(dragStart.x, dragCurrent.x) * 100}%`,
          top: `${Math.min(dragStart.y, dragCurrent.y) * 100}%`,
          width: `${Math.abs(dragCurrent.x - dragStart.x) * 100}%`,
          height: `${Math.abs(dragCurrent.y - dragStart.y) * 100}%`,
        }
      : null;

  return (
    <div className="space-y-6">
      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {/* Step 3.1: OCR Auto Scan Controls */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <ScanText className="h-5 w-5 text-[#FF5A36]" />
              Bước 3.1: Quét OCR phát hiện Phụ đề gốc (Hardsub) &amp; Tên kênh / Watermark
            </h2>
            <p className="mt-1 text-xs text-[#8E95A5]">
              Job: <code className="text-emerald-300">{job.job_id}</code> ({videoWidth}x{videoHeight}, {duration}s)
              {detectInfo && <span className="ml-2 text-emerald-300">&bull; {detectInfo}</span>}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label className="flex items-center gap-1.5 text-[#C3C8D4]">
              <span>Nhịp quét:</span>
              <select
                value={sampleFps}
                onChange={(e) => setSampleFps(Number(e.target.value))}
                className="rounded-lg border border-white/[0.12] bg-[#0E0F12] px-2 py-1.5 text-[#E3E5EA]"
              >
                <option value={0.5}>0.5 fps</option>
                <option value={1.0}>1.0 fps</option>
                <option value={2.0}>2.0 fps</option>
              </select>
            </label>
            <label className="flex items-center gap-1.5 text-[#C3C8D4]">
              <span>Lề (px):</span>
              <input
                type="number"
                min={0}
                max={40}
                value={paddingPx}
                onChange={(e) => setPaddingPx(Number(e.target.value))}
                className="w-16 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-2 py-1.5 text-[#E3E5EA]"
              />
            </label>
            <button
              type="button"
              disabled={detecting}
              onClick={() => void handleDetect(false)}
              className="inline-flex items-center gap-2 rounded-xl bg-[#FF5A36] px-4 py-2 text-xs font-semibold text-white hover:bg-[#FF6E4D] disabled:opacity-50"
            >
              {detecting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
              Quét OCR tự động
            </button>
            <button
              type="button"
              disabled={detecting}
              onClick={() => void handleDetect(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-xs text-[#C3C8D4] hover:bg-[#222630] disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Quét lại
            </button>
            <button
              type="button"
              disabled={skipping}
              onClick={() => void handleSkipStage3()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.14] bg-[#0E0F12] px-3 py-2 text-xs text-[#C3C8D4] hover:border-amber-400/50 hover:text-amber-200 disabled:opacity-50"
              title="Không che phụ đề/logo, xuất thẳng master.mp4 và sang Stage 4"
            >
              {skipping ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <SkipForward className="h-3.5 w-3.5" />}
              Bỏ qua → Stage 4
            </button>
          </div>
        </div>
      </section>

      {/* Step 3.2: Visual 9:16 Overlay + Region Editor */}
      <div className="grid gap-6 lg:grid-cols-[300px_1fr]">
        {/* Interactive 9:16 Frame Canvas */}
        <div className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-4 shadow-xl">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="font-semibold text-[#E3E5EA]">Khung hình xem trước (9:16)</span>
            <span className="text-[11px] text-[#8E95A5]">Kéo chuột để vẽ vùng che</span>
          </div>

          <div
            ref={canvasRef}
            onMouseDown={onCanvasMouseDown}
            onMouseMove={onCanvasMouseMove}
            onMouseUp={onCanvasMouseUp}
            onMouseLeave={onCanvasMouseUp}
            className="relative aspect-[9/16] w-full select-none overflow-hidden rounded-xl border border-white/[0.12] bg-black cursor-crosshair"
          >
            {previewFrameUrl ? (
              <img
                src={previewFrameUrl}
                alt="Preview frame"
                draggable={false}
                className="h-full w-full object-contain pointer-events-none"
              />
            ) : (
              <div className="flex h-full w-full items-center justify-center text-xs text-[#6E7585]">
                Chưa có khung hình
              </div>
            )}

            {regions.map((r) => {
              const st = KIND_STYLE[r.kind];
              const isSel = r.id === selectedId;
              const nearTop = videoHeight > 0 && r.y / videoHeight < 0.06;
              const nearRight = videoWidth > 0 && r.x / videoWidth > 0.65;
              return (
                <div
                  key={r.id}
                  onMouseDown={(e) => {
                    e.stopPropagation();
                    setSelectedId(r.id);
                  }}
                  style={{
                    left: `${(r.x / videoWidth) * 100}%`,
                    top: `${(r.y / videoHeight) * 100}%`,
                    width: `${(r.w / videoWidth) * 100}%`,
                    height: `${(r.h / videoHeight) * 100}%`,
                  }}
                  className={`absolute border-2 transition cursor-pointer ${
                    r.enabled ? st.border : "border-white/20 border-dashed bg-[#222630]/35 opacity-50"
                  } ${isSel ? "ring-2 ring-white" : ""}`}
                >
                  <span
                    className={`absolute ${nearTop ? "top-0.5" : "-top-5"} ${
                      nearRight ? "right-0" : "left-0"
                    } whitespace-nowrap rounded bg-[#0E0F12]/90 px-1.5 py-0.5 text-[10px] font-medium text-white shadow`}
                  >
                    {r.label}
                  </span>
                </div>
              );
            })}

            {draftRect && (
              <div
                style={draftRect}
                className="absolute border-2 border-dashed border-cyan-300 bg-cyan-400/20 pointer-events-none"
              />
            )}
          </div>
        </div>

        {/* Region List & Fine-tuning */}
        <div className="space-y-4 rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">
              Bước 3.2: Danh sách vùng che ({regions.length})
            </h3>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => addManualRegion()}
                className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
              >
                <Plus className="h-3.5 w-3.5" />
                Thêm vùng thủ công
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveRegions()}
                className="inline-flex items-center gap-1 rounded-lg border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-3 py-1.5 text-xs font-medium text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                Lưu tọa độ
              </button>
            </div>
          </div>

          {regions.length === 0 ? (
            <div className="rounded-xl border border-white/[0.08] bg-[#121316] p-6 text-center text-xs text-[#8E95A5]">
              Chưa phát hiện vùng chữ/logo nào. Bạn có thể bấm <strong>Quét OCR tự động</strong>, hoặc kéo chuột trực tiếp trên ảnh bên trái để vẽ vùng che thủ công.
            </div>
          ) : (
            <div className="max-h-[470px] space-y-3 overflow-y-auto pr-1">
              {regions.map((r) => {
                const st = KIND_STYLE[r.kind];
                const isSel = r.id === selectedId;
                return (
                  <div
                    key={r.id}
                    onClick={() => setSelectedId(r.id)}
                    className={`rounded-xl border p-3.5 space-y-2.5 transition ${
                      isSel
                        ? "border-[#FF5A36] bg-[#0E0F12]"
                        : "border-white/[0.08] bg-[#121316]/80 hover:border-white/[0.12]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={r.enabled}
                          onChange={(e) => updateRegion(r.id, { enabled: e.target.checked })}
                          className="h-4 w-4 rounded accent-[#FF5A36]"
                          title="Bật / Tắt vùng che"
                        />
                        <span className={`rounded px-2 py-0.5 text-[11px] font-semibold ${st.badge}`}>
                          {st.label}
                        </span>
                        <input
                          type="text"
                          value={r.label}
                          onChange={(e) => updateRegion(r.id, { label: e.target.value })}
                          className="w-40 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-xs font-medium text-white"
                        />
                      </div>

                      <div className="flex items-center gap-2 text-xs">
                        <select
                          value={r.method}
                          onChange={(e) => updateRegion(r.id, { method: e.target.value as MaskMethod })}
                          className="rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-xs text-[#E3E5EA]"
                        >
                          <option value="inpaint">Xóa nền thông minh (Inpaint · Khuyên dùng)</option>
                          <option value="delogo">Xóa logo mịn (delogo)</option>
                          <option value="boxblur">Làm mờ (boxblur)</option>
                          <option value="drawbox">Che hộp màu (drawbox)</option>
                        </select>
                        <button
                          type="button"
                          onClick={() => setRegions((prev) => prev.filter((item) => item.id !== r.id))}
                          className="rounded p-1 text-[#6E7585] hover:bg-rose-500/15 hover:text-rose-400"
                          title="Xóa vùng này"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {r.sample_texts.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {r.sample_texts.map((txt, i) => (
                          <span
                            key={i}
                            className="rounded bg-[#222630] px-2 py-0.5 text-[11px] text-[#C3C8D4]"
                          >
                            &ldquo;{txt}&rdquo;
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                      <label className="flex flex-col gap-0.5 text-[11px] text-[#8E95A5]">
                        X (px)
                        <input
                          type="number"
                          value={r.x}
                          onChange={(e) => updateRegion(r.id, { x: Number(e.target.value) })}
                          className="rounded border border-white/[0.12] bg-[#1A1D24] px-2 py-1 font-mono text-[#F4F5F7]"
                        />
                      </label>
                      <label className="flex flex-col gap-0.5 text-[11px] text-[#8E95A5]">
                        Y (px)
                        <input
                          type="number"
                          value={r.y}
                          onChange={(e) => updateRegion(r.id, { y: Number(e.target.value) })}
                          className="rounded border border-white/[0.12] bg-[#1A1D24] px-2 py-1 font-mono text-[#F4F5F7]"
                        />
                      </label>
                      <label className="flex flex-col gap-0.5 text-[11px] text-[#8E95A5]">
                        Rộng W (px)
                        <input
                          type="number"
                          value={r.w}
                          onChange={(e) => updateRegion(r.id, { w: Number(e.target.value) })}
                          className="rounded border border-white/[0.12] bg-[#1A1D24] px-2 py-1 font-mono text-[#F4F5F7]"
                        />
                      </label>
                      <label className="flex flex-col gap-0.5 text-[11px] text-[#8E95A5]">
                        Cao H (px)
                        <input
                          type="number"
                          value={r.h}
                          onChange={(e) => updateRegion(r.id, { h: Number(e.target.value) })}
                          className="rounded border border-white/[0.12] bg-[#1A1D24] px-2 py-1 font-mono text-[#F4F5F7]"
                        />
                      </label>
                    </div>

                    {r.method === "boxblur" && (
                      <label className="flex items-center gap-3 text-xs text-[#C3C8D4]">
                        <span>Độ mờ (Blur): {r.blur_strength}</span>
                        <input
                          type="range"
                          min={4}
                          max={50}
                          value={r.blur_strength}
                          onChange={(e) => updateRegion(r.id, { blur_strength: Number(e.target.value) })}
                          className="flex-1 accent-[#FF5A36]"
                        />
                      </label>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Step 3.2b: Styled Hardsub (ASS) & Marketing Overlays */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Subtitles className="h-4 w-4 text-amber-400" />
            Bước 3.2b: Đốt phụ đề mới (Hardsub) &amp; Overlay Marketing
          </h3>
          <button
            type="button"
            onClick={() => setShowOverlayPanel((prev) => !prev)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs text-[#C3C8D4] hover:bg-[#222630]"
          >
            <Tag className="h-3.5 w-3.5 text-[#FF5A36]" />
            {showOverlayPanel ? "Ẩn Overlay Marketing" : "Thêm Watermark / Nhãn Giá / Social Proof"}
          </button>
        </div>

        {/* Hardsub Options */}
        <div className="rounded-xl border border-white/[0.08] bg-[#121316]/80 p-3.5 space-y-3">
          <label className="inline-flex items-center gap-2 text-xs font-medium text-[#E3E5EA] cursor-pointer">
            <input
              type="checkbox"
              checked={burnSubtitles}
              disabled={availableSubLangs.length === 0}
              onChange={(e) => setBurnSubtitles(e.target.checked)}
              className="rounded accent-[#FF5A36]"
            />
            <span>
              Đốt phụ đề mới lên video (6 phong cách ASS, font Noto Sans sắc nét)
              {availableSubLangs.length === 0 && " — Cần phân tích/dịch lời thoại ở Stage 2 trước"}
            </span>
          </label>

          {burnSubtitles && availableSubLangs.length > 0 && (
            <div className="grid gap-3 sm:grid-cols-3 text-xs">
              <label className="space-y-1 text-[#C3C8D4]">
                <span>Phong cách phụ đề</span>
                <select
                  value={subStyle}
                  onChange={(e) => setSubStyle(e.target.value as SubtitleStyle)}
                  className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7]"
                >
                  <option value="tiktok_pop">TikTok Pop (Highlight từng chữ nổi bật)</option>
                  <option value="karaoke_highlight">Karaoke Highlight (Vàng chạy chữ)</option>
                  <option value="classic_box">Classic Box (Nền đen mờ)</option>
                  <option value="outline_bold">Outline Bold (Viền đen đậm)</option>
                  <option value="science_yellow">Science Yellow (Nền vàng chữ đen)</option>
                  <option value="minimal_clean">Minimal Clean (Tối giản)</option>
                </select>
              </label>

              <label className="space-y-1 text-[#C3C8D4]">
                <span>Vị trí phụ đề</span>
                <select
                  value={subPosition}
                  onChange={(e) => setSubPosition(e.target.value as SubtitlePosition)}
                  className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7]"
                >
                  <option value="bottom">Phía dưới (Khuyên dùng)</option>
                  <option value="middle">Ở giữa khung hình</option>
                  <option value="top">Phía trên</option>
                </select>
              </label>

              <label className="space-y-1 text-[#C3C8D4]">
                <span>Ngôn ngữ phụ đề</span>
                <select
                  value={subLanguage}
                  onChange={(e) => setSubLanguage(e.target.value)}
                  className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7]"
                >
                  {availableSubLangs.map((code) => (
                    <option key={code} value={code}>
                      {code.toUpperCase()}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
        </div>

        {/* Collapsible Marketing Overlay Panel */}
        {showOverlayPanel && (
          <div className="grid gap-3 rounded-xl border border-white/[0.08] bg-[#121316]/80 p-3.5 sm:grid-cols-3 text-xs">
            <div className="space-y-1.5">
              <label className="block font-medium text-[#E3E5EA]">Watermark thương hiệu</label>
              <input
                type="text"
                value={watermarkText}
                onChange={(e) => setWatermarkText(e.target.value)}
                placeholder="VD: @ShopCuaBan"
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7] placeholder:text-[#666C7A]"
              />
              <select
                value={watermarkPos}
                onChange={(e) => setWatermarkPos(e.target.value as CornerPosition)}
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-[#C3C8D4]"
              >
                <option value="top_right">Góc trên phải</option>
                <option value="top_left">Góc trên trái</option>
                <option value="bottom_right">Góc dưới phải</option>
                <option value="bottom_left">Góc dưới trái</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="block font-medium text-[#E3E5EA]">Nhãn Giá / Khuyến mãi</label>
              <input
                type="text"
                value={priceBadgeText}
                onChange={(e) => setPriceBadgeText(e.target.value)}
                placeholder="VD: Chỉ 99K - Freeship"
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7] placeholder:text-[#666C7A]"
              />
              <select
                value={priceBadgePos}
                onChange={(e) => setPriceBadgePos(e.target.value as CornerPosition)}
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-[#C3C8D4]"
              >
                <option value="top_left">Góc trên trái</option>
                <option value="top_right">Góc trên phải</option>
                <option value="bottom_left">Góc dưới trái</option>
                <option value="bottom_right">Góc dưới phải</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="block font-medium text-[#E3E5EA]">Social Proof (Bằng chứng XH)</label>
              <input
                type="text"
                value={socialProofText}
                onChange={(e) => setSocialProofText(e.target.value)}
                placeholder="VD: 4.9/5 | Đã bán 12.000+"
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-[#F4F5F7] placeholder:text-[#666C7A]"
              />
              <select
                value={socialProofPos}
                onChange={(e) => setSocialProofPos(e.target.value as CenterPosition)}
                className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-[#C3C8D4]"
              >
                <option value="top_center">Giữa phía trên</option>
                <option value="bottom_center">Giữa phía dưới</option>
              </select>
            </div>
          </div>
        )}
      </section>

      {/* Step 3.3: Render Master MP4 */}
      <section className="rounded-2xl border border-[#FF5A36]/40 bg-[#1A1D24] p-5 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
              <EyeOff className="h-4 w-4 text-emerald-400" />
              Bước 3.3: Che chữ &amp; Xuất bản Master (`master.mp4`)
            </h3>
            <label className="inline-flex items-center gap-2 text-xs text-[#C3C8D4] cursor-pointer">
              <input
                type="checkbox"
                checked={useStage2Audio}
                disabled={!hasStage2Audio}
                onChange={(e) => setUseStage2Audio(e.target.checked)}
                className="rounded accent-[#FF5A36]"
              />
              <span>
                Ghép cùng âm thanh lồng tiếng Stage 2 (`audio_final.wav`)
                {!hasStage2Audio && " — Chưa có file Stage 2, sẽ dùng âm thanh gốc"}
              </span>
            </label>
            <label className="inline-flex items-center gap-2 text-xs text-[#C3C8D4] cursor-pointer">
              <input
                type="checkbox"
                checked={smartCropEdgeWatermarks}
                onChange={(e) => setSmartCropEdgeWatermarks(e.target.checked)}
                className="rounded accent-emerald-500"
              />
              <span>Tự động cắt gọn logo sát mép (Smart Crop — không để lại vết che)</span>
            </label>
          </div>

          <button
            type="button"
            disabled={rendering}
            onClick={() => void handleRenderMaster()}
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg hover:bg-emerald-500 disabled:opacity-50"
          >
            {rendering ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}
            {rendering ? "Đang che chữ & xuất Master..." : "Xuất bản Master (master.mp4)"}
          </button>
        </div>

        {renderInfo && <p className="mt-2 text-xs text-emerald-300">{renderInfo}</p>}

        {masterVideoUrl && (
          <div className="mt-4 flex flex-col gap-4 sm:flex-row">
            <div className="w-full sm:w-48 shrink-0 overflow-hidden rounded-xl border border-white/[0.08] bg-black">
              <video
                key={masterVideoUrl}
                src={masterVideoUrl}
                controls
                playsInline
                className="aspect-[9/16] w-full object-contain"
              />
            </div>

            <div className="flex flex-1 flex-col justify-between gap-3">
              <div>
                <p className="text-sm font-medium text-emerald-300">
                  master.mp4 đã xuất thành công (Stage 3 Done)
                </p>
                {masterMeta && (
                  <div className="mt-2 flex flex-wrap gap-2 text-xs">
                    <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                      {masterMeta.width}x{masterMeta.height}
                    </span>
                    <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                      {masterMeta.duration}s
                    </span>
                    <span className="rounded bg-[#FF5A36]/15 px-2 py-1 font-mono text-[#FFB4A3]">
                      {masterMeta.video_codec.toUpperCase()} / {masterMeta.audio_codec?.toUpperCase()} / {masterMeta.pix_fmt}
                    </span>
                    {masterMeta.has_faststart && (
                      <span className="rounded bg-emerald-500/15 px-2 py-1 font-mono text-emerald-300">
                        +faststart
                      </span>
                    )}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#121316]/80 px-3 py-2.5 text-xs text-[#8E95A5]">
                <span>Chọn bước tiếp theo sau khi xuất Master:</span>
                <div className="flex flex-wrap items-center gap-2">
                  <a
                    href={masterVideoUrl}
                    download={`${job.job_id}_master.mp4`}
                    className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-3 py-1.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
                  >
                    Tải Master MP4
                  </a>
                  {onProceedStage4 && (
                    <button
                      type="button"
                      onClick={onProceedStage4}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      Hoàn thành ngay / Mở OpenCut (Stage 4)
                      <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
