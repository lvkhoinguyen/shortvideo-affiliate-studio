import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  Film,
  Folder,
  FolderOpen,
  Layers,
  LayoutGrid,
  Loader2,
  LogIn,
  Maximize2,
  PackageOpen,
  Play,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Tag,
  UserCheck,
  X,
} from "lucide-react";
import { getTikTokStatus, startTikTokLogin } from "../api/client";
import { TikTokPublishModal, type TikTokPublishModalItem } from "./TikTokPublishModal";
import type {
  OutputLibraryResponse,
  OutputTopicSummary,
  OutputVideoItem,
  OutputVideoKind,
  TikTokAccountStatusResponse,
} from "../types/api";

interface OutputLibraryPanelProps {
  outputs: OutputLibraryResponse | null;
  loading: boolean;
  onRefresh: () => void;
  onOpenJobStage: (jobId: string, stage: number) => void;
  onOpenFolder: (jobId?: string) => void;
  highlightJobIds?: string[];
  onClearHighlight?: () => void;
}

const DEFAULT_TOPIC = "Chưa phân chủ đề";

const KIND_META: Record<OutputVideoKind, { label: string; cls: string }> = {
  variant: {
    label: "Biến thể TikTok",
    cls: "border-[#FF5A36]/45 bg-[#FF5A36]/15 text-[#FFB4A3]",
  },
  master: {
    label: "Master 9:16",
    cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  },
  dubbed: {
    label: "Lồng tiếng",
    cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
  },
};

function formatFileSize(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 MB";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatDuration(sec?: number | null): string {
  if (!sec || sec <= 0) return "00:00";
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function getItemTopic(item: OutputVideoItem): string {
  const t = (item.topic || "").trim();
  return t || DEFAULT_TOPIC;
}

function getItemGroupKey(item: OutputVideoItem): string {
  return (item.source_key || "").trim() || item.job_id;
}

function getShortVariantLabel(item: OutputVideoItem, idx: number): string {
  if (item.kind === "variant") return `#${idx + 1}`;
  if (item.kind === "master") return "Master";
  return "Dub";
}

interface SourceVideoGroup {
  groupKey: string;
  jobId: string;
  topic: string;
  items: OutputVideoItem[];
  activeItem: OutputVideoItem;
  hasPublished: boolean;
}

function dedupeToLatestJob(items: OutputVideoItem[]): OutputVideoItem[] {
  const latestByJob = new Map<string, string>();
  for (const it of items) {
    const prev = latestByJob.get(it.job_id) || "";
    if ((it.created_at || "") >= prev) {
      latestByJob.set(it.job_id, it.created_at || "");
    }
  }
  let bestJobId = items[0]?.job_id || "";
  let bestTs = "";
  for (const [jid, ts] of latestByJob.entries()) {
    if (ts >= bestTs) {
      bestTs = ts;
      bestJobId = jid;
    }
  }
  return items.filter((it) => it.job_id === bestJobId);
}

export function OutputLibraryPanel({
  outputs,
  loading,
  onRefresh,
  onOpenJobStage,
  onOpenFolder,
  highlightJobIds,
  onClearHighlight,
}: OutputLibraryPanelProps) {
  const [kindFilter, setKindFilter] = useState<"all" | OutputVideoKind>("all");
  const [topicFilter, setTopicFilter] = useState<string>("all");
  const [searchText, setSearchText] = useState("");
  const [groupBySource, setGroupBySource] = useState(true);
  const [showIntermediate, setShowIntermediate] = useState(false);
  const [activeVariantByGroup, setActiveVariantByGroup] = useState<Record<string, string>>({});
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [previewItem, setPreviewItem] = useState<OutputVideoItem | null>(null);
  const [copiedKey, setCopiedKey] = useState<"caption" | "hashtags" | null>(null);
  const [scopeFilter, setScopeFilter] = useState<"recent" | "all">(
    highlightJobIds && highlightJobIds.length > 0 ? "recent" : "all"
  );
  const [publishTarget, setPublishTarget] = useState<TikTokPublishModalItem | null>(null);
  const [tiktokAccount, setTiktokAccount] = useState<TikTokAccountStatusResponse | null>(null);
  const [loggingInTikTok, setLoggingInTikTok] = useState(false);

  const [collapsedTopics, setCollapsedTopics] = useState<Record<string, boolean>>({});
  const [brokenThumbs, setBrokenThumbs] = useState<Record<string, boolean>>({});
  const [sidebarPlayerError, setSidebarPlayerError] = useState<string | null>(null);
  const [modalPlayerError, setModalPlayerError] = useState<string | null>(null);
  const [playerRetryKey, setPlayerRetryKey] = useState(0);

  const modalVideoRef = useRef<HTMLVideoElement | null>(null);
  const highlightKey = (highlightJobIds ?? []).join(",");

  useEffect(() => {
    if (highlightJobIds && highlightJobIds.length > 0) {
      setScopeFilter("recent");
    } else {
      setScopeFilter("all");
    }
    setTopicFilter("all");
  }, [highlightKey]);

  const refreshTikTokStatus = async () => {
    try {
      const st = await getTikTokStatus();
      setTiktokAccount(st);
    } catch {
      // ignore transient error
    }
  };

  useEffect(() => {
    void refreshTikTokStatus();
  }, []);

  useEffect(() => {
    if (!tiktokAccount?.login_in_progress) return;
    const timer = window.setInterval(() => {
      void refreshTikTokStatus();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [tiktokAccount?.login_in_progress]);

  const handleQuickLogin = async () => {
    setLoggingInTikTok(true);
    try {
      const res = await startTikTokLogin();
      setTiktokAccount(res);
    } catch {
      // user can retry from modal
    } finally {
      setLoggingInTikTok(false);
    }
  };

  const highlightSet = useMemo(() => new Set(highlightJobIds ?? []), [highlightKey]);

  const scopedItems = useMemo(() => {
    const all = outputs?.items ?? [];
    if (scopeFilter === "recent" && highlightSet.size > 0) {
      return all.filter((item) => highlightSet.has(item.job_id));
    }
    return all;
  }, [outputs, scopeFilter, highlightSet]);

  const intermediateCount = useMemo(
    () => scopedItems.filter((it) => it.is_final_output === false).length,
    [scopedItems]
  );

  // Hide intermediate master/dubbed files unless user explicitly toggles them on or picks that kind tab
  const visiblePoolItems = useMemo(() => {
    if (showIntermediate || kindFilter === "master" || kindFilter === "dubbed") {
      return scopedItems;
    }
    return scopedItems.filter((it) => it.is_final_output !== false);
  }, [scopedItems, showIntermediate, kindFilter]);

  const topicSummaries: OutputTopicSummary[] = useMemo(() => {
    const buckets = new Map<
      string,
      { topic: string; keys: Set<string>; variant_count: number; published_keys: Set<string> }
    >();
    for (const item of visiblePoolItems) {
      const topic = getItemTopic(item);
      const bucket = buckets.get(topic) ?? {
        topic,
        keys: new Set<string>(),
        variant_count: 0,
        published_keys: new Set<string>(),
      };
      const unitKey = groupBySource ? getItemGroupKey(item) : item.output_id;
      bucket.keys.add(unitKey);
      if (item.kind === "variant") bucket.variant_count += 1;
      if (item.published_to_tiktok) bucket.published_keys.add(unitKey);
      buckets.set(topic, bucket);
    }
    return Array.from(buckets.values())
      .map((b) => ({
        topic: b.topic,
        count: b.keys.size,
        variant_count: b.variant_count,
        published_count: b.published_keys.size,
      }))
      .sort((a, b) => {
        const aDefault = a.topic === DEFAULT_TOPIC ? 1 : 0;
        const bDefault = b.topic === DEFAULT_TOPIC ? 1 : 0;
        if (aDefault !== bDefault) return aDefault - bDefault;
        if (b.count !== a.count) return b.count - a.count;
        return a.topic.localeCompare(b.topic, "vi");
      });
  }, [visiblePoolItems, groupBySource]);

  // Reset topicFilter if current topic disappears after filtering/refresh
  useEffect(() => {
    if (topicFilter !== "all" && !topicSummaries.some((t) => t.topic === topicFilter)) {
      setTopicFilter("all");
    }
  }, [topicFilter, topicSummaries]);

  const filteredItems = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return visiblePoolItems.filter((item) => {
      const itemTopic = getItemTopic(item);
      if (topicFilter !== "all" && itemTopic !== topicFilter) return false;
      if (kindFilter !== "all" && item.kind !== kindFilter) return false;
      if (!q) return true;
      return (
        item.title.toLowerCase().includes(q) ||
        item.job_title.toLowerCase().includes(q) ||
        item.job_id.toLowerCase().includes(q) ||
        item.strategy.toLowerCase().includes(q) ||
        item.tiktok_caption.toLowerCase().includes(q) ||
        itemTopic.toLowerCase().includes(q)
      );
    });
  }, [visiblePoolItems, topicFilter, kindFilter, searchText]);

  const groupedSections = useMemo(() => {
    const topicOrder: string[] = [];
    const topicMap = new Map<string, OutputVideoItem[]>();
    for (const item of filteredItems) {
      const topic = getItemTopic(item);
      if (!topicMap.has(topic)) {
        topicOrder.push(topic);
        topicMap.set(topic, []);
      }
      topicMap.get(topic)!.push(item);
    }
    topicOrder.sort((a, b) => {
      const aDefault = a === DEFAULT_TOPIC ? 1 : 0;
      const bDefault = b === DEFAULT_TOPIC ? 1 : 0;
      if (aDefault !== bDefault) return aDefault - bDefault;
      return a.localeCompare(b, "vi");
    });

    return topicOrder.map((topic) => {
      const rawItems = topicMap.get(topic) ?? [];
      if (!groupBySource) {
        const flatGroups: SourceVideoGroup[] = rawItems.map((it) => ({
          groupKey: it.output_id,
          jobId: it.job_id,
          topic,
          items: [it],
          activeItem: it,
          hasPublished: Boolean(it.published_to_tiktok),
        }));
        return {
          topic,
          items: rawItems,
          groups: flatGroups,
          uniqueSourceCount: new Set(rawItems.map(getItemGroupKey)).size,
        };
      }

      const byKey = new Map<string, OutputVideoItem[]>();
      const keyOrder: string[] = [];
      for (const it of rawItems) {
        const gk = getItemGroupKey(it);
        if (!byKey.has(gk)) {
          keyOrder.push(gk);
          byKey.set(gk, []);
        }
        byKey.get(gk)!.push(it);
      }

      const groups: SourceVideoGroup[] = keyOrder.map((gk) => {
        const deduped = dedupeToLatestJob(byKey.get(gk) ?? []);
        const preferredId = activeVariantByGroup[gk];
        const activeItem =
          (preferredId ? deduped.find((it) => it.output_id === preferredId) : undefined) ??
          deduped[0];
        return {
          groupKey: gk,
          jobId: activeItem.job_id,
          topic,
          items: deduped,
          activeItem,
          hasPublished: deduped.some((it) => it.published_to_tiktok),
        };
      });

      return {
        topic,
        items: groups.flatMap((g) => g.items),
        groups,
        uniqueSourceCount: groups.length,
      };
    });
  }, [filteredItems, groupBySource, activeVariantByGroup]);

  const flatNavigationItems = useMemo(() => {
    if (!groupBySource) return filteredItems;
    return groupedSections.flatMap((s) => s.items);
  }, [groupBySource, filteredItems, groupedSections]);

  // Sibling lookup (same source video & latest job) for variant switcher in side player & modal
  const siblingsByOutputId = useMemo(() => {
    const map = new Map<string, OutputVideoItem[]>();
    const rawByKey = new Map<string, OutputVideoItem[]>();
    for (const it of visiblePoolItems) {
      const gk = getItemGroupKey(it);
      if (!rawByKey.has(gk)) rawByKey.set(gk, []);
      rawByKey.get(gk)!.push(it);
    }
    for (const list of rawByKey.values()) {
      const deduped = dedupeToLatestJob(list);
      for (const it of deduped) {
        map.set(it.output_id, deduped);
      }
    }
    return map;
  }, [visiblePoolItems]);

  const selected: OutputVideoItem | null = useMemo(() => {
    if (flatNavigationItems.length === 0) return null;
    if (selectedId) {
      const hit = flatNavigationItems.find((it) => it.output_id === selectedId);
      if (hit) return hit;
    }
    return flatNavigationItems[0];
  }, [flatNavigationItems, selectedId]);

  const previewIndex = previewItem
    ? flatNavigationItems.findIndex((it) => it.output_id === previewItem.output_id)
    : -1;

  useEffect(() => {
    setCopiedKey(null);
    setSidebarPlayerError(null);
  }, [selected?.output_id]);

  useEffect(() => {
    setModalPlayerError(null);
  }, [previewItem?.output_id]);

  // Keyboard navigation for lightbox player modal
  useEffect(() => {
    if (!previewItem) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (publishTarget) return;
      if (e.key === "Escape") {
        setPreviewItem(null);
      } else if (e.key === "ArrowLeft" && previewIndex > 0) {
        const target = flatNavigationItems[previewIndex - 1];
        setPreviewItem(target);
        setSelectedId(target.output_id);
        setActiveVariantByGroup((prev) => ({ ...prev, [getItemGroupKey(target)]: target.output_id }));
      } else if (
        e.key === "ArrowRight" &&
        previewIndex >= 0 &&
        previewIndex < flatNavigationItems.length - 1
      ) {
        const target = flatNavigationItems[previewIndex + 1];
        setPreviewItem(target);
        setSelectedId(target.output_id);
        setActiveVariantByGroup((prev) => ({ ...prev, [getItemGroupKey(target)]: target.output_id }));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previewItem, previewIndex, flatNavigationItems, publishTarget]);

  const selectVariantInGroup = (target: OutputVideoItem, openModal = false) => {
    const gk = getItemGroupKey(target);
    setActiveVariantByGroup((prev) => ({ ...prev, [gk]: target.output_id }));
    setSelectedId(target.output_id);
    setSidebarPlayerError(null);
    if (openModal) {
      setModalPlayerError(null);
      setPreviewItem(target);
    }
  };

  const handleWatchNow = (item: OutputVideoItem) => {
    selectVariantInGroup(item, true);
  };

  const copyText = async (text: string, key: "caption" | "hashtags") => {
    if (!text.trim()) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
    } catch {
      // ignore clipboard errors on restricted contexts
    }
  };

  const finalCount = scopedItems.filter((it) => it.is_final_output !== false).length;
  const variantCount = scopedItems.filter((it) => it.kind === "variant").length;
  const masterCount = scopedItems.filter((it) => it.kind === "master").length;
  const dubbedCount = scopedItems.filter((it) => it.kind === "dubbed").length;
  const allTotalCount = outputs?.total ?? 0;
  const totalUniqueTopicsCount = topicSummaries.reduce((acc, ts) => acc + ts.count, 0);
  const recentTotalCount = useMemo(() => {
    if (highlightSet.size === 0) return 0;
    return (outputs?.items ?? []).filter((it) => highlightSet.has(it.job_id)).length;
  }, [outputs, highlightSet]);

  const openPublishModal = (item: OutputVideoItem) => {
    setPublishTarget({
      job_id: item.job_id,
      relative_path: item.relative_path,
      filename: item.filename,
      title: item.title,
      video_url: item.video_url,
      tiktok_caption: item.tiktok_caption,
      tiktok_hashtags: item.tiktok_hashtags,
      duration: item.duration,
      width: item.width,
      height: item.height,
      size_bytes: item.size_bytes,
      originality_score: item.originality_score,
    });
  };

  const toggleTopicCollapse = (topic: string) => {
    setCollapsedTopics((prev) => ({ ...prev, [topic]: !prev[topic] }));
  };

  const renderVideoCard = (group: SourceVideoGroup) => {
    const item = group.activeItem;
    const isSelected = Boolean(
      selected && group.items.some((it) => it.output_id === selected.output_id)
    );
    const meta = KIND_META[item.kind];
    const thumbBroken = Boolean(brokenThumbs[item.output_id]);
    const topicLabel = getItemTopic(item);
    const hasMultipleVariants = groupBySource && group.items.length > 1;

    return (
      <article
        key={group.groupKey}
        onClick={() => selectVariantInGroup(item, false)}
        className={`group flex cursor-pointer flex-col overflow-hidden rounded-xl border bg-[#1A1D24] transition ${
          isSelected
            ? "border-[#FF5A36] ring-1 ring-[#FF5A36]/40"
            : "border-white/[0.08] hover:border-white/25"
        }`}
      >
        <div
          onClick={(e) => {
            e.stopPropagation();
            handleWatchNow(item);
          }}
          className="relative aspect-[9/16] max-h-[280px] w-full overflow-hidden bg-[#0B0C0F]"
          title="Bấm để xem video ngay"
        >
          {item.thumbnail_url && !thumbBroken ? (
            <img
              src={item.thumbnail_url}
              alt={item.title}
              loading="lazy"
              onError={() =>
                setBrokenThumbs((prev) => ({ ...prev, [item.output_id]: true }))
              }
              className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
            />
          ) : (
            <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-b from-[#171920] to-[#0B0C0F] text-[#8E95A5]">
              <Film className="h-8 w-8 opacity-45" />
              <span className="px-3 text-center font-mono text-[10px] opacity-70">
                {item.filename}
              </span>
            </div>
          )}

          <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#0D0E11]/90 via-transparent to-[#0D0E11]/60" />

          <div className="absolute left-2.5 right-2.5 top-2.5 flex flex-wrap items-center justify-between gap-1.5">
            <span
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-medium backdrop-blur-sm ${meta.cls}`}
            >
              {meta.label}
            </span>
            <div className="flex items-center gap-1">
              {item.published_to_tiktok && (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/50 bg-emerald-600/85 px-2 py-0.5 font-mono text-[10px] font-semibold text-white backdrop-blur-sm">
                  <CheckCircle2 className="h-2.5 w-2.5" />
                  Đã đăng TikTok
                </span>
              )}
              {typeof item.originality_score === "number" && (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-[#0D0E11]/85 px-2 py-0.5 font-mono text-[10px] text-emerald-300 backdrop-blur-sm">
                  <ShieldCheck className="h-2.5 w-2.5" />
                  {item.originality_score}/100
                </span>
              )}
            </div>
          </div>

          <div className="absolute inset-0 flex items-center justify-center">
            <span className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-white/25 bg-black/65 text-white shadow-lg backdrop-blur-sm transition group-hover:scale-110 group-hover:border-[#FF5A36] group-hover:bg-[#FF5A36]/90">
              <Play className="h-4.5 w-4.5 fill-white pl-0.5" />
            </span>
          </div>

          <div className="absolute bottom-2 left-2.5 right-2.5 flex items-center justify-between gap-2 font-mono text-[10px] text-[#F4F5F7]">
            <span className="rounded bg-black/75 px-1.5 py-0.5">
              {formatDuration(item.duration)}
              {item.width && item.height ? ` · ${item.width}x${item.height}` : ""}
            </span>
            <span className="rounded bg-black/75 px-1.5 py-0.5 text-[#D2D6DF]">
              {formatFileSize(item.size_bytes)}
            </span>
          </div>
        </div>

        <div className="flex flex-1 flex-col justify-between gap-2.5 p-3">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex max-w-full items-center gap-1 truncate rounded bg-[#222630] px-1.5 py-0.5 text-[10px] font-medium text-[#FFB4A3]">
                <Tag className="h-2.5 w-2.5 shrink-0" />
                <span className="truncate">{topicLabel}</span>
              </span>
              {hasMultipleVariants && (
                <span className="inline-flex items-center gap-1 rounded bg-[#FF5A36]/15 px-1.5 py-0.5 font-mono text-[10px] font-medium text-[#FFB4A3]">
                  <Layers className="h-2.5 w-2.5" />
                  {group.items.length} biến thể
                </span>
              )}
            </div>
            <h3
              className="line-clamp-2 text-[13px] font-semibold leading-snug text-[#F4F5F7]"
              title={groupBySource ? item.job_title : item.title}
            >
              {groupBySource ? item.job_title : item.title}
            </h3>
            <p className="truncate text-[11px] text-[#8E95A5]" title={item.title}>
              {groupBySource ? item.title : item.job_title}
            </p>
            {hasMultipleVariants && (
              <div
                className="flex flex-wrap items-center gap-1 pt-0.5"
                onClick={(e) => e.stopPropagation()}
              >
                {group.items.map((sib, idx) => {
                  const active = sib.output_id === item.output_id;
                  return (
                    <button
                      key={sib.output_id}
                      type="button"
                      onClick={() => selectVariantInGroup(sib, false)}
                      title={sib.title}
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-mono text-[10px] font-medium transition ${
                        active
                          ? "border-[#FF5A36] bg-[#FF5A36]/20 text-white"
                          : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:border-white/25 hover:text-[#F4F5F7]"
                      }`}
                    >
                      <span>{getShortVariantLabel(sib, idx)}</span>
                      {sib.published_to_tiktok && (
                        <CheckCircle2 className="h-2.5 w-2.5 text-emerald-400" />
                      )}
                    </button>
                  );
                })}
              </div>
            )}
            <p className="truncate font-mono text-[10px] text-[#8E95A5]/80">
              {item.filename}
            </p>
          </div>

          <div
            className="flex flex-col gap-1.5 pt-0.5"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => openPublishModal(item)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-2.5 py-1.5 text-xs font-semibold text-white transition hover:brightness-110"
            >
              <Send className="h-3 w-3" />
              {item.published_to_tiktok ? "Đăng lại TikTok" : "Đăng TikTok"}
            </button>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => handleWatchNow(item)}
                className="studio-btn-ghost inline-flex flex-1 items-center justify-center gap-1 px-2 py-1.5 text-xs font-medium text-[#F4F5F7] hover:border-[#FF5A36]/60"
              >
                <Play className="h-3 w-3 fill-current" />
                Xem ngay
              </button>
              <a
                href={item.download_url}
                download={item.filename}
                className="studio-btn-ghost inline-flex items-center justify-center gap-1 px-2.5 py-1.5 text-xs"
                title="Tải file MP4"
              >
                <Download className="h-3.5 w-3.5" />
              </a>
              <button
                type="button"
                onClick={() =>
                  onOpenJobStage(item.job_id, item.kind === "dubbed" ? 2 : item.kind === "master" ? 3 : 5)
                }
                className="studio-btn-ghost px-2 py-1.5 font-mono text-[10px] text-[#FFB4A3]"
                title="Mở Job này"
              >
                {item.kind === "dubbed" ? "S2" : item.kind === "master" ? "S3" : "S5"}
              </button>
            </div>
          </div>
        </div>
      </article>
    );
  };

  return (
    <div className="flex flex-col gap-5">
      {/* Top Filter & Summary Bar */}
      <section className="studio-card flex flex-col gap-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#FF5A36]/15 text-[#FF5A36]">
              <Film className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-[#F4F5F7]">
                Thành quả Video &amp; Đăng TikTok trực tiếp
              </h2>
              <p className="font-mono text-[11px] text-[#8E95A5]">
                {outputs?.jobs_dir_path || "data/jobs"}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {tiktokAccount?.connected ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300">
                <UserCheck className="h-3.5 w-3.5" />
                {tiktokAccount.account_name || "Đã kết nối TikTok"}
              </span>
            ) : (
              <button
                type="button"
                disabled={loggingInTikTok || tiktokAccount?.login_in_progress}
                onClick={() => void handleQuickLogin()}
                className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/45 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
              >
                {loggingInTikTok || tiktokAccount?.login_in_progress ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <LogIn className="h-3.5 w-3.5" />
                )}
                {tiktokAccount?.login_in_progress ? "Đang chờ đăng nhập TikTok..." : "Kết nối TikTok"}
              </button>
            )}
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="studio-btn-ghost inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-[#FF5A36]" : ""}`} />
              Làm mới
            </button>
            <button
              type="button"
              onClick={() => onOpenFolder()}
              className="studio-btn-ghost inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
            >
              <FolderOpen className="h-3.5 w-3.5 text-[#8E95A5]" />
              Mở thư mục
            </button>
          </div>
        </div>

        {highlightSet.size > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              <span className="font-medium text-emerald-100">
                Đang xem thành quả từ đợt chạy vừa hoàn tất
              </span>
              <button
                type="button"
                onClick={() => setScopeFilter("recent")}
                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition ${
                  scopeFilter === "recent"
                    ? "border-emerald-400/70 bg-emerald-500/25 text-white"
                    : "border-white/[0.12] bg-[#0E0F12]/60 text-emerald-200 hover:text-white"
                }`}
              >
                Đợt chạy vừa xong ({recentTotalCount} video)
              </button>
              <button
                type="button"
                onClick={() => setScopeFilter("all")}
                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition ${
                  scopeFilter === "all"
                    ? "border-[#FF5A36]/70 bg-[#FF5A36]/20 text-white"
                    : "border-white/[0.12] bg-[#0E0F12]/60 text-[#D2D6DF] hover:text-white"
                }`}
              >
                Tất cả thành quả ({allTotalCount})
              </button>
            </div>
            {onClearHighlight && (
              <button
                type="button"
                onClick={onClearHighlight}
                className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] text-emerald-200/80 hover:bg-white/[0.08] hover:text-white"
              >
                <X className="h-3 w-3" />
                Bỏ lọc đợt chạy
              </button>
            )}
          </div>
        )}

        {/* Topic Categories Filter Bar */}
        {topicSummaries.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-t border-white/[0.08] pt-3">
            <span className="inline-flex items-center gap-1.5 pr-1 font-mono text-[10px] uppercase tracking-wider text-[#8E95A5]">
              <Folder className="h-3.5 w-3.5 text-[#FF5A36]" />
              Chủ đề
            </span>
            <button
              type="button"
              onClick={() => setTopicFilter("all")}
              className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                topicFilter === "all"
                  ? "border-[#FF5A36]/70 bg-[#FF5A36]/15 text-[#F4F5F7]"
                  : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
              }`}
            >
              Tất cả chủ đề ({totalUniqueTopicsCount})
            </button>
            {topicSummaries.map((ts) => {
              const active = topicFilter === ts.topic;
              return (
                <button
                  key={ts.topic}
                  type="button"
                  onClick={() => setTopicFilter(ts.topic)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${
                    active
                      ? "border-emerald-400/70 bg-emerald-500/20 text-white"
                      : "border-white/[0.08] bg-[#0E0F12] text-[#C3C8D4] hover:border-emerald-400/40 hover:text-white"
                  }`}
                >
                  <Tag className="h-3 w-3 text-[#FFB4A3]" />
                  <span>{ts.topic}</span>
                  <span className="rounded-full bg-white/[0.08] px-1.5 py-0.2 font-mono text-[10px] text-[#D2D6DF]">
                    {ts.count}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* Kind Filter + Dedupe Mode + Search Bar */}
        <div className="flex flex-col justify-between gap-3 border-t border-white/[0.08] pt-3 lg:flex-row lg:items-center">
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                { id: "all", label: `Thành phẩm cuối (${finalCount})` },
                { id: "variant", label: `Biến thể (${variantCount})` },
                { id: "master", label: `Master (${masterCount})` },
                { id: "dubbed", label: `Lồng tiếng (${dubbedCount})` },
              ] as const
            ).map((pill) => {
              const active = kindFilter === pill.id;
              return (
                <button
                  key={pill.id}
                  type="button"
                  onClick={() => setKindFilter(pill.id)}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                    active
                      ? "border-[#FF5A36]/60 bg-[#FF5A36]/15 text-[#F4F5F7]"
                      : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
                  }`}
                >
                  {pill.label}
                </button>
              );
            })}

            <div className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] bg-[#0E0F12] p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setGroupBySource(true)}
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-medium transition ${
                  groupBySource
                    ? "bg-[#FF5A36]/20 text-[#FFB4A3]"
                    : "text-[#8E95A5] hover:text-[#F4F5F7]"
                }`}
                title="Gộp các biến thể của cùng 1 video gốc vào 1 thẻ"
              >
                <Layers className="h-3 w-3" />
                Gọn (1 thẻ / video gốc)
              </button>
              <button
                type="button"
                onClick={() => setGroupBySource(false)}
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-medium transition ${
                  !groupBySource
                    ? "bg-[#222630] text-[#F4F5F7]"
                    : "text-[#8E95A5] hover:text-[#F4F5F7]"
                }`}
                title="Hiển thị riêng từng file biến thể"
              >
                <LayoutGrid className="h-3 w-3" />
                Mở hết biến thể
              </button>
            </div>

            {intermediateCount > 0 && kindFilter !== "master" && kindFilter !== "dubbed" && (
              <button
                type="button"
                onClick={() => setShowIntermediate((v) => !v)}
                className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                  showIntermediate
                    ? "border-sky-500/50 bg-sky-500/15 text-sky-200"
                    : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
                }`}
              >
                {showIntermediate
                  ? `Đang hiện bản trung gian (+${intermediateCount})`
                  : `Hiện bản trung gian (+${intermediateCount})`}
              </button>
            )}
          </div>

          <div className="relative min-w-[220px] lg:w-64">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8E95A5]" />
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Lọc theo chủ đề, tiêu đề, job_id..."
              className="studio-input w-full py-1.5 pl-8 pr-3 text-xs"
            />
          </div>
        </div>
      </section>

      {/* Main Content */}
      {loading && !outputs ? (
        <div className="studio-card flex items-center justify-center gap-2 py-20 text-xs text-[#8E95A5]">
          <Loader2 className="h-4 w-4 animate-spin text-[#FF5A36]" />
          <span>Đang quét danh sách video output...</span>
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="studio-card flex flex-col items-center justify-center gap-3 px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#14161B] text-[#8E95A5]">
            <PackageOpen className="h-6 w-6" />
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-[#F4F5F7]">
              {allTotalCount === 0
                ? "Chưa có video output nào"
                : "Không tìm thấy video phù hợp bộ lọc"}
            </h3>
            <p className="max-w-md text-xs text-[#8E95A5]">
              {allTotalCount === 0
                ? "Hãy chọn video ở Stage 1 và chạy qua Stage 2–5. Toàn bộ file dubbed.mp4, master.mp4 và biến thể TikTok sẽ tự động hiện ở đây theo từng chủ đề để xem và đăng ngay."
                : "Hãy thử đổi chủ đề, loại video hoặc xóa từ khóa tìm kiếm."}
            </p>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-5 xl:flex-row xl:items-start">
          {/* Left: Topic-grouped Sections */}
          <div className="flex flex-1 flex-col gap-5">
            {groupedSections.map((section) => {
              const isCollapsed = Boolean(collapsedTopics[section.topic]) && topicFilter === "all";
              const secVariants = section.items.filter((i) => i.kind === "variant").length;
              const secPublished = section.items.filter((i) => i.published_to_tiktok).length;
              return (
                <section
                  key={section.topic}
                  className="overflow-hidden rounded-2xl border border-white/[0.08] bg-[#14161B]/90"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] bg-[#1A1D24]/80 px-4 py-3">
                    <button
                      type="button"
                      onClick={() => {
                        if (topicFilter === "all") toggleTopicCollapse(section.topic);
                      }}
                      className="flex min-w-0 items-center gap-2.5 text-left"
                    >
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#FF5A36]/15 text-[#FF5A36]">
                        <Folder className="h-3.5 w-3.5" />
                      </div>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="truncate text-sm font-semibold text-[#F4F5F7]">
                            {section.topic}
                          </h3>
                          <span className="rounded-full bg-[#222630] px-2 py-0.5 font-mono text-[10px] font-medium text-[#D2D6DF]">
                            {groupBySource
                              ? `${section.uniqueSourceCount} video gốc`
                              : `${section.items.length} file`}
                          </span>
                          {secVariants > 0 && (
                            <span className="rounded-full bg-[#FF5A36]/15 px-2 py-0.5 font-mono text-[10px] text-[#FFB4A3]">
                              {secVariants} biến thể
                            </span>
                          )}
                          {secPublished > 0 && (
                            <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                              {secPublished} đã đăng TikTok
                            </span>
                          )}
                        </div>
                      </div>
                    </button>

                    <div className="flex items-center gap-2">
                      {topicFilter === "all" ? (
                        <>
                          {groupedSections.length > 1 && (
                            <button
                              type="button"
                              onClick={() => setTopicFilter(section.topic)}
                              className="studio-btn-ghost px-2.5 py-1 text-[11px] text-[#FFB4A3]"
                            >
                              Chỉ xem chủ đề này
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => toggleTopicCollapse(section.topic)}
                            className="rounded-lg p-1 text-[#8E95A5] transition hover:bg-white/[0.06] hover:text-white"
                            title={isCollapsed ? "Mở rộng chủ đề" : "Thu gọn chủ đề"}
                          >
                            <ChevronDown
                              className={`h-4 w-4 transition-transform ${
                                isCollapsed ? "-rotate-90" : ""
                              }`}
                            />
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setTopicFilter("all")}
                          className="studio-btn-ghost px-2.5 py-1 text-[11px]"
                        >
                          ← Xem tất cả chủ đề
                        </button>
                      )}
                    </div>
                  </div>

                  {!isCollapsed && (
                    <div className="grid grid-cols-1 gap-3.5 p-4 sm:grid-cols-2 lg:grid-cols-3">
                      {section.groups.map(renderVideoCard)}
                    </div>
                  )}
                </section>
              );
            })}
          </div>

          {/* Right: Sticky Built-in 9:16 Player & Publish Kit */}
          {selected && (
            <aside className="studio-card flex w-full shrink-0 flex-col gap-4 p-4 xl:sticky xl:top-20 xl:w-[390px]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-medium ${KIND_META[selected.kind].cls}`}
                  >
                    {selected.label}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full border border-white/[0.1] bg-[#222630] px-2 py-0.5 text-[10px] text-[#FFB4A3]">
                    <Tag className="h-2.5 w-2.5" />
                    {getItemTopic(selected)}
                  </span>
                </div>
                {typeof selected.originality_score === "number" && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                    <ShieldCheck className="h-3 w-3" />
                    {selected.originality_score}/100
                  </span>
                )}
              </div>

              <div className="space-y-2">
                <div className="relative mx-auto aspect-[9/16] max-h-[460px] w-full max-w-[270px] overflow-hidden rounded-xl border border-white/10 bg-black">
                  <video
                    key={`${selected.video_url}_${playerRetryKey}`}
                    src={selected.video_url}
                    controls
                    playsInline
                    preload="metadata"
                    poster={selected.thumbnail_url || undefined}
                    onError={() =>
                      setSidebarPlayerError(
                        "Không phát được video trực tiếp trên trình duyệt này. Bạn có thể thử tải lại hoặc tải file MP4."
                      )
                    }
                    className="h-full w-full object-contain"
                  />
                </div>

                {sidebarPlayerError && (
                  <div className="flex flex-col gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11px] text-amber-200">
                    <div className="flex items-start gap-1.5">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
                      <span>{sidebarPlayerError}</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setSidebarPlayerError(null);
                          setPlayerRetryKey((k) => k + 1);
                        }}
                        className="studio-btn-ghost px-2 py-1 text-[10px]"
                      >
                        Thử tải lại
                      </button>
                      <a
                        href={selected.download_url}
                        download={selected.filename}
                        className="studio-btn-ghost px-2 py-1 text-[10px] text-emerald-300"
                      >
                        Tải MP4
                      </a>
                    </div>
                  </div>
                )}

                <button
                  type="button"
                  onClick={() => handleWatchNow(selected)}
                  className="studio-btn-ghost inline-flex w-full items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#F4F5F7] hover:border-[#FF5A36]/60"
                >
                  <Maximize2 className="h-3.5 w-3.5 text-[#FF5A36]" />
                  Phóng to &amp; Phát ngay
                </button>
              </div>

              <div className="space-y-2">
                <h3 className="text-sm font-semibold leading-snug text-[#F4F5F7]">
                  {selected.title}
                </h3>
                {(siblingsByOutputId.get(selected.output_id)?.length ?? 0) > 1 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] text-[#8E95A5]">Biến thể khác:</span>
                    {(siblingsByOutputId.get(selected.output_id) ?? []).map((sib, idx) => {
                      const active = sib.output_id === selected.output_id;
                      return (
                        <button
                          key={sib.output_id}
                          type="button"
                          onClick={() => selectVariantInGroup(sib, false)}
                          title={sib.title}
                          className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-mono text-[10px] font-medium transition ${
                            active
                              ? "border-[#FF5A36] bg-[#FF5A36]/20 text-white"
                              : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:border-white/25 hover:text-[#F4F5F7]"
                          }`}
                        >
                          <span>{getShortVariantLabel(sib, idx)}</span>
                          {sib.published_to_tiktok && (
                            <CheckCircle2 className="h-2.5 w-2.5 text-emerald-400" />
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
                <div className="grid grid-cols-2 gap-2 rounded-lg border border-white/[0.06] bg-[#0E0F12] p-2.5 font-mono text-[11px]">
                  <div>
                    <span className="block text-[10px] text-[#8E95A5]">Khung hình</span>
                    <span className="text-[#F4F5F7]">
                      {selected.width && selected.height
                        ? `${selected.width}×${selected.height}`
                        : "9:16"}
                    </span>
                  </div>
                  <div>
                    <span className="block text-[10px] text-[#8E95A5]">Thời lượng / Dung lượng</span>
                    <span className="text-[#F4F5F7]">
                      {formatDuration(selected.duration)} · {formatFileSize(selected.size_bytes)}
                    </span>
                  </div>
                  <div className="col-span-2">
                    <span className="block text-[10px] text-[#8E95A5]">Đường dẫn file</span>
                    <span className="break-all text-[10px] text-[#D2D6DF]">
                      data/jobs/{selected.job_id}/{selected.relative_path}
                    </span>
                  </div>
                  {(selected.strategy || selected.visual_preset) && (
                    <div className="col-span-2 flex flex-wrap gap-1.5 pt-0.5">
                      {selected.strategy && (
                        <span className="rounded bg-[#222630] px-1.5 py-0.5 text-[10px] text-[#FFB4A3]">
                          {selected.strategy}
                        </span>
                      )}
                      {selected.visual_preset && (
                        <span className="rounded bg-[#222630] px-1.5 py-0.5 text-[10px] text-sky-300">
                          {selected.visual_preset}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              </div>

              {(selected.tiktok_caption || selected.tiktok_hashtags.length > 0) && (
                <div className="space-y-2 rounded-lg border border-white/[0.08] bg-[#14161B] p-3 text-xs">
                  <div className="flex items-center gap-1.5 font-semibold text-[#F4F5F7]">
                    <Sparkles className="h-3.5 w-3.5 text-[#FF5A36]" />
                    <span>Caption &amp; Hashtags TikTok</span>
                  </div>
                  {selected.tiktok_caption && (
                    <div className="space-y-1.5">
                      <p className="rounded bg-[#0E0F12] p-2 text-[11px] leading-relaxed text-[#D2D6DF]">
                        {selected.tiktok_caption}
                      </p>
                      <button
                        type="button"
                        onClick={() => void copyText(selected.tiktok_caption, "caption")}
                        className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px]"
                      >
                        {copiedKey === "caption" ? (
                          <>
                            <Check className="h-3 w-3 text-emerald-400" />
                            <span className="text-emerald-300">Đã copy Caption</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            Copy Caption
                          </>
                        )}
                      </button>
                    </div>
                  )}
                  {selected.tiktok_hashtags.length > 0 && (
                    <div className="space-y-1.5">
                      <p className="break-words font-mono text-[11px] text-sky-300">
                        {selected.tiktok_hashtags.join(" ")}
                      </p>
                      <button
                        type="button"
                        onClick={() =>
                          void copyText(selected.tiktok_hashtags.join(" "), "hashtags")
                        }
                        className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px]"
                      >
                        {copiedKey === "hashtags" ? (
                          <>
                            <Check className="h-3 w-3 text-emerald-400" />
                            <span className="text-emerald-300">Đã copy Hashtags</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            Copy Hashtags
                          </>
                        )}
                      </button>
                    </div>
                  )}
                </div>
              )}

              <div className="space-y-2 border-t border-white/[0.08] pt-3">
                <button
                  type="button"
                  onClick={() => openPublishModal(selected)}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2.5 text-xs font-semibold text-white shadow-lg transition hover:brightness-110"
                >
                  <Send className="h-4 w-4" />
                  {selected.published_to_tiktok
                    ? "Đăng lại lên TikTok"
                    : "Đăng lên TikTok ngay"}
                </button>
                {selected.published_to_tiktok && selected.last_published_at && (
                  <p className="text-center font-mono text-[10px] text-emerald-300">
                    ✓ Đã đăng TikTok lúc{" "}
                    {new Date(selected.last_published_at).toLocaleString("vi-VN")}
                  </p>
                )}

                <div className="grid grid-cols-2 gap-2">
                  <a
                    href={selected.download_url}
                    download={selected.filename}
                    className="studio-btn-primary inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Tải MP4
                  </a>
                  {selected.download_zip_url ? (
                    <a
                      href={selected.download_zip_url}
                      className="studio-btn-ghost inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs text-emerald-300"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Tải ZIP Job
                    </a>
                  ) : (
                    <button
                      type="button"
                      onClick={() =>
                        onOpenJobStage(selected.job_id, selected.kind === "dubbed" ? 2 : 3)
                      }
                      className="studio-btn-ghost px-3 py-2 text-xs"
                    >
                      Mở Job
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      onOpenJobStage(
                        selected.job_id,
                        selected.kind === "dubbed" ? 2 : selected.kind === "master" ? 3 : 5
                      )
                    }
                    className="studio-btn-ghost px-3 py-2 text-xs"
                  >
                    Mở ở {selected.kind === "dubbed" ? "Stage 2" : selected.kind === "master" ? "Stage 3" : "Stage 5"}
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenFolder(selected.job_id)}
                    className="studio-btn-ghost inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs"
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                    Thư mục Job
                  </button>
                </div>
              </div>
            </aside>
          )}
        </div>
      )}

      {/* Dedicated Lightbox Video Player Modal ("Xem ngay") */}
      {previewItem && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-sm"
          onClick={() => setPreviewItem(null)}
        >
          <div
            className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/[0.12] bg-[#14161B] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] bg-[#101216] px-5 py-3">
              <div className="flex min-w-0 items-center gap-2">
                <span
                  className={`shrink-0 rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-medium ${KIND_META[previewItem.kind].cls}`}
                >
                  {previewItem.label}
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#222630] px-2 py-0.5 text-[10px] text-[#FFB4A3]">
                  <Tag className="h-2.5 w-2.5" />
                  {getItemTopic(previewItem)}
                </span>
                <h3 className="truncate text-sm font-semibold text-[#F4F5F7]">
                  {previewItem.title}
                </h3>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                {previewIndex >= 0 && (
                  <span className="font-mono text-[11px] text-[#8E95A5]">
                    {previewIndex + 1} / {flatNavigationItems.length}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => setPreviewItem(null)}
                  className="rounded-lg p-1.5 text-[#8E95A5] transition hover:bg-white/[0.08] hover:text-white"
                  title="Đóng (Esc)"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            {/* Body */}
            <div className="grid flex-1 gap-5 overflow-y-auto p-5 md:grid-cols-[minmax(0,340px)_minmax(0,1fr)]">
              <div className="relative flex flex-col items-center justify-center gap-2">
                <div className="relative aspect-[9/16] max-h-[68vh] w-full max-w-[340px] overflow-hidden rounded-xl border border-white/10 bg-black">
                  <video
                    ref={modalVideoRef}
                    key={`${previewItem.video_url}_${playerRetryKey}`}
                    src={previewItem.video_url}
                    autoPlay
                    controls
                    playsInline
                    preload="auto"
                    poster={previewItem.thumbnail_url || undefined}
                    onError={() =>
                      setModalPlayerError(
                        "Không phát được video trực tiếp. Hãy kiểm tra file MP4 hoặc bấm 'Thử tải lại' / 'Tải MP4'."
                      )
                    }
                    className="h-full w-full object-contain"
                  />
                </div>

                {modalPlayerError && (
                  <div className="flex w-full items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-200">
                    <span className="flex items-center gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-300" />
                      {modalPlayerError}
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setModalPlayerError(null);
                        setPlayerRetryKey((k) => k + 1);
                      }}
                      className="studio-btn-ghost shrink-0 px-2 py-1 text-[10px]"
                    >
                      Thử tải lại
                    </button>
                  </div>
                )}

                <div className="flex w-full items-center justify-between gap-2">
                  <button
                    type="button"
                    disabled={previewIndex <= 0}
                    onClick={() => {
                      const prev = flatNavigationItems[previewIndex - 1];
                      if (prev) {
                        selectVariantInGroup(prev, true);
                      }
                    }}
                    className="studio-btn-ghost inline-flex items-center gap-1 px-3 py-1.5 text-xs disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Video trước
                  </button>
                  <button
                    type="button"
                    disabled={previewIndex < 0 || previewIndex >= flatNavigationItems.length - 1}
                    onClick={() => {
                      const next = flatNavigationItems[previewIndex + 1];
                      if (next) {
                        selectVariantInGroup(next, true);
                      }
                    }}
                    className="studio-btn-ghost inline-flex items-center gap-1 px-3 py-1.5 text-xs disabled:opacity-40"
                  >
                    Video tiếp
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <div className="flex flex-col justify-between gap-4 text-xs">
                <div className="space-y-3">
                  {(siblingsByOutputId.get(previewItem.output_id)?.length ?? 0) > 1 && (
                    <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-white/[0.08] bg-[#1A1D24] p-2.5">
                      <span className="pr-1 text-[11px] font-medium text-[#8E95A5]">
                        Đổi biến thể cùng video gốc:
                      </span>
                      {(siblingsByOutputId.get(previewItem.output_id) ?? []).map((sib, idx) => {
                        const active = sib.output_id === previewItem.output_id;
                        return (
                          <button
                            key={sib.output_id}
                            type="button"
                            onClick={() => selectVariantInGroup(sib, true)}
                            title={sib.title}
                            className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 font-mono text-[11px] font-medium transition ${
                              active
                                ? "border-[#FF5A36] bg-[#FF5A36]/20 text-white"
                                : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:border-white/25 hover:text-[#F4F5F7]"
                            }`}
                          >
                            <span>{getShortVariantLabel(sib, idx)}</span>
                            {sib.published_to_tiktok && (
                              <CheckCircle2 className="h-3 w-3 text-emerald-400" />
                            )}
                          </button>
                        );
                      })}
                    </div>
                  )}

                  <div className="rounded-xl border border-white/[0.08] bg-[#1A1D24] p-3.5 font-mono text-[11px] space-y-1.5">
                    <div className="text-[#8E95A5]">
                      Chủ đề: <span className="font-sans font-semibold text-[#FFB4A3]">{getItemTopic(previewItem)}</span>
                    </div>
                    <div className="text-[#8E95A5]">
                      Video gốc: <span className="font-sans text-[#F4F5F7]">{previewItem.job_title}</span>
                    </div>
                    <div className="text-[#8E95A5]">
                      Kích thước:{" "}
                      <span className="text-[#F4F5F7]">
                        {previewItem.width && previewItem.height
                          ? `${previewItem.width}×${previewItem.height}`
                          : "9:16"}{" "}
                        · {formatDuration(previewItem.duration)} · {formatFileSize(previewItem.size_bytes)}
                      </span>
                    </div>
                    <div className="break-all text-[10px] text-[#8E95A5]">
                      data/jobs/{previewItem.job_id}/{previewItem.relative_path}
                    </div>
                  </div>

                  {(previewItem.tiktok_caption || previewItem.tiktok_hashtags.length > 0) && (
                    <div className="space-y-2 rounded-xl border border-white/[0.08] bg-[#1A1D24] p-3.5">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-[#F4F5F7]">Caption &amp; Hashtags</span>
                        <button
                          type="button"
                          onClick={() =>
                            void copyText(
                              previewItem.tiktok_caption || previewItem.tiktok_hashtags.join(" "),
                              "caption"
                            )
                          }
                          className="studio-btn-ghost inline-flex items-center gap-1 px-2.5 py-1 text-[11px]"
                        >
                          {copiedKey === "caption" ? (
                            <>
                              <Check className="h-3 w-3 text-emerald-400" />
                              Đã copy
                            </>
                          ) : (
                            <>
                              <Copy className="h-3 w-3" />
                              Copy
                            </>
                          )}
                        </button>
                      </div>
                      {previewItem.tiktok_caption && (
                        <p className="whitespace-pre-wrap rounded-lg bg-[#0E0F12] p-2.5 text-[11px] leading-relaxed text-[#D2D6DF]">
                          {previewItem.tiktok_caption}
                        </p>
                      )}
                      {previewItem.tiktok_hashtags.length > 0 && (
                        <p className="break-words font-mono text-[11px] text-sky-300">
                          {previewItem.tiktok_hashtags.join(" ")}
                        </p>
                      )}
                    </div>
                  )}
                </div>

                <div className="space-y-2 border-t border-white/[0.08] pt-3">
                  <button
                    type="button"
                    onClick={() => openPublishModal(previewItem)}
                    className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2.5 text-xs font-semibold text-white shadow-lg transition hover:brightness-110"
                  >
                    <Send className="h-4 w-4" />
                    {previewItem.published_to_tiktok
                      ? "Đăng lại lên TikTok"
                      : "Đăng lên TikTok ngay"}
                  </button>
                  <div className="grid grid-cols-2 gap-2">
                    <a
                      href={previewItem.download_url}
                      download={previewItem.filename}
                      className="studio-btn-primary inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Tải MP4
                    </a>
                    <button
                      type="button"
                      onClick={() => onOpenFolder(previewItem.job_id)}
                      className="studio-btn-ghost inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs"
                    >
                      <FolderOpen className="h-3.5 w-3.5" />
                      Mở thư mục
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      <TikTokPublishModal
        item={publishTarget}
        onClose={() => setPublishTarget(null)}
        onPublished={() => {
          onRefresh();
          void refreshTikTokStatus();
        }}
      />
    </div>
  );
}
