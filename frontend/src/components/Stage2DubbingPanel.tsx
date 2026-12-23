import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  AudioWaveform,
  CheckCircle2,
  Languages,
  Loader2,
  Mic,
  Music,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SkipForward,
  Trash2,
  Upload,
  UserCheck,
  Volume2,
  VolumeX,
} from "lucide-react";
import {
  analyzeJobAudio,
  deleteClonedVoice,
  fetchVoiceSampleBlob,
  getDubbingLanguages,
  getStage2State,
  renderDubbedVideo,
  separateJobAudio,
  skipJobStage,
  translateJobScript,
  uploadClonedVoice,
  validateDubbingClaims,
} from "../api/client";
import { VoiceSelectOptions } from "./VoiceSelectOptions";
import type {
  AsrResult,
  AudioMode,
  CacheReport,
  ClaimViolation,
  Gender,
  JobRecord,
  LanguageOption,
  SpeakerProfile,
  TranscriptSegment,
  VideoMeta,
  VoiceOption,
} from "../types/api";

interface Stage2DubbingPanelProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onProceedStage3?: () => void;
}

export function Stage2DubbingPanel({ job, onJobUpdated, onProceedStage3 }: Stage2DubbingPanelProps) {
  const [languages, setLanguages] = useState<LanguageOption[]>([]);
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [showAllVoices, setShowAllVoices] = useState(false);

  const [asr, setAsr] = useState<AsrResult | null>(null);
  const [targetLanguage, setTargetLanguage] = useState("vi");
  const [audioMode, setAudioMode] = useState<AudioMode>("keep_bgm");
  const [bgmVolume, setBgmVolume] = useState(0.3);
  const [bgmDucking, setBgmDucking] = useState(true);
  const [speakers, setSpeakers] = useState<SpeakerProfile[]>([]);
  const [segments, setSegments] = useState<TranscriptSegment[]>([]);

  const [bgmUrl, setBgmUrl] = useState<string | null>(null);
  const [sepEngine, setSepEngine] = useState<string | null>(null);
  const [dubbedVideoUrl, setDubbedVideoUrl] = useState<string | null>(null);
  const [dubbedMeta, setDubbedMeta] = useState<VideoMeta | null>(null);
  const [cacheReport, setCacheReport] = useState<CacheReport | null>(null);
  const [translatorEngine, setTranslatorEngine] = useState<string | null>(null);

  const [loadingState, setLoadingState] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [separating, setSeparating] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [samplingVoiceId, setSamplingVoiceId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showClonePanel, setShowClonePanel] = useState(false);
  const [cloneName, setCloneName] = useState("");
  const [cloneGender, setCloneGender] = useState<Gender>("female");
  const [cloneFile, setCloneFile] = useState<File | null>(null);
  const [cloningVoice, setCloningVoice] = useState(false);
  const [cloneInfo, setCloneInfo] = useState<string | null>(null);
  const [skipping, setSkipping] = useState(false);
  const [checkingClaims, setCheckingClaims] = useState(false);
  const [claimViolations, setClaimViolations] = useState<ClaimViolation[] | null>(null);
  const [claimInfo, setClaimInfo] = useState<string | null>(null);

  const handleSkipStage2 = async () => {
    setSkipping(true);
    setError(null);
    try {
      const updated = await skipJobStage(job.job_id, "stage2");
      onJobUpdated(updated);
      onProceedStage3?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể bỏ qua Stage 2.");
    } finally {
      setSkipping(false);
    }
  };

  const handleValidateClaims = async (autoClean: boolean) => {
    if (segments.length === 0) return;
    setCheckingClaims(true);
    setError(null);
    try {
      const res = await validateDubbingClaims(job.job_id, {
        segments,
        auto_clean: autoClean,
        use_llm: true,
      });
      if (autoClean) {
        setSegments(res.cleaned_segments);
        setClaimViolations(res.is_clean ? [] : res.violations);
        setClaimInfo(
          res.violations.length > 0
            ? `Đã tự động sửa ${res.violations.length} cụm từ rủi ro Ads (${res.rewrite_engine}).`
            : "Kịch bản sạch, không có từ cấm quảng cáo."
        );
      } else {
        setClaimViolations(res.violations);
        setClaimInfo(
          res.violations.length === 0
            ? "An toàn! Không phát hiện claim vi phạm chính sách Meta/TikTok."
            : `Phát hiện ${res.violations.length} từ/cụm từ có nguy cơ vi phạm quảng cáo.`
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không kiểm tra được từ cấm Ads.");
    } finally {
      setCheckingClaims(false);
    }
  };

  const sampleAudioRef = useRef<HTMLAudioElement | null>(null);
  const cloneFileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    void getDubbingLanguages()
      .then((res) => {
        setLanguages(res.languages);
        setVoices(res.voices);
      })
      .catch(() => {
        // ignore; fallback handled on backend
      });
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoadingState(true);
    setError(null);
    setCacheReport(null);
    void getStage2State(job.job_id)
      .then((st) => {
        if (cancelled) return;
        setAsr(st.asr);
        setTargetLanguage(st.target_language || "vi");
        setAudioMode(st.audio_mode || "keep_bgm");
        setBgmVolume(st.bgm_volume ?? 0.3);
        setBgmDucking(st.bgm_ducking ?? true);
        setSpeakers(st.speakers || []);
        setSegments(st.segments || []);
        setBgmUrl(st.bgm_url ? `${st.bgm_url}?t=${Date.now()}` : null);
        setDubbedVideoUrl(st.dubbed_video_url ? `${st.dubbed_video_url}?t=${Date.now()}` : null);
        setDubbedMeta(st.dubbed_meta);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Không tải được trạng thái Stage 2.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingState(false);
      });
    return () => {
      cancelled = true;
    };
  }, [job.job_id]);

  const defaultVoiceFor = (langCode: string, gender: Gender): string => {
    const lang = languages.find((l) => l.code === langCode);
    if (lang) {
      return gender === "male" ? lang.default_male_voice : lang.default_female_voice;
    }
    const v = voices.find((item) => item.language_code === langCode && item.gender === gender);
    if (v) return v.short_name;
    return gender === "male" ? "en-US-AndrewNeural" : "en-US-AvaNeural";
  };

  const filteredVoices = useMemo(() => {
    if (showAllVoices) return voices;
    const byLang = voices.filter((v) => v.language_code === targetLanguage);
    return byLang.length > 0 ? byLang : voices;
  }, [voices, targetLanguage, showAllVoices]);

  const handleAnalyze = async (force = false) => {
    setAnalyzing(true);
    setError(null);
    try {
      const res = await analyzeJobAudio(job.job_id, { force_reanalyze: force });
      setAsr(res);
      setSpeakers(res.speakers);
      setSegments(res.segments);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi trích xuất ASR & người nói.");
    } finally {
      setAnalyzing(false);
    }
  };

  const handleTranslate = async (force = false) => {
    setTranslating(true);
    setError(null);
    try {
      const res = await translateJobScript(job.job_id, {
        target_language: targetLanguage,
        force_retranslate: force,
      });
      setTranslatorEngine(res.translator_engine + (res.cached ? " (cached)" : ""));
      setSegments(res.segments);
      // Update voices to match new target language while keeping manual gender overrides if already customized
      setSpeakers((prev) => {
        if (prev.length === 0) return res.speakers;
        return prev.map((spk) => ({
          ...spk,
          voice_id: defaultVoiceFor(targetLanguage, spk.gender),
        }));
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi dịch kịch bản.");
    } finally {
      setTranslating(false);
    }
  };

  const handleSeparateAudio = async (force = false) => {
    setSeparating(true);
    setError(null);
    try {
      const res = await separateJobAudio(job.job_id, { force_reseparate: force });
      setSepEngine(res.engine_used + (res.cached ? " (cached)" : ""));
      setBgmUrl(`${res.bgm_url}?t=${Date.now()}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi tách nhạc nền.");
    } finally {
      setSeparating(false);
    }
  };

  const handleRender = async () => {
    setRendering(true);
    setError(null);
    try {
      const res = await renderDubbedVideo(job.job_id, {
        target_language: targetLanguage,
        audio_mode: audioMode,
        bgm_volume: bgmVolume,
        bgm_ducking: bgmDucking,
        speakers,
        segments,
      });
      setDubbedVideoUrl(`${res.dubbed_video_url}?t=${Date.now()}`);
      setDubbedMeta(res.probe_meta);
      setCacheReport(res.cache_report);
      if (res.bgm_url) {
        setBgmUrl(`${res.bgm_url}?t=${Date.now()}`);
      }
      onJobUpdated(res.job);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi render video lồng tiếng.");
    } finally {
      setRendering(false);
    }
  };

  const handlePlayVoiceSample = async (spk: SpeakerProfile) => {
    if (!spk.voice_id) return;
    setSamplingVoiceId(spk.speaker_id);
    try {
      const firstLine =
        segments.find((s) => s.speaker_id === spk.speaker_id)?.translated_text ||
        segments.find((s) => s.speaker_id === spk.speaker_id)?.text ||
        "Xin chào, đây là giọng đọc thử nghiệm.";
      const blob = await fetchVoiceSampleBlob({
        voice_id: spk.voice_id,
        text: firstLine.slice(0, 120),
        rate: spk.rate,
        pitch: spk.pitch,
      });
      const url = URL.createObjectURL(blob);
      if (sampleAudioRef.current) {
        sampleAudioRef.current.src = url;
        await sampleAudioRef.current.play();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể phát giọng đọc thử.");
    } finally {
      setSamplingVoiceId(null);
    }
  };

  const handleCloneUpload = async () => {
    if (!cloneName.trim() || !cloneFile) return;
    setCloningVoice(true);
    setError(null);
    setCloneInfo(null);
    try {
      const created = await uploadClonedVoice({
        name: cloneName.trim(),
        gender: cloneGender,
        file: cloneFile,
      });
      const catalog = await getDubbingLanguages();
      setLanguages(catalog.languages);
      setVoices(catalog.voices);
      setSpeakers((prev) =>
        prev.map((spk, i) => (i === 0 ? { ...spk, voice_id: created.short_name, gender: created.gender } : spk))
      );
      setCloneInfo(`Đã thêm giọng clone "${created.friendly_name}". Bạn có thể bấm Nghe thử ngay!`);
      setCloneName("");
      setCloneFile(null);
      if (cloneFileInputRef.current) cloneFileInputRef.current.value = "";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể tạo giọng clone.");
    } finally {
      setCloningVoice(false);
    }
  };

  const handleDeleteClonedVoice = async (voiceId: string) => {
    try {
      await deleteClonedVoice(voiceId);
      const catalog = await getDubbingLanguages();
      setLanguages(catalog.languages);
      setVoices(catalog.voices);
      setSpeakers((prev) =>
        prev.map((spk) =>
          spk.voice_id === voiceId ? { ...spk, voice_id: defaultVoiceFor(targetLanguage, spk.gender) } : spk
        )
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không xóa được giọng clone.");
    }
  };

  const updateSpeaker = (speakerId: string, patch: Partial<SpeakerProfile>) => {
    setSpeakers((prev) =>
      prev.map((spk) => {
        if (spk.speaker_id !== speakerId) return spk;
        const next = { ...spk, ...patch };
        if (patch.gender && !patch.voice_id) {
          next.voice_id = defaultVoiceFor(targetLanguage, patch.gender);
        }
        return next;
      })
    );
  };

  const handleAddSpeaker = () => {
    const nextIdx = speakers.length;
    const newId = `SPEAKER_${String(nextIdx).padStart(2, "0")}`;
    const gender: Gender = nextIdx % 2 === 0 ? "female" : "male";
    setSpeakers((prev) => [
      ...prev,
      {
        speaker_id: newId,
        label: `Người nói ${nextIdx + 1}`,
        gender,
        median_f0_hz: null,
        gender_confidence: 1.0,
        voice_id: defaultVoiceFor(targetLanguage, gender),
        rate: "+0%",
        pitch: "+0Hz",
        segment_count: 0,
      },
    ]);
  };

  const handleDeleteSpeaker = (speakerId: string) => {
    if (speakers.length <= 1) return;
    const remaining = speakers.filter((s) => s.speaker_id !== speakerId);
    const fallbackId = remaining[0].speaker_id;
    setSpeakers(remaining);
    setSegments((prev) =>
      prev.map((seg) => (seg.speaker_id === speakerId ? { ...seg, speaker_id: fallbackId } : seg))
    );
  };

  if (loadingState) {
    return (
      <div className="flex items-center justify-center rounded-2xl border border-white/[0.08] bg-[#14161B] p-12 text-sm text-[#8E95A5]">
        <Loader2 className="mr-2 h-5 w-5 animate-spin text-[#FF5A36]" />
        Đang tải dữ liệu Stage 2 của job {job.job_id}...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <audio ref={sampleAudioRef} className="hidden" />

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {/* Step 2.1: ASR & Diarization */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <Mic className="h-5 w-5 text-[#FF5A36]" />
              Bước 2.1: Trích xuất lời thoại, Ngôn ngữ gốc &amp; Đa người nói
            </h2>
            <p className="mt-1 text-xs text-[#8E95A5]">
              Job: <code className="text-emerald-300">{job.job_id}</code> &bull;{" "}
              {asr ? (
                <>
                  Ngôn ngữ gốc: <strong className="uppercase text-[#FFB4A3]">{asr.source_language}</strong>{" "}
                  ({asr.asr_engine} / {asr.diarization_engine})
                  {asr.cached && (
                    <span className="ml-2 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] text-emerald-300">
                      Cached asr.json
                    </span>
                  )}
                </>
              ) : (
                "Chưa phân tích lời thoại."
              )}
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={analyzing}
              onClick={() => void handleAnalyze(false)}
              className="inline-flex items-center gap-2 rounded-xl bg-[#FF5A36] px-4 py-2 text-xs font-semibold text-white hover:bg-[#FF6E4D] disabled:opacity-50"
            >
              {analyzing ? <Loader2 className="h-4 w-4 animate-spin" /> : <AudioWaveform className="h-4 w-4" />}
              {asr ? "Dùng cache / Kiểm tra" : "Phân tích lời thoại & Người nói"}
            </button>
            {asr && (
              <button
                type="button"
                disabled={analyzing}
                onClick={() => void handleAnalyze(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-xs text-[#C3C8D4] hover:bg-[#222630] disabled:opacity-50"
                title="Chạy lại ASR & Diarization bỏ qua cache"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Phân tích lại
              </button>
            )}
            <button
              type="button"
              disabled={skipping}
              onClick={() => void handleSkipStage2()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.14] bg-[#0E0F12] px-3 py-2 text-xs text-[#C3C8D4] hover:border-amber-400/50 hover:text-amber-200 disabled:opacity-50"
              title="Giữ nguyên âm thanh gốc và chuyển thẳng sang Stage 3"
            >
              {skipping ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <SkipForward className="h-3.5 w-3.5" />}
              Bỏ qua → Stage 3
            </button>
          </div>
        </div>
      </section>

      {/* Step 2.2: Target Language & Audio Mode */}
      <div className="grid gap-5 lg:grid-cols-2">
        {/* Translation Card */}
        <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Languages className="h-4 w-4 text-[#FF5A36]" />
            Bước 2.2: Chọn ngôn ngữ đích &amp; Dịch kịch bản
          </h3>
          <p className="mt-1 text-xs text-[#8E95A5]">
            Hỗ trợ mọi ngôn ngữ đích của Edge-TTS; thay đổi ngôn ngữ sẽ giữ nguyên cache ASR &amp; nhạc nền.
          </p>

          <div className="mt-4 flex flex-col gap-3 sm:flex-row">
            <select
              value={targetLanguage}
              onChange={(e) => setTargetLanguage(e.target.value)}
              className="min-w-0 flex-1 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2.5 text-sm text-[#F4F5F7] outline-none focus:border-[#FF5A36]"
            >
              {languages.length === 0 && (
                <option value={targetLanguage} className="bg-[#1A1D24] text-[#F4F5F7]">
                  {targetLanguage}
                </option>
              )}
              {languages.map((lang) => (
                <option key={lang.code} value={lang.code} className="bg-[#1A1D24] text-[#F4F5F7]">
                  {lang.native_name} ({lang.name} - {lang.code})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={translating || (!asr && segments.length === 0)}
              onClick={() => void handleTranslate(false)}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-[#FF5A36] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#FF6E4D] disabled:opacity-50"
            >
              {translating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Languages className="h-4 w-4" />}
              Dịch kịch bản
            </button>
          </div>

          {translatorEngine && (
            <p className="mt-2 text-xs text-emerald-300">
              Engine dịch: <code className="font-mono">{translatorEngine}</code>
            </p>
          )}
        </section>

        {/* Audio Mode Switcher Card */}
        <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Music className="h-4 w-4 text-[#FF5A36]" />
            Bước 2.3: Chế độ âm thanh gốc
          </h3>
          <div className="mt-3 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setAudioMode("keep_bgm")}
              className={`flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition ${
                audioMode === "keep_bgm"
                  ? "border-[#FF5A36] bg-[#FF5A36]/15 text-white"
                  : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:border-white/[0.12]"
              }`}
            >
              <div className="flex items-center gap-2 text-xs font-semibold">
                <Volume2 className="h-4 w-4 text-emerald-400" />
                Tách lời &amp; Giữ nhạc nền
              </div>
              <span className="text-[11px] text-[#8E95A5]">
                Xóa giọng gốc, giữ beat/nhạc nền (bgm.wav)
              </span>
            </button>

            <button
              type="button"
              onClick={() => setAudioMode("mute_original")}
              className={`flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition ${
                audioMode === "mute_original"
                  ? "border-[#FF5A36] bg-[#FF5A36]/15 text-white"
                  : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:border-white/[0.12]"
              }`}
            >
              <div className="flex items-center gap-2 text-xs font-semibold">
                <VolumeX className="h-4 w-4 text-rose-400" />
                Tắt hẳn 100% âm gốc
              </div>
              <span className="text-[11px] text-[#8E95A5]">
                Chỉ giữ giọng lồng tiếng mới hoàn toàn sạch
              </span>
            </button>
          </div>

          {audioMode === "keep_bgm" && (
            <div className="mt-3 space-y-2.5 rounded-xl border border-white/[0.08] bg-[#121316]/80 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                  type="button"
                  disabled={separating}
                  onClick={() => void handleSeparateAudio(false)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-3 py-1.5 text-xs font-medium text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
                >
                  {separating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Music className="h-3.5 w-3.5" />}
                  {bgmUrl ? "Kiểm tra / Dùng bgm.wav" : "Tách nhạc nền ngay"}
                </button>
                {sepEngine && (
                  <span className="text-[11px] text-emerald-300">Engine: {sepEngine}</span>
                )}
              </div>

              {bgmUrl && (
                <audio controls src={bgmUrl} className="h-8 w-full" />
              )}

              <div className="flex flex-wrap items-center gap-4 text-xs text-[#C3C8D4]">
                <label className="flex flex-1 items-center gap-2">
                  <span>Âm lượng nhạc nền: {Math.round(bgmVolume * 100)}%</span>
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={bgmVolume}
                    onChange={(e) => setBgmVolume(Number(e.target.value))}
                    className="flex-1 accent-[#FF5A36]"
                  />
                </label>
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={bgmDucking}
                    onChange={(e) => setBgmDucking(e.target.checked)}
                    className="rounded accent-[#FF5A36]"
                  />
                  <span>Tự giảm nhạc khi nói (Ducking)</span>
                </label>
              </div>
            </div>
          )}
        </section>
      </div>

      {/* Step 2.4: Speaker Manual Override */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
              <UserCheck className="h-4 w-4 text-[#FF5A36]" />
              Bước 2.4: Danh sách người nói &amp; Chỉnh tay (Manual Override)
            </h3>
            <p className="text-xs text-[#8E95A5]">
              Tự nhận diện Nam/Nữ bằng tần số cơ bản F0; bạn có thể thêm/bớt người nói, đổi giới tính và chọn giọng Edge-TTS riêng.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-xs text-[#8E95A5] cursor-pointer">
              <input
                type="checkbox"
                checked={showAllVoices}
                onChange={(e) => setShowAllVoices(e.target.checked)}
                className="rounded accent-[#FF5A36]"
              />
              Hiện tất cả ngôn ngữ giọng
            </label>
            <button
              type="button"
              onClick={() => setShowClonePanel((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/25"
            >
              <Upload className="h-3.5 w-3.5" />
              Clone giọng 3–8s
            </button>
            <button
              type="button"
              onClick={handleAddSpeaker}
              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-3 py-1.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
            >
              <Plus className="h-3.5 w-3.5" />
              Thêm người nói
            </button>
          </div>
        </div>

        {showClonePanel && (
          <div className="mb-4 space-y-2.5 rounded-xl border border-emerald-500/30 bg-[#121316] p-3.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-emerald-300">
                Nhân bản giọng người thật (VieNeu-TTS Zero-Shot Clone)
              </span>
              <span className="text-[11px] text-[#8E95A5]">
                Tải lên đoạn ghi âm giọng nói rõ (3–12 giây, .wav / .mp3 / .m4a)
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={cloneName}
                onChange={(e) => setCloneName(e.target.value)}
                placeholder="Tên giọng (VD: Giọng Review Ngọc)"
                className="min-w-[180px] flex-1 rounded-lg border border-white/[0.12] bg-[#0E0F12] px-2.5 py-1.5 text-xs text-white outline-none focus:border-[#FF5A36]"
              />
              <select
                value={cloneGender}
                onChange={(e) => setCloneGender(e.target.value as Gender)}
                className="rounded-lg border border-white/[0.12] bg-[#0E0F12] px-2.5 py-1.5 text-xs text-[#F4F5F7]"
              >
                <option value="female">Nữ</option>
                <option value="male">Nam</option>
              </select>
              <input
                ref={cloneFileInputRef}
                type="file"
                accept="audio/*,.wav,.mp3,.m4a,.ogg"
                onChange={(e) => setCloneFile(e.target.files?.[0] ?? null)}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => cloneFileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-3 py-1.5 text-xs text-[#E3E5EA] hover:bg-[#222630]"
              >
                <Upload className="h-3.5 w-3.5 text-[#FF5A36]" />
                {cloneFile ? cloneFile.name : "Chọn file âm thanh mẫu"}
              </button>
              <button
                type="button"
                disabled={cloningVoice || !cloneName.trim() || !cloneFile}
                onClick={() => void handleCloneUpload()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {cloningVoice ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                Lưu giọng Clone
              </button>
            </div>
            {cloneInfo && <p className="text-[11px] text-emerald-300">{cloneInfo}</p>}
          </div>
        )}

        {speakers.length === 0 ? (
          <p className="rounded-xl border border-white/[0.08] bg-[#121316] p-4 text-xs text-[#8E95A5]">
            Hãy bấm &ldquo;Phân tích lời thoại &amp; Người nói&rdquo; ở Bước 2.1 để tự động nhận diện người nói.
          </p>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {speakers.map((spk) => (
              <div
                key={spk.speaker_id}
                className="rounded-xl border border-white/[0.08] bg-[#0E0F12]/80 p-3.5 space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={spk.label}
                      onChange={(e) => updateSpeaker(spk.speaker_id, { label: e.target.value })}
                      className="w-36 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1 text-xs font-semibold text-white outline-none focus:border-[#FF5A36]"
                    />
                    <span className="font-mono text-[11px] text-[#6E7585]">{spk.speaker_id}</span>
                    {spk.median_f0_hz && (
                      <span className="rounded bg-[#222630] px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">
                        F0 ~{spk.median_f0_hz}Hz
                      </span>
                    )}
                  </div>
                  {speakers.length > 1 && (
                    <button
                      type="button"
                      onClick={() => handleDeleteSpeaker(spk.speaker_id)}
                      className="rounded p-1 text-[#6E7585] hover:bg-rose-500/15 hover:text-rose-400"
                      title="Xóa người nói"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>

                {/* Gender toggle + Speed */}
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <div className="inline-flex rounded-lg border border-white/[0.08] bg-[#1A1D24] p-0.5">
                    <button
                      type="button"
                      onClick={() => updateSpeaker(spk.speaker_id, { gender: "male" })}
                      className={`rounded-md px-2.5 py-1 font-medium transition ${
                        spk.gender === "male"
                          ? "bg-sky-600 text-white"
                          : "text-[#8E95A5] hover:text-[#E3E5EA]"
                      }`}
                    >
                      Nam
                    </button>
                    <button
                      type="button"
                      onClick={() => updateSpeaker(spk.speaker_id, { gender: "female" })}
                      className={`rounded-md px-2.5 py-1 font-medium transition ${
                        spk.gender === "female"
                          ? "bg-pink-600 text-white"
                          : "text-[#8E95A5] hover:text-[#E3E5EA]"
                      }`}
                    >
                      Nữ
                    </button>
                  </div>

                  <select
                    value={spk.rate}
                    onChange={(e) => updateSpeaker(spk.speaker_id, { rate: e.target.value })}
                    className="rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1 text-xs text-[#E3E5EA]"
                    title="Tốc độ đọc"
                  >
                    <option value="-20%">Tốc độ -20%</option>
                    <option value="-10%">Tốc độ -10%</option>
                    <option value="+0%">Tốc độ 0%</option>
                    <option value="+10%">Tốc độ +10%</option>
                    <option value="+20%">Tốc độ +20%</option>
                  </select>
                </div>

                {/* Voice Dropdown + Preview */}
                <div className="flex gap-2">
                  <select
                    value={spk.voice_id}
                    onChange={(e) => updateSpeaker(spk.speaker_id, { voice_id: e.target.value })}
                    className="min-w-0 flex-1 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-xs text-[#F4F5F7] outline-none focus:border-[#FF5A36]"
                  >
                    <VoiceSelectOptions voices={filteredVoices} currentVoiceId={spk.voice_id} />
                  </select>
                  <button
                    type="button"
                    disabled={samplingVoiceId === spk.speaker_id || !spk.voice_id}
                    onClick={() => void handlePlayVoiceSample(spk)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-2.5 py-1.5 text-xs font-medium text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
                  >
                    {samplingVoiceId === spk.speaker_id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                    Nghe thử
                  </button>
                  {spk.voice_id.startsWith("vieneu_clone:") && (
                    <button
                      type="button"
                      onClick={() => void handleDeleteClonedVoice(spk.voice_id)}
                      className="rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 py-1.5 text-[#8E95A5] hover:bg-rose-500/15 hover:text-rose-400"
                      title="Xóa giọng clone này"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Step 2.5: Editable Segments Timeline */}
      {segments.length > 0 && (
        <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">
              Bước 2.5: Kịch bản theo dòng thời gian ({segments.length} đoạn)
            </h3>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={checkingClaims}
                onClick={() => void handleValidateClaims(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20 disabled:opacity-50"
                title="Quét từ khóa phóng đại / y tế dễ bị Meta & TikTok từ chối"
              >
                {checkingClaims ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldAlert className="h-3.5 w-3.5" />}
                Kiểm tra từ cấm Ads
              </button>
              {claimViolations && claimViolations.length > 0 && (
                <button
                  type="button"
                  disabled={checkingClaims}
                  onClick={() => void handleValidateClaims(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Tự động sửa an toàn
                </button>
              )}
            </div>
          </div>

          {claimInfo && (
            <div
              className={`mb-3 rounded-xl border px-3 py-2 text-xs ${
                claimViolations && claimViolations.length > 0
                  ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                  : "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
              }`}
            >
              <div className="font-medium">{claimInfo}</div>
              {claimViolations && claimViolations.length > 0 && (
                <ul className="mt-1.5 space-y-1">
                  {claimViolations.map((v, idx) => (
                    <li key={`${v.segment_id}-${v.reason}-${idx}`} className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                          v.severity === "block"
                            ? "bg-rose-500/25 text-rose-300"
                            : "bg-amber-500/25 text-amber-300"
                        }`}
                      >
                        {v.severity === "block" ? "CẤM" : "CẢNH BÁO"}
                      </span>
                      <span className="text-[#C3C8D4]">Đoạn #{v.segment_id}:</span>
                      <code className="rounded bg-black/30 px-1 text-rose-300">{v.matched}</code>
                      <span className="text-[#8E95A5]">→ gợi ý:</span>
                      <span className="text-emerald-300">{v.suggestion}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
            {segments.map((seg) => (
              <div
                key={seg.id}
                className="grid gap-2 rounded-xl border border-white/[0.08] bg-[#121316]/85 p-3 md:grid-cols-[110px_150px_1fr_1fr]"
              >
                <div className="font-mono text-[11px] text-[#8E95A5]">
                  {seg.start.toFixed(2)}s &rarr; {seg.end.toFixed(2)}s
                </div>
                <select
                  value={seg.speaker_id}
                  onChange={(e) =>
                    setSegments((prev) =>
                      prev.map((s) => (s.id === seg.id ? { ...s, speaker_id: e.target.value } : s))
                    )
                  }
                  className="h-8 rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2 text-xs text-[#E3E5EA]"
                >
                  {speakers.map((spk) => (
                    <option key={spk.speaker_id} value={spk.speaker_id}>
                      {spk.label} ({spk.gender === "male" ? "Nam" : "Nữ"})
                    </option>
                  ))}
                </select>
                <p className="text-xs text-[#8E95A5]">{seg.text}</p>
                <textarea
                  rows={2}
                  value={seg.translated_text}
                  onChange={(e) =>
                    setSegments((prev) =>
                      prev.map((s) =>
                        s.id === seg.id ? { ...s, translated_text: e.target.value } : s
                      )
                    )
                  }
                  placeholder="Nhập câu lồng tiếng..."
                  className="w-full rounded-lg border border-white/[0.12] bg-[#1A1D24] px-2.5 py-1.5 text-xs text-[#F4F5F7] outline-none focus:border-[#FF5A36]"
                />
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Step 2.6: Render & Synced Preview */}
      <section className="rounded-2xl border border-[#FF5A36]/40 bg-[#1A1D24] p-5 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-white">
              Bước 2.6: Tổng hợp giọng đọc &amp; Đồng bộ Timeline
            </h3>
            <p className="text-xs text-[#8E95A5]">
              Tự căn tốc độ vừa khung thời gian từng câu, tái sử dụng cache từng đoạn TTS nếu không đổi lời/giọng.
            </p>
          </div>
          <button
            type="button"
            disabled={rendering || segments.length === 0}
            onClick={() => void handleRender()}
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg hover:bg-emerald-500 disabled:opacity-50"
          >
            {rendering ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}
            {rendering ? "Đang lồng tiếng & đồng bộ..." : "Lồng tiếng & Đồng bộ Video"}
          </button>
        </div>

        {cacheReport && (
          <div className="mt-3 flex flex-wrap gap-2 text-xs">
            <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 text-emerald-300">
              ASR Cache: {cacheReport.asr_cached ? "Hit" : "Miss"}
            </span>
            <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 text-emerald-300">
              BGM Cache: {cacheReport.bgm_cached ? "Hit" : "N/A / New"}
            </span>
            <span className="rounded-md bg-[#FF5A36]/15 px-2 py-0.5 text-[#FFB4A3]">
              TTS Reused: {cacheReport.tts_segments_reused} &bull; Generated: {cacheReport.tts_segments_generated}
            </span>
          </div>
        )}

        {dubbedVideoUrl && (
          <div className="mt-4 flex flex-col gap-4 sm:flex-row">
            <div className="w-full sm:w-48 shrink-0 overflow-hidden rounded-xl border border-white/[0.08] bg-black">
              <video
                key={dubbedVideoUrl}
                src={dubbedVideoUrl}
                controls
                playsInline
                className="aspect-[9/16] w-full object-contain"
              />
            </div>
            <div className="flex flex-1 flex-col justify-between gap-2">
              <div>
                <p className="text-sm font-medium text-emerald-300">
                  dubbed.mp4 sẵn sàng (Stage 2 Done)
                </p>
                {dubbedMeta && (
                  <div className="mt-2 flex flex-wrap gap-2 text-xs">
                    <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                      {dubbedMeta.width}x{dubbedMeta.height}
                    </span>
                    <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                      {dubbedMeta.duration}s
                    </span>
                    <span className="rounded bg-[#FF5A36]/15 px-2 py-1 font-mono text-[#FFB4A3]">
                      {dubbedMeta.video_codec.toUpperCase()} / {dubbedMeta.audio_codec?.toUpperCase()} / {dubbedMeta.pix_fmt}
                    </span>
                    {dubbedMeta.has_faststart && (
                      <span className="rounded bg-emerald-500/15 px-2 py-1 font-mono text-emerald-300">
                        +faststart
                      </span>
                    )}
                  </div>
                )}
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-[#8E95A5]">
                  Bạn có thể đổi giọng, đổi ngôn ngữ đích hoặc chuyển chế độ giữ nhạc/tắt âm gốc ở trên rồi bấm Render lại ngay mà không phải phân tích lại từ đầu.
                </p>
                {onProceedStage3 && (
                  <button
                    type="button"
                    onClick={onProceedStage3}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#FF5A36] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#FF6E4D]"
                  >
                    Tiếp tục sang Stage 3: Che chữ
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
