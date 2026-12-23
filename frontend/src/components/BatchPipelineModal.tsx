import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FolderOpen,
  Layers,
  Loader2,
  Play,
  Send,
  Square,
  X,
  XCircle,
} from "lucide-react";
import { getDubbingLanguages, openOutputFolder } from "../api/client";
import type {
  AudioMode,
  BatchRunRecord,
  BatchStartPayload,
  LanguageOption,
  MaskMethod,
  UnifiedVideoItem,
} from "../types/api";

interface BatchPipelineModalProps {
  open: boolean;
  onClose: () => void;
  collectionId: string | null;
  filteredItems: UnifiedVideoItem[];
  approvedItems: UnifiedVideoItem[];
  activeBatch: BatchRunRecord | null;
  onStartBatch: (payload: BatchStartPayload) => Promise<void>;
  onCancelBatch: (batchId: string) => Promise<void>;
  onResetBatchView: () => void;
  onOpenJob: (jobId: string, stage: number) => void;
  onViewResults: (jobIds: string[]) => void;
  defaultAffiliateMode?: boolean;
  defaultProductName?: string;
  defaultProductPrice?: string;
  defaultProductUsp?: string;
}

const STAGE_LABEL_MAP: Record<string, string> = {
  queued: "Đang chờ",
  stage1_download: "Stage 1 · Đang tải & chuẩn hóa 9:16",
  stage2_dubbing: "Stage 2 · Dịch & Lồng tiếng",
  stage3_masking: "Stage 3 · Quét OCR & Che chữ/Logo",
  stage4_finalize: "Stage 4 · Chốt nguồn Stage 5",
  stage5_variants: "Stage 5 · Nhân bản biến thể",
  stage1_done: "Hoàn tất Stage 1",
  stage2_done: "Hoàn tất Stage 1–2",
  stage3_done: "Hoàn tất Stage 1–3",
  stage4_done: "Hoàn tất Stage 1–4",
  stage5_done: "Hoàn tất trọn bộ 1–5",
  cancelled: "Đã hủy",
};

export function BatchPipelineModal({
  open,
  onClose,
  collectionId,
  filteredItems,
  approvedItems,
  activeBatch,
  onStartBatch,
  onCancelBatch,
  onResetBatchView,
  onOpenJob,
  onViewResults,
  defaultAffiliateMode = true,
  defaultProductName = "",
  defaultProductPrice = "",
  defaultProductUsp = "",
}: BatchPipelineModalProps) {
  const [scope, setScope] = useState<"filtered" | "approved">(
    approvedItems.length > 0 ? "approved" : "filtered"
  );
  const [maxItems, setMaxItems] = useState<number>(10);
  const [maxStage, setMaxStage] = useState<number>(5);
  const [targetLanguage, setTargetLanguage] = useState("vi");
  const [audioMode, setAudioMode] = useState<AudioMode>("keep_bgm");
  const [autoDetectMasks, setAutoDetectMasks] = useState(true);
  const [maskMethod, setMaskMethod] = useState<MaskMethod>("inpaint");
  const [smartCropEdgeWatermarks, setSmartCropEdgeWatermarks] = useState(true);
  const [variantCount, setVariantCount] = useState(1);
  const [enableVisualVariations, setEnableVisualVariations] = useState(true);
  const [affiliateMode, setAffiliateMode] = useState(defaultAffiliateMode);
  const [productName, setProductName] = useState(defaultProductName);
  const [productPrice, setProductPrice] = useState(defaultProductPrice);
  const [productUsp, setProductUsp] = useState(defaultProductUsp);
  const [burnSubtitles, setBurnSubtitles] = useState(true);
  const [enableAffiliateOverlay, setEnableAffiliateOverlay] = useState(true);
  const [languages, setLanguages] = useState<LanguageOption[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const initScope = approvedItems.length > 0 ? "approved" : "filtered";
    setScope(initScope);
    const poolLen = initScope === "approved" ? approvedItems.length : filteredItems.length;
    setMaxItems(poolLen > 10 ? 10 : 0);
    setAffiliateMode(defaultAffiliateMode);
    setProductName(defaultProductName);
    setProductPrice(defaultProductPrice);
    setProductUsp(defaultProductUsp);
    setBurnSubtitles(defaultAffiliateMode);
    setEnableAffiliateOverlay(defaultAffiliateMode);
    setErrMsg(null);
    if (languages.length === 0) {
      void getDubbingLanguages()
        .then((res) => setLanguages(res.languages))
        .catch(() => {});
    }
  }, [
    open,
    approvedItems.length,
    filteredItems.length,
    languages.length,
    defaultAffiliateMode,
    defaultProductName,
    defaultProductPrice,
    defaultProductUsp,
  ]);

  if (!open) return null;

  const targetItems = scope === "approved" && approvedItems.length > 0 ? approvedItems : filteredItems;
  const effectiveItems = maxItems > 0 ? targetItems.slice(0, maxItems) : targetItems;

  const handleStart = async () => {
    if (effectiveItems.length === 0) {
      setErrMsg("Không có video nào để chạy.");
      return;
    }
    setSubmitting(true);
    setErrMsg(null);
    try {
      await onStartBatch({
        collection_id: collectionId,
        items: effectiveItems,
        approve_in_collection: true,
        max_stage: maxStage,
        target_language: targetLanguage,
        audio_mode: audioMode,
        bgm_volume: 0.3,
        bgm_ducking: true,
        auto_detect_masks: autoDetectMasks,
        mask_method: maskMethod,
        smart_crop_edge_watermarks: smartCropEdgeWatermarks,
        variant_count: variantCount,
        enable_visual_variations: enableVisualVariations,
        affiliate_mode: affiliateMode,
        product_name: productName,
        product_price: productPrice,
        product_usp: productUsp,
        burn_subtitles: burnSubtitles || affiliateMode,
        subtitle_style: "tiktok_pop",
        enable_affiliate_overlay: enableAffiliateOverlay || affiliateMode,
      });
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : "Không khởi chạy được batch.");
    } finally {
      setSubmitting(false);
    }
  };

  const processedCount = activeBatch
    ? activeBatch.completed_count + activeBatch.failed_count
    : 0;
  const pct =
    activeBatch && activeBatch.total_count > 0
      ? Math.round((processedCount / activeBatch.total_count) * 100)
      : 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-white/[0.1] bg-[#14161B] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#FF5A36]/15 text-[#FF5A36]">
              <Layers className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-[#F4F5F7]">
                Duyệt &amp; Chạy Pipeline Hàng Loạt
              </h2>
              <p className="text-[11px] text-[#8E95A5]">
                Tự động tải nhiều video về Job và chạy tiếp qua các Stage 2 → 5
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[#8E95A5] transition hover:bg-white/[0.06] hover:text-[#F4F5F7]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {!activeBatch ? (
            <>
              {/* 1. Scope */}
              <div className="space-y-2">
                <label className="font-mono text-[11px] uppercase tracking-wider text-[#8E95A5]">
                  1. Chọn nhóm video cần chạy
                </label>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <button
                    type="button"
                    onClick={() => setScope("filtered")}
                    className={`rounded-xl border p-3 text-left transition ${
                      scope === "filtered"
                        ? "border-[#FF5A36] bg-[#FF5A36]/10 text-[#F4F5F7]"
                        : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:border-white/20"
                    }`}
                  >
                    <div className="font-semibold text-[#F4F5F7]">
                      Duyệt tất cả &amp; chạy danh sách đang lọc
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-[#FFB4A3]">
                      {filteredItems.length} video
                    </div>
                  </button>

                  <button
                    type="button"
                    disabled={approvedItems.length === 0}
                    onClick={() => setScope("approved")}
                    className={`rounded-xl border p-3 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
                      scope === "approved"
                        ? "border-[#10B981] bg-[#10B981]/10 text-[#F4F5F7]"
                        : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:border-white/20"
                    }`}
                  >
                    <div className="font-semibold text-[#F4F5F7]">
                      Chỉ chạy các video Đã duyệt
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-emerald-300">
                      {approvedItems.length} video đã duyệt
                    </div>
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <span className="text-[11px] text-[#8E95A5]">Số video chạy đợt này:</span>
                  {[
                    { value: 1, label: "1 (Test nhanh)" },
                    { value: 5, label: "5 video" },
                    { value: 10, label: "10 video" },
                    { value: 20, label: "20 video" },
                    { value: 0, label: `Tất cả (${targetItems.length})` },
                  ].map((preset) => {
                    const active = maxItems === preset.value;
                    return (
                      <button
                        key={preset.value}
                        type="button"
                        onClick={() => setMaxItems(preset.value)}
                        className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                          active
                            ? "border-[#FF5A36]/70 bg-[#FF5A36]/15 text-[#FFB4A3]"
                            : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:text-[#F4F5F7]"
                        }`}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 2. Target Stage */}
              <div className="space-y-2">
                <label className="font-mono text-[11px] uppercase tracking-wider text-[#8E95A5]">
                  2. Chạy tự động tới giai đoạn nào?
                </label>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    { stage: 1, title: "Stage 1", desc: "Chỉ tải về tạo Job" },
                    { stage: 2, title: "Stage 1 → 2", desc: "Tải + Dịch & Lồng tiếng" },
                    { stage: 3, title: "Stage 1 → 3", desc: "+ Quét & Che chữ/Logo" },
                    { stage: 5, title: "Trọn bộ 1 → 5", desc: "+ Nhân bản biến thể" },
                  ].map((opt) => (
                    <button
                      key={opt.stage}
                      type="button"
                      onClick={() => setMaxStage(opt.stage)}
                      className={`rounded-xl border p-2.5 text-left transition ${
                        maxStage === opt.stage
                          ? "border-[#FF5A36] bg-[#FF5A36]/15 text-[#F4F5F7]"
                          : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:border-white/20"
                      }`}
                    >
                      <div className="font-semibold text-[#F4F5F7]">{opt.title}</div>
                      <div className="mt-0.5 text-[11px] leading-snug">{opt.desc}</div>
                    </button>
                  ))}
                </div>
              </div>

              {/* 3. Pipeline Settings */}
              {maxStage >= 2 && (
                <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#1A1D24] p-4">
                  <div className="font-mono text-[11px] uppercase tracking-wider text-[#8E95A5]">
                    3. Cấu hình tự động cho toàn bộ batch
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-[11px] text-[#8E95A5]">
                        Ngôn ngữ dịch &amp; lồng tiếng
                      </label>
                      <select
                        value={targetLanguage}
                        onChange={(e) => setTargetLanguage(e.target.value)}
                        className="studio-input w-full px-2.5 py-1.5 text-xs text-[#F4F5F7]"
                      >
                        {languages.length > 0 ? (
                          languages.map((l) => (
                            <option key={l.code} value={l.code} className="bg-[#1A1D24]">
                              {l.native_name} ({l.code})
                            </option>
                          ))
                        ) : (
                          <>
                            <option value="vi" className="bg-[#1A1D24]">Tiếng Việt (vi)</option>
                            <option value="en" className="bg-[#1A1D24]">English (en)</option>
                            <option value="zh" className="bg-[#1A1D24]">中文 (zh)</option>
                          </>
                        )}
                      </select>
                    </div>

                    <div>
                      <label className="mb-1 block text-[11px] text-[#8E95A5]">
                        Âm thanh gốc
                      </label>
                      <select
                        value={audioMode}
                        onChange={(e) => setAudioMode(e.target.value as AudioMode)}
                        className="studio-input w-full px-2.5 py-1.5 text-xs text-[#F4F5F7]"
                      >
                        <option value="keep_bgm" className="bg-[#1A1D24]">
                          Giữ nhạc nền gốc (tách giọng)
                        </option>
                        <option value="mute_original" className="bg-[#1A1D24]">
                          Tắt tiếng gốc hoàn toàn
                        </option>
                      </select>
                    </div>

                    <label className="flex items-center gap-2 text-xs font-medium text-amber-200 sm:col-span-2">
                      <input
                        type="checkbox"
                        checked={affiliateMode}
                        onChange={(e) => {
                          setAffiliateMode(e.target.checked);
                          if (e.target.checked) {
                            setBurnSubtitles(true);
                            setEnableAffiliateOverlay(true);
                          }
                        }}
                        className="accent-amber-500"
                      />
                      Chế độ Affiliate Ra Đơn (Tự viết lời Hook→USP→CTA, gắn phụ đề TikTok Pop &amp; nhãn giá/giỏ hàng)
                    </label>
                    <label className="flex items-center gap-2 text-xs text-[#F4F5F7]">
                      <input
                        type="checkbox"
                        checked={burnSubtitles || affiliateMode}
                        disabled={affiliateMode}
                        onChange={(e) => setBurnSubtitles(e.target.checked)}
                        className="accent-[#FF5A36]"
                      />
                      Gắn phụ đề TikTok Pop tự động
                    </label>
                    <label className="flex items-center gap-2 text-xs text-[#F4F5F7]">
                      <input
                        type="checkbox"
                        checked={enableAffiliateOverlay || affiliateMode}
                        disabled={affiliateMode}
                        onChange={(e) => setEnableAffiliateOverlay(e.target.checked)}
                        className="accent-[#FF5A36]"
                      />
                      Gắn nhãn giá / CTA giỏ hàng
                    </label>
                    {maxStage >= 3 && (
                      <>
                        <label className="flex items-center gap-2 text-xs text-[#F4F5F7]">
                          <input
                            type="checkbox"
                            checked={autoDetectMasks}
                            onChange={(e) => setAutoDetectMasks(e.target.checked)}
                            className="accent-[#FF5A36]"
                          />
                          Tự động quét OCR &amp; che phụ đề/logo (Stage 3)
                        </label>

                        <div>
                          <label className="mb-1 block text-[11px] text-[#8E95A5]">
                            Kiểu che chữ/logo
                          </label>
                          <select
                            value={maskMethod}
                            disabled={!autoDetectMasks}
                            onChange={(e) => setMaskMethod(e.target.value as MaskMethod)}
                            className="studio-input w-full px-2.5 py-1.5 text-xs text-[#F4F5F7] disabled:opacity-50"
                          >
                            <option value="inpaint" className="bg-[#1A1D24]">
                              Xóa nền thông minh (Inpaint · Khuyên dùng)
                            </option>
                            <option value="delogo" className="bg-[#1A1D24]">Delogo</option>
                            <option value="boxblur" className="bg-[#1A1D24]">Làm mờ (Box Blur)</option>
                            <option value="drawbox" className="bg-[#1A1D24]">Che hộp màu (Drawbox)</option>
                          </select>
                        </div>

                        <label className="flex items-center gap-2 text-xs text-[#F4F5F7] sm:col-span-2">
                          <input
                            type="checkbox"
                            checked={smartCropEdgeWatermarks}
                            disabled={!autoDetectMasks}
                            onChange={(e) => setSmartCropEdgeWatermarks(e.target.checked)}
                            className="accent-emerald-500"
                          />
                          Tự động cắt gọn logo sát mép (Smart Crop — không để lại vết che)
                        </label>
                      </>
                    )}

                    {maxStage >= 5 && (
                      <>
                        <div>
                          <label className="mb-1 block text-[11px] text-[#8E95A5]">
                            Số biến thể mỗi video (Stage 5)
                          </label>
                          <input
                            type="number"
                            min={1}
                            max={10}
                            value={variantCount}
                            onChange={(e) =>
                              setVariantCount(Math.max(1, Math.min(10, Number(e.target.value) || 1)))
                            }
                            className="studio-input w-full px-2.5 py-1.5 text-xs text-[#F4F5F7]"
                          />
                          <p className="mt-1 text-[10px] leading-snug text-[#8E95A5]">
                            Video ngắn (≤ 65s) tự động xuất 1 video trọn vẹn; chỉ video dài &gt; 65s mới chia nhiều bản.
                          </p>
                        </div>

                        <label className="flex items-center gap-2 self-end pb-1.5 text-xs text-[#F4F5F7]">
                          <input
                            type="checkbox"
                            checked={enableVisualVariations}
                            onChange={(e) => setEnableVisualVariations(e.target.checked)}
                            className="accent-[#FF5A36]"
                          />
                          Biến đổi màu/zoom nhẹ cho mỗi biến thể
                        </label>
                      </>
                    )}
                  </div>
                </div>
              )}

              {errMsg && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-200">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
                  <span>{errMsg}</span>
                </div>
              )}
            </>
          ) : (
            /* Live Batch Progress View */
            <div className="space-y-4">
              <div className="rounded-xl border border-white/[0.08] bg-[#1A1D24] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {activeBatch.status === "running" ? (
                      <Loader2 className="h-4 w-4 animate-spin text-[#FF5A36]" />
                    ) : activeBatch.status === "completed" ? (
                      <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
                    ) : (
                      <AlertTriangle className="h-4 w-4 text-amber-400" />
                    )}
                    <span className="font-semibold text-[#F4F5F7]">
                      {activeBatch.status === "running"
                        ? `Đang xử lý ${Math.min(activeBatch.current_index + 1, activeBatch.total_count)} / ${activeBatch.total_count} video...`
                        : activeBatch.status === "completed"
                        ? `Hoàn tất toàn bộ ${activeBatch.completed_count}/${activeBatch.total_count} video`
                        : activeBatch.status === "cancelled"
                        ? `Đã dừng (${activeBatch.completed_count} hoàn tất)`
                        : `Hoàn tất: ${activeBatch.completed_count} thành công, ${activeBatch.failed_count} lỗi`}
                    </span>
                  </div>
                  <span className="font-mono text-[11px] text-[#8E95A5]">
                    {pct}% · Tới Stage {activeBatch.max_stage}
                  </span>
                </div>

                <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-[#0E0F12]">
                  <div
                    className="h-full rounded-full bg-[#FF5A36] transition-all duration-300"
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>

              {activeBatch.status !== "running" && activeBatch.completed_count > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/45 bg-emerald-500/12 p-4">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="text-sm font-semibold text-emerald-200">
                      Đã hoàn thành {activeBatch.completed_count} video!
                    </div>
                    <p className="text-[11px] text-emerald-100/85">
                      Tất cả video đã sẵn sàng để xem trước thành quả và đăng trực tiếp lên TikTok.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      const jobIds = activeBatch.items
                        .map((it) => it.job_id)
                        .filter((id): id is string => Boolean(id));
                      onViewResults(jobIds);
                      onClose();
                    }}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2 text-xs font-semibold text-white shadow-lg transition hover:brightness-110"
                  >
                    <Send className="h-3.5 w-3.5" />
                    Xem thành quả &amp; Đăng TikTok
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              <div className="max-h-[340px] space-y-2 overflow-y-auto pr-1">
                {activeBatch.items.map((it, idx) => (
                  <div
                    key={it.key}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.07] bg-[#1A1D24] px-3.5 py-2.5"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[10px] text-[#8E95A5]">#{idx + 1}</span>
                        {it.status === "running" && (
                          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#FF5A36]" />
                        )}
                        {it.status === "completed" && (
                          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#10B981]" />
                        )}
                        {it.status === "failed" && (
                          <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                        )}
                        <span className="truncate font-medium text-[#F4F5F7]" title={it.title}>
                          {it.title}
                        </span>
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-2 pl-6 text-[11px]">
                        <span className="font-mono text-[#8E95A5]">
                          {STAGE_LABEL_MAP[it.current_stage] || it.current_stage}
                        </span>
                        {it.status === "running" && it.detail && (
                          <span className="text-[#FFB4A3]">· {it.detail}</span>
                        )}
                        {it.variants_count > 0 && (
                          <span className="rounded bg-[#10B981]/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                            {it.variants_count} biến thể
                          </span>
                        )}
                        {it.error && <span className="text-rose-300">{it.error}</span>}
                      </div>
                    </div>

                    {it.job_id && (
                      <button
                        type="button"
                        onClick={() => {
                          onOpenJob(it.job_id!, activeBatch.max_stage >= 5 ? 5 : activeBatch.max_stage);
                          onClose();
                        }}
                        className="studio-btn-ghost shrink-0 px-2.5 py-1 text-[11px] text-[#FFB4A3]"
                      >
                        Mở Job
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] bg-[#101216] px-5 py-3">
          <div className="text-[11px] text-[#8E95A5]">
            {activeBatch
              ? "Bạn có thể đóng cửa sổ này — batch vẫn tiếp tục chạy nền."
              : "Video nào bị lỗi sẽ được bỏ qua để các video còn lại vẫn chạy tiếp."}
          </div>

          <div className="flex items-center gap-2">
            {!activeBatch ? (
              <>
                <button type="button" onClick={onClose} className="studio-btn-ghost px-3 py-1.5 text-xs">
                  Đóng
                </button>
                <button
                  type="button"
                  disabled={submitting || effectiveItems.length === 0}
                  onClick={() => void handleStart()}
                  className="studio-btn-primary inline-flex items-center gap-1.5 px-4 py-1.5 text-xs disabled:opacity-50"
                >
                  {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  Bắt đầu chạy ({effectiveItems.length} video)
                </button>
              </>
            ) : activeBatch.status === "running" ? (
              <>
                <button type="button" onClick={onClose} className="studio-btn-ghost px-3 py-1.5 text-xs">
                  Ẩn (chạy nền)
                </button>
                <button
                  type="button"
                  disabled={activeBatch.cancel_requested}
                  onClick={() => void onCancelBatch(activeBatch.batch_id)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-50"
                >
                  <Square className="h-3 w-3" />
                  {activeBatch.cancel_requested ? "Đang dừng..." : "Dừng batch"}
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => void openOutputFolder()}
                  className="studio-btn-ghost inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  Mở thư mục
                </button>
                <button
                  type="button"
                  onClick={onResetBatchView}
                  className="studio-btn-ghost px-3 py-1.5 text-xs"
                >
                  Chạy batch mới
                </button>
                {activeBatch.completed_count > 0 ? (
                  <>
                    <button type="button" onClick={onClose} className="studio-btn-ghost px-3 py-1.5 text-xs">
                      Đóng
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const jobIds = activeBatch.items
                          .map((it) => it.job_id)
                          .filter((id): id is string => Boolean(id));
                        onViewResults(jobIds);
                        onClose();
                      }}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-1.5 text-xs font-semibold text-white shadow hover:brightness-110"
                    >
                      <Send className="h-3.5 w-3.5" />
                      Xem thành quả &amp; Đăng TikTok
                    </button>
                  </>
                ) : (
                  <button type="button" onClick={onClose} className="studio-btn-primary px-4 py-1.5 text-xs">
                    Xong
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
