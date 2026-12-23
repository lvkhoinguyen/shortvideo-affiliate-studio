import { Check, CheckCircle2, Download, Eye, Loader2, X } from "lucide-react";
import type { ReviewStatus, UnifiedVideoItem } from "../types/api";

interface VideoCardProps {
  item: UnifiedVideoItem;
  isSelecting: boolean;
  isSelectedJob: boolean;
  reviewStatus?: ReviewStatus;
  linkedJobId?: string | null;
  onPreview: (item: UnifiedVideoItem) => void;
  onSelect: (item: UnifiedVideoItem) => void;
  onSetReviewStatus?: (item: UnifiedVideoItem, status: ReviewStatus) => void;
}

const PLATFORM_BADGE: Record<UnifiedVideoItem["platform"], { label: string; color: string }> = {
  youtube: { label: "YT Shorts", color: "text-rose-400" },
  douyin: { label: "Douyin", color: "text-emerald-400" },
  bilibili: { label: "Bilibili", color: "text-pink-400" },
  facebook_ads: { label: "FB Ads", color: "text-amber-300" },
  instagram: { label: "IG Reels", color: "text-fuchsia-400" },
  pinterest: { label: "Pinterest", color: "text-red-400" },
  pexels: { label: "Pexels", color: "text-emerald-300" },
  pixabay: { label: "Pixabay", color: "text-lime-300" },
  coverr: { label: "Coverr", color: "text-cyan-300" },
  mixkit: { label: "Mixkit", color: "text-violet-300" },
  peertube: { label: "PeerTube", color: "text-orange-300" },
  tiktok: { label: "TikTok", color: "text-sky-300" },
  xiaohongshu: { label: "小红书", color: "text-rose-300" },
  facebook_reels: { label: "FB Reels", color: "text-blue-300" },
  vimeo: { label: "Vimeo", color: "text-teal-300" },
  x_twitter: { label: "X/Twitter", color: "text-slate-300" },
};

export function VideoCard({
  item,
  isSelecting,
  isSelectedJob,
  reviewStatus,
  linkedJobId,
  onPreview,
  onSelect,
  onSetReviewStatus,
}: VideoCardProps) {
  const badge = PLATFORM_BADGE[item.platform];
  const isRejected = reviewStatus === "rejected";
  const isApproved = reviewStatus === "approved";

  return (
    <article
      className={`group flex flex-col overflow-hidden rounded-xl border bg-[#1A1D24] transition-all ${
        isSelectedJob
          ? "border-[#10B981] ring-1 ring-[#10B981]/40"
          : isApproved
          ? "border-emerald-500/50"
          : isRejected
          ? "border-white/[0.05] opacity-55"
          : "border-white/[0.08] hover:border-[#FF5A36]/60"
      }`}
    >
      {/* Full-bleed 9:16 Portrait Poster */}
      <button
        type="button"
        onClick={() => onPreview(item)}
        className="relative aspect-[9/16] w-full overflow-hidden bg-[#0E0F12] text-left focus:outline-none"
      >
        {item.thumbnail ? (
          <img
            src={item.thumbnail}
            alt={item.title}
            loading="lazy"
            referrerPolicy="no-referrer"
            className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-105"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center font-mono text-xs text-[#8E95A5]">
            NO THUMBNAIL
          </div>
        )}

        <div className="absolute inset-0 bg-gradient-to-t from-[#0D0E11]/90 via-transparent to-[#0D0E11]/45" />

        {/* Top Badges */}
        <div className="absolute left-2.5 right-2.5 top-2.5 flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1">
            <span
              className={`rounded-full border border-white/10 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] font-medium backdrop-blur-sm ${badge.color}`}
            >
              {badge.label}
            </span>
            <span className="rounded-full border border-white/10 bg-[#0D0E11]/85 px-1.5 py-0.5 font-mono text-[10px] text-[#8E95A5] backdrop-blur-sm">
              {item.width && item.height ? `${item.width}x${item.height}` : "9:16"}
              {item.will_auto_crop_9_16 ? " → 9:16" : ""}
            </span>
          </div>

          <span className="rounded-full border border-white/10 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] text-[#F4F5F7] backdrop-blur-sm">
            {item.duration_formatted}
          </span>
        </div>

        {/* Review Status Pill */}
        {reviewStatus && (
          <div className="absolute bottom-2.5 left-2.5 flex items-center gap-1">
            {reviewStatus === "approved" && (
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] text-emerald-300 backdrop-blur-sm">
                <Check className="h-2.5 w-2.5" />
                Đã duyệt
              </span>
            )}
            {reviewStatus === "rejected" && (
              <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] text-rose-300 backdrop-blur-sm">
                <X className="h-2.5 w-2.5" />
                Bỏ qua
              </span>
            )}
            {linkedJobId && (
              <span className="rounded-full border border-[#FF5A36]/40 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] text-[#FFB4A3] backdrop-blur-sm">
                Job
              </span>
            )}
          </div>
        )}

        {/* Center Hover Cue */}
        <div className="absolute inset-0 flex items-center justify-center opacity-0 transition group-hover:opacity-100">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-[#0D0E11]/90 px-3 py-1.5 text-xs font-medium text-[#F4F5F7] backdrop-blur">
            <Eye className="h-3.5 w-3.5 text-[#FF5A36]" />
            Xem trước
          </span>
        </div>

        {item.views_formatted && (
          <div className="absolute bottom-2.5 right-2.5 rounded bg-[#0D0E11]/80 px-1.5 py-0.5 font-mono text-[10px] text-[#8E95A5]">
            {item.views_formatted}
          </div>
        )}
      </button>

      {/* Card Body & Action Tray */}
      <div className="flex flex-1 flex-col justify-between gap-2.5 p-3">
        <div>
          <h3
            className="line-clamp-2 text-[13px] font-semibold leading-snug text-[#F4F5F7]"
            title={item.title}
          >
            {item.title}
          </h3>
          <p className="mt-1 truncate text-xs text-[#8E95A5]">{item.channel}</p>
        </div>

        <div className="flex items-center gap-1.5 pt-0.5">
          {onSetReviewStatus && (
            <>
              <button
                type="button"
                onClick={() =>
                  onSetReviewStatus(item, reviewStatus === "approved" ? "pending" : "approved")
                }
                className={`rounded-lg border p-1.5 transition ${
                  reviewStatus === "approved"
                    ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                    : "border-white/10 bg-[#222630] text-[#8E95A5] hover:border-emerald-500/50 hover:text-emerald-300"
                }`}
                title="Duyệt (Lưu lại)"
              >
                <Check className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() =>
                  onSetReviewStatus(item, reviewStatus === "rejected" ? "pending" : "rejected")
                }
                className={`rounded-lg border p-1.5 transition ${
                  reviewStatus === "rejected"
                    ? "border-rose-500/60 bg-rose-500/20 text-rose-200"
                    : "border-white/10 bg-[#222630] text-[#8E95A5] hover:border-rose-500/50 hover:text-rose-300"
                }`}
                title="Bỏ qua"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => onPreview(item)}
            className="studio-btn-ghost flex-1 px-2 py-1.5 text-xs"
          >
            Xem
          </button>
          <button
            type="button"
            disabled={isSelecting}
            onClick={() => onSelect(item)}
            className="studio-btn-primary inline-flex flex-1 items-center justify-center gap-1 px-2 py-1.5 text-xs disabled:opacity-50"
          >
            {isSelecting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : isSelectedJob ? (
              <CheckCircle2 className="h-3.5 w-3.5" />
            ) : (
              <Download className="h-3.5 w-3.5" />
            )}
            {isSelecting ? "Đang tải..." : "Tải Job"}
          </button>
        </div>
      </div>
    </article>
  );
}
