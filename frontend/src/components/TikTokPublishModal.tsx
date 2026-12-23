import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  FolderOpen,
  Loader2,
  LogIn,
  LogOut,
  Send,
  ShieldCheck,
  UserCheck,
  X,
  XCircle,
} from "lucide-react";
import {
  getTikTokPublishTask,
  getTikTokStatus,
  logoutTikTok,
  openTikTokStudioFallback,
  preflightTikTokVideo,
  publishVideoToTikTok,
  startTikTokLogin,
} from "../api/client";
import type {
  TikTokAccountStatusResponse,
  TikTokPrivacy,
  TikTokPublishMode,
  TikTokPublishTaskRecord,
  TikTokVideoPreflight,
} from "../types/api";

export interface TikTokPublishModalItem {
  job_id: string;
  relative_path: string;
  filename: string;
  title: string;
  video_url: string;
  tiktok_caption?: string;
  tiktok_hashtags?: string[];
  duration?: number | null;
  width?: number | null;
  height?: number | null;
  size_bytes?: number;
  originality_score?: number | null;
}

interface TikTokPublishModalProps {
  item: TikTokPublishModalItem | null;
  onClose: () => void;
  onPublished?: () => void;
}

function buildInitialCaption(item: TikTokPublishModalItem): string {
  const base = (item.tiktok_caption || "").trim();
  const tags = (item.tiktok_hashtags || []).filter((t) => t && t.trim());
  if (!base && tags.length === 0) {
    return `${item.title}\n#xuhuong #tiktokvietnam`.slice(0, 2200);
  }
  const missingTags = tags.filter((tag) => !base.toLowerCase().includes(tag.toLowerCase()));
  if (missingTags.length === 0) return base.slice(0, 2200);
  return `${base}${base ? "\n" : ""}${missingTags.join(" ")}`.slice(0, 2200);
}

function formatFileSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return "";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatDuration(sec?: number | null): string {
  if (!sec || sec <= 0) return "";
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

const ACTIVE_TASK_STATUSES = new Set([
  "queued",
  "validating",
  "launching_browser",
  "login_required",
  "uploading",
  "filling_caption",
  "awaiting_user_post",
  "posting",
]);

export function TikTokPublishModal({ item, onClose, onPublished }: TikTokPublishModalProps) {
  const [account, setAccount] = useState<TikTokAccountStatusResponse | null>(null);
  const [preflight, setPreflight] = useState<TikTokVideoPreflight | null>(null);
  const [caption, setCaption] = useState("");
  const [privacy, setPrivacy] = useState<TikTokPrivacy>("public");
  const [mode, setMode] = useState<TikTokPublishMode>("prefill_review");
  const [task, setTask] = useState<TikTokPublishTaskRecord | null>(null);

  const [loadingInit, setLoadingInit] = useState(false);
  const [startingLogin, setStartingLogin] = useState(false);
  const [startingPublish, setStartingPublish] = useState(false);
  const [openingFallback, setOpeningFallback] = useState(false);
  const [copiedCaption, setCopiedCaption] = useState(false);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!item) return;
    let cancelled = false;
    setCaption(buildInitialCaption(item));
    setPrivacy("public");
    setMode("prefill_review");
    setTask(null);
    setErrorMsg(null);
    setFallbackNotice(null);
    setCopiedCaption(false);
    setLoadingInit(true);

    void Promise.all([
      getTikTokStatus().catch(() => null),
      preflightTikTokVideo(item.job_id, item.relative_path).catch(() => null),
    ])
      .then(([statusRes, preRes]) => {
        if (cancelled) return;
        if (statusRes) setAccount(statusRes);
        if (preRes) setPreflight(preRes);
      })
      .finally(() => {
        if (!cancelled) setLoadingInit(false);
      });

    return () => {
      cancelled = true;
    };
  }, [item?.job_id, item?.relative_path]);

  // Poll account status while login browser is open
  useEffect(() => {
    if (!item || !account?.login_in_progress) return;
    const timer = window.setInterval(() => {
      void getTikTokStatus()
        .then((res) => setAccount(res))
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [item, account?.login_in_progress]);

  // Poll publish task while active
  useEffect(() => {
    if (!item || !task || !ACTIVE_TASK_STATUSES.has(task.status)) return;
    const timer = window.setInterval(() => {
      void getTikTokPublishTask(task.publish_id)
        .then((updated) => {
          setTask(updated);
          if (updated.status === "published") {
            onPublished?.();
            void getTikTokStatus()
              .then((st) => setAccount(st))
              .catch(() => {});
          }
        })
        .catch(() => {});
    }, 1200);
    return () => window.clearInterval(timer);
  }, [item, task?.publish_id, task?.status, onPublished]);

  if (!item) return null;

  const isTaskRunning = Boolean(task && ACTIVE_TASK_STATUSES.has(task.status));

  const handleCopyCaption = async () => {
    if (!caption.trim()) return;
    try {
      await navigator.clipboard.writeText(caption);
      setCopiedCaption(true);
      window.setTimeout(() => setCopiedCaption(false), 1800);
    } catch {
      // ignore clipboard restrictions
    }
  };

  const handleLogin = async () => {
    setStartingLogin(true);
    setErrorMsg(null);
    try {
      const res = await startTikTokLogin();
      setAccount(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không thể mở cửa sổ đăng nhập TikTok.");
    } finally {
      setStartingLogin(false);
    }
  };

  const handleLogout = async () => {
    setErrorMsg(null);
    try {
      const res = await logoutTikTok();
      setAccount(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không thể ngắt kết nối TikTok.");
    }
  };

  const handlePublish = async () => {
    setStartingPublish(true);
    setErrorMsg(null);
    setFallbackNotice(null);
    try {
      const created = await publishVideoToTikTok({
        job_id: item.job_id,
        relative_path: item.relative_path,
        caption: caption.trim(),
        privacy,
        mode,
      });
      setTask(created);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không thể khởi chạy đăng TikTok.");
    } finally {
      setStartingPublish(false);
    }
  };

  const handleOpenFallback = async () => {
    setOpeningFallback(true);
    setErrorMsg(null);
    setFallbackNotice(null);
    try {
      if (caption.trim()) {
        await navigator.clipboard.writeText(caption).catch(() => {});
        setCopiedCaption(true);
      }
      const res = await openTikTokStudioFallback(item.job_id, item.relative_path);
      setFallbackNotice(
        res.opened_folder
          ? "Đã copy Caption, mở TikTok Studio và trỏ sẵn vào file MP4 trong Explorer. Bạn chỉ cần kéo thả file & dán Caption!"
          : "Đã copy Caption và mở TikTok Studio. File nằm tại: " + res.file_path
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không thể mở TikTok Studio.");
    } finally {
      setOpeningFallback(false);
    }
  };

  const preflightDims =
    preflight?.width && preflight?.height
      ? `${preflight.width}×${preflight.height}`
      : item.width && item.height
      ? `${item.width}×${item.height}`
      : "9:16";
  const preflightDur = formatDuration(preflight?.duration ?? item.duration);
  const preflightSize = formatFileSize(preflight?.size_bytes || item.size_bytes);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/[0.12] bg-[#14161B] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#101216] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-[#FF5A36] to-[#FF2C55] text-white shadow">
              <Send className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-[#F4F5F7]">
                Đăng trực tiếp lên TikTok
              </h2>
              <p className="truncate font-mono text-[11px] text-[#8E95A5]">
                {item.filename} · {item.job_id}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[#8E95A5] transition hover:bg-white/[0.08] hover:text-[#F4F5F7]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="grid flex-1 gap-5 overflow-y-auto p-5 lg:grid-cols-[260px_minmax(0,1fr)]">
          {/* Left: 9:16 Preview + Preflight */}
          <div className="flex flex-col gap-3">
            <div className="relative mx-auto aspect-[9/16] w-full max-w-[240px] overflow-hidden rounded-xl border border-white/10 bg-black">
              <video
                src={item.video_url}
                controls
                playsInline
                preload="metadata"
                className="h-full w-full object-contain"
              />
            </div>

            <div className="space-y-2 rounded-xl border border-white/[0.08] bg-[#1A1D24] p-3 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#F4F5F7]">Kiểm tra chuẩn TikTok</span>
                {loadingInit ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[#FF5A36]" />
                ) : preflight?.ready !== false ? (
                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                    <CheckCircle2 className="h-3 w-3" />
                    Sẵn sàng đăng
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-mono text-[10px] text-rose-300">
                    <XCircle className="h-3 w-3" />
                    Cần kiểm tra
                  </span>
                )}
              </div>

              <div className="space-y-1 font-mono text-[10px] text-[#C3C8D4]">
                <div>Khung hình: {preflightDims}</div>
                {(preflightDur || preflightSize) && (
                  <div>
                    {[preflightDur, preflightSize].filter(Boolean).join(" · ")}
                  </div>
                )}
                {preflight?.video_codec && (
                  <div>
                    Codec: {preflight.video_codec.toUpperCase()}
                    {preflight.audio_codec ? ` + ${preflight.audio_codec.toUpperCase()}` : ""}
                    {preflight.has_faststart ? " · faststart" : ""}
                  </div>
                )}
              </div>

              {typeof item.originality_score === "number" && (
                <div className="flex items-center gap-1.5 border-t border-white/[0.06] pt-2 text-[10px] text-emerald-300">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>Điểm nguyên bản: {item.originality_score}/100</span>
                </div>
              )}

              {preflight && preflight.warnings.length > 0 && (
                <ul className="space-y-1 border-t border-white/[0.06] pt-2 text-[10px] text-amber-300">
                  {preflight.warnings.map((w, idx) => (
                    <li key={idx} className="flex items-start gap-1">
                      <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                      <span>{w}</span>
                    </li>
                  ))}
                </ul>
              )}

              {preflight && preflight.errors.length > 0 && (
                <ul className="space-y-1 border-t border-white/[0.06] pt-2 text-[10px] text-rose-300">
                  {preflight.errors.map((e, idx) => (
                    <li key={idx} className="flex items-start gap-1">
                      <XCircle className="mt-0.5 h-3 w-3 shrink-0" />
                      <span>{e}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Right: Account + Caption + Mode + Status */}
          <div className="flex flex-col gap-4 text-xs">
            {/* 1. TikTok Account */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#1A1D24] p-3.5">
              <div className="flex min-w-0 items-center gap-2.5">
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
                    account?.connected
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-white/[0.06] text-[#8E95A5]"
                  }`}
                >
                  {account?.connected ? (
                    <UserCheck className="h-4 w-4" />
                  ) : (
                    <LogIn className="h-4 w-4" />
                  )}
                </div>
                <div className="min-w-0">
                  <div className="font-semibold text-[#F4F5F7]">
                    {account?.connected
                      ? account.account_name || "Đã kết nối tài khoản TikTok"
                      : "Chưa kết nối tài khoản TikTok"}
                  </div>
                  <div className="text-[11px] text-[#8E95A5]">
                    {account?.login_in_progress
                      ? account.login_message || "Đang chờ bạn đăng nhập trên trình duyệt..."
                      : account?.connected
                      ? "Phiên đăng nhập đã được lưu trên máy để đăng nhanh."
                      : "Đăng nhập 1 lần qua trình duyệt tích hợp, sau đó đăng thẳng từ app."}
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {account?.connected ? (
                  <button
                    type="button"
                    disabled={isTaskRunning || startingLogin}
                    onClick={() => void handleLogout()}
                    className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[11px] text-rose-300 disabled:opacity-50"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Ngắt kết nối
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={startingLogin || account?.login_in_progress || isTaskRunning}
                    onClick={() => void handleLogin()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/45 bg-emerald-500/15 px-3 py-1.5 text-[11px] font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
                  >
                    {startingLogin || account?.login_in_progress ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <LogIn className="h-3.5 w-3.5" />
                    )}
                    {account?.login_in_progress ? "Đang chờ đăng nhập..." : "Kết nối tài khoản TikTok"}
                  </button>
                )}
              </div>
            </div>

            {/* 2. Caption & Hashtags */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="font-semibold text-[#F4F5F7]">
                  Caption &amp; Hashtags đăng bài
                </label>
                <div className="flex items-center gap-2">
                  <span
                    className={`font-mono text-[10px] ${
                      caption.length > 2000 ? "text-amber-300" : "text-[#8E95A5]"
                    }`}
                  >
                    {caption.length} / 2200
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCopyCaption()}
                    className="studio-btn-ghost inline-flex items-center gap-1 px-2 py-0.5 text-[11px]"
                  >
                    {copiedCaption ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" />
                        <span className="text-emerald-300">Đã copy</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        Copy
                      </>
                    )}
                  </button>
                </div>
              </div>
              <textarea
                value={caption}
                onChange={(e) => setCaption(e.target.value.slice(0, 2200))}
                rows={5}
                placeholder="Nhập caption và hashtag cho video TikTok..."
                className="studio-input w-full resize-y px-3 py-2 text-xs leading-relaxed text-[#F4F5F7]"
              />
            </div>

            {/* 3. Publish Mode & Privacy */}
            <div className="grid gap-3 sm:grid-cols-[1.5fr_1fr]">
              <div className="space-y-1.5">
                <label className="font-semibold text-[#F4F5F7]">Chế độ đăng</label>
                <div className="grid gap-2">
                  <button
                    type="button"
                    onClick={() => setMode("prefill_review")}
                    className={`rounded-xl border p-2.5 text-left transition ${
                      mode === "prefill_review"
                        ? "border-[#FF5A36] bg-[#FF5A36]/12 text-[#F4F5F7]"
                        : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:border-white/20"
                    }`}
                  >
                    <div className="font-semibold text-[#F4F5F7]">
                      Điền sẵn trên TikTok Studio (Khuyên dùng)
                    </div>
                    <div className="mt-0.5 text-[10px] leading-snug">
                      Tự nạp video + điền Caption &amp; Hashtags để bạn kiểm tra hoặc gắn link TikTok Shop trước khi bấm Đăng.
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => setMode("auto_post")}
                    className={`rounded-xl border p-2.5 text-left transition ${
                      mode === "auto_post"
                        ? "border-emerald-500 bg-emerald-500/12 text-[#F4F5F7]"
                        : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5] hover:border-white/20"
                    }`}
                  >
                    <div className="font-semibold text-[#F4F5F7]">Đăng tự động ngay</div>
                    <div className="mt-0.5 text-[10px] leading-snug">
                      Tự nạp video, điền Caption, chọn quyền riêng tư và tự bấm nút Đăng khi TikTok xử lý xong.
                    </div>
                  </button>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="font-semibold text-[#F4F5F7]">Quyền xem video</label>
                <select
                  value={privacy}
                  onChange={(e) => setPrivacy(e.target.value as TikTokPrivacy)}
                  className="studio-input w-full px-3 py-2 text-xs text-[#F4F5F7]"
                >
                  <option value="public" className="bg-[#1A1D24]">
                    Công khai (Mọi người)
                  </option>
                  <option value="friends" className="bg-[#1A1D24]">
                    Bạn bè
                  </option>
                  <option value="private" className="bg-[#1A1D24]">
                    Chỉ mình tôi (Riêng tư)
                  </option>
                </select>
                <p className="text-[10px] leading-snug text-[#8E95A5]">
                  Nếu chưa đăng nhập trước đó, trình duyệt sẽ mở trang đăng nhập để bạn xác nhận 1 lần rồi tự tiếp tục.
                </p>
              </div>
            </div>

            {/* Playwright warning if missing */}
            {account && (!account.playwright_available || !account.chromium_installed) && (
              <div className="flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-[11px] text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                <span>
                  Chưa phát hiện Playwright Chromium trên máy. Bạn vẫn có thể dùng nút{" "}
                  <strong>Mở TikTok Studio + Chọn file (Thủ công)</strong> bên dưới.
                </span>
              </div>
            )}

            {/* Live Publish Task Status */}
            {task && (
              <div
                className={`rounded-xl border p-3.5 text-xs ${
                  task.status === "published"
                    ? "border-emerald-500/45 bg-emerald-500/12 text-emerald-200"
                    : task.status === "failed"
                    ? "border-rose-500/45 bg-rose-500/12 text-rose-200"
                    : task.status === "awaiting_user_post" || task.status === "login_required"
                    ? "border-amber-500/45 bg-amber-500/12 text-amber-100"
                    : "border-[#FF5A36]/45 bg-[#FF5A36]/12 text-[#F4F5F7]"
                }`}
              >
                <div className="flex items-center gap-2 font-semibold">
                  {task.status === "published" ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                  ) : task.status === "failed" ? (
                    <XCircle className="h-4 w-4 shrink-0 text-rose-400" />
                  ) : task.status === "awaiting_user_post" || task.status === "login_required" ? (
                    <ExternalLink className="h-4 w-4 shrink-0 text-amber-300" />
                  ) : (
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[#FF5A36]" />
                  )}
                  <span>{task.detail}</span>
                </div>
                {task.error && <p className="mt-1.5 text-[11px] text-rose-200">{task.error}</p>}
              </div>
            )}

            {fallbackNotice && (
              <div className="flex items-start gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-[11px] text-emerald-200">
                <FolderOpen className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" />
                <span>{fallbackNotice}</span>
              </div>
            )}

            {errorMsg && (
              <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                <span>{errorMsg}</span>
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] bg-[#101216] px-5 py-3">
          <button
            type="button"
            disabled={openingFallback}
            onClick={() => void handleOpenFallback()}
            className="studio-btn-ghost inline-flex items-center gap-1.5 px-3 py-2 text-xs text-[#D2D6DF] disabled:opacity-50"
          >
            {openingFallback ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FolderOpen className="h-3.5 w-3.5 text-[#8E95A5]" />
            )}
            Mở TikTok Studio + Chọn file (Thủ công)
          </button>

          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} className="studio-btn-ghost px-3.5 py-2 text-xs">
              Đóng
            </button>
            <button
              type="button"
              disabled={startingPublish || isTaskRunning || preflight?.ready === false}
              onClick={() => void handlePublish()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2 text-xs font-semibold text-white shadow-lg transition hover:brightness-110 disabled:opacity-50"
            >
              {startingPublish || isTaskRunning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              {isTaskRunning
                ? "Đang mở TikTok Studio..."
                : mode === "auto_post"
                ? "Đăng lên TikTok ngay"
                : "Mở & Điền sẵn trên TikTok Studio"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
