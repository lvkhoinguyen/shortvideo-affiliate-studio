import { useEffect, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Loader2,
  X,
} from "lucide-react";
import { getPreviewStreamUrl, openExternalUrl } from "../api/client";
import type { ReviewStatus, UnifiedVideoItem } from "../types/api";

interface VideoPreviewModalProps {
  item: UnifiedVideoItem | null;
  isSelecting: boolean;
  reviewStatus?: ReviewStatus;
  positionLabel?: string;
  onClose: () => void;
  onSelect: (item: UnifiedVideoItem) => void;
  onSetReviewStatus?: (item: UnifiedVideoItem, status: ReviewStatus) => void;
  onPrev?: () => void;
  onNext?: () => void;
}

export function VideoPreviewModal({
  item,
  isSelecting,
  reviewStatus,
  positionLabel,
  onClose,
  onSelect,
  onSetReviewStatus,
  onPrev,
  onNext,
}: VideoPreviewModalProps) {
  const [streamError, setStreamError] = useState(false);
  const [loadingStream, setLoadingStream] = useState(false);

  useEffect(() => {
    setStreamError(false);
    setLoadingStream(Boolean(item));
  }, [item?.platform, item?.id]);

  useEffect(() => {
    if (!item) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) {
        return;
      }
      if (e.key === "Escape") {
        onClose();
      } else if (e.key === "ArrowLeft" && onPrev) {
        e.preventDefault();
        onPrev();
      } else if (e.key === "ArrowRight" && onNext) {
        e.preventDefault();
        onNext();
      } else if ((e.key === "a" || e.key === "A") && onSetReviewStatus) {
        onSetReviewStatus(item, reviewStatus === "approved" ? "pending" : "approved");
      } else if ((e.key === "x" || e.key === "X") && onSetReviewStatus) {
        onSetReviewStatus(item, reviewStatus === "rejected" ? "pending" : "rejected");
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [item, reviewStatus, onClose, onPrev, onNext, onSetReviewStatus]);

  if (!item) return null;

  const streamUrl = getPreviewStreamUrl(item);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="relative flex max-h-[92vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-white/12 bg-[#1A1D24] shadow-[0_16px_48px_rgba(0,0,0,0.65)] md:flex-row"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={onClose}
          className="absolute right-3 top-3 z-10 rounded-full border border-white/10 bg-[#0E0F12]/90 p-1.5 text-[#8E95A5] hover:bg-[#222630] hover:text-[#F4F5F7]"
          title="Đóng (Esc)"
        >
          <X className="h-4 w-4" />
        </button>

        {/* Left: Vertical 9:16 Video Player */}
        <div className="relative flex shrink-0 items-center justify-center bg-[#0D0E11] p-4 md:w-[340px]">
          {!streamError ? (
            <div className="relative aspect-[9/16] max-h-[75vh] w-full overflow-hidden rounded-lg bg-black">
              {loadingStream && (
                <div className="pointer-events-none absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-black/65 text-xs text-[#F4F5F7]">
                  <Loader2 className="h-5 w-5 animate-spin text-[#FF5A36]" />
                  <span>Đang nạp luồng xem trước...</span>
                </div>
              )}
              <video
                key={streamUrl}
                src={streamUrl}
                poster={item.thumbnail || undefined}
                controls
                autoPlay
                playsInline
                onLoadedData={() => setLoadingStream(false)}
                onCanPlay={() => setLoadingStream(false)}
                onError={() => {
                  setLoadingStream(false);
                  setStreamError(true);
                }}
                className="h-full w-full object-contain"
              />
            </div>
          ) : (
            <div className="flex aspect-[9/16] w-full flex-col items-center justify-center gap-3 rounded-lg border border-white/[0.08] bg-[#14161B] p-4 text-center">
              <p className="text-xs text-rose-300">
                Không phát trực tiếp được luồng xem trước do nguồn chặn stream. Bạn vẫn có thể tải trực tiếp vào Job hoặc mở trên trình duyệt ngoài.
              </p>
              <button
                type="button"
                onClick={() => void openExternalUrl(item.url)}
                className="studio-btn-ghost inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
              >
                <ExternalLink className="h-3.5 w-3.5 text-[#FF5A36]" />
                Mở link ngoài
              </button>
            </div>
          )}
        </div>

        {/* Right: Metadata, Review Actions & Select Action */}
        <div className="flex flex-1 flex-col justify-between gap-4 p-6">
          <div className="space-y-3">
            {(onPrev || onNext || positionLabel) && (
              <div className="flex items-center justify-between gap-2 pr-8">
                <span className="font-mono text-[11px] text-[#8E95A5]">
                  {positionLabel || ""}
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={!onPrev}
                    onClick={onPrev}
                    className="studio-btn-ghost inline-flex items-center gap-1 px-2.5 py-1 text-xs disabled:opacity-40"
                    title="Video trước (←)"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Trước
                  </button>
                  <button
                    type="button"
                    disabled={!onNext}
                    onClick={onNext}
                    className="studio-btn-ghost inline-flex items-center gap-1 px-2.5 py-1 text-xs disabled:opacity-40"
                    title="Video sau (→)"
                  >
                    Sau
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-full border border-[#FF5A36]/40 bg-[#FF5A36]/15 px-2.5 py-0.5 font-mono text-[11px] font-semibold uppercase text-[#FFB4A3]">
                {item.platform}
              </span>
              <span className="rounded-full border border-white/[0.08] bg-[#222630] px-2.5 py-0.5 font-mono text-[11px] text-[#F4F5F7]">
                {item.duration_formatted} ({item.duration}s)
              </span>
              {item.width && item.height && (
                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                  {item.width}x{item.height}{" "}
                  {item.will_auto_crop_9_16 ? "(Tự crop 9:16 khi tải)" : "(9:16)"}
                </span>
              )}
            </div>

            <h2 className="text-base font-semibold leading-snug text-[#F4F5F7]">{item.title}</h2>

            <div className="space-y-1.5 text-xs text-[#8E95A5]">
              <p>
                Kênh / Nhà quảng cáo: <span className="text-[#F4F5F7]">{item.channel}</span>
              </p>
              {item.views_formatted && (
                <p>
                  Lượt xem: <span className="font-mono text-[#F4F5F7]">{item.views_formatted}</span>
                </p>
              )}
              {item.upload_date && (
                <p>
                  Ngày đăng: <span className="font-mono text-[#F4F5F7]">{item.upload_date}</span>
                </p>
              )}
            </div>

            <button
              type="button"
              onClick={() => void openExternalUrl(item.url)}
              className="inline-flex items-center gap-1.5 text-xs text-[#FF5A36] hover:underline"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              Mở trang gốc trên trình duyệt
            </button>
          </div>

          <div className="flex flex-col gap-2.5 border-t border-white/[0.08] pt-4">
            {onSetReviewStatus && (
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() =>
                    onSetReviewStatus(item, reviewStatus === "approved" ? "pending" : "approved")
                  }
                  className={`inline-flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                    reviewStatus === "approved"
                      ? "border-emerald-500 bg-emerald-500/20 text-emerald-200"
                      : "border-white/10 bg-[#222630] text-[#F4F5F7] hover:border-emerald-500/50 hover:text-emerald-300"
                  }`}
                >
                  <Check className="h-3.5 w-3.5" />
                  {reviewStatus === "approved" ? "Đã duyệt (Bỏ)" : "Duyệt (Lưu) [A]"}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onSetReviewStatus(item, reviewStatus === "rejected" ? "pending" : "rejected")
                  }
                  className={`inline-flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                    reviewStatus === "rejected"
                      ? "border-rose-500 bg-rose-500/20 text-rose-200"
                      : "border-white/10 bg-[#222630] text-[#F4F5F7] hover:border-rose-500/50 hover:text-rose-300"
                  }`}
                >
                  <X className="h-3.5 w-3.5" />
                  {reviewStatus === "rejected" ? "Đã bỏ qua (Khôi phục)" : "Bỏ qua [X]"}
                </button>
              </div>
            )}

            <button
              type="button"
              disabled={isSelecting}
              onClick={() => onSelect(item)}
              className="studio-btn-primary inline-flex w-full items-center justify-center gap-2 px-4 py-3 text-sm disabled:opacity-50"
            >
              {isSelecting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Download className="h-4 w-4" />
              )}
              {isSelecting ? "Đang tải & chuẩn hóa H.264/AAC..." : "Chọn & Tải về Job (source.mp4)"}
            </button>
            <p className="text-center text-[11px] text-[#8E95A5]">
              Dùng phím ← / → chuyển video, A để Duyệt, X để Bỏ qua.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
