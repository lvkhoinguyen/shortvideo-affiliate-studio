import { useRef, useState } from "react";
import { Download, ImagePlus, Loader2, PlusCircle, Search, Sparkles, Upload, X } from "lucide-react";
import type {
  FbAdType,
  FbSortBy,
  ImageAnalysisResponse,
  Platform,
} from "../types/api";

interface SearchBarProps {
  query: string;
  onQueryChange: (q: string) => void;
  platforms: Platform[];
  onPlatformsChange: (platforms: Platform[]) => void;
  limitPerPlatform: number;
  onLimitChange: (limit: number) => void;
  country: string;
  onCountryChange: (country: string) => void;
  autoTranslateCn: boolean;
  onAutoTranslateCnChange: (val: boolean) => void;
  allowBilibiliLandscape: boolean;
  onAllowBilibiliLandscapeChange: (val: boolean) => void;
  allowFbAdsLandscape: boolean;
  onAllowFbAdsLandscapeChange: (val: boolean) => void;
  allowOpenLandscape: boolean;
  onAllowOpenLandscapeChange: (val: boolean) => void;
  fbAdType: FbAdType;
  onFbAdTypeChange: (val: FbAdType) => void;
  fbSortBy: FbSortBy;
  onFbSortByChange: (val: FbSortBy) => void;
  activeCollectionTopic?: string | null;
  onSearch: (overrideQuery?: string, appendToActive?: boolean) => void;
  onSearchAndProcess?: (maxStage: number, overrideQuery?: string) => void;
  onAnalyzeImage: (file: File) => Promise<ImageAnalysisResponse>;
  onUploadVideo?: (file: File, autoCropTo916: boolean) => Promise<void>;
  isSearching: boolean;
  isUploadingVideo?: boolean;
  isBatchRunning?: boolean;
  affiliateMode: boolean;
  onAffiliateModeChange: (val: boolean) => void;
  productName: string;
  onProductNameChange: (val: string) => void;
  productPrice: string;
  onProductPriceChange: (val: string) => void;
  productUsp: string;
  onProductUspChange: (val: string) => void;
}

const PLATFORM_OPTIONS: { id: Platform; label: string; dot: string }[] = [
  { id: "youtube", label: "YouTube Shorts", dot: "bg-rose-500" },
  { id: "coverr", label: "Coverr Stock", dot: "bg-cyan-400" },
  { id: "mixkit", label: "Mixkit Stock", dot: "bg-violet-400" },
  { id: "peertube", label: "PeerTube Open", dot: "bg-orange-400" },
  { id: "bilibili", label: "Bilibili (B站)", dot: "bg-pink-400" },
  { id: "douyin", label: "Douyin (抖音)", dot: "bg-teal-400" },
  { id: "facebook_ads", label: "FB Ads", dot: "bg-sky-400" },
  { id: "pinterest", label: "Pinterest", dot: "bg-red-400" },
  { id: "pexels", label: "Pexels Stock", dot: "bg-emerald-400" },
  { id: "pixabay", label: "Pixabay Stock", dot: "bg-lime-400" },
];

export function SearchBar({
  query,
  onQueryChange,
  platforms,
  onPlatformsChange,
  limitPerPlatform,
  onLimitChange,
  country,
  onCountryChange,
  autoTranslateCn,
  onAutoTranslateCnChange,
  allowBilibiliLandscape,
  onAllowBilibiliLandscapeChange,
  allowFbAdsLandscape,
  onAllowFbAdsLandscapeChange,
  allowOpenLandscape,
  onAllowOpenLandscapeChange,
  fbAdType,
  onFbAdTypeChange,
  fbSortBy,
  onFbSortByChange,
  activeCollectionTopic,
  onSearch,
  onSearchAndProcess,
  onAnalyzeImage,
  onUploadVideo,
  isSearching,
  isUploadingVideo = false,
  isBatchRunning = false,
  affiliateMode,
  onAffiliateModeChange,
  productName,
  onProductNameChange,
  productPrice,
  onProductPriceChange,
  productUsp,
  onProductUspChange,
}: SearchBarProps) {
  const [mode, setMode] = useState<"keyword" | "image" | "upload">("keyword");
  const [autoMaxStage, setAutoMaxStage] = useState<number>(5);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysis, setAnalysis] = useState<ImageAnalysisResponse | null>(null);
  const [imagePreviewUrl, setImagePreviewUrl] = useState<string | null>(null);
  const [imageError, setImageError] = useState<string | null>(null);
  const [uploadAutoCrop, setUploadAutoCrop] = useState(true);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isDraggingVideo, setIsDraggingVideo] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const videoInputRef = useRef<HTMLInputElement | null>(null);

  const fbSelected = platforms.includes("facebook_ads");
  const canSubmitEmptyFbTop = fbSelected && fbAdType === "political_and_issue_ads";
  const canSubmit = !isSearching && (Boolean(query.trim()) || canSubmitEmptyFbTop);

  const togglePlatform = (p: Platform) => {
    if (platforms.includes(p)) {
      if (platforms.length === 1) return;
      onPlatformsChange(platforms.filter((item) => item !== p));
    } else {
      onPlatformsChange([...platforms, p]);
    }
  };

  const handleImagePicked = async (file: File | null) => {
    if (!file) return;
    setImageError(null);
    setAnalysis(null);
    if (imagePreviewUrl) URL.revokeObjectURL(imagePreviewUrl);
    setImagePreviewUrl(URL.createObjectURL(file));

    setAnalyzing(true);
    try {
      const res = await onAnalyzeImage(file);
      setAnalysis(res);
      if (res.recommended_query) {
        onQueryChange(res.recommended_query);
      }
    } catch (err) {
      setImageError(err instanceof Error ? err.message : "Lỗi phân tích ảnh sản phẩm.");
    } finally {
      setAnalyzing(false);
    }
  };

  const clearImage = () => {
    if (imagePreviewUrl) URL.revokeObjectURL(imagePreviewUrl);
    setImagePreviewUrl(null);
    setAnalysis(null);
    setImageError(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleVideoPicked = async (file: File | null) => {
    if (!file || !onUploadVideo) return;
    setUploadError(null);
    try {
      await onUploadVideo(file, uploadAutoCrop);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Lỗi tải lên và chuẩn hóa video.");
    } finally {
      if (videoInputRef.current) videoInputRef.current.value = "";
    }
  };

  return (
    <section className="studio-card flex flex-col gap-4 p-5">
      {/* Top Row: Segmented Mode Switch + Compact Controls */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div className="inline-flex w-fit rounded-lg border border-white/[0.08] bg-[#0E0F12] p-1">
          <button
            type="button"
            onClick={() => setMode("keyword")}
            className={`inline-flex items-center gap-2 rounded-md px-3.5 py-1.5 text-[13px] font-medium transition ${
              mode === "keyword"
                ? "bg-[#222630] font-semibold text-[#F4F5F7]"
                : "text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
          >
            <Search className="h-3.5 w-3.5 text-[#FF5A36]" />
            Chủ đề / Link
          </button>
          <button
            type="button"
            onClick={() => setMode("image")}
            className={`inline-flex items-center gap-2 rounded-md px-3.5 py-1.5 text-[13px] font-medium transition ${
              mode === "image"
                ? "bg-[#222630] font-semibold text-[#F4F5F7]"
                : "text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
          >
            <ImagePlus className="h-3.5 w-3.5 text-[#FF5A36]" />
            Phân tích ảnh AI
          </button>
          <button
            type="button"
            onClick={() => setMode("upload")}
            className={`inline-flex items-center gap-2 rounded-md px-3.5 py-1.5 text-[13px] font-medium transition ${
              mode === "upload"
                ? "bg-[#222630] font-semibold text-[#F4F5F7]"
                : "text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
          >
            <Upload className="h-3.5 w-3.5 text-[#FF5A36]" />
            Tải video từ máy
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-[#8E95A5]">
          {fbSelected && (
            <>
              <button
            type="button"
            onClick={() => onAffiliateModeChange(!affiliateMode)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
              affiliateMode
                ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
            title="Ưu tiên tìm video review/quảng cáo sản phẩm thật, tự viết lời chốt đơn Hook→USP→CTA, gắn phụ đề TikTok Pop và nhãn giá/giỏ hàng"
          >
            <Sparkles className={`h-3.5 w-3.5 ${affiliateMode ? "text-amber-300" : "text-[#8E95A5]"}`} />
            Chế độ Affiliate {affiliateMode ? "BẬT" : "TẮT"}
          </button>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-[#0E0F12] px-2.5 py-1">
                <span>Quốc gia FB:</span>
                <select
                  value={country}
                  onChange={(e) => onCountryChange(e.target.value)}
                  className="bg-transparent font-mono text-xs font-medium text-[#F4F5F7] focus:outline-none"
                >
                  <option value="VN" className="bg-[#1A1D24]">VN</option>
                  <option value="US" className="bg-[#1A1D24]">US</option>
                  <option value="TH" className="bg-[#1A1D24]">TH</option>
                  <option value="ID" className="bg-[#1A1D24]">ID</option>
                  <option value="ALL" className="bg-[#1A1D24]">ALL</option>
                </select>
              </label>

              <button
            type="button"
            onClick={() => onAffiliateModeChange(!affiliateMode)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
              affiliateMode
                ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
            title="Ưu tiên tìm video review/quảng cáo sản phẩm thật, tự viết lời chốt đơn Hook→USP→CTA, gắn phụ đề TikTok Pop và nhãn giá/giỏ hàng"
          >
            <Sparkles className={`h-3.5 w-3.5 ${affiliateMode ? "text-amber-300" : "text-[#8E95A5]"}`} />
            Chế độ Affiliate {affiliateMode ? "BẬT" : "TẮT"}
          </button>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-[#0E0F12] px-2.5 py-1">
                <span>Loại FB Ads:</span>
                <select
                  value={fbAdType}
                  onChange={(e) => onFbAdTypeChange(e.target.value as FbAdType)}
                  className="bg-transparent text-xs font-medium text-[#F4F5F7] focus:outline-none"
                >
                  <option value="all" className="bg-[#1A1D24]">Tất cả</option>
                  <option value="political_and_issue_ads" className="bg-[#1A1D24]">Chính trị & Xã hội</option>
                </select>
              </label>

              <button
            type="button"
            onClick={() => onAffiliateModeChange(!affiliateMode)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
              affiliateMode
                ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
            title="Ưu tiên tìm video review/quảng cáo sản phẩm thật, tự viết lời chốt đơn Hook→USP→CTA, gắn phụ đề TikTok Pop và nhãn giá/giỏ hàng"
          >
            <Sparkles className={`h-3.5 w-3.5 ${affiliateMode ? "text-amber-300" : "text-[#8E95A5]"}`} />
            Chế độ Affiliate {affiliateMode ? "BẬT" : "TẮT"}
          </button>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-[#0E0F12] px-2.5 py-1">
                <span>Sắp xếp FB:</span>
                <select
                  value={fbSortBy}
                  onChange={(e) => onFbSortByChange(e.target.value as FbSortBy)}
                  className="bg-transparent text-xs font-medium text-[#F4F5F7] focus:outline-none"
                >
                  <option value="relevance" className="bg-[#1A1D24]">Mặc định</option>
                  <option value="total_impressions" className="bg-[#1A1D24]">Lượt hiển thị cao nhất</option>
                </select>
              </label>
            </>
          )}

          <button
            type="button"
            onClick={() => onAffiliateModeChange(!affiliateMode)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
              affiliateMode
                ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
            }`}
            title="Ưu tiên tìm video review/quảng cáo sản phẩm thật, tự viết lời chốt đơn Hook→USP→CTA, gắn phụ đề TikTok Pop và nhãn giá/giỏ hàng"
          >
            <Sparkles className={`h-3.5 w-3.5 ${affiliateMode ? "text-amber-300" : "text-[#8E95A5]"}`} />
            Chế độ Affiliate {affiliateMode ? "BẬT" : "TẮT"}
          </button>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-[#0E0F12] px-2.5 py-1">
            <span>Kết quả / nguồn:</span>
            <select
              value={limitPerPlatform}
              onChange={(e) => onLimitChange(Number(e.target.value))}
              className="bg-transparent font-mono text-xs font-semibold text-[#F4F5F7] focus:outline-none"
            >
              <option value={1} className="bg-[#1A1D24]">1 (Test)</option>
              <option value={10} className="bg-[#1A1D24]">10</option>
              <option value={20} className="bg-[#1A1D24]">20</option>
              <option value={40} className="bg-[#1A1D24]">40</option>
              <option value={60} className="bg-[#1A1D24]">60</option>
              <option value={100} className="bg-[#1A1D24]">100</option>
            </select>
          </label>
        </div>
      </div>

      {/* Image Upload Zone */}
      {mode === "image" && (
        <div className="rounded-lg border border-dashed border-white/15 bg-[#121316] p-4">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
            <div className="flex items-center gap-3">
              {imagePreviewUrl && (
                <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-lg border border-white/10 bg-[#0E0F12]">
                  <img src={imagePreviewUrl} alt="Product" className="h-full w-full object-cover" />
                  <button
                    type="button"
                    onClick={clearImage}
                    className="absolute right-1 top-1 rounded-full bg-black/80 p-1 text-white hover:bg-[#FF5A36]"
                    title="Xóa ảnh"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              )}

              <div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*"
                  onChange={(e) => void handleImagePicked(e.target.files?.[0] ?? null)}
                  className="hidden"
                />
                <button
                  type="button"
                  disabled={analyzing}
                  onClick={() => fileInputRef.current?.click()}
                  className="studio-btn-ghost inline-flex items-center gap-2 px-3.5 py-2 text-xs"
                >
                  {analyzing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[#FF5A36]" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5 text-[#FF5A36]" />
                  )}
                  {analyzing ? "AI Vision đang phân tích..." : "Chọn ảnh sản phẩm"}
                </button>
                <p className="mt-1.5 text-[11px] text-[#8E95A5]">
                  Hỗ trợ PNG/JPG/WebP (&le; 10MB). AI sẽ nhận diện sản phẩm và sinh từ khóa tìm video 9:16.
                </p>
              </div>
            </div>

            {analysis && (
              <div className="flex-1 rounded-lg border border-white/[0.08] bg-[#1A1D24] p-3">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold text-[#10B981]">{analysis.product_name}</span>
                  <span className="rounded bg-[#222630] px-2 py-0.5 font-mono text-[11px] text-[#8E95A5]">
                    {analysis.category}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {analysis.search_keywords.map((kw) => (
                    <button
                      key={kw}
                      type="button"
                      onClick={() => {
                        onQueryChange(kw);
                        onSearch(kw);
                      }}
                      className="rounded-full border border-[#FF5A36]/40 bg-[#FF5A36]/10 px-2.5 py-1 text-xs text-[#FFB4A3] transition hover:bg-[#FF5A36]/25"
                    >
                      {kw}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {imageError && (
            <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {imageError}
            </div>
          )}
        </div>
      )}

      {/* Local Video Upload Zone */}
      {mode === "upload" && (
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setIsDraggingVideo(true);
          }}
          onDragLeave={() => setIsDraggingVideo(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDraggingVideo(false);
            const dropped = e.dataTransfer.files?.[0] ?? null;
            void handleVideoPicked(dropped);
          }}
          className={`rounded-lg border border-dashed p-5 transition ${
            isDraggingVideo
              ? "border-[#FF5A36] bg-[#FF5A36]/10"
              : "border-white/15 bg-[#121316]"
          }`}
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1.5">
              <input
                ref={videoInputRef}
                type="file"
                accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.webm,.mkv,.m4v,.avi"
                onChange={(e) => void handleVideoPicked(e.target.files?.[0] ?? null)}
                className="hidden"
              />
              <button
                type="button"
                disabled={isUploadingVideo || !onUploadVideo}
                onClick={() => videoInputRef.current?.click()}
                className="studio-btn-primary inline-flex items-center gap-2 px-4 py-2 text-xs disabled:opacity-50"
              >
                {isUploadingVideo ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Upload className="h-4 w-4" />
                )}
                {isUploadingVideo
                  ? "Đang chuẩn hóa & tạo Job..."
                  : "Chọn file video từ máy (MP4 / MOV / WebM)"}
              </button>
              <p className="text-[11px] text-[#8E95A5]">
                Dùng khi bạn đã tải sẵn video Douyin/TikTok về máy (&le; 60s, tối đa 200MB) hoặc kéo thả vào đây. Hệ thống tự chuẩn hóa H.264/AAC và tạo Job sẵn sàng cho Stage 2–5.
              </p>
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-white/[0.08] bg-[#1A1D24] px-3 py-2 text-xs text-[#F4F5F7] select-none">
              <input
                type="checkbox"
                checked={uploadAutoCrop}
                onChange={(e) => setUploadAutoCrop(e.target.checked)}
                className="rounded border-white/20 bg-[#0E0F12] accent-[#FF5A36]"
              />
              <span>Tự động cắt 9:16 (center-crop) nếu là video ngang</span>
            </label>
          </div>

          {uploadError && (
            <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {uploadError}
            </div>
          )}
        </div>
      )}

      {mode !== "upload" && (
        <>
          {/* Search Input Row */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (canSubmit) onSearch();
        }}
        className="flex flex-wrap items-center gap-2.5"
      >
        <div className="relative min-w-[260px] flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#8E95A5]" />
          <input
            type="text"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            placeholder={
              canSubmitEmptyFbTop
                ? "Để trống để lấy Top FB Ads Chính trị/Xã hội hoặc nhập chủ đề / dán link FB Ads Library..."
                : "Nhập tên đề tài, mô tả ý tưởng (VD: video giới thiệu nông sản sạch để bán affiliate) hoặc dán link trực tiếp..."
            }
            className="studio-input w-full py-2.5 pl-10 pr-4 text-[13px] placeholder:text-[#8E95A5]/60"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={!canSubmit}
            className="studio-btn-primary inline-flex items-center justify-center gap-2 px-4 py-2.5 text-[13px] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isSearching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
            {isSearching ? "Đang gom video..." : "Tìm & Lưu danh sách"}
          </button>

          {onSearchAndProcess && (
            <div className="inline-flex items-stretch overflow-hidden rounded-lg border border-emerald-500/45 bg-emerald-500/15">
              <select
                value={autoMaxStage}
                onChange={(e) => setAutoMaxStage(Number(e.target.value))}
                disabled={!canSubmit || isBatchRunning}
                title="Chọn giai đoạn tự động xử lý sau khi tải hết video"
                className="border-r border-emerald-500/30 bg-transparent px-2.5 py-2 text-xs font-medium text-emerald-200 focus:outline-none disabled:opacity-50"
              >
                <option value={1} className="bg-[#1A1D24] text-[#F4F5F7]">Chỉ tải hết (Stage 1)</option>
                <option value={2} className="bg-[#1A1D24] text-[#F4F5F7]">Tải + Lồng tiếng (1→2)</option>
                <option value={3} className="bg-[#1A1D24] text-[#F4F5F7]">Tải + Che chữ (1→3)</option>
                <option value={5} className="bg-[#1A1D24] text-[#F4F5F7]">Tải + Trọn bộ (1→5)</option>
              </select>
              <button
                type="button"
                disabled={!canSubmit || isBatchRunning}
                onClick={() => onSearchAndProcess(autoMaxStage)}
                title="Tìm theo từ khóa, tự động tải toàn bộ video tìm thấy về và chạy xử lý ngay"
                className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 text-[13px] font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Download className="h-4 w-4 text-emerald-300" />
                {isBatchRunning ? "Đang chạy Batch..." : "Tìm, Tải hết & Xử lý"}
              </button>
            </div>
          )}

          {activeCollectionTopic && (
            <button
              type="button"
              disabled={!canSubmit}
              onClick={() => onSearch(undefined, true)}
              title={`Tìm thêm video và gộp vào danh sách "${activeCollectionTopic}"`}
              className="studio-btn-ghost inline-flex items-center justify-center gap-1.5 px-3.5 py-2.5 text-[13px] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <PlusCircle className="h-4 w-4 text-[#FF5A36]" />
              Tìm thêm vào DS
            </button>
          )}
        </div>
      </form>

      {/* Compact Affiliate Product Brief */}
      {affiliateMode && (
        <div className="grid grid-cols-1 gap-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.05] p-2.5 sm:grid-cols-3">
          <input
            type="text"
            value={productName}
            onChange={(e) => onProductNameChange(e.target.value)}
            placeholder="Tên sản phẩm (tùy chọn, VD: Chuột không dây XYZ)"
            className="studio-input px-2.5 py-1.5 text-xs placeholder:text-[#8E95A5]/60"
          />
          <input
            type="text"
            value={productPrice}
            onChange={(e) => onProductPriceChange(e.target.value)}
            placeholder="Giá / Ưu đãi (VD: Chỉ 149K, Freeship)"
            className="studio-input px-2.5 py-1.5 text-xs placeholder:text-[#8E95A5]/60"
          />
          <input
            type="text"
            value={productUsp}
            onChange={(e) => onProductUspChange(e.target.value)}
            placeholder="Điểm ăn tiền (VD: Pin trâu, bấm siêu êm, gọn nhẹ)"
            className="studio-input px-2.5 py-1.5 text-xs placeholder:text-[#8E95A5]/60"
          />
        </div>
      )}

      {/* Bottom Row: Platform Filter Pills + Compact Checkboxes */}
      <div className="flex flex-col justify-between gap-3 border-t border-white/[0.08] pt-3 xl:flex-row xl:items-center">
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-1 font-mono text-[11px] uppercase tracking-wider text-[#8E95A5]">
            Nguồn:
          </span>
          {PLATFORM_OPTIONS.map((opt) => {
            const active = platforms.includes(opt.id);
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => togglePlatform(opt.id)}
                className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium transition ${
                  active
                    ? "border-[#FF5A36]/60 bg-[#222630] text-[#F4F5F7]"
                    : "border-white/[0.08] bg-[#0E0F12] text-[#8E95A5] hover:text-[#F4F5F7]"
                }`}
              >
                <span className={`h-2 w-2 rounded-full ${active ? opt.dot : "bg-[#8E95A5]/40"}`} />
                <span>{opt.label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-4 text-xs text-[#8E95A5]">
          <label className="inline-flex cursor-pointer items-center gap-2 select-none">
            <input
              type="checkbox"
              checked={autoTranslateCn}
              onChange={(e) => onAutoTranslateCnChange(e.target.checked)}
              className="rounded border-white/20 bg-[#0E0F12] accent-[#FF5A36]"
            />
            <span>Tự dịch đa ngôn ngữ (Việt ↔ Trung ↔ Anh)</span>
          </label>

          <label className="inline-flex cursor-pointer items-center gap-2 select-none">
            <input
              type="checkbox"
              checked={allowBilibiliLandscape}
              onChange={(e) => onAllowBilibiliLandscapeChange(e.target.checked)}
              className="rounded border-white/20 bg-[#0E0F12] accent-[#FF5A36]"
            />
            <span>Bilibili: tự crop 16:9 → 9:16</span>
          </label>

          <label className="inline-flex cursor-pointer items-center gap-2 select-none">
            <input
              type="checkbox"
              checked={allowFbAdsLandscape}
              onChange={(e) => onAllowFbAdsLandscapeChange(e.target.checked)}
              className="rounded border-white/20 bg-[#0E0F12] accent-[#FF5A36]"
            />
            <span>FB Ads: tự crop vuông/ngang → 9:16</span>
          </label>

          <label className="inline-flex cursor-pointer items-center gap-2 select-none">
            <input
              type="checkbox"
              checked={allowOpenLandscape}
              onChange={(e) => onAllowOpenLandscapeChange(e.target.checked)}
              className="rounded border-white/20 bg-[#0E0F12] accent-[#FF5A36]"
            />
            <span>Stock/Mở: tự crop 16:9 → 9:16</span>
          </label>
        </div>
      </div>
      <p className="text-[11px] leading-snug text-[#8E95A5]">
        Hỗ trợ dán link trực tiếp: <span className="text-[#D2D6DF]">TikTok, Xiaohongshu (小红书), IG Reels, FB Reels, Vimeo, X/Twitter, YouTube, Douyin, Pinterest, Bilibili</span> · 3 nguồn Stock/Mở (<span className="text-cyan-300">Coverr</span>, <span className="text-violet-300">Mixkit</span>, <span className="text-orange-300">PeerTube</span>) chạy ngay không cần API Key.
      </p>
        </>
      )}
    </section>
  );
}
