import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Archive,
  Check,
  CheckCircle2,
  CheckSquare,
  Copy,
  CopyPlus,
  Download,
  Film,
  Loader2,
  Play,
  RefreshCw,
  Scissors,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";
import {
  deleteVariant,
  detectJobScenes,
  downloadVariantsBatch,
  fetchVoiceSampleBlob,
  generateVariants,
  getDubbingLanguages,
  getStage5State,
  getTikTokPublishKit,
} from "../api/client";
import { TikTokPublishModal, type TikTokPublishModalItem } from "./TikTokPublishModal";
import { VoiceSelectOptions } from "./VoiceSelectOptions";
import type {
  JobRecord,
  LanguageOption,
  SceneShot,
  Stage5StateResponse,
  TikTokGoal,
  TikTokPublishKitResponse,
  VariantItem,
  VoiceOption,
} from "../types/api";

interface Stage5VariantsPanelProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onOpenOutputs?: (jobId: string) => void;
}

export function Stage5VariantsPanel({ job, onJobUpdated, onOpenOutputs }: Stage5VariantsPanelProps) {
  const [state, setState] = useState<Stage5StateResponse | null>(null);
  const [languages, setLanguages] = useState<LanguageOption[]>([]);
  const [voices, setVoices] = useState<VoiceOption[]>([]);

  const [scenes, setScenes] = useState<SceneShot[]>([]);
  const [variants, setVariants] = useState<VariantItem[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  const [count, setCount] = useState(1);
  const [targetLanguage, setTargetLanguage] = useState("vi");
  const [voiceId, setVoiceId] = useState("");
  const [keepBgm, setKeepBgm] = useState(true);
  const [bgmVolume, setBgmVolume] = useState(0.25);
  const [enableVisualVariations, setEnableVisualVariations] = useState(true);
  const [enableAntiFingerprint, setEnableAntiFingerprint] = useState(true);
  const [tiktokGoal, setTiktokGoal] = useState<TikTokGoal>("growth_follow");
  const [productCtaHint, setProductCtaHint] = useState("");
  const [appendMode, setAppendMode] = useState(false);

  const [tiktokKit, setTiktokKit] = useState<TikTokPublishKitResponse | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [publishTarget, setPublishTarget] = useState<TikTokPublishModalItem | null>(null);

  const [loading, setLoading] = useState(true);
  const [mediaRev, setMediaRev] = useState(0);
  const [detectingScenes, setDetectingScenes] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [samplingVoice, setSamplingVoice] = useState(false);
  const [downloadingBatch, setDownloadingBatch] = useState(false);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const sampleAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    void getDubbingLanguages()
      .then((res) => {
        setLanguages(res.languages);
        setVoices(res.voices);
      })
      .catch(() => {});
  }, []);

  const loadState = async () => {
    setLoading(true);
    setError(null);
    try {
      const st = await getStage5State(job.job_id);
      setState(st);
      setMediaRev((r) => r + 1);
      setScenes(st.scenes);
      setVariants(st.variants);
      setSelectedIds(st.variants.map((v) => v.variant_id));
      setTargetLanguage(st.default_target_language || "vi");
      setVoiceId(st.default_voice_id || "");
      setKeepBgm(st.has_bgm);
      try {
        const kit = await getTikTokPublishKit(job.job_id, tiktokGoal, productCtaHint);
        setTiktokKit(kit);
      } catch {
        setTiktokKit(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được dữ liệu Stage 5.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setInfoMsg(null);
    void loadState();
  }, [job.job_id]);

  const langVoices = useMemo(() => {
    const filtered = voices.filter((v) => v.language_code === targetLanguage);
    return filtered.length > 0 ? filtered : voices;
  }, [voices, targetLanguage]);

  const handleLanguageChange = (code: string) => {
    setTargetLanguage(code);
    const lang = languages.find((l) => l.code === code);
    if (lang) {
      setVoiceId(lang.default_female_voice);
    }
  };

  const handlePlaySample = async () => {
    if (!voiceId) return;
    setSamplingVoice(true);
    setError(null);
    try {
      const sampleText =
        targetLanguage === "vi"
          ? "Xin chào, đây là giọng đọc tiếng Việt tự nhiên cho video ngắn."
          : "Hello, this is a voice sample for your short video.";
      const blob = await fetchVoiceSampleBlob({
        voice_id: voiceId,
        text: sampleText,
      });
      const url = URL.createObjectURL(blob);
      if (sampleAudioRef.current) {
        sampleAudioRef.current.src = url;
        await sampleAudioRef.current.play();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể phát giọng đọc thử.");
    } finally {
      setSamplingVoice(false);
    }
  };

  const handleDetectScenes = async (force = false) => {
    setDetectingScenes(true);
    setError(null);
    try {
      const res = await detectJobScenes(job.job_id, { force_redetect: force });
      setScenes(res.scenes);
      setInfoMsg(
        `Đã tách thành ${res.scenes.length} cảnh (${res.detection_method})${res.cached ? " [Cached scenes.json]" : ""}`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi tách cảnh PySceneDetect.");
    } finally {
      setDetectingScenes(false);
    }
  };

  const handleCopyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
    } catch {
      // ignore clipboard errors in headless mode
    }
  };

  const refreshKit = async (goalOverride?: TikTokGoal) => {
    try {
      const kit = await getTikTokPublishKit(job.job_id, goalOverride ?? tiktokGoal, productCtaHint);
      setTiktokKit(kit);
    } catch {
      // ignore
    }
  };

  const handleGenerate = async () => {
    setGenerating(true);
    setError(null);
    setInfoMsg(null);
    try {
      const res = await generateVariants(job.job_id, {
        count,
        target_language: targetLanguage,
        voice_id: voiceId,
        keep_bgm: keepBgm,
        bgm_volume: bgmVolume,
        enable_visual_variations: enableVisualVariations,
        enable_anti_fingerprint: enableAntiFingerprint,
        tiktok_goal: tiktokGoal,
        product_cta_hint: productCtaHint,
        append: appendMode,
      });
      setVariants(res.variants);
      setSelectedIds(res.variants.map((v) => v.variant_id));
      setInfoMsg(
        `Đã tạo ${res.generated_count} biến thể mới (Planner: ${res.planner_engine}${
          res.scenes_cached ? ", dùng cache scenes.json" : ""
        }).`
      );
      await loadState();
      // Refresh parent job state lightly via onJobUpdated
      onJobUpdated({ ...job, current_stage: "stage5_done", status: "variants_ready" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi nhân bản biến thể video.");
    } finally {
      setGenerating(false);
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const toggleSelectAll = () => {
    if (selectedIds.length === variants.length) {
      setSelectedIds([]);
    } else {
      setSelectedIds(variants.map((v) => v.variant_id));
    }
  };

  const handleBatchDownload = async (forceZip = false) => {
    if (selectedIds.length === 0) return;
    setDownloadingBatch(true);
    setError(null);
    try {
      const { blob, filename } = await downloadVariantsBatch(job.job_id, selectedIds, forceZip);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi tải hàng loạt.");
    } finally {
      setDownloadingBatch(false);
    }
  };

  const handleDeleteVariant = async (variantId: string) => {
    await deleteVariant(job.job_id, variantId);
    setVariants((prev) => prev.filter((v) => v.variant_id !== variantId));
    setSelectedIds((prev) => prev.filter((id) => id !== variantId));
  };

  if (loading || !state) {
    return (
      <div className="flex items-center justify-center rounded-2xl border border-white/[0.08] bg-[#14161B] p-12 text-sm text-[#8E95A5]">
        <Loader2 className="mr-2 h-5 w-5 animate-spin text-[#FF5A36]" />
        Đang tải dữ liệu Stage 5 của job {job.job_id}...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {infoMsg && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          <Sparkles className="h-4 w-4 shrink-0" />
          {infoMsg}
        </div>
      )}

      {/* Top 2 Clear PRD Choices: Tải về máy vs Nhân bản video */}
      <div className="grid gap-5 lg:grid-cols-[340px_1fr]">
        {/* Choice 1: Tải về máy (Master / OpenCut export) */}
        <section className="flex flex-col justify-between rounded-2xl border border-emerald-500/35 bg-[#1A1D24] p-5 shadow-xl">
          <div className="space-y-3">
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <Download className="h-5 w-5 text-emerald-400" />
              Lựa chọn 1: Tải về máy
            </h2>
            <p className="text-xs text-[#8E95A5]">
              File đầu ra: <code className="text-emerald-300">{state.master_input_name || "Chưa có"}</code>
            </p>

            {state.master_video_url && (
              <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-black">
                <video
                  key={`${state.master_video_url}_${mediaRev}`}
                  src={`${state.master_video_url}?v=${mediaRev}`}
                  controls
                  playsInline
                  className="aspect-[9/16] max-h-64 w-full object-contain"
                />
              </div>
            )}

            {state.master_meta && (
              <div className="flex flex-wrap gap-1.5 text-[11px] font-mono">
                <span className="rounded bg-[#222630] px-2 py-0.5 text-[#E3E5EA]">
                  {state.master_meta.width}x{state.master_meta.height}
                </span>
                <span className="rounded bg-[#222630] px-2 py-0.5 text-[#E3E5EA]">
                  {state.master_meta.duration}s
                </span>
                <span className="rounded bg-[#FF5A36]/15 px-2 py-0.5 text-[#FFB4A3]">
                  {state.master_meta.video_codec.toUpperCase()}/{state.master_meta.audio_codec?.toUpperCase()}
                </span>
              </div>
            )}
          </div>

          {state.master_video_url && (
            <a
              href={state.master_video_url}
              download={`${job.job_id}_${state.master_input_name}`}
              className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow hover:bg-emerald-500"
            >
              <Download className="h-4 w-4" />
              Tải về máy (.mp4)
            </a>
          )}
        </section>

        {/* Choice 2: Nhân bản video có nghĩa */}
        <section className="flex flex-col justify-between rounded-2xl border border-[#FF5A36]/40 bg-[#1A1D24] p-5 shadow-xl space-y-4">
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                  <CopyPlus className="h-5 w-5 text-[#FF5A36]" />
                  Lựa chọn 2: Nhân bản biến thể có nghĩa
                </h2>
                <p className="mt-0.5 text-xs text-[#8E95A5]">
                  Tách cảnh (`PySceneDetect`) &rarr; AI Storyboard đảo thứ tự cảnh (Hook/Body/CTA) + viết kịch bản mới &rarr; Lồng tiếng &amp; xuất chuẩn MP4.
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={detectingScenes}
                  onClick={() => void handleDetectScenes(false)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630] disabled:opacity-50"
                >
                  {detectingScenes ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Scissors className="h-3.5 w-3.5" />}
                  Tách cảnh ({scenes.length})
                </button>
                {scenes.length > 0 && (
                  <button
                    type="button"
                    disabled={detectingScenes}
                    onClick={() => void handleDetectScenes(true)}
                    className="rounded-lg border border-white/[0.12] bg-[#0E0F12] p-1.5 text-[#8E95A5] hover:bg-[#222630] hover:text-white"
                    title="Tách cảnh lại"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>

            {/* Scene Strip */}
            {scenes.length > 0 && (
              <div className="flex gap-2 overflow-x-auto pb-1">
                {scenes.map((sc) => (
                  <div
                    key={sc.scene_id}
                    className="w-28 shrink-0 overflow-hidden rounded-xl border border-white/[0.08] bg-[#0E0F12] text-[11px]"
                  >
                    {sc.thumbnail_url ? (
                      <img
                        src={sc.thumbnail_url}
                        alt={`Scene ${sc.scene_id}`}
                        className="h-20 w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-20 items-center justify-center bg-[#1A1D24] text-[#6E7585]">
                        <Film className="h-4 w-4" />
                      </div>
                    )}
                    <div className="p-1.5">
                      <div className="flex items-center justify-between font-mono text-[10px]">
                        <span className="font-semibold text-[#FFB4A3]">Cảnh #{sc.scene_id}</span>
                        <span className="uppercase text-amber-300">{sc.role_hint}</span>
                      </div>
                      <p className="text-[10px] text-[#8E95A5]">
                        {sc.start.toFixed(1)}s–{sc.end.toFixed(1)}s
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Controls */}
            <div className="grid gap-3 sm:grid-cols-4">
              <label className="flex flex-col gap-1 text-xs text-[#C3C8D4]">
                <span>Số lượng biến thể (N):</span>
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={count}
                  onChange={(e) => setCount(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
                  className="rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-sm font-semibold text-white outline-none focus:border-[#FF5A36]"
                />
              </label>

              <label className="flex flex-col gap-1 text-xs text-[#C3C8D4]">
                <span>Ngôn ngữ kịch bản mới:</span>
                <select
                  value={targetLanguage}
                  onChange={(e) => handleLanguageChange(e.target.value)}
                  className="rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-xs text-[#F4F5F7] outline-none focus:border-[#FF5A36]"
                >
                  {languages.map((l) => (
                    <option key={l.code} value={l.code}>
                      {l.native_name} ({l.code})
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1 text-xs text-[#C3C8D4] sm:col-span-2">
                <span>Giọng đọc lồng tiếng:</span>
                <div className="flex gap-2">
                  <select
                    value={voiceId}
                    onChange={(e) => setVoiceId(e.target.value)}
                    className="min-w-0 flex-1 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-xs text-[#F4F5F7] outline-none focus:border-[#FF5A36]"
                  >
                    <VoiceSelectOptions voices={langVoices} currentVoiceId={voiceId} />
                  </select>
                  <button
                    type="button"
                    disabled={samplingVoice || !voiceId}
                    onClick={() => void handlePlaySample()}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-3 py-2 text-xs font-medium text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
                  >
                    {samplingVoice ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                    Nghe thử
                  </button>
                </div>
              </label>
            </div>
            <audio ref={sampleAudioRef} className="hidden" />

            {/* TikTok Creator Mode (1,000 Follow / Affiliate) */}
            <div className="grid gap-3 rounded-xl border border-emerald-500/20 bg-[#121316]/80 p-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs text-[#C3C8D4]">
                <span className="font-medium text-emerald-300">Mục tiêu kênh TikTok</span>
                <select
                  value={tiktokGoal}
                  onChange={(e) => {
                    const nextGoal = e.target.value as TikTokGoal;
                    setTiktokGoal(nextGoal);
                    void refreshKit(nextGoal);
                  }}
                  className="rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs text-[#F4F5F7] outline-none focus:border-emerald-400"
                >
                  <option value="growth_follow">Tăng 1.000 Follow (Mở LIVE / Kênh ngách)</option>
                  <option value="affiliate_review">Bán Affiliate / Giỏ hàng TikTok Shop</option>
                  <option value="balanced">Cân bằng (Follow + Gợi ý sản phẩm)</option>
                </select>
              </label>

              <label className="flex flex-col gap-1 text-xs text-[#C3C8D4]">
                <span>Gợi ý CTA sản phẩm (tùy chọn)</span>
                <input
                  type="text"
                  value={productCtaHint}
                  onChange={(e) => setProductCtaHint(e.target.value)}
                  onBlur={() => void refreshKit()}
                  placeholder={
                    tiktokGoal === "affiliate_review"
                      ? "VD: Link ở giỏ hàng góc trái màn hình nhé"
                      : "Tự động theo mục tiêu tăng Follow"
                  }
                  className="rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs text-[#F4F5F7] outline-none focus:border-emerald-400 placeholder:text-[#666C7A]"
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-xs text-[#C3C8D4]">
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={enableVisualVariations}
                  onChange={(e) => setEnableVisualVariations(e.target.checked)}
                  className="rounded accent-[#FF5A36]"
                />
                <span>Biến thể hình nhẹ (Zoom / Màu LUT / Grain)</span>
              </label>

              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={enableAntiFingerprint}
                  onChange={(e) => setEnableAntiFingerprint(e.target.checked)}
                  className="rounded accent-emerald-500"
                />
                <span>Tối ưu độ nguyên bản TikTok (-14 LUFS &amp; xóa metadata)</span>
              </label>

              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={keepBgm}
                  disabled={!state.has_bgm}
                  onChange={(e) => setKeepBgm(e.target.checked)}
                  className="rounded accent-[#FF5A36]"
                />
                <span>Giữ nhạc nền (`bgm.wav`)</span>
              </label>

              {keepBgm && state.has_bgm && (
                <label className="inline-flex items-center gap-2">
                  <span>Nhạc: {Math.round(bgmVolume * 100)}%</span>
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={bgmVolume}
                    onChange={(e) => setBgmVolume(Number(e.target.value))}
                    className="w-24 accent-[#FF5A36]"
                  />
                </label>
              )}

              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={appendMode}
                  onChange={(e) => setAppendMode(e.target.checked)}
                  className="rounded accent-[#FF5A36]"
                />
                <span>Tạo thêm (giữ các biến thể cũ)</span>
              </label>
            </div>
          </div>

          <button
            type="button"
            disabled={generating || !state.master_input_name}
            onClick={() => void handleGenerate()}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#FF5A36] px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-indigo-600/25 hover:bg-[#FF6E4D] disabled:opacity-50"
          >
            {generating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {generating ? `Đang nhân bản ${count} video mới...` : `Nhân bản ${count} video mới`}
          </button>
        </section>
      </div>

      {/* TikTok Originality Score & Ready-to-Post Publish Kit */}
      {tiktokKit && (
        <section className="rounded-2xl border border-emerald-500/35 bg-[#1A1D24] p-5 shadow-xl space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-white">
                  TikTok Originality &amp; Bộ Đăng Bài Chuẩn ({tiktokKit.topic})
                </h3>
                <p className="text-xs text-[#8E95A5]">
                  Mức độ nguyên bản:{" "}
                  <strong className="text-emerald-300">{tiktokKit.originality_level}</strong>
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="rounded-xl border border-emerald-500/45 bg-emerald-500/15 px-3.5 py-1.5 font-mono text-base font-bold text-emerald-300">
                {tiktokKit.originality_score}/100
              </span>
            </div>
          </div>

          {/* Checklist pills */}
          <div className="flex flex-wrap gap-1.5">
            {tiktokKit.checklist.map((item) => (
              <span
                key={item.key}
                title={item.detail}
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] ${
                  item.passed
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                    : "border-amber-500/30 bg-amber-500/10 text-amber-200"
                }`}
              >
                <CheckCircle2 className="h-3 w-3 shrink-0" />
                {item.label}
              </span>
            ))}
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {/* Caption + Hashtags */}
            <div className="rounded-xl border border-white/[0.08] bg-[#121316] p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-[#F4F5F7]">Caption + Hashtag sẵn sàng đăng</span>
                <button
                  type="button"
                  onClick={() => void handleCopyText("caption", tiktokKit.caption)}
                  className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1 text-[11px] font-medium text-[#E3E5EA] hover:bg-[#222630]"
                >
                  {copiedKey === "caption" ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      Đã chép
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Copy Caption
                    </>
                  )}
                </button>
              </div>
              <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-[#C3C8D4]">
                {tiktokKit.caption}
              </pre>
            </div>

            {/* Pinned Comment & Growth Tips */}
            <div className="rounded-xl border border-white/[0.08] bg-[#121316] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-[#F4F5F7]">Bình luận ghim kéo tương tác</span>
                <button
                  type="button"
                  onClick={() => void handleCopyText("comment", tiktokKit.pinned_comment)}
                  className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1 text-[11px] font-medium text-[#E3E5EA] hover:bg-[#222630]"
                >
                  {copiedKey === "comment" ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      Đã chép
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Copy Comment
                    </>
                  )}
                </button>
              </div>
              <p className="text-xs text-amber-200">&ldquo;{tiktokKit.pinned_comment}&rdquo;</p>
              <ul className="list-disc space-y-1 pl-4 text-[11px] text-[#8E95A5]">
                {tiktokKit.growth_tips.map((tip, idx) => (
                  <li key={idx}>{tip}</li>
                ))}
              </ul>
            </div>
          </div>
        </section>
      )}

      {/* Variants Grid with Preview, Checkboxes & Batch Download */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <h3 className="text-sm font-semibold text-white">
              Danh sách biến thể đã nhân bản ({variants.length})
            </h3>
            {variants.length > 0 && (
              <button
                type="button"
                onClick={toggleSelectAll}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-2.5 py-1 text-xs text-[#C3C8D4] hover:bg-[#222630]"
              >
                {selectedIds.length === variants.length ? (
                  <CheckSquare className="h-3.5 w-3.5 text-[#FF5A36]" />
                ) : (
                  <Square className="h-3.5 w-3.5" />
                )}
                {selectedIds.length === variants.length ? "Bỏ chọn tất cả" : "Chọn tất cả"}
              </button>
            )}
          </div>

          {variants.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              {onOpenOutputs && (
                <button
                  type="button"
                  onClick={() => onOpenOutputs(job.job_id)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2 text-xs font-semibold text-white shadow hover:brightness-110"
                >
                  <Send className="h-3.5 w-3.5" />
                  Xem thành quả &amp; Đăng TikTok
                </button>
              )}
              <button
                type="button"
                disabled={downloadingBatch || selectedIds.length === 0}
                onClick={() => void handleBatchDownload(false)}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {downloadingBatch ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                Tải các bản đã chọn ({selectedIds.length})
              </button>
              {selectedIds.length >= 1 && (
                <button
                  type="button"
                  disabled={downloadingBatch}
                  onClick={() => void handleBatchDownload(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-3.5 py-2 text-xs font-medium text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
                >
                  <Archive className="h-3.5 w-3.5" />
                  Tải gói .ZIP
                </button>
              )}
            </div>
          )}
        </div>

        {variants.length === 0 ? (
          <div className="rounded-xl border border-white/[0.08] bg-[#121316] p-10 text-center text-xs text-[#8E95A5]">
            Chưa có biến thể nào. Nhập số lượng <strong>N</strong> và bấm <strong>Nhân bản video mới</strong> ở trên.
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {variants.map((v) => {
              const checked = selectedIds.includes(v.variant_id);
              return (
                <div
                  key={v.variant_id}
                  className={`flex flex-col overflow-hidden rounded-2xl border bg-[#0E0F12]/85 transition ${
                    checked ? "border-[#FF5A36] ring-1 ring-[#FF5A36]/40" : "border-white/[0.08]"
                  }`}
                >
                  {/* Card Header with Checkbox */}
                  <div className="flex items-center justify-between gap-2 border-b border-white/[0.08] px-3.5 py-2.5">
                    <label className="flex items-center gap-2 cursor-pointer min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSelect(v.variant_id)}
                        className="h-4 w-4 rounded accent-[#FF5A36]"
                      />
                      <span className="truncate text-xs font-semibold text-white">
                        {v.variant_id}: {v.strategy}
                      </span>
                    </label>
                    <button
                      type="button"
                      onClick={() => void handleDeleteVariant(v.variant_id)}
                      className="rounded p-1 text-[#6E7585] hover:bg-rose-500/15 hover:text-rose-400"
                      title="Xóa biến thể"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>

                  {/* 9:16 Video Player */}
                  <div className="bg-black p-2">
                    <video
                      key={`${v.video_url}_${v.created_at}`}
                      src={`${v.video_url}?v=${encodeURIComponent(v.created_at)}`}
                      controls
                      playsInline
                      className="aspect-[9/16] max-h-80 w-full rounded-lg object-contain"
                    />
                  </div>

                  {/* Metadata + Reordered Scene Flow + Rewritten Script */}
                  <div className="flex flex-1 flex-col justify-between gap-2.5 p-3.5 text-xs">
                    <div className="space-y-2">
                      <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                        <span className="rounded bg-[#FF5A36]/15 px-1.5 py-0.5 text-[#FFB4A3]">
                          Thứ tự: {v.scene_order.map((id) => `#${id}`).join(" → ")}
                        </span>
                        <span className="rounded bg-[#222630] px-1.5 py-0.5 text-[#C3C8D4]">
                          {v.probe_meta.duration}s
                        </span>
                        {v.visual_preset !== "none" && (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                            {v.visual_preset}
                          </span>
                        )}
                        {Boolean(v.originality_score && v.originality_score > 0) && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-300">
                            Original {v.originality_score}%
                          </span>
                        )}
                      </div>

                      <div className="max-h-28 space-y-1 overflow-y-auto rounded-lg border border-white/[0.08] bg-[#14161B] p-2">
                        {v.script_segments.map((seg, i) => (
                          <p key={i} className="text-[11px] leading-snug text-[#C3C8D4]">
                            <span className="mr-1 font-mono text-[10px] uppercase text-[#FF5A36]">
                              [{seg.role} #{seg.scene_id}]
                            </span>
                            {seg.text}
                          </p>
                        ))}
                      </div>
                    </div>

                    <div className="flex flex-col gap-1.5">
                      <button
                        type="button"
                        onClick={() =>
                          setPublishTarget({
                            job_id: job.job_id,
                            relative_path: `variants/${v.filename}`,
                            filename: v.filename,
                            title: v.title || `${v.variant_id}: ${v.strategy}`,
                            video_url: v.video_url,
                            tiktok_caption:
                              v.tiktok_caption ||
                              tiktokKit?.variant_captions?.[v.variant_id] ||
                              tiktokKit?.caption ||
                              "",
                            tiktok_hashtags: v.tiktok_hashtags || tiktokKit?.hashtags || [],
                            duration: v.probe_meta.duration,
                            width: v.probe_meta.width,
                            height: v.probe_meta.height,
                            size_bytes: v.probe_meta.size_bytes,
                            originality_score: v.originality_score,
                          })
                        }
                        className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-3 py-1.5 text-xs font-semibold text-white transition hover:brightness-110"
                      >
                        <Send className="h-3.5 w-3.5" />
                        Đăng TikTok
                      </button>
                      <a
                        href={v.video_url}
                        download={`${job.job_id}_${v.filename}`}
                        className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-3 py-1.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
                      >
                        <Download className="h-3.5 w-3.5" />
                        Tải {v.filename}
                      </a>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <TikTokPublishModal
        item={publishTarget}
        onClose={() => setPublishTarget(null)}
        onPublished={() => {
          onJobUpdated({ ...job });
        }}
      />
    </div>
  );
}
