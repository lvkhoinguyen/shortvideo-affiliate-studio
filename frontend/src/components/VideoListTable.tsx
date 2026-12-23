import { useEffect, useState } from "react";
import {
  Check,
  CheckCircle2,
  Download,
  ExternalLink,
  Eye,
  Loader2,
  X,
} from "lucide-react";
import { openExternalUrl } from "../api/client";
import type {
  Platform,
  ReviewStatus,
  SearchCollectionItem,
  UnifiedVideoItem,
} from "../types/api";

interface VideoListTableProps {
  entries: SearchCollectionItem[];
  selectingId: string | null;
  activeJobSourceKey: string | null;
  hasCollection: boolean;
  onPreview: (item: UnifiedVideoItem) => void;
  onSelect: (item: UnifiedVideoItem) => void;
  onSetReviewStatus?: (item: UnifiedVideoItem, status: ReviewStatus) => void;
  onUpdateNote?: (item: UnifiedVideoItem, note: string) => void;
}

const PLATFORM_META: Record<Platform, { label: string; cls: string }> = {
  youtube: { label: "YT Shorts", cls: "text-rose-400 border-rose-500/30 bg-rose-500/10" },
  douyin: { label: "Douyin", cls: "text-emerald-400 border-emerald-500/30 bg-emerald-500/10" },
  bilibili: { label: "Bilibili", cls: "text-pink-400 border-pink-500/30 bg-pink-500/10" },
  facebook_ads: { label: "FB Ads", cls: "text-amber-300 border-amber-500/30 bg-amber-500/10" },
  instagram: { label: "IG Reels", cls: "text-fuchsia-300 border-fuchsia-500/30 bg-fuchsia-500/10" },
  pinterest: { label: "Pinterest", cls: "text-red-300 border-red-500/30 bg-red-500/10" },
  pexels: { label: "Pexels", cls: "text-emerald-300 border-emerald-500/30 bg-emerald-500/10" },
  pixabay: { label: "Pixabay", cls: "text-lime-300 border-lime-500/30 bg-lime-500/10" },
  coverr: { label: "Coverr", cls: "text-cyan-300 border-cyan-500/30 bg-cyan-500/10" },
  mixkit: { label: "Mixkit", cls: "text-violet-300 border-violet-500/30 bg-violet-500/10" },
  peertube: { label: "PeerTube", cls: "text-orange-300 border-orange-500/30 bg-orange-500/10" },
  tiktok: { label: "TikTok", cls: "text-sky-300 border-sky-500/30 bg-sky-500/10" },
  xiaohongshu: { label: "小红书", cls: "text-rose-300 border-rose-500/30 bg-rose-500/10" },
  facebook_reels: { label: "FB Reels", cls: "text-blue-300 border-blue-500/30 bg-blue-500/10" },
  vimeo: { label: "Vimeo", cls: "text-teal-300 border-teal-500/30 bg-teal-500/10" },
  x_twitter: { label: "X/Twitter", cls: "text-slate-300 border-slate-500/30 bg-slate-500/10" },
};

function NoteInput({
  initialNote,
  onCommit,
}: {
  initialNote: string;
  onCommit: (val: string) => void;
}) {
  const [val, setVal] = useState(initialNote);

  useEffect(() => {
    setVal(initialNote);
  }, [initialNote]);

  return (
    <input
      type="text"
      value={val}
      onChange={(e) => setVal(e.target.value)}
      onBlur={() => {
        if (val !== initialNote) onCommit(val);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          (e.target as HTMLInputElement).blur();
        }
      }}
      placeholder="Ghi chú duyệt..."
      className="mt-1.5 w-full rounded border border-white/[0.06] bg-[#0E0F12]/80 px-2 py-1 text-[11px] text-[#F4F5F7] placeholder:text-[#8E95A5]/50 focus:border-[#FF5A36]/60 focus:outline-none"
    />
  );
}

export function VideoListTable({
  entries,
  selectingId,
  activeJobSourceKey,
  hasCollection,
  onPreview,
  onSelect,
  onSetReviewStatus,
  onUpdateNote,
}: VideoListTableProps) {
  return (
    <div className="studio-card overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/[0.08] bg-[#14161B] font-mono text-[11px] uppercase tracking-wider text-[#8E95A5]">
              <th className="w-10 px-3 py-2.5">#</th>
              <th className="min-w-[320px] px-3 py-2.5">Video & Ghi chú</th>
              <th className="px-3 py-2.5">Nguồn</th>
              <th className="px-3 py-2.5">Thời lượng / Khung</th>
              <th className="px-3 py-2.5">Lượt xem</th>
              <th className="px-3 py-2.5">Trạng thái</th>
              <th className="px-3 py-2.5 text-right">Thao tác</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/[0.06]">
            {entries.map((entry, idx) => {
              const item = entry.item;
              const key = `${item.platform}:${item.id}`;
              const isSelecting = selectingId === key;
              const isActiveJob = activeJobSourceKey === key;
              const plat = PLATFORM_META[item.platform];
              const isRejected = entry.review_status === "rejected";

              return (
                <tr
                  key={key}
                  className={`transition hover:bg-[#222630]/60 ${
                    isRejected ? "opacity-55" : ""
                  } ${isActiveJob ? "bg-[#10B981]/5" : ""}`}
                >
                  <td className="px-3 py-3 font-mono text-[11px] text-[#8E95A5]">{idx + 1}</td>

                  <td className="px-3 py-3">
                    <div className="flex items-start gap-3">
                      <button
                        type="button"
                        onClick={() => onPreview(item)}
                        className="group relative h-16 w-10 shrink-0 overflow-hidden rounded border border-white/10 bg-[#0E0F12]"
                        title="Xem trước video"
                      >
                        {item.thumbnail ? (
                          <img
                            src={item.thumbnail}
                            alt={item.title}
                            loading="lazy"
                            referrerPolicy="no-referrer"
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <div className="flex h-full w-full items-center justify-center font-mono text-[9px] text-[#8E95A5]">
                            9:16
                          </div>
                        )}
                        <span className="absolute inset-0 flex items-center justify-center bg-black/50 opacity-0 transition group-hover:opacity-100">
                          <Eye className="h-3.5 w-3.5 text-[#FF5A36]" />
                        </span>
                      </button>

                      <div className="min-w-0 flex-1">
                        <button
                          type="button"
                          onClick={() => onPreview(item)}
                          className="line-clamp-2 text-left text-[13px] font-semibold text-[#F4F5F7] hover:text-[#FF5A36]"
                          title={item.title}
                        >
                          {item.title}
                        </button>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-[#8E95A5]">
                          <span className="truncate max-w-[200px]">{item.channel}</span>
                          {item.upload_date && (
                            <span className="font-mono text-[10px]">· {item.upload_date}</span>
                          )}
                        </div>
                        {hasCollection && onUpdateNote && (
                          <NoteInput
                            initialNote={entry.note}
                            onCommit={(val) => onUpdateNote(item, val)}
                          />
                        )}
                      </div>
                    </div>
                  </td>

                  <td className="px-3 py-3 whitespace-nowrap">
                    <span className={`inline-block rounded-full border px-2 py-0.5 font-mono text-[10px] font-medium ${plat.cls}`}>
                      {plat.label}
                    </span>
                  </td>

                  <td className="px-3 py-3 whitespace-nowrap font-mono text-[11px]">
                    <div className="text-[#F4F5F7]">{item.duration_formatted}</div>
                    <div className="text-[10px] text-[#8E95A5]">
                      {item.width && item.height ? `${item.width}x${item.height}` : "9:16"}
                      {item.will_auto_crop_9_16 ? " → 9:16" : ""}
                    </div>
                  </td>

                  <td className="px-3 py-3 whitespace-nowrap font-mono text-[11px] text-[#F4F5F7]">
                    {item.views_formatted || "—"}
                  </td>

                  <td className="px-3 py-3 whitespace-nowrap">
                    <div className="flex flex-col gap-1">
                      {entry.review_status === "approved" ? (
                        <span className="inline-flex w-fit items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                          <Check className="h-2.5 w-2.5" />
                          Đã duyệt
                        </span>
                      ) : entry.review_status === "rejected" ? (
                        <span className="inline-flex w-fit items-center gap-1 rounded-full border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 font-mono text-[10px] text-rose-300">
                          <X className="h-2.5 w-2.5" />
                          Bỏ qua
                        </span>
                      ) : (
                        <span className="inline-flex w-fit items-center rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-300">
                          Chờ duyệt
                        </span>
                      )}

                      {entry.job_id && (
                        <span className="inline-flex w-fit items-center gap-1 rounded bg-[#FF5A36]/15 px-1.5 py-0.5 font-mono text-[10px] text-[#FFB4A3]">
                          <CheckCircle2 className="h-2.5 w-2.5" />
                          {entry.job_id}
                        </span>
                      )}
                    </div>
                  </td>

                  <td className="px-3 py-3 whitespace-nowrap text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => onPreview(item)}
                        className="studio-btn-ghost inline-flex items-center gap-1 px-2 py-1 text-[11px]"
                        title="Xem trước"
                      >
                        <Eye className="h-3 w-3" />
                        Xem
                      </button>

                      {hasCollection && onSetReviewStatus && (
                        <>
                          <button
                            type="button"
                            onClick={() =>
                              onSetReviewStatus(
                                item,
                                entry.review_status === "approved" ? "pending" : "approved"
                              )
                            }
                            className={`rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                              entry.review_status === "approved"
                                ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                                : "border-white/10 bg-[#222630] text-[#8E95A5] hover:border-emerald-500/50 hover:text-emerald-300"
                            }`}
                            title="Đánh dấu Đã duyệt"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={() =>
                              onSetReviewStatus(
                                item,
                                entry.review_status === "rejected" ? "pending" : "rejected"
                              )
                            }
                            className={`rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                              entry.review_status === "rejected"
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
                        disabled={isSelecting}
                        onClick={() => onSelect(item)}
                        className="studio-btn-primary inline-flex items-center gap-1 px-2.5 py-1 text-[11px] disabled:opacity-50"
                        title="Tải video vào Pipeline Stage 2-5"
                      >
                        {isSelecting ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Download className="h-3 w-3" />
                        )}
                        {isSelecting ? "Tải..." : "Tải Job"}
                      </button>

                      <button
                        type="button"
                        onClick={() => void openExternalUrl(item.url)}
                        className="studio-btn-ghost p-1 text-[#8E95A5] hover:text-[#F4F5F7]"
                        title="Mở link gốc"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
