import type {
  AsrResult,
  AudioMode,
  BatchRunRecord,
  BatchStartPayload,
  ClaimValidateResponse,
  DubRenderResponse,
  FbAdType,
  FbSortBy,
  Gender,
  HealthStatus,
  ImageAnalysisResponse,
  JobRecord,
  LanguageOption,
  MarketingOverlayConfig,
  MaskDetectResponse,
  MaskMethod,
  MaskRegion,
  MaskRenderResponse,
  OpenCutHealthResponse,
  OpenCutLaunchResponse,
  OpenFolderResponse,
  OutputLibraryResponse,
  Platform,
  ReviewStatus,
  SceneDetectionResponse,
  SearchCollectionItem,
  SearchCollectionRecord,
  SearchCollectionSummary,
  SearchResponse,
  SelectVideoResponse,
  SeparateAudioResponse,
  SpeakerProfile,
  Stage2StateResponse,
  Stage3StateResponse,
  Stage4FinalizeResponse,
  Stage4StateResponse,
  Stage5StateResponse,
  SubtitleBurnConfig,
  SystemSettingsPayload,
  SystemSettingsResponse,
  TikTokAccountStatusResponse,
  TikTokGoal,
  TikTokOpenStudioResponse,
  TikTokPublishKitResponse,
  TikTokPublishRequest,
  TikTokPublishTaskRecord,
  TikTokVideoPreflight,
  TranscriptSegment,
  TranslateResponse,
  UnifiedVideoItem,
  VariantGenerateResponse,
  VoiceOption,
} from "../types/api";

async function parseJsonOrThrow<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export async function getHealth(): Promise<HealthStatus> {
  const resp = await fetch("/api/health");
  return parseJsonOrThrow<HealthStatus>(resp);
}

export async function searchVideos(params: {
  query: string;
  platforms: Platform[];
  limit_per_platform: number;
  country: string;
  auto_translate_cn?: boolean;
  allow_bilibili_landscape?: boolean;
  allow_fb_ads_landscape?: boolean;
  allow_open_landscape?: boolean;
  fb_ad_type?: FbAdType;
  fb_sort_by?: FbSortBy;
  save_collection?: boolean;
  collection_id?: string | null;
  collection_topic?: string | null;
  affiliate_mode?: boolean;
}): Promise<SearchResponse> {
  const resp = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<SearchResponse>(resp);
}

export async function analyzeProductImage(file: File): Promise<ImageAnalysisResponse> {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch("/api/search/analyze-image", {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<ImageAnalysisResponse>(resp);
}

export async function selectVideo(
  item: UnifiedVideoItem,
  autoCropTo916 = false,
  collectionId?: string | null
): Promise<SelectVideoResponse> {
  const resp = await fetch("/api/search/select", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      item,
      auto_crop_to_9_16: autoCropTo916,
      collection_id: collectionId || null,
    }),
  });
  return parseJsonOrThrow<SelectVideoResponse>(resp);
}

export async function uploadLocalVideo(
  file: File,
  autoCropTo916 = true
): Promise<SelectVideoResponse> {
  const form = new FormData();
  form.append("file", file);
  form.append("auto_crop_to_9_16", String(autoCropTo916));
  const resp = await fetch("/api/search/upload-video", {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<SelectVideoResponse>(resp);
}

export async function listSearchCollections(): Promise<SearchCollectionSummary[]> {
  const resp = await fetch("/api/search/collections");
  return parseJsonOrThrow<SearchCollectionSummary[]>(resp);
}

export async function getSearchCollection(collectionId: string): Promise<SearchCollectionRecord> {
  const resp = await fetch(`/api/search/collections/${encodeURIComponent(collectionId)}`);
  return parseJsonOrThrow<SearchCollectionRecord>(resp);
}

export async function updateSearchCollection(
  collectionId: string,
  params: { topic?: string; remove_rejected?: boolean }
): Promise<SearchCollectionRecord> {
  const resp = await fetch(`/api/search/collections/${encodeURIComponent(collectionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<SearchCollectionRecord>(resp);
}

export async function deleteSearchCollection(collectionId: string): Promise<void> {
  const resp = await fetch(`/api/search/collections/${encodeURIComponent(collectionId)}`, {
    method: "DELETE",
  });
  await parseJsonOrThrow<{ deleted: boolean }>(resp);
}

export async function updateCollectionItem(
  collectionId: string,
  platform: Platform,
  itemId: string,
  params: { review_status?: ReviewStatus; note?: string; job_id?: string | null }
): Promise<SearchCollectionItem> {
  const resp = await fetch(
    `/api/search/collections/${encodeURIComponent(collectionId)}/items/${encodeURIComponent(platform)}/${encodeURIComponent(itemId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    }
  );
  return parseJsonOrThrow<SearchCollectionItem>(resp);
}

export async function bulkReviewCollection(
  collectionId: string,
  reviewStatus: ReviewStatus,
  items?: Array<{ platform: Platform; id: string }>
): Promise<SearchCollectionRecord> {
  const resp = await fetch(
    `/api/search/collections/${encodeURIComponent(collectionId)}/bulk-review`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        review_status: reviewStatus,
        items: items ?? null,
      }),
    }
  );
  return parseJsonOrThrow<SearchCollectionRecord>(resp);
}

export function getExportCollectionUrl(
  collectionId: string,
  format: "csv" | "json" = "csv",
  status: "all" | ReviewStatus = "all"
): string {
  const qs = new URLSearchParams({ format, status });
  return `/api/search/collections/${encodeURIComponent(collectionId)}/export?${qs.toString()}`;
}

export async function listJobs(): Promise<JobRecord[]> {
  const resp = await fetch("/api/jobs");
  return parseJsonOrThrow<JobRecord[]>(resp);
}

export async function listOutputVideos(): Promise<OutputLibraryResponse> {
  const resp = await fetch("/api/jobs/outputs");
  return parseJsonOrThrow<OutputLibraryResponse>(resp);
}

export async function deleteJob(jobId: string): Promise<void> {
  const resp = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
  await parseJsonOrThrow<{ deleted: boolean }>(resp);
}

export function getPreviewStreamUrl(item: UnifiedVideoItem): string {
  const qs = new URLSearchParams({
    url: item.url,
    platform: item.platform,
  });
  if (item.preview_url) {
    qs.set("preview_url", item.preview_url);
  }
  return `/api/search/preview-stream?${qs.toString()}`;
}

export async function getDubbingLanguages(): Promise<{
  languages: LanguageOption[];
  voices: VoiceOption[];
}> {
  const resp = await fetch("/api/dubbing/languages");
  return parseJsonOrThrow<{ languages: LanguageOption[]; voices: VoiceOption[] }>(resp);
}

export async function fetchVoiceSampleBlob(params: {
  voice_id: string;
  text?: string;
  rate?: string;
  pitch?: string;
}): Promise<Blob> {
  const resp = await fetch("/api/dubbing/voice-sample", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return resp.blob();
}

export async function uploadClonedVoice(params: {
  name: string;
  gender: Gender;
  file: File;
  refText?: string;
}): Promise<VoiceOption> {
  const form = new FormData();
  form.append("name", params.name);
  form.append("gender", params.gender);
  form.append("ref_text", params.refText || "");
  form.append("file", params.file);
  const resp = await fetch("/api/dubbing/voices/clone", {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<VoiceOption>(resp);
}

export async function deleteClonedVoice(voiceId: string): Promise<{ deleted: boolean }> {
  const resp = await fetch(`/api/dubbing/voices/clone/${encodeURIComponent(voiceId)}`, {
    method: "DELETE",
  });
  return parseJsonOrThrow<{ deleted: boolean }>(resp);
}

export async function getStage2State(jobId: string): Promise<Stage2StateResponse> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/state`);
  return parseJsonOrThrow<Stage2StateResponse>(resp);
}

export async function analyzeJobAudio(
  jobId: string,
  params: { force_reanalyze?: boolean; max_speakers?: number } = {}
): Promise<AsrResult> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/analyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<AsrResult>(resp);
}

export async function translateJobScript(
  jobId: string,
  params: { target_language: string; force_retranslate?: boolean }
): Promise<TranslateResponse> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<TranslateResponse>(resp);
}

export async function separateJobAudio(
  jobId: string,
  params: { force_reseparate?: boolean; engine?: "auto" | "audio_separator" | "demucs" | "ffmpeg_fallback" } = {}
): Promise<SeparateAudioResponse> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/separate-audio`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<SeparateAudioResponse>(resp);
}

export async function renderDubbedVideo(
  jobId: string,
  params: {
    target_language: string;
    audio_mode: AudioMode;
    bgm_volume: number;
    bgm_ducking: boolean;
    speakers: SpeakerProfile[];
    segments: TranscriptSegment[];
  }
): Promise<DubRenderResponse> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/render`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<DubRenderResponse>(resp);
}

export async function getStage3State(jobId: string): Promise<Stage3StateResponse> {
  const resp = await fetch(`/api/masking/${encodeURIComponent(jobId)}/state`);
  return parseJsonOrThrow<Stage3StateResponse>(resp);
}

export async function detectMaskRegions(
  jobId: string,
  params: { force_redetect?: boolean; sample_fps?: number; padding_px?: number } = {}
): Promise<MaskDetectResponse> {
  const resp = await fetch(`/api/masking/${encodeURIComponent(jobId)}/detect`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<MaskDetectResponse>(resp);
}

export async function saveMaskRegions(
  jobId: string,
  regions: MaskRegion[]
): Promise<MaskRegion[]> {
  const resp = await fetch(`/api/masking/${encodeURIComponent(jobId)}/regions`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ regions }),
  });
  return parseJsonOrThrow<MaskRegion[]>(resp);
}

export async function skipJobStage(
  jobId: string,
  stage: "stage2" | "stage3"
): Promise<JobRecord> {
  const resp = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/skip-stage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ stage }),
  });
  return parseJsonOrThrow<JobRecord>(resp);
}

export async function validateDubbingClaims(
  jobId: string,
  params: { segments: TranscriptSegment[]; auto_clean?: boolean; use_llm?: boolean }
): Promise<ClaimValidateResponse> {
  const resp = await fetch(`/api/dubbing/${encodeURIComponent(jobId)}/validate-claims`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<ClaimValidateResponse>(resp);
}

export async function renderMaskedMaster(
  jobId: string,
  params: {
    regions: MaskRegion[];
    use_stage2_audio: boolean;
    default_method?: MaskMethod | null;
    subtitle?: SubtitleBurnConfig;
    overlay?: MarketingOverlayConfig;
    smart_crop_edge_watermarks?: boolean;
  }
): Promise<MaskRenderResponse> {
  const resp = await fetch(`/api/masking/${encodeURIComponent(jobId)}/render`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<MaskRenderResponse>(resp);
}

export async function getOpenCutHealth(): Promise<OpenCutHealthResponse> {
  const resp = await fetch("/api/opencut/health");
  return parseJsonOrThrow<OpenCutHealthResponse>(resp);
}

export async function getStage4State(jobId: string): Promise<Stage4StateResponse> {
  const resp = await fetch(`/api/opencut/${encodeURIComponent(jobId)}/state`);
  return parseJsonOrThrow<Stage4StateResponse>(resp);
}

export async function launchOpenCut(
  jobId: string,
  params: { auto_start?: boolean; source_artifact?: "auto" | "master" | "dubbed" | "source" } = {}
): Promise<OpenCutLaunchResponse> {
  const resp = await fetch(`/api/opencut/${encodeURIComponent(jobId)}/launch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<OpenCutLaunchResponse>(resp);
}

export async function finalizeStage4(
  jobId: string,
  source: "master" | "opencut_export" = "master"
): Promise<Stage4FinalizeResponse> {
  const resp = await fetch(`/api/opencut/${encodeURIComponent(jobId)}/finalize`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source }),
  });
  return parseJsonOrThrow<Stage4FinalizeResponse>(resp);
}

export async function importOpenCutUpload(
  jobId: string,
  file: File
): Promise<Stage4FinalizeResponse> {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch(`/api/opencut/${encodeURIComponent(jobId)}/import-upload`, {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<Stage4FinalizeResponse>(resp);
}

export async function importOpenCutPath(
  jobId: string,
  filePath: string
): Promise<Stage4FinalizeResponse> {
  const resp = await fetch(`/api/opencut/${encodeURIComponent(jobId)}/import-path`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file_path: filePath }),
  });
  return parseJsonOrThrow<Stage4FinalizeResponse>(resp);
}

export async function getStage5State(jobId: string): Promise<Stage5StateResponse> {
  const resp = await fetch(`/api/variants/${encodeURIComponent(jobId)}/state`);
  return parseJsonOrThrow<Stage5StateResponse>(resp);
}

export async function detectJobScenes(
  jobId: string,
  params: { force_redetect?: boolean; threshold?: number } = {}
): Promise<SceneDetectionResponse> {
  const resp = await fetch(`/api/variants/${encodeURIComponent(jobId)}/detect-scenes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<SceneDetectionResponse>(resp);
}

export async function generateVariants(
  jobId: string,
  params: {
    count: number;
    target_language: string;
    voice_id: string;
    rate?: string;
    keep_bgm: boolean;
    bgm_volume: number;
    enable_visual_variations: boolean;
    enable_anti_fingerprint?: boolean;
    tiktok_goal?: TikTokGoal;
    product_cta_hint?: string;
    append: boolean;
  }
): Promise<VariantGenerateResponse> {
  const resp = await fetch(`/api/variants/${encodeURIComponent(jobId)}/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return parseJsonOrThrow<VariantGenerateResponse>(resp);
}

export async function getTikTokPublishKit(
  jobId: string,
  goal: TikTokGoal = "growth_follow",
  productCtaHint = ""
): Promise<TikTokPublishKitResponse> {
  const qs = new URLSearchParams({ goal });
  if (productCtaHint.trim()) {
    qs.set("product_cta_hint", productCtaHint.trim());
  }
  const resp = await fetch(`/api/variants/${encodeURIComponent(jobId)}/tiktok-kit?${qs.toString()}`);
  return parseJsonOrThrow<TikTokPublishKitResponse>(resp);
}

export async function downloadVariantsBatch(
  jobId: string,
  variantIds: string[],
  asZip = false
): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetch(`/api/variants/${encodeURIComponent(jobId)}/download-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ variant_ids: variantIds, as_zip: asZip }),
  });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  const disp = resp.headers.get("content-disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : asZip || variantIds.length > 1 ? `${jobId}_variants.zip` : `${jobId}_variant.mp4`;
  const blob = await resp.blob();
  return { blob, filename };
}

export async function deleteVariant(jobId: string, variantId: string): Promise<void> {
  const resp = await fetch(
    `/api/variants/${encodeURIComponent(jobId)}/${encodeURIComponent(variantId)}`,
    { method: "DELETE" }
  );
  await parseJsonOrThrow<{ deleted: boolean }>(resp);
}

export async function getSystemSettings(): Promise<SystemSettingsResponse> {
  const resp = await fetch("/api/system/settings");
  return parseJsonOrThrow<SystemSettingsResponse>(resp);
}

export async function updateSystemSettings(
  payload: SystemSettingsPayload
): Promise<SystemSettingsResponse> {
  const resp = await fetch("/api/system/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<SystemSettingsResponse>(resp);
}

export async function openOutputFolder(jobId?: string): Promise<OpenFolderResponse> {
  const resp = await fetch("/api/system/open-folder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(jobId ? { job_id: jobId } : {}),
  });
  return parseJsonOrThrow<OpenFolderResponse>(resp);
}

export async function openExternalUrl(url: string): Promise<{ opened: boolean; url: string }> {
  const resp = await fetch("/api/system/open-url", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
  return parseJsonOrThrow<{ opened: boolean; url: string }>(resp);
}

export async function startBatchPipeline(payload: BatchStartPayload): Promise<BatchRunRecord> {
  const resp = await fetch("/api/batch/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<BatchRunRecord>(resp);
}

export async function getBatchStatus(batchId: string): Promise<BatchRunRecord> {
  const resp = await fetch(`/api/batch/${encodeURIComponent(batchId)}`);
  return parseJsonOrThrow<BatchRunRecord>(resp);
}

export async function cancelBatchPipeline(batchId: string): Promise<BatchRunRecord> {
  const resp = await fetch(`/api/batch/${encodeURIComponent(batchId)}/cancel`, {
    method: "POST",
  });
  return parseJsonOrThrow<BatchRunRecord>(resp);
}

export async function getTikTokStatus(): Promise<TikTokAccountStatusResponse> {
  const resp = await fetch("/api/tiktok/status");
  return parseJsonOrThrow<TikTokAccountStatusResponse>(resp);
}

export async function startTikTokLogin(): Promise<TikTokAccountStatusResponse> {
  const resp = await fetch("/api/tiktok/login", { method: "POST" });
  return parseJsonOrThrow<TikTokAccountStatusResponse>(resp);
}

export async function logoutTikTok(): Promise<TikTokAccountStatusResponse> {
  const resp = await fetch("/api/tiktok/logout", { method: "POST" });
  return parseJsonOrThrow<TikTokAccountStatusResponse>(resp);
}

export async function preflightTikTokVideo(
  jobId: string,
  relativePath: string
): Promise<TikTokVideoPreflight> {
  const qs = new URLSearchParams({ job_id: jobId, relative_path: relativePath });
  const resp = await fetch(`/api/tiktok/preflight?${qs.toString()}`);
  return parseJsonOrThrow<TikTokVideoPreflight>(resp);
}

export async function publishVideoToTikTok(
  payload: TikTokPublishRequest
): Promise<TikTokPublishTaskRecord> {
  const resp = await fetch("/api/tiktok/publish", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<TikTokPublishTaskRecord>(resp);
}

export async function getTikTokPublishTask(publishId: string): Promise<TikTokPublishTaskRecord> {
  const resp = await fetch(`/api/tiktok/publish/${encodeURIComponent(publishId)}`);
  return parseJsonOrThrow<TikTokPublishTaskRecord>(resp);
}

export async function openTikTokStudioFallback(
  jobId: string,
  relativePath: string
): Promise<TikTokOpenStudioResponse> {
  const resp = await fetch("/api/tiktok/open-studio", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ job_id: jobId, relative_path: relativePath }),
  });
  return parseJsonOrThrow<TikTokOpenStudioResponse>(resp);
}
