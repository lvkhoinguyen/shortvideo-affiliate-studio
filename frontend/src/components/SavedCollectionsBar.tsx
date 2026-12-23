import { Download, FolderHeart, Trash2, Eraser } from "lucide-react";
import { getExportCollectionUrl } from "../api/client";
import type { SearchCollectionRecord, SearchCollectionSummary } from "../types/api";

interface SavedCollectionsBarProps {
  collections: SearchCollectionSummary[];
  activeCollection: SearchCollectionRecord | null;
  onSelectCollection: (collectionId: string) => void;
  onRemoveRejected: (collectionId: string) => void;
  onDeleteCollection: (collectionId: string) => void;
}

function formatShortDate(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("vi-VN", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export function SavedCollectionsBar({
  collections,
  activeCollection,
  onSelectCollection,
  onRemoveRejected,
  onDeleteCollection,
}: SavedCollectionsBarProps) {
  if (collections.length === 0) return null;

  const activeSummary = collections.find(
    (c) => c.collection_id === activeCollection?.collection_id
  );

  return (
    <section className="studio-card flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <FolderHeart className="h-4 w-4 text-[#FF5A36]" />
          <span className="text-xs font-semibold uppercase tracking-wider text-[#F4F5F7]">
            Danh sách chủ đề đã lưu để duyệt sau
          </span>
          <span className="rounded-full bg-[#222630] px-2 py-0.5 font-mono text-[11px] text-[#8E95A5]">
            {collections.length}
          </span>
        </div>

        {activeCollection && (
          <div className="flex flex-wrap items-center gap-1.5">
            <a
              href={getExportCollectionUrl(activeCollection.collection_id, "csv", "all")}
              className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px]"
            >
              <Download className="h-3 w-3 text-[#8E95A5]" />
              Xuất CSV (Tất cả)
            </a>
            <a
              href={getExportCollectionUrl(activeCollection.collection_id, "csv", "approved")}
              className="studio-btn-ghost inline-flex items-center gap-1.5 border-emerald-500/30 px-2.5 py-1 text-[11px] text-emerald-300"
            >
              <Download className="h-3 w-3 text-emerald-400" />
              Xuất CSV (Đã duyệt)
            </a>
            {activeSummary && activeSummary.rejected_count > 0 && (
              <button
                type="button"
                onClick={() => onRemoveRejected(activeCollection.collection_id)}
                className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] text-amber-300"
              >
                <Eraser className="h-3 w-3" />
                Dọn mục bỏ qua ({activeSummary.rejected_count})
              </button>
            )}
            <button
              type="button"
              onClick={() => onDeleteCollection(activeCollection.collection_id)}
              className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] text-rose-300 hover:border-rose-500/40"
            >
              <Trash2 className="h-3 w-3" />
              Xóa danh sách
            </button>
          </div>
        )}
      </div>

      <div className="flex gap-2 overflow-x-auto pb-1">
        {collections.map((col) => {
          const isActive = activeCollection?.collection_id === col.collection_id;
          return (
            <button
              key={col.collection_id}
              type="button"
              onClick={() => onSelectCollection(col.collection_id)}
              className={`flex min-w-[220px] max-w-[280px] shrink-0 flex-col gap-1.5 rounded-lg border p-2.5 text-left transition ${
                isActive
                  ? "border-[#FF5A36]/70 bg-[#222630]"
                  : "border-white/[0.08] bg-[#13151A] hover:border-white/20 hover:bg-[#1A1D24]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-semibold text-[#F4F5F7]" title={col.topic}>
                  {col.topic}
                </span>
                <span className="shrink-0 font-mono text-[10px] text-[#8E95A5]">
                  {formatShortDate(col.updated_at)}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                <span className="rounded bg-[#0E0F12] px-1.5 py-0.5 text-[#F4F5F7]">
                  {col.total_count} video
                </span>
                <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-amber-300">
                  Chờ: {col.pending_count}
                </span>
                <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">
                  Duyệt: {col.approved_count}
                </span>
                {col.downloaded_count > 0 && (
                  <span className="rounded bg-[#FF5A36]/15 px-1.5 py-0.5 text-[#FFB4A3]">
                    Job: {col.downloaded_count}
                  </span>
                )}
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
