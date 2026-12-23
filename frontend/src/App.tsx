import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCheck,
  CheckCircle2,
  Clapperboard,
  Compass,
  CopyPlus,
  Eraser,
  Film,
  FolderOpen,
  Languages,
  Layers,
  LayoutGrid,
  List,
  Loader2,
  Plus,
  Scissors,
  Search,
  Send,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import {
  analyzeProductImage,
  bulkReviewCollection,
  cancelBatchPipeline,
  deleteJob,
  deleteSearchCollection,
  getBatchStatus,
  getHealth,
  getSearchCollection,
  listJobs,
  listOutputVideos,
  listSearchCollections,
  openOutputFolder,
  searchVideos,
  selectVideo,
  startBatchPipeline,
  updateCollectionItem,
  updateSearchCollection,
  uploadLocalVideo,
} from "./api/client";
import { ActiveJobPanel } from "./components/ActiveJobPanel";
import { BatchPipelineModal } from "./components/BatchPipelineModal";
import { OutputLibraryPanel } from "./components/OutputLibraryPanel";
import { SavedCollectionsBar } from "./components/SavedCollectionsBar";
import { SearchBar } from "./components/SearchBar";
import { SettingsModal } from "./components/SettingsModal";
import { Stage2DubbingPanel } from "./components/Stage2DubbingPanel";
import { Stage3MaskingPanel } from "./components/Stage3MaskingPanel";
import { Stage4OpenCutPanel } from "./components/Stage4OpenCutPanel";
import { Stage5VariantsPanel } from "./components/Stage5VariantsPanel";
import { VideoCard } from "./components/VideoCard";
import { VideoListTable } from "./components/VideoListTable";
import { VideoPreviewModal } from "./components/VideoPreviewModal";
import type {
  BatchRunRecord,
  BatchStartPayload,
  FbAdType,
  FbSortBy,
  HealthStatus,
  JobPlatform,
  JobRecord,
  OutputLibraryResponse,
  Platform,
  ReviewStatus,
  SearchCollectionItem,
  SearchCollectionRecord,
  SearchCollectionSummary,
  SearchResponse,
  UnifiedVideoItem,
} from "./types/api";

const PIPELINE_STAGES = [
  { id: 1, short: "1. Tìm nguồn 9:16", title: "Stage 1 · Tìm kiếm & Tuyển chọn Nguồn 9:16", icon: Compass },
  { id: 2, short: "2. Dịch & Lồng tiếng", title: "Stage 2 · Dịch thuật, Đa người nói & Tách âm", icon: Languages },
  { id: 3, short: "3. Che chữ / Logo", title: "Stage 3 · Phát hiện & Che Phụ đề / Logo", icon: Eraser },
  { id: 4, short: "4. Hậu kỳ OpenCut", title: "Stage 4 · Hoàn thiện hoặc Hậu kỳ OpenCut", icon: Scissors },
  { id: 5, short: "5. Nhân bản & Xuất", title: "Stage 5 · Nhân bản Biến thể & Xuất hàng loạt", icon: CopyPlus },
] as const;

const PLATFORM_SHORT_LABEL: Record<Platform, string> = {
  youtube: "YT Shorts",
  douyin: "Douyin",
  bilibili: "Bilibili",
  facebook_ads: "FB Ads",
  instagram: "IG Reels",
  pinterest: "Pinterest",
  pexels: "Pexels",
  pixabay: "Pixabay",
  coverr: "Coverr",
  mixkit: "Mixkit",
  peertube: "PeerTube",
  tiktok: "TikTok",
  xiaohongshu: "小红书",
  facebook_reels: "FB Reels",
  vimeo: "Vimeo",
  x_twitter: "X/Twitter",
};

const JOB_PLATFORM_LABEL: Record<JobPlatform, string> = {
  ...PLATFORM_SHORT_LABEL,
  local: "Tải từ máy",
};

function inferNextStage(job: JobRecord): number {
  const s = (job.current_stage || "").toLowerCase();
  if (s.includes("stage5") || s.includes("variant")) return 5;
  if (s.includes("stage4") || s.includes("opencut")) return 4;
  if (s.includes("stage3") || s.includes("mask") || job.artifacts?.master_video) return 3;
  if (s.includes("stage2") || s.includes("dub")) return 2;
  return 2;
}

export function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [activeStage, setActiveStage] = useState<number>(1);
  const [activeView, setActiveView] = useState<"pipeline" | "outputs">("pipeline");
  const [settingsOpen, setSettingsOpen] = useState(false);

  const [query, setQuery] = useState("");
  const [platforms, setPlatforms] = useState<Platform[]>([
    "youtube",
    "coverr",
    "mixkit",
    "peertube",
    "bilibili",
  ]);
  const [limitPerPlatform, setLimitPerPlatform] = useState(10);
  const [country, setCountry] = useState("VN");
  const [autoTranslateCn, setAutoTranslateCn] = useState(true);
  const [allowBilibiliLandscape, setAllowBilibiliLandscape] = useState(true);
  const [allowFbAdsLandscape, setAllowFbAdsLandscape] = useState(true);
  const [allowOpenLandscape, setAllowOpenLandscape] = useState(true);
  const [fbAdType, setFbAdType] = useState<FbAdType>("all");
  const [fbSortBy, setFbSortBy] = useState<FbSortBy>("relevance");
  const [affiliateMode, setAffiliateMode] = useState(true);
  const [productName, setProductName] = useState("");
  const [productPrice, setProductPrice] = useState("");
  const [productUsp, setProductUsp] = useState("");

  const [isSearching, setIsSearching] = useState(false);
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [activePlatformTab, setActivePlatformTab] = useState<"all" | Platform>("all");

  const [collections, setCollections] = useState<SearchCollectionSummary[]>([]);
  const [activeCollection, setActiveCollection] = useState<SearchCollectionRecord | null>(null);
  const [viewMode, setViewMode] = useState<"list" | "grid">("list");
  const [reviewFilter, setReviewFilter] = useState<"all" | ReviewStatus | "downloaded">("all");
  const [localFilter, setLocalFilter] = useState("");
  const [sortBy, setSortBy] = useState<"default" | "views_desc" | "duration_asc" | "duration_desc">("default");

  const [previewItem, setPreviewItem] = useState<UnifiedVideoItem | null>(null);
  const [selectingId, setSelectingId] = useState<string | null>(null);
  const [selectError, setSelectError] = useState<string | null>(null);
  const [isUploadingVideo, setIsUploadingVideo] = useState(false);

  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [recentJobs, setRecentJobs] = useState<JobRecord[]>([]);
  const [outputLibrary, setOutputLibrary] = useState<OutputLibraryResponse | null>(null);
  const [outputsLoading, setOutputsLoading] = useState(false);

  const [bulkBusy, setBulkBusy] = useState(false);
  const [batchModalOpen, setBatchModalOpen] = useState(false);
  const [activeBatch, setActiveBatch] = useState<BatchRunRecord | null>(null);
  const [highlightOutputJobIds, setHighlightOutputJobIds] = useState<string[]>([]);
  const [batchBannerDismissedId, setBatchBannerDismissedId] = useState<string | null>(null);

  const refreshHealth = async () => {
    try {
      const h = await getHealth();
      setHealth(h);
    } catch {
      // ignore initial health failure
    }
  };

  const refreshOutputs = async () => {
    setOutputsLoading(true);
    try {
      const data = await listOutputVideos();
      setOutputLibrary(data);
    } catch {
      // ignore transient errors
    } finally {
      setOutputsLoading(false);
    }
  };

  const refreshJobs = async () => {
    try {
      const jobs = await listJobs();
      setRecentJobs(jobs);
      setActiveJob((prev) => {
        if (!prev) return null;
        return jobs.find((j) => j.job_id === prev.job_id) || prev;
      });
    } catch {
      // ignore initial errors
    }
    void refreshOutputs();
  };

  const refreshCollections = async (autoSelectLatest = false) => {
    try {
      const cols = await listSearchCollections();
      setCollections(cols);
      if (autoSelectLatest && cols.length > 0) {
        const latest = await getSearchCollection(cols[0].collection_id);
        setActiveCollection(latest);
      }
    } catch {
      // ignore initial errors
    }
  };

  useEffect(() => {
    void refreshHealth();
    void refreshJobs();
    void refreshCollections(true);
  }, []);

  useEffect(() => {
    if (!activeBatch || activeBatch.status !== "running") return;
    let disposed = false;
    const timer = window.setInterval(async () => {
      try {
        const updated = await getBatchStatus(activeBatch.batch_id);
        if (disposed) return;
        setActiveBatch(updated);
        void refreshJobs();
        if (updated.collection_id) {
          void getSearchCollection(updated.collection_id)
            .then((col) => {
              if (!disposed) {
                setActiveCollection((prev) =>
                  prev?.collection_id === col.collection_id ? col : prev
                );
              }
            })
            .catch(() => {});
          void refreshCollections(false);
        }
      } catch {
        // ignore transient poll error
      }
    }, 1200);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [activeBatch?.batch_id, activeBatch?.status]);

  const handleSelectCollection = async (collectionId: string) => {
    try {
      const rec = await getSearchCollection(collectionId);
      setActiveCollection(rec);
      setSearchResult(null);
      setActivePlatformTab("all");
      setReviewFilter("all");
      setLocalFilter("");
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Không tải được danh sách đã lưu.");
    }
  };

  const handleSearch = async (
    overrideQuery?: string,
    appendToActive = false,
    autoBatchMaxStage?: number
  ) => {
    const q = (overrideQuery ?? query).trim();
    const canEmptyFb = platforms.includes("facebook_ads") && fbAdType === "political_and_issue_ads";
    if (!q && !canEmptyFb) return;

    setIsSearching(true);
    setSearchError(null);
    setActivePlatformTab("all");
    setReviewFilter("all");
    try {
      const res = await searchVideos({
        query: q,
        platforms,
        limit_per_platform: limitPerPlatform,
        country,
        auto_translate_cn: autoTranslateCn,
        allow_bilibili_landscape: allowBilibiliLandscape,
        allow_fb_ads_landscape: allowFbAdsLandscape,
        allow_open_landscape: allowOpenLandscape,
        fb_ad_type: fbAdType,
        fb_sort_by: fbSortBy,
        save_collection: true,
        collection_id: appendToActive && activeCollection ? activeCollection.collection_id : null,
        collection_topic: q || "Top Facebook Ads",
        affiliate_mode: affiliateMode,
      });
      setSearchResult(res);
      if (res.collection) {
        setActiveCollection(res.collection);
      }
      await refreshCollections(false);

      if (autoBatchMaxStage !== undefined) {
        if (res.items.length === 0) {
          setSearchError("Không tìm thấy video nào cho từ khóa này để tải về xử lý.");
        } else {
          const cappedItems = res.items.slice(0, Math.min(limitPerPlatform, res.items.length));
          await handleStartBatch({
            collection_id: res.collection_id ?? res.collection?.collection_id ?? null,
            items: cappedItems,
            approve_in_collection: true,
            max_stage: autoBatchMaxStage,
            target_language: "vi",
            audio_mode: "keep_bgm",
            bgm_volume: 0.3,
            bgm_ducking: true,
            auto_detect_masks: true,
            mask_method: "inpaint",
            smart_crop_edge_watermarks: true,
            variant_count: 1,
            enable_visual_variations: true,
            affiliate_mode: affiliateMode,
            product_name: productName,
            product_price: productPrice,
            product_usp: productUsp,
            burn_subtitles: affiliateMode,
            subtitle_style: "tiktok_pop",
            enable_affiliate_overlay: affiliateMode,
          });
          setBatchModalOpen(true);
        }
      }
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Tìm kiếm thất bại.");
    } finally {
      setIsSearching(false);
    }
  };

  const handleSetReviewStatus = async (item: UnifiedVideoItem, status: ReviewStatus) => {
    if (!activeCollection) return;
    try {
      const updatedEntry = await updateCollectionItem(
        activeCollection.collection_id,
        item.platform,
        item.id,
        { review_status: status }
      );
      setActiveCollection((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((e) =>
                e.item.platform === item.platform && e.item.id === item.id ? updatedEntry : e
              ),
            }
          : prev
      );
      await refreshCollections(false);
    } catch (err) {
      setSelectError(err instanceof Error ? err.message : "Không cập nhật được trạng thái duyệt.");
    }
  };

  const handleUpdateNote = async (item: UnifiedVideoItem, note: string) => {
    if (!activeCollection) return;
    try {
      const updatedEntry = await updateCollectionItem(
        activeCollection.collection_id,
        item.platform,
        item.id,
        { note }
      );
      setActiveCollection((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((e) =>
                e.item.platform === item.platform && e.item.id === item.id ? updatedEntry : e
              ),
            }
          : prev
      );
    } catch {
      // ignore transient note save error
    }
  };

  const handleRemoveRejected = async (collectionId: string) => {
    try {
      const updated = await updateSearchCollection(collectionId, { remove_rejected: true });
      setActiveCollection(updated);
      await refreshCollections(false);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Không dọn được các mục bỏ qua.");
    }
  };

  const handleDeleteCollection = async (collectionId: string) => {
    try {
      await deleteSearchCollection(collectionId);
      const cols = await listSearchCollections();
      setCollections(cols);
      if (activeCollection?.collection_id === collectionId) {
        if (cols.length > 0) {
          const nextRec = await getSearchCollection(cols[0].collection_id);
          setActiveCollection(nextRec);
        } else {
          setActiveCollection(null);
          setSearchResult(null);
        }
      }
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Không xóa được danh sách.");
    }
  };

  const handleSelectVideo = async (item: UnifiedVideoItem) => {
    const key = `${item.platform}:${item.id}`;
    setSelectingId(key);
    setSelectError(null);
    try {
      const res = await selectVideo(
        item,
        Boolean(item.will_auto_crop_9_16),
        activeCollection?.collection_id ?? null
      );
      setActiveJob(res.job);
      setPreviewItem(null);
      await refreshJobs();
      if (activeCollection) {
        const refreshed = await getSearchCollection(activeCollection.collection_id);
        setActiveCollection(refreshed);
        await refreshCollections(false);
      }
    } catch (err) {
      setSelectError(err instanceof Error ? err.message : "Không thể tải video về Job.");
    } finally {
      setSelectingId(null);
    }
  };

  const handleUploadVideo = async (file: File, autoCropTo916: boolean) => {
    setIsUploadingVideo(true);
    setSelectError(null);
    try {
      const res = await uploadLocalVideo(file, autoCropTo916);
      setActiveJob(res.job);
      await refreshJobs();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Không thể tải lên video từ máy.";
      setSelectError(msg);
      throw err;
    } finally {
      setIsUploadingVideo(false);
    }
  };

  const handleDeleteJob = async (jobId: string) => {
    await deleteJob(jobId);
    if (activeJob?.job_id === jobId) {
      setActiveJob(null);
      setActiveStage(1);
    }
    await refreshJobs();
  };

  const handleOpenFolder = async (jobId?: string) => {
    try {
      await openOutputFolder(jobId ?? activeJob?.job_id);
    } catch {
      // ignore if invoked on headless test environment
    }
  };

  const handleBulkApproveFiltered = async () => {
    if (!activeCollection || filteredEntries.length === 0) return;
    setBulkBusy(true);
    setSelectError(null);
    try {
      const updated = await bulkReviewCollection(
        activeCollection.collection_id,
        "approved",
        filteredEntries.map((e) => ({ platform: e.item.platform, id: e.item.id }))
      );
      setActiveCollection(updated);
      await refreshCollections(false);
    } catch (err) {
      setSelectError(err instanceof Error ? err.message : "Không thể duyệt tất cả video.");
    } finally {
      setBulkBusy(false);
    }
  };

  const handleStartBatch = async (payload: BatchStartPayload) => {
    const started = await startBatchPipeline(payload);
    setActiveBatch(started);
    if (started.collection_id) {
      const refreshed = await getSearchCollection(started.collection_id);
      setActiveCollection(refreshed);
      await refreshCollections(false);
    }
  };

  const handleCancelBatch = async (batchId: string) => {
    const updated = await cancelBatchPipeline(batchId);
    setActiveBatch(updated);
  };

  const handleOpenOutputs = (jobIds?: string[]) => {
    setHighlightOutputJobIds(jobIds && jobIds.length > 0 ? jobIds : []);
    setActiveView("outputs");
    void refreshOutputs();
  };

  const handleOpenBatchJob = async (jobId: string, stage: number) => {
    try {
      const jobs = await listJobs();
      setRecentJobs(jobs);
      const found = jobs.find((j) => j.job_id === jobId);
      if (found) {
        setActiveJob(found);
        setActiveView("pipeline");
        setActiveStage(stage);
      }
    } catch {
      // ignore
    }
  };

  const stageMeta = PIPELINE_STAGES.find((s) => s.id === activeStage) ?? PIPELINE_STAGES[0];

  const baseEntries: SearchCollectionItem[] = useMemo(() => {
    if (activeCollection) {
      return activeCollection.items;
    }
    if (searchResult) {
      return searchResult.items.map((item) => ({
        item,
        review_status: "pending" as const,
        note: "",
        added_at: "",
        job_id: null,
      }));
    }
    return [];
  }, [activeCollection, searchResult]);

  const activePlatformStatus = activeCollection?.platform_status ?? searchResult?.platform_status ?? {};
  const activeCnQuery = activeCollection?.cn_query_used ?? searchResult?.cn_query_used ?? null;
  const warningEntries = Object.entries(activePlatformStatus).filter(([, st]) => Boolean(st?.warning));

  const reviewCounts = useMemo(() => {
    let pending = 0;
    let approved = 0;
    let rejected = 0;
    let downloaded = 0;
    for (const e of baseEntries) {
      if (e.review_status === "approved") approved += 1;
      else if (e.review_status === "rejected") rejected += 1;
      else pending += 1;
      if (e.job_id) downloaded += 1;
    }
    return { total: baseEntries.length, pending, approved, rejected, downloaded };
  }, [baseEntries]);

  const filteredEntries = useMemo(() => {
    const qLower = localFilter.trim().toLowerCase();
    const list = baseEntries.filter((entry) => {
      if (activePlatformTab !== "all" && entry.item.platform !== activePlatformTab) {
        return false;
      }
      if (reviewFilter === "downloaded") {
        if (!entry.job_id) return false;
      } else if (reviewFilter !== "all" && entry.review_status !== reviewFilter) {
        return false;
      }
      if (qLower) {
        const hay = `${entry.item.title} ${entry.item.channel} ${entry.note}`.toLowerCase();
        if (!hay.includes(qLower)) return false;
      }
      return true;
    });

    if (sortBy === "views_desc") {
      return [...list].sort((a, b) => (b.item.views ?? -1) - (a.item.views ?? -1));
    }
    if (sortBy === "duration_asc") {
      return [...list].sort((a, b) => a.item.duration - b.item.duration);
    }
    if (sortBy === "duration_desc") {
      return [...list].sort((a, b) => b.item.duration - a.item.duration);
    }
    return list;
  }, [baseEntries, activePlatformTab, reviewFilter, localFilter, sortBy]);

  const activeJobSourceKey = activeJob?.source_item
    ? `${activeJob.source_item.platform}:${activeJob.source_item.id}`
    : null;

  const previewIndex = previewItem
    ? filteredEntries.findIndex(
        (e) => e.item.platform === previewItem.platform && e.item.id === previewItem.id
      )
    : -1;
  const previewEntry = previewIndex >= 0 ? filteredEntries[previewIndex] : null;

  const hasWorkspaceResults = Boolean(activeCollection || searchResult);

  return (
    <div className="min-h-screen bg-[#0E0F12] text-[#F4F5F7]">
      {/* Fixed Left Sidebar (256px Studio Workstation Nav) */}
      <aside className="fixed left-0 top-0 z-40 hidden h-screen w-64 flex-col justify-between border-r border-white/[0.08] bg-[#14161B] p-4 md:flex">
        <div className="flex min-h-0 flex-1 flex-col gap-5">
          {/* Brand Header */}
          <div className="flex items-center gap-3 px-1 pt-0.5">
            <div className="relative flex h-10 w-8 shrink-0 items-center justify-center rounded-lg bg-[#FF5A36] text-white shadow-sm">
              <div className="h-5 w-3.5 rounded-[3px] border-2 border-white/95" />
            </div>
            <div className="min-w-0">
              <div className="truncate text-[15px] font-bold tracking-tight text-[#F4F5F7]">
                ShortVideo 9:16
              </div>
              <span className="mt-0.5 inline-flex items-center rounded bg-[#222630] px-1.5 py-0.5 font-mono text-[10px] font-medium tracking-wider text-[#8E95A5]">
                DESKTOP STUDIO
              </span>
            </div>
          </div>

          {/* Vertical 5-Stage Pipeline */}
          <div className="flex flex-col gap-1">
            <div className="flex items-center justify-between px-2 pb-1">
              <span className="font-mono text-[10px] uppercase tracking-wider text-[#8E95A5]">
                Pipeline 5 giai đoạn
              </span>
              <span className="font-mono text-[11px] font-medium text-[#FF5A36]">
                {activeStage}/5
              </span>
            </div>

            <nav className="flex flex-col gap-1">
              {PIPELINE_STAGES.map((st) => {
                const Icon = st.icon;
                const isCurrent = activeView === "pipeline" && activeStage === st.id;
                const disabled = st.id >= 2 && !activeJob;
                return (
                  <button
                    key={st.id}
                    type="button"
                    disabled={disabled}
                    onClick={() => {
                      setActiveView("pipeline");
                      setActiveStage(st.id);
                    }}
                    className={`flex w-full items-center justify-between rounded-r-lg py-2 pl-3 pr-2.5 text-left text-[13px] transition-all ${
                      isCurrent
                        ? "border-l-2 border-[#FF5A36] bg-[#1A1D24] font-semibold text-[#F4F5F7]"
                        : disabled
                        ? "cursor-not-allowed border-l-2 border-transparent text-[#8E95A5]/45"
                        : "border-l-2 border-transparent text-[#8E95A5] hover:bg-[#222630] hover:text-[#F4F5F7]"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <Icon
                        className={`h-4 w-4 shrink-0 ${
                          isCurrent ? "text-[#FF5A36]" : disabled ? "opacity-40" : "text-[#8E95A5]"
                        }`}
                      />
                      <span className="truncate">{st.short}</span>
                    </span>
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                        isCurrent
                          ? "bg-[#FF5A36]"
                          : activeJob && st.id === 1
                          ? "bg-[#10B981]"
                          : "bg-white/15"
                      }`}
                    />
                  </button>
                );
              })}
            </nav>

            <button
              type="button"
              onClick={() => handleOpenOutputs()}
              className={`mt-2 flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-[13px] transition-all ${
                activeView === "outputs"
                  ? "border-[#FF5A36]/70 bg-[#FF5A36]/15 font-semibold text-[#F4F5F7]"
                  : "border-white/[0.08] bg-[#1A1D24]/80 text-[#D2D6DF] hover:border-[#FF5A36]/40 hover:bg-[#222630]"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2.5">
                <Film
                  className={`h-4 w-4 shrink-0 ${
                    activeView === "outputs" ? "text-[#FF5A36]" : "text-emerald-400"
                  }`}
                />
                <span className="truncate">Thành quả &amp; Đăng TikTok</span>
              </span>
              <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
                {outputLibrary?.total ?? 0}
              </span>
            </button>
          </div>

          {/* Recent Jobs Scrollable List */}
          <div className="flex min-h-0 flex-1 flex-col gap-2 border-t border-white/[0.08] pt-3">
            <div className="flex items-center justify-between px-1">
              <span className="font-mono text-[10px] uppercase tracking-wider text-[#8E95A5]">
                Job gần đây
              </span>
              <span className="font-mono text-[11px] text-[#8E95A5]">{recentJobs.length}</span>
            </div>

            <div className="flex-1 space-y-1.5 overflow-y-auto pr-1">
              {recentJobs.length === 0 ? (
                <div className="rounded-lg border border-dashed border-white/[0.08] bg-[#0E0F12]/50 p-3 text-center text-[11px] text-[#8E95A5]">
                  Chưa có job nào. Hãy tìm và chọn video 9:16 ở Stage 1.
                </div>
              ) : (
                recentJobs.map((j) => {
                  const isActive = activeJob?.job_id === j.job_id;
                  const meta = j.probe_meta;
                  const plat = j.source_item?.platform;
                  return (
                    <div
                      key={j.job_id}
                      className={`group flex items-center justify-between gap-1.5 rounded-lg border p-2 transition ${
                        isActive
                          ? "border-[#FF5A36]/60 bg-[#1A1D24]"
                          : "border-white/[0.07] bg-[#1A1D24]/60 hover:border-white/15 hover:bg-[#1A1D24]"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setActiveJob(j);
                          setActiveView("pipeline");
                          if (activeStage === 1) {
                            setActiveStage(inferNextStage(j));
                          }
                        }}
                        className="min-w-0 flex-1 text-left"
                      >
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                              isActive ? "bg-[#FF5A36]" : "bg-[#10B981]"
                            }`}
                          />
                          <span className="truncate text-xs font-medium text-[#F4F5F7]">
                            {j.source_item?.title || j.job_id}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center gap-1.5 pl-3">
                          {plat && (
                            <span className="rounded bg-[#222630] px-1.5 py-0.5 font-mono text-[10px] text-[#8E95A5]">
                              {JOB_PLATFORM_LABEL[plat]}
                            </span>
                          )}
                          <span className="truncate font-mono text-[10px] text-[#8E95A5]">
                            {meta ? `${Math.round(meta.duration)}s · ${meta.width}x${meta.height}` : j.job_id}
                          </span>
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => void handleDeleteJob(j.job_id)}
                        className="rounded p-1 text-[#8E95A5] opacity-0 transition hover:bg-white/[0.06] hover:text-rose-400 group-hover:opacity-100"
                        title="Xóa job"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>

        {/* Bottom Utility Dock */}
        <div className="flex flex-col gap-2 border-t border-white/[0.08] pt-3">
          <div className="flex items-center justify-between rounded-lg border border-white/[0.08] bg-[#1A1D24] px-2.5 py-1.5">
            <span className="flex items-center gap-1.5 font-mono text-[11px] font-medium text-[#10B981]">
              <CheckCircle2 className="h-3.5 w-3.5" />
              {health?.ffmpeg_ok && health?.ffprobe_ok ? "FFmpeg Ready" : "Check FFmpeg"}
            </span>
            <span className="font-mono text-[10px] text-[#8E95A5]">9:16</span>
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              onClick={() => void handleOpenFolder()}
              className="studio-btn-ghost flex items-center justify-center gap-1.5 px-2 py-1.5 text-xs"
            >
              <FolderOpen className="h-3.5 w-3.5 text-[#8E95A5]" />
              <span>Mở thư mục</span>
            </button>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="studio-btn-ghost flex items-center justify-center gap-1.5 px-2 py-1.5 text-xs"
            >
              <Settings className="h-3.5 w-3.5 text-[#8E95A5]" />
              <span>Cài đặt API</span>
            </button>
          </div>
        </div>
      </aside>

      {/* Main Workspace Shell */}
      <div className="flex min-h-screen flex-col md:ml-64">
        {/* Compact Sticky Studio Topbar */}
        <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#121316]/95 px-5 py-3 backdrop-blur">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-[#FF5A36] text-white md:hidden">
              <Clapperboard className="h-4 w-4" />
            </div>
            <h1 className="text-[16px] font-semibold tracking-tight text-[#F4F5F7]">
              {activeView === "outputs" ? "Thành quả Video & Đăng TikTok" : stageMeta.title}
            </h1>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-[#1A1D24] px-2.5 py-0.5 font-mono text-[11px] text-[#8E95A5]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#FF5A36]" />
              9:16 · &lt;= 60s
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`rounded-full border px-2.5 py-1 font-mono text-[11px] ${
                health?.gemini_configured
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                  : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5]"
              }`}
            >
              Gemini: {health?.gemini_configured ? "Ready" : "Chưa có Key"}
            </span>
            {health?.elevenlabs_configured && (
              <span className="rounded-full border border-sky-500/35 bg-sky-500/10 px-2.5 py-1 font-mono text-[11px] text-sky-300">
                ElevenLabs: Ready
              </span>
            )}
            <span
              className={`rounded-full border px-2.5 py-1 font-mono text-[11px] ${
                health?.meta_token_configured
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                  : "border-white/[0.08] bg-[#1A1D24] text-[#8E95A5]"
              }`}
            >
              FB Ads: {health?.meta_token_configured ? "Graph API" : "Playwright"}
            </span>

            {activeBatch && (
              <button
                type="button"
                onClick={() => setBatchModalOpen(true)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] transition ${
                  activeBatch.status === "running"
                    ? "border-[#FF5A36]/50 bg-[#FF5A36]/15 text-[#FFB4A3]"
                    : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                }`}
              >
                {activeBatch.status === "running" && (
                  <Loader2 className="h-3 w-3 animate-spin" />
                )}
                Batch: {activeBatch.completed_count}/{activeBatch.total_count}
              </button>
            )}

            {activeJob && (
              <span className="rounded-full border border-[#FF5A36]/40 bg-[#FF5A36]/10 px-2.5 py-1 font-mono text-[11px] text-[#FFB4A3]">
                Job: {activeJob.job_id}
              </span>
            )}

            {activeBatch && activeBatch.status !== "running" && activeBatch.completed_count > 0 && (
              <button
                type="button"
                onClick={() => {
                  const jobIds = activeBatch.items
                    .map((it) => it.job_id)
                    .filter((id): id is string => Boolean(id));
                  handleOpenOutputs(jobIds);
                }}
                className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-3 py-1 text-xs font-semibold text-white shadow transition hover:brightness-110"
              >
                <Send className="h-3.5 w-3.5" />
                <span>Xem thành quả ({activeBatch.completed_count})</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => handleOpenOutputs()}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition ${
                activeView === "outputs"
                  ? "border-[#FF5A36]/60 bg-[#FF5A36]/15 text-[#F4F5F7]"
                  : "border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
              }`}
            >
              <Film className="h-3.5 w-3.5" />
              <span>Thành quả ({outputLibrary?.total ?? 0})</span>
            </button>

            <button
              type="button"
              onClick={() => {
                setActiveView("pipeline");
                setActiveStage(1);
              }}
              className="studio-btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
            >
              <Plus className="h-3.5 w-3.5" />
              Tìm nguồn mới
            </button>
          </div>
        </header>

        {/* Mobile Stage Switcher (only shown on <768px) */}
        <div className="flex gap-1.5 overflow-x-auto border-b border-white/[0.08] bg-[#14161B] px-4 py-2 md:hidden">
          {PIPELINE_STAGES.map((st) => {
            const disabled = st.id >= 2 && !activeJob;
            return (
              <button
                key={st.id}
                type="button"
                disabled={disabled}
                onClick={() => {
                  setActiveView("pipeline");
                  setActiveStage(st.id);
                }}
                className={`shrink-0 rounded-md px-2.5 py-1 text-xs ${
                  activeView === "pipeline" && activeStage === st.id
                    ? "bg-[#FF5A36] font-semibold text-white"
                    : "bg-[#1A1D24] text-[#8E95A5]"
                }`}
              >
                {st.short}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => handleOpenOutputs()}
            className={`shrink-0 rounded-md px-2.5 py-1 text-xs ${
              activeView === "outputs"
                ? "bg-emerald-600 font-semibold text-white"
                : "bg-[#1A1D24] text-emerald-300"
            }`}
          >
            Thành quả ({outputLibrary?.total ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="shrink-0 rounded-md bg-[#222630] px-2.5 py-1 text-xs text-[#F4F5F7]"
          >
            Cài đặt API
          </button>
        </div>

        {/* Main Workspace Canvas */}
        <main className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col gap-5 p-5 lg:p-6">
          {activeView !== "outputs" &&
            activeBatch &&
            activeBatch.status !== "running" &&
            activeBatch.completed_count > 0 &&
            batchBannerDismissedId !== activeBatch.batch_id && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-emerald-500/45 bg-gradient-to-r from-emerald-500/15 via-[#14161B] to-[#FF5A36]/12 px-4 py-3 shadow-lg">
                <div className="flex min-w-0 items-center gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/20 text-emerald-300">
                    <CheckCircle2 className="h-5 w-5" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-[#F4F5F7]">
                      Đã chạy xong {activeBatch.completed_count}/{activeBatch.total_count} video!
                    </div>
                    <p className="text-xs text-[#C3C8D4]">
                      Bấm để xem thành quả và đăng trực tiếp lên TikTok.
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      const jobIds = activeBatch.items
                        .map((it) => it.job_id)
                        .filter((id): id is string => Boolean(id));
                      handleOpenOutputs(jobIds);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#FF5A36] to-[#FF2C55] px-4 py-2 text-xs font-semibold text-white shadow transition hover:brightness-110"
                  >
                    <Send className="h-3.5 w-3.5" />
                    Xem thành quả &amp; Đăng TikTok →
                  </button>
                  <button
                    type="button"
                    onClick={() => setBatchBannerDismissedId(activeBatch.batch_id)}
                    className="rounded-lg p-1.5 text-[#8E95A5] transition hover:bg-white/[0.08] hover:text-[#F4F5F7]"
                    title="Ẩn thông báo"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
            )}

          {activeView === "outputs" ? (
            <OutputLibraryPanel
              outputs={outputLibrary}
              loading={outputsLoading}
              onRefresh={() => void refreshOutputs()}
              onOpenJobStage={(jobId, stage) => void handleOpenBatchJob(jobId, stage)}
              onOpenFolder={(jobId) => void handleOpenFolder(jobId)}
              highlightJobIds={highlightOutputJobIds}
              onClearHighlight={() => setHighlightOutputJobIds([])}
            />
          ) : activeStage === 5 && activeJob ? (
            <Stage5VariantsPanel
              job={activeJob}
              onJobUpdated={(updated) => {
                setActiveJob(updated);
                void refreshJobs();
              }}
              onOpenOutputs={(jid) => handleOpenOutputs([jid])}
            />
          ) : activeStage === 4 && activeJob ? (
            <Stage4OpenCutPanel
              job={activeJob}
              onJobUpdated={(updated) => {
                setActiveJob(updated);
                void refreshJobs();
              }}
              onProceedStage5={() => setActiveStage(5)}
            />
          ) : activeStage === 3 && activeJob ? (
            <Stage3MaskingPanel
              job={activeJob}
              onJobUpdated={(updated) => {
                setActiveJob(updated);
                void refreshJobs();
              }}
              onProceedStage4={() => setActiveStage(4)}
            />
          ) : activeStage === 2 && activeJob ? (
            <Stage2DubbingPanel
              job={activeJob}
              onJobUpdated={(updated) => {
                setActiveJob(updated);
                void refreshJobs();
              }}
              onProceedStage3={() => setActiveStage(3)}
            />
          ) : (
            <>
              <ActiveJobPanel
                job={activeJob}
                onProceedStage2={() => setActiveStage(2)}
              />

              <SearchBar
                query={query}
                onQueryChange={setQuery}
                platforms={platforms}
                onPlatformsChange={setPlatforms}
                limitPerPlatform={limitPerPlatform}
                onLimitChange={setLimitPerPlatform}
                country={country}
                onCountryChange={setCountry}
                autoTranslateCn={autoTranslateCn}
                onAutoTranslateCnChange={setAutoTranslateCn}
                allowBilibiliLandscape={allowBilibiliLandscape}
                onAllowBilibiliLandscapeChange={setAllowBilibiliLandscape}
                allowFbAdsLandscape={allowFbAdsLandscape}
                onAllowFbAdsLandscapeChange={setAllowFbAdsLandscape}
                allowOpenLandscape={allowOpenLandscape}
                onAllowOpenLandscapeChange={setAllowOpenLandscape}
                fbAdType={fbAdType}
                onFbAdTypeChange={setFbAdType}
                fbSortBy={fbSortBy}
                onFbSortByChange={setFbSortBy}
                activeCollectionTopic={activeCollection?.topic ?? null}
                onSearch={handleSearch}
                onSearchAndProcess={(maxStage, overrideQ) =>
                  void handleSearch(overrideQ, false, maxStage)
                }
                onAnalyzeImage={analyzeProductImage}
                onUploadVideo={handleUploadVideo}
                isSearching={isSearching}
                isUploadingVideo={isUploadingVideo}
                isBatchRunning={activeBatch?.status === "running"}
                affiliateMode={affiliateMode}
                onAffiliateModeChange={setAffiliateMode}
                productName={productName}
                onProductNameChange={setProductName}
                productPrice={productPrice}
                onProductPriceChange={setProductPrice}
                productUsp={productUsp}
                onProductUspChange={setProductUsp}
              />

              <SavedCollectionsBar
                collections={collections}
                activeCollection={activeCollection}
                onSelectCollection={(cid) => void handleSelectCollection(cid)}
                onRemoveRejected={(cid) => void handleRemoveRejected(cid)}
                onDeleteCollection={(cid) => void handleDeleteCollection(cid)}
              />

              {(searchError || selectError) && (
                <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                  <span>{searchError || selectError}</span>
                </div>
              )}

              {hasWorkspaceResults && (
                <div className="flex flex-col gap-4">
                  {/* Warnings */}
                  {warningEntries.length > 0 && (
                    <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 p-3.5 text-xs text-amber-200">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="font-semibold">Lưu ý từ một số nền tảng:</p>
                        {warningEntries.some(([, st]) =>
                          /COOKIE|API|TOKEN|GEMINI|PEXELS|PIXABAY/i.test(st?.warning || "")
                        ) && (
                          <button
                            type="button"
                            onClick={() => setSettingsOpen(true)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-100 transition hover:bg-amber-500/25"
                          >
                            <Settings className="h-3 w-3" />
                            Mở Cài đặt API
                          </button>
                        )}
                      </div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4">
                        {warningEntries.map(([plat, st]) => (
                          <li key={plat}>
                            <span className="font-mono uppercase">{plat}</span>: {st?.warning}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Results Summary & Review Toolbar */}
                  <div className="studio-card flex flex-col gap-3 p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-2.5 text-xs">
                        <span className="text-sm font-semibold text-[#F4F5F7]">
                          {activeCollection ? (
                            <>
                              Chủ đề:{" "}
                              <span className="text-[#FF5A36]">{activeCollection.topic}</span> ·{" "}
                              <span className="font-mono">{reviewCounts.total}</span> video
                            </>
                          ) : (
                            <>
                              Tìm thấy{" "}
                              <span className="font-mono text-[#FF5A36]">{reviewCounts.total}</span>{" "}
                              video 9:16
                            </>
                          )}
                        </span>
                        <div className="h-4 w-px bg-white/[0.1]" />
                        {searchResult?.effective_search_query && (
                          <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 font-mono text-[11px] text-amber-300">
                            Từ khóa rút gọn: &quot;{searchResult.effective_search_query}&quot;
                          </span>
                        )}
                        {activeCnQuery && (
                          <span className="rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-0.5 font-mono text-[11px] text-cyan-300">
                            CN: &quot;{activeCnQuery}&quot;
                          </span>
                        )}
                        {Object.entries(activePlatformStatus).map(([plat, st]) => (
                          <span
                            key={plat}
                            className="rounded-full border border-white/[0.08] bg-[#14161B] px-2.5 py-0.5 font-mono text-[11px] text-[#8E95A5]"
                          >
                            {plat}: {st?.count ?? 0}
                          </span>
                        ))}
                      </div>

                      {/* Bulk Actions + View Mode Switcher */}
                      <div className="flex flex-wrap items-center gap-2">
                        {activeCollection && filteredEntries.length > 0 && (
                          <button
                            type="button"
                            disabled={bulkBusy}
                            onClick={() => void handleBulkApproveFiltered()}
                            className="studio-btn-ghost inline-flex items-center gap-1.5 border-emerald-500/30 px-2.5 py-1.5 text-xs text-emerald-300 hover:border-emerald-400/60 disabled:opacity-50"
                            title="Đánh dấu Đã duyệt cho tất cả video đang hiển thị"
                          >
                            {bulkBusy ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <CheckCheck className="h-3.5 w-3.5" />
                            )}
                            Duyệt tất cả ({filteredEntries.length})
                          </button>
                        )}

                        {filteredEntries.length > 0 && (
                          <button
                            type="button"
                            onClick={() => setBatchModalOpen(true)}
                            className="studio-btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
                            title="Duyệt & chạy tự động pipeline Stage 1 → 5 cho nhiều video"
                          >
                            <Layers className="h-3.5 w-3.5" />
                            {activeBatch?.status === "running"
                              ? `Đang chạy Batch (${activeBatch.completed_count}/${activeBatch.total_count})`
                              : reviewCounts.approved > 0
                              ? `Chạy hàng loạt (${reviewCounts.approved} đã duyệt)`
                              : `Duyệt & Chạy tiếp (${filteredEntries.length})`}
                          </button>
                        )}

                        <div className="inline-flex items-center gap-1 rounded-lg border border-white/[0.08] bg-[#14161B] p-1 text-xs">
                          <button
                            type="button"
                            onClick={() => setViewMode("list")}
                            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition ${
                              viewMode === "list"
                                ? "bg-[#222630] text-[#F4F5F7]"
                                : "text-[#8E95A5] hover:text-[#F4F5F7]"
                            }`}
                          >
                            <List className="h-3.5 w-3.5" />
                            Danh sách
                          </button>
                          <button
                            type="button"
                            onClick={() => setViewMode("grid")}
                            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition ${
                              viewMode === "grid"
                                ? "bg-[#222630] text-[#F4F5F7]"
                                : "text-[#8E95A5] hover:text-[#F4F5F7]"
                            }`}
                          >
                            <LayoutGrid className="h-3.5 w-3.5" />
                            Lưới thẻ
                          </button>
                        </div>
                      </div>
                    </div>

                    {/* Platform Tabs + Review Status Filter + Local Search & Sort */}
                    <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-white/[0.06] pt-2.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="inline-flex items-center gap-1 rounded-lg border border-white/[0.08] bg-[#14161B] p-1 text-xs">
                          {(["all", ...platforms] as const).map((tab) => (
                            <button
                              key={tab}
                              type="button"
                              onClick={() => setActivePlatformTab(tab)}
                              className={`rounded-md px-2.5 py-1 font-medium transition ${
                                activePlatformTab === tab
                                  ? "bg-[#222630] text-[#F4F5F7]"
                                  : "text-[#8E95A5] hover:text-[#F4F5F7]"
                              }`}
                            >
                              {tab === "all" ? "Tất cả" : PLATFORM_SHORT_LABEL[tab]}
                            </button>
                          ))}
                        </div>

                        {activeCollection && (
                          <div className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-white/[0.08] bg-[#14161B] p-1 text-xs">
                            {(
                              [
                                { id: "all", label: `Tất cả (${reviewCounts.total})` },
                                { id: "pending", label: `Chờ duyệt (${reviewCounts.pending})` },
                                { id: "approved", label: `Đã duyệt (${reviewCounts.approved})` },
                                { id: "rejected", label: `Bỏ qua (${reviewCounts.rejected})` },
                                { id: "downloaded", label: `Đã tạo Job (${reviewCounts.downloaded})` },
                              ] as const
                            ).map((rf) => (
                              <button
                                key={rf.id}
                                type="button"
                                onClick={() => setReviewFilter(rf.id)}
                                className={`rounded-md px-2 py-1 font-medium transition ${
                                  reviewFilter === rf.id
                                    ? "bg-[#FF5A36]/20 text-[#FFB4A3]"
                                    : "text-[#8E95A5] hover:text-[#F4F5F7]"
                                }`}
                              >
                                {rf.label}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <div className="relative">
                          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8E95A5]" />
                          <input
                            type="text"
                            value={localFilter}
                            onChange={(e) => setLocalFilter(e.target.value)}
                            placeholder="Lọc nhanh theo tiêu đề, kênh..."
                            className="studio-input py-1 pl-8 pr-3 text-xs placeholder:text-[#8E95A5]/60"
                          />
                        </div>

                        <select
                          value={sortBy}
                          onChange={(e) =>
                            setSortBy(
                              e.target.value as
                                | "default"
                                | "views_desc"
                                | "duration_asc"
                                | "duration_desc"
                            )
                          }
                          className="studio-input px-2.5 py-1 text-xs text-[#F4F5F7]"
                        >
                          <option value="default" className="bg-[#1A1D24]">Thứ tự mặc định</option>
                          <option value="views_desc" className="bg-[#1A1D24]">Lượt xem cao nhất</option>
                          <option value="duration_asc" className="bg-[#1A1D24]">Thời lượng ngắn → dài</option>
                          <option value="duration_desc" className="bg-[#1A1D24]">Thời lượng dài → ngắn</option>
                        </select>
                      </div>
                    </div>
                  </div>

                  {/* Filtered Results List or Grid */}
                  {filteredEntries.length === 0 ? (
                    <div className="studio-card p-10 text-center text-sm text-[#8E95A5]">
                      Không có video nào khớp bộ lọc hiện tại. Hãy đổi tab nguồn, trạng thái duyệt hoặc tìm thêm video mới.
                    </div>
                  ) : viewMode === "list" ? (
                    <VideoListTable
                      entries={filteredEntries}
                      selectingId={selectingId}
                      activeJobSourceKey={activeJobSourceKey}
                      hasCollection={Boolean(activeCollection)}
                      onPreview={setPreviewItem}
                      onSelect={handleSelectVideo}
                      onSetReviewStatus={handleSetReviewStatus}
                      onUpdateNote={handleUpdateNote}
                    />
                  ) : (
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                      {filteredEntries.map((entry) => {
                        const item = entry.item;
                        const key = `${item.platform}:${item.id}`;
                        const isSelectedJob = activeJobSourceKey === key;
                        return (
                          <VideoCard
                            key={key}
                            item={item}
                            isSelecting={selectingId === key}
                            isSelectedJob={isSelectedJob}
                            reviewStatus={activeCollection ? entry.review_status : undefined}
                            linkedJobId={entry.job_id}
                            onPreview={setPreviewItem}
                            onSelect={handleSelectVideo}
                            onSetReviewStatus={activeCollection ? handleSetReviewStatus : undefined}
                          />
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </main>
      </div>

      <VideoPreviewModal
        item={previewItem}
        isSelecting={
          previewItem ? selectingId === `${previewItem.platform}:${previewItem.id}` : false
        }
        reviewStatus={activeCollection && previewEntry ? previewEntry.review_status : undefined}
        positionLabel={
          previewIndex >= 0 ? `Video ${previewIndex + 1} / ${filteredEntries.length}` : undefined
        }
        onClose={() => setPreviewItem(null)}
        onSelect={handleSelectVideo}
        onSetReviewStatus={activeCollection ? handleSetReviewStatus : undefined}
        onPrev={
          previewIndex > 0
            ? () => setPreviewItem(filteredEntries[previewIndex - 1].item)
            : undefined
        }
        onNext={
          previewIndex >= 0 && previewIndex < filteredEntries.length - 1
            ? () => setPreviewItem(filteredEntries[previewIndex + 1].item)
            : undefined
        }
      />

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onSaved={() => void refreshHealth()}
      />

      <BatchPipelineModal
        open={batchModalOpen}
        onClose={() => setBatchModalOpen(false)}
        collectionId={activeCollection?.collection_id ?? null}
        filteredItems={filteredEntries
          .filter((e) => e.review_status !== "rejected")
          .map((e) => e.item)}
        approvedItems={baseEntries
          .filter((e) => e.review_status === "approved")
          .map((e) => e.item)}
        activeBatch={activeBatch}
        onStartBatch={handleStartBatch}
        onCancelBatch={handleCancelBatch}
        onResetBatchView={() => setActiveBatch(null)}
        onOpenJob={(jid, stage) => void handleOpenBatchJob(jid, stage)}
        onViewResults={(jobIds) => handleOpenOutputs(jobIds)}
        defaultAffiliateMode={affiliateMode}
        defaultProductName={productName}
        defaultProductPrice={productPrice}
        defaultProductUsp={productUsp}
      />
    </div>
  );
}

export default App;
