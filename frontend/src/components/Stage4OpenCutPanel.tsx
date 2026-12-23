import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FolderInput,
  Loader2,
  RefreshCw,
  Scissors,
  Upload,
} from "lucide-react";
import {
  finalizeStage4,
  getOpenCutHealth,
  getStage4State,
  importOpenCutPath,
  importOpenCutUpload,
  launchOpenCut,
} from "../api/client";
import type {
  JobRecord,
  OpenCutLaunchResponse,
  Stage4StateResponse,
} from "../types/api";

interface Stage4OpenCutPanelProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onProceedStage5?: () => void;
}

export function Stage4OpenCutPanel({
  job,
  onJobUpdated,
  onProceedStage5,
}: Stage4OpenCutPanelProps) {
  const [state, setState] = useState<Stage4StateResponse | null>(null);
  const [launchRes, setLaunchRes] = useState<OpenCutLaunchResponse | null>(null);
  const [localFilePath, setLocalFilePath] = useState("");
  const [copiedPath, setCopiedPath] = useState(false);

  const [loading, setLoading] = useState(true);
  const [mediaRev, setMediaRev] = useState(0);
  const [checkingHealth, setCheckingHealth] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadState = async () => {
    setLoading(true);
    setError(null);
    try {
      const st = await getStage4State(job.job_id);
      setState(st);
      setMediaRev((r) => r + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được trạng thái Stage 4.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLaunchRes(null);
    setSuccessMsg(null);
    void loadState();
  }, [job.job_id]);

  const handleRefreshHealth = async () => {
    setCheckingHealth(true);
    try {
      const health = await getOpenCutHealth();
      setState((prev) => (prev ? { ...prev, opencut_health: health } : prev));
    } finally {
      setCheckingHealth(false);
    }
  };

  const handleCompleteNow = async () => {
    setFinalizing(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await finalizeStage4(job.job_id, "master");
      onJobUpdated(res.job);
      setSuccessMsg(`Đã chốt bản ${res.stage5_input} sẵn sàng cho Stage 5 (Tải / Nhân bản).`);
      await loadState();
      if (onProceedStage5) onProceedStage5();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không chốt được bản Master.");
    } finally {
      setFinalizing(false);
    }
  };

  const handleLaunchOpenCut = async () => {
    setLaunching(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await launchOpenCut(job.job_id, {
        auto_start: true,
        source_artifact: "auto",
      });
      setLaunchRes(res);
      if (res.ok && res.editor_url) {
        window.open(res.editor_url, "_blank", "noopener,noreferrer");
        setSuccessMsg(res.message);
      } else {
        setError(res.message);
      }
      await handleRefreshHealth();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi mở OpenCut.");
    } finally {
      setLaunching(false);
    }
  };

  const handleUploadExport = async (file: File | null) => {
    if (!file) return;
    setImporting(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await importOpenCutUpload(job.job_id, file);
      onJobUpdated(res.job);
      setSuccessMsg("Đã nạp file export từ OpenCut và chuẩn hóa H.264/AAC làm đầu vào Stage 5.");
      await loadState();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi nạp file export từ OpenCut.");
    } finally {
      setImporting(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleImportByPath = async () => {
    if (!localFilePath.trim()) return;
    setImporting(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await importOpenCutPath(job.job_id, localFilePath);
      onJobUpdated(res.job);
      setSuccessMsg("Đã nạp file export từ đường dẫn máy làm đầu vào Stage 5.");
      await loadState();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lỗi đọc file từ đường dẫn.");
    } finally {
      setImporting(false);
    }
  };

  const handleUseOpenCutExportForStage5 = async () => {
    setFinalizing(true);
    setError(null);
    try {
      const res = await finalizeStage4(job.job_id, "opencut_export");
      onJobUpdated(res.job);
      setSuccessMsg("Đã chuyển file export từ OpenCut sang Stage 5 (Tải / Nhân bản).");
      await loadState();
      if (onProceedStage5) onProceedStage5();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể chuyển tiếp sang Stage 5.");
    } finally {
      setFinalizing(false);
    }
  };

  const copyImportPath = async (text: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedPath(true);
    setTimeout(() => setCopiedPath(false), 1800);
  };

  if (loading || !state) {
    return (
      <div className="flex items-center justify-center rounded-2xl border border-white/[0.08] bg-[#14161B] p-12 text-sm text-[#8E95A5]">
        <Loader2 className="mr-2 h-5 w-5 animate-spin text-[#FF5A36]" />
        Đang kiểm tra trạng thái Stage 4 &amp; OpenCut...
      </div>
    );
  }

  const health = state.opencut_health;

  return (
    <div className="space-y-6">
      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {successMsg && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          {successMsg}
        </div>
      )}

      {/* Two Clear Action Paths (PRD Stage 4) */}
      <div className="grid gap-5 md:grid-cols-2">
        {/* Path 1: Hoàn thành ngay */}
        <section className="flex flex-col justify-between rounded-2xl border border-emerald-500/35 bg-[#1A1D24] p-5 shadow-xl">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                Hướng 1: Hoàn thành ngay
              </h2>
              {state.has_master && (
                <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                  master.mp4 sẵn sàng
                </span>
              )}
            </div>
            <p className="mt-1.5 text-xs text-[#8E95A5]">
              Không cần chỉnh sửa timeline thủ công. Chốt ngay bản Master để tải về máy hoặc nhân bản thành N biến thể mới ở Stage 5.
            </p>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={finalizing}
              onClick={() => void handleCompleteNow()}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow hover:bg-emerald-500 disabled:opacity-50"
            >
              {finalizing ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowRight className="h-4 w-4" />}
              Hoàn thành ngay (Sang Stage 5)
            </button>
            {state.master_video_url && (
              <a
                href={state.master_video_url}
                download={`${job.job_id}_master.mp4`}
                className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3.5 py-2.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
              >
                <Download className="h-4 w-4" />
                Tải Master
              </a>
            )}
          </div>
        </section>

        {/* Path 2: Mở OpenCut */}
        <section className="flex flex-col justify-between rounded-2xl border border-[#FF5A36]/40 bg-[#1A1D24] p-5 shadow-xl">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <Scissors className="h-5 w-5 text-[#FF5A36]" />
                Hướng 2: Mở OpenCut Timeline
              </h2>
              <div className="flex items-center gap-1.5">
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                    health.running
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-amber-500/15 text-amber-300"
                  }`}
                >
                  {health.running ? `Online (${health.url})` : `Offline (${health.url})`}
                </span>
                <button
                  type="button"
                  disabled={checkingHealth}
                  onClick={() => void handleRefreshHealth()}
                  className="rounded-lg p-1 text-[#8E95A5] hover:bg-[#222630] hover:text-white"
                  title="Kiểm tra lại /api/health"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${checkingHealth ? "animate-spin" : ""}`} />
                </button>
              </div>
            </div>
            <p className="mt-1.5 text-xs text-[#8E95A5]">{health.message}</p>
          </div>

          <div className="mt-4 space-y-2">
            <button
              type="button"
              disabled={launching}
              onClick={() => void handleLaunchOpenCut()}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#FF5A36] px-4 py-2.5 text-sm font-semibold text-white shadow hover:bg-[#FF6E4D] disabled:opacity-50"
            >
              {launching ? <Loader2 className="h-4 w-4 animate-spin" /> : <ExternalLink className="h-4 w-4" />}
              {launching ? "Đang chuẩn bị sidecar & kết nối OpenCut..." : "Mở OpenCut (Nạp clip lên Timeline)"}
            </button>

            {launchRes && (
              <div className="rounded-xl border border-white/[0.08] bg-[#0E0F12]/80 p-2.5 text-[11px] text-[#C3C8D4] space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono text-[#8E95A5]" title={launchRes.import_path}>
                    importPath: {launchRes.import_path}
                  </span>
                  <button
                    type="button"
                    onClick={() => void copyImportPath(launchRes.import_path)}
                    className="inline-flex shrink-0 items-center gap-1 rounded bg-[#222630] px-2 py-0.5 text-[#E3E5EA] hover:bg-[#2A2F3D]"
                  >
                    <Copy className="h-3 w-3" />
                    {copiedPath ? "Đã copy" : "Copy path"}
                  </button>
                </div>
                {launchRes.editor_url && (
                  <a
                    href={launchRes.editor_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[#FF5A36] hover:underline"
                  >
                    <ExternalLink className="h-3 w-3" />
                    Mở lại URL OpenCut (?importPath=...)
                  </a>
                )}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* Return Flow: Import OpenCut Export & Forward to Stage 5 */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#1A1D24] p-5 shadow-xl space-y-4">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
            <FolderInput className="h-4 w-4 text-[#FF5A36]" />
            Sau khi sửa trên OpenCut: Đưa file export quay lại hệ thống
          </h3>
          <p className="mt-1 text-xs text-[#8E95A5]">
            Chọn file bạn vừa export từ OpenCut (upload trực tiếp hoặc dán đường dẫn file trên máy) để chuẩn hóa làm đầu vào cho Stage 5.
          </p>
        </div>

        <div className="grid gap-3 xl:grid-cols-[auto_1fr]">
          <div>
            <input
              ref={fileInputRef}
              type="file"
              accept="video/*"
              onChange={(e) => void handleUploadExport(e.target.files?.[0] ?? null)}
              className="hidden"
            />
            <button
              type="button"
              disabled={importing}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-2 rounded-xl border border-[#FF5A36]/45 bg-[#FF5A36]/15 px-4 py-2.5 text-xs font-semibold text-[#FFB4A3] hover:bg-[#FF5A36]/25 disabled:opacity-50"
            >
              {importing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
              Chọn file vừa Export từ OpenCut
            </button>
          </div>

          <div className="flex gap-2">
            <input
              type="text"
              value={localFilePath}
              onChange={(e) => setLocalFilePath(e.target.value)}
              placeholder="Hoặc dán đường dẫn file trên máy (VD: C:\Users\...\Downloads\opencut_out.mp4)"
              className="min-w-0 flex-1 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-3 py-2 text-xs text-[#F4F5F7] placeholder:text-[#6E7585] outline-none focus:border-[#FF5A36]"
            />
            <button
              type="button"
              disabled={importing || !localFilePath.trim()}
              onClick={() => void handleImportByPath()}
              className="shrink-0 rounded-xl border border-white/[0.12] bg-[#0E0F12] px-4 py-2 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630] disabled:opacity-50"
            >
              Nạp từ đường dẫn
            </button>
          </div>
        </div>

        {/* Preview of Active Stage 5 Input (Master or OpenCut Export) */}
        {state.active_stage5_url && (
          <div className="mt-4 flex flex-col gap-4 rounded-xl border border-emerald-500/30 bg-[#121316]/85 p-4 sm:flex-row">
            <div className="w-full sm:w-40 shrink-0 overflow-hidden rounded-xl border border-white/[0.08] bg-black">
              <video
                key={`${state.active_stage5_url}_${mediaRev}`}
                src={`${state.active_stage5_url}?v=${mediaRev}`}
                controls
                playsInline
                className="aspect-[9/16] w-full object-contain"
              />
            </div>

            <div className="flex flex-1 flex-col justify-between gap-3">
              <div>
                <p className="text-xs text-[#8E95A5]">Đầu vào đang chọn cho Stage 5:</p>
                <p className="mt-0.5 font-mono text-sm font-semibold text-emerald-300">
                  {state.active_stage5_input}
                </p>
                {(state.has_opencut_export ? state.opencut_export_meta : state.master_meta) && (
                  <div className="mt-2 flex flex-wrap gap-2 text-xs">
                    {(() => {
                      const m = state.has_opencut_export ? state.opencut_export_meta : state.master_meta;
                      if (!m) return null;
                      return (
                        <>
                          <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                            {m.width}x{m.height}
                          </span>
                          <span className="rounded bg-[#222630] px-2 py-1 font-mono text-[#E3E5EA]">
                            {m.duration}s
                          </span>
                          <span className="rounded bg-[#FF5A36]/15 px-2 py-1 font-mono text-[#FFB4A3]">
                            {m.video_codec.toUpperCase()} / {m.audio_codec?.toUpperCase()} / {m.pix_fmt}
                          </span>
                        </>
                      );
                    })()}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={finalizing}
                  onClick={() =>
                    state.has_opencut_export
                      ? void handleUseOpenCutExportForStage5()
                      : void handleCompleteNow()
                  }
                  className="inline-flex items-center gap-2 rounded-xl bg-[#FF5A36] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#FF6E4D] disabled:opacity-50"
                >
                  Chuyển tiếp sang bước Tải / Nhân bản
                  <ArrowRight className="h-4 w-4" />
                </button>
                <a
                  href={state.active_stage5_url}
                  download={`${job.job_id}_${state.active_stage5_input}`}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#1A1D24] px-3.5 py-2.5 text-xs font-medium text-[#E3E5EA] hover:bg-[#222630]"
                >
                  <Download className="h-4 w-4" />
                  Tải về máy
                </a>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
