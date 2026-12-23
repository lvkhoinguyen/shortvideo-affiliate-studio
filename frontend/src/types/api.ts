export type Platform =
  | "youtube"
  | "douyin"
  | "bilibili"
  | "facebook_ads"
  | "instagram"
  | "pinterest"
  | "pexels"
  | "pixabay"
  | "coverr"
  | "mixkit"
  | "peertube"
  | "tiktok"
  | "xiaohongshu"
  | "facebook_reels"
  | "vimeo"
  | "x_twitter";
export type JobPlatform = Platform | "local";
export type ReviewStatus = "pending" | "approved" | "rejected";
export type FbAdType = "all" | "political_and_issue_ads";
export type FbSortBy = "relevance" | "total_impressions";

export interface VideoMeta {
  width: number;
  height: number;
  duration: number;
  fps: number;
  video_codec: string;
  audio_codec: string | null;
  pix_fmt: string | null;
  size_bytes: number;
  aspect_ratio: number;
  is_vertical_9_16: boolean;
  is_short: boolean;
  has_faststart: boolean | null;
}

export interface UnifiedVideoItem {
  id: string;
  platform: Platform;
  title: string;
  url: string;
  preview_url: string | null;
  thumbnail: string;
  channel: string;
  channel_url: string;
  duration: number;
  duration_formatted: string;
  width: number | null;
  height: number | null;
  aspect_ratio: number | null;
  is_vertical: boolean;
  will_auto_crop_9_16?: boolean;
  views: number | null;
  views_formatted: string;
  upload_date: string;
  raw_meta: Record<string, unknown>;
}

export interface PlatformStatus {
  ok: boolean;
  count: number;
  mode: string;
  warning: string | null;
}

export interface SearchCollectionItem {
  item: UnifiedVideoItem;
  review_status: ReviewStatus;
  note: string;
  added_at: string;
  job_id: string | null;
}

export interface SearchCollectionRecord {
  collection_id: string;
  topic: string;
  query: string;
  cn_query_used?: string | null;
  platforms: Platform[];
  country: string;
  fb_ad_type: FbAdType;
  fb_sort_by: FbSortBy;
  created_at: string;
  updated_at: string;
  platform_status: Partial<Record<Platform, PlatformStatus>>;
  items: SearchCollectionItem[];
}

export interface SearchCollectionSummary {
  collection_id: string;
  topic: string;
  query: string;
  created_at: string;
  updated_at: string;
  platforms: Platform[];
  total_count: number;
  pending_count: number;
  approved_count: number;
  rejected_count: number;
  downloaded_count: number;
}

export interface SearchResponse {
  query: string;
  effective_search_query?: string | null;
  cn_query_used?: string | null;
  total: number;
  items: UnifiedVideoItem[];
  platform_status: Partial<Record<Platform, PlatformStatus>>;
  collection_id?: string | null;
  collection?: SearchCollectionRecord | null;
}

export interface ImageAnalysisResponse {
  product_name: string;
  category: string;
  visual_features: string[];
  search_keywords: string[];
  suggested_hashtags: string[];
  recommended_query: string;
}

export interface JobRecord {
  job_id: string;
  created_at: string;
  updated_at: string;
  status: string;
  current_stage: string;
  source_item: (Omit<UnifiedVideoItem, "platform"> & { platform: JobPlatform }) | null;
  probe_meta: VideoMeta | null;
  artifacts: Record<string, string>;
  stage_hashes: Record<string, string>;
}

export interface SelectVideoResponse {
  job_id: string;
  job: JobRecord;
  probe_meta: VideoMeta;
  video_url: string;
}

export interface HealthStatus {
  status: string;
  ffmpeg_ok: boolean;
  ffprobe_ok: boolean;
  ffmpeg_path: string | null;
  ffprobe_path: string | null;
  gemini_configured: boolean;
  elevenlabs_configured?: boolean;
  meta_token_configured: boolean;
}

export type Gender = "male" | "female";
export type AudioMode = "keep_bgm" | "mute_original";

export interface VoiceOption {
  short_name: string;
  friendly_name: string;
  locale: string;
  language_code: string;
  gender: Gender;
  provider?: string;
}

export interface LanguageOption {
  code: string;
  name: string;
  native_name: string;
  default_male_voice: string;
  default_female_voice: string;
}

export interface SpeakerProfile {
  speaker_id: string;
  label: string;
  gender: Gender;
  median_f0_hz: number | null;
  gender_confidence: number;
  voice_id: string;
  rate: string;
  pitch: string;
  segment_count: number;
}

export interface TranscriptSegment {
  id: number;
  start: number;
  end: number;
  speaker_id: string;
  text: string;
  translated_text: string;
}

export interface AsrResult {
  job_id: string;
  source_language: string;
  asr_engine: string;
  diarization_engine: string;
  duration: number;
  speakers: SpeakerProfile[];
  segments: TranscriptSegment[];
  asr_hash: string;
  cached: boolean;
}

export interface TranslateResponse {
  job_id: string;
  source_language: string;
  target_language: string;
  translator_engine: string;
  speakers: SpeakerProfile[];
  segments: TranscriptSegment[];
  cached: boolean;
}

export interface SeparateAudioResponse {
  job_id: string;
  engine_used: string;
  bgm_url: string;
  vocals_url: string;
  cached: boolean;
}

export interface CacheReport {
  asr_cached: boolean;
  bgm_cached: boolean;
  tts_segments_reused: number;
  tts_segments_generated: number;
}

export interface DubRenderResponse {
  job_id: string;
  job: JobRecord;
  dubbed_video_url: string;
  audio_final_url: string;
  bgm_url: string | null;
  probe_meta: VideoMeta;
  cache_report: CacheReport;
}

export interface Stage2StateResponse {
  job_id: string;
  asr: AsrResult | null;
  target_language: string;
  audio_mode: AudioMode;
  bgm_volume: number;
  bgm_ducking: boolean;
  speakers: SpeakerProfile[];
  segments: TranscriptSegment[];
  has_bgm: boolean;
  bgm_url: string | null;
  has_dubbed: boolean;
  dubbed_video_url: string | null;
  dubbed_meta: VideoMeta | null;
}

export interface ClaimViolation {
  segment_id: number;
  field: string;
  matched: string;
  reason: string;
  severity: "block" | "warn";
  suggestion: string;
}

export interface ClaimValidateResponse {
  is_clean: boolean;
  violations: ClaimViolation[];
  cleaned_segments: TranscriptSegment[];
  rewrite_engine: string;
}

export type RegionKind = "hardsub" | "watermark" | "manual";
export type MaskMethod = "boxblur" | "delogo" | "drawbox" | "inpaint";
export type SubtitleStyle =
  | "classic_box"
  | "outline_bold"
  | "karaoke_highlight"
  | "tiktok_pop"
  | "minimal_clean"
  | "science_yellow";
export type SubtitlePosition = "bottom" | "middle" | "top";
export type CornerPosition = "top_left" | "top_right" | "bottom_left" | "bottom_right";
export type CenterPosition = "top_center" | "bottom_center";

export interface SubtitleBurnConfig {
  enabled: boolean;
  style: SubtitleStyle;
  position: SubtitlePosition;
  target_language: string;
  font_scale: number;
}

export interface MarketingOverlayConfig {
  watermark_text: string;
  watermark_position: CornerPosition;
  price_badge_text: string;
  price_badge_position: CornerPosition;
  social_proof_text: string;
  social_proof_position: CenterPosition;
}

export interface MaskRegion {
  id: string;
  kind: RegionKind;
  label: string;
  x: number;
  y: number;
  w: number;
  h: number;
  norm_x: number;
  norm_y: number;
  norm_w: number;
  norm_h: number;
  always_on: boolean;
  start_time: number;
  end_time: number;
  method: MaskMethod;
  blur_strength: number;
  fill_color: string;
  enabled: boolean;
  sample_texts: string[];
  hit_count: number;
  confidence: number;
}

export interface MaskDetectResponse {
  job_id: string;
  video_width: number;
  video_height: number;
  duration: number;
  frames_scanned: number;
  ocr_engine: string;
  preview_frame_url: string;
  regions: MaskRegion[];
  cached: boolean;
}

export interface MaskRenderResponse {
  job_id: string;
  job: JobRecord;
  master_video_url: string;
  probe_meta: VideoMeta;
  regions_applied: number;
  audio_source: string;
  subtitle_burned?: boolean;
  overlays_applied?: number;
}

export interface Stage3StateResponse {
  job_id: string;
  video_width: number;
  video_height: number;
  duration: number;
  has_mask_regions: boolean;
  preview_frame_url: string | null;
  regions: MaskRegion[];
  has_stage2_audio: boolean;
  has_master: boolean;
  master_video_url: string | null;
  master_meta: VideoMeta | null;
  available_subtitle_languages?: string[];
  has_subtitles?: boolean;
}

export interface OpenCutHealthResponse {
  running: boolean;
  url: string;
  health_endpoint: string | null;
  opencut_dir_configured: boolean;
  opencut_dir_exists: boolean;
  message: string;
}

export interface OpenCutLaunchResponse {
  ok: boolean;
  running: boolean;
  started_new_process: boolean;
  editor_url: string | null;
  import_path: string;
  sidecar_created: boolean;
  probe_meta: VideoMeta;
  message: string;
}

export interface Stage4FinalizeResponse {
  job_id: string;
  job: JobRecord;
  stage5_input: string;
  stage5_video_url: string;
  probe_meta: VideoMeta;
}

export interface Stage4StateResponse {
  job_id: string;
  has_master: boolean;
  master_video_url: string | null;
  master_meta: VideoMeta | null;
  has_opencut_export: boolean;
  opencut_export_url: string | null;
  opencut_export_meta: VideoMeta | null;
  active_stage5_input: string | null;
  active_stage5_url: string | null;
  opencut_health: OpenCutHealthResponse;
}

export interface SceneShot {
  scene_id: number;
  start: number;
  end: number;
  duration: number;
  role_hint: "hook" | "body" | "cta";
  transcript_snippet: string;
  thumbnail_url: string | null;
}

export interface SceneDetectionResponse {
  job_id: string;
  source_video: string;
  duration: number;
  detection_method: string;
  scenes: SceneShot[];
  cached: boolean;
}

export interface VariantScriptSegment {
  scene_id: number;
  role: string;
  text: string;
}

export type TikTokGoal = "growth_follow" | "affiliate_review" | "balanced";

export interface OriginalityCheckItem {
  key: string;
  label: string;
  passed: boolean;
  points: number;
  max_points: number;
  detail: string;
}

export interface TikTokPublishKitResponse {
  job_id: string;
  tiktok_goal: TikTokGoal;
  topic: string;
  originality_score: number;
  originality_level: string;
  checklist: OriginalityCheckItem[];
  hook_titles: string[];
  caption: string;
  hashtags: string[];
  pinned_comment: string;
  growth_tips: string[];
  variant_captions: Record<string, string>;
}

export interface VariantItem {
  variant_id: string;
  filename: string;
  video_url: string;
  strategy: string;
  title: string;
  scene_order: number[];
  script_segments: VariantScriptSegment[];
  visual_preset: string;
  planner_engine: string;
  probe_meta: VideoMeta;
  created_at: string;
  originality_score?: number;
  tiktok_caption?: string;
  tiktok_hashtags?: string[];
}

export interface VariantGenerateResponse {
  job_id: string;
  scenes_cached: boolean;
  planner_engine: string;
  generated_count: number;
  variants: VariantItem[];
}

export interface Stage5StateResponse {
  job_id: string;
  master_input_name: string | null;
  master_video_url: string | null;
  master_meta: VideoMeta | null;
  has_bgm: boolean;
  default_target_language: string;
  default_voice_id: string;
  scenes: SceneShot[];
  variants: VariantItem[];
}

export interface SystemSettingsPayload {
  gemini_api_key: string;
  gemini_base_url: string;
  gemini_model: string;
  groq_api_key: string;
  elevenlabs_api_key: string;
  elevenlabs_model: string;
  meta_ad_access_token: string;
  meta_ad_country: string;
  pexels_api_key: string;
  pixabay_api_key: string;
  douyin_cookie: string;
  bilibili_cookie: string;
  instagram_cookie: string;
  pinterest_cookie: string;
  tiktok_cookie: string;
  xiaohongshu_cookie: string;
  opencut_url: string;
  opencut_dir: string;
  whisper_model: string;
  ollama_base_url: string;
  ollama_model: string;
  ollama_vision_model: string;
  data_dir: string;
}

export interface SystemSettingsResponse extends SystemSettingsPayload {
  env_file_path: string;
  jobs_dir_path: string;
  ffmpeg_ok: boolean;
  ffprobe_ok: boolean;
}

export interface OpenFolderResponse {
  opened: boolean;
  path: string;
}

export type BatchItemStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type BatchRunStatus = "running" | "completed" | "completed_with_errors" | "cancelled";

export interface BatchStartPayload {
  collection_id?: string | null;
  items: UnifiedVideoItem[];
  approve_in_collection?: boolean;
  max_stage: number;
  target_language: string;
  audio_mode: AudioMode;
  bgm_volume: number;
  bgm_ducking: boolean;
  auto_detect_masks: boolean;
  mask_method: MaskMethod;
  smart_crop_edge_watermarks?: boolean;
  variant_count: number;
  enable_visual_variations: boolean;
  affiliate_mode?: boolean;
  product_name?: string;
  product_usp?: string;
  product_price?: string;
  product_cta_hint?: string;
  burn_subtitles?: boolean;
  subtitle_style?: SubtitleStyle;
  enable_affiliate_overlay?: boolean;
}

export interface BatchItemProgress {
  key: string;
  platform: Platform;
  item_id: string;
  title: string;
  status: BatchItemStatus;
  current_stage: string;
  detail?: string | null;
  job_id: string | null;
  variants_count: number;
  error: string | null;
}

export interface BatchRunRecord {
  batch_id: string;
  collection_id: string | null;
  created_at: string;
  updated_at: string;
  status: BatchRunStatus;
  max_stage: number;
  cancel_requested: boolean;
  total_count: number;
  completed_count: number;
  failed_count: number;
  current_index: number;
  items: BatchItemProgress[];
}

export type OutputVideoKind = "variant" | "master" | "dubbed";

export interface OutputVideoItem {
  output_id: string;
  job_id: string;
  job_title: string;
  platform: string;
  kind: OutputVideoKind;
  label: string;
  title: string;
  filename: string;
  relative_path: string;
  video_url: string;
  download_url: string;
  download_zip_url?: string | null;
  size_bytes: number;
  duration?: number | null;
  width?: number | null;
  height?: number | null;
  created_at: string;
  strategy: string;
  visual_preset: string;
  originality_score?: number | null;
  tiktok_caption: string;
  tiktok_hashtags: string[];
  tiktok_ready?: boolean;
  published_to_tiktok?: boolean;
  last_published_at?: string | null;
  topic?: string;
  collection_id?: string | null;
  thumbnail_url?: string | null;
  source_key?: string;
  is_final_output?: boolean;
}

export interface OutputTopicSummary {
  topic: string;
  count: number;
  variant_count: number;
  published_count: number;
}

export interface OutputLibraryResponse {
  total: number;
  variant_count: number;
  master_count: number;
  dubbed_count: number;
  jobs_dir_path: string;
  items: OutputVideoItem[];
  topics?: OutputTopicSummary[];
}

export type TikTokPrivacy = "public" | "friends" | "private";
export type TikTokPublishMode = "auto_post" | "prefill_review";
export type TikTokPublishStatus =
  | "queued"
  | "validating"
  | "launching_browser"
  | "login_required"
  | "uploading"
  | "filling_caption"
  | "awaiting_user_post"
  | "posting"
  | "published"
  | "failed";

export interface TikTokVideoPreflight {
  ready: boolean;
  warnings: string[];
  errors: string[];
  width?: number | null;
  height?: number | null;
  duration?: number | null;
  size_bytes: number;
  video_codec: string;
  audio_codec?: string | null;
  has_faststart: boolean;
}

export interface TikTokPublishRequest {
  job_id: string;
  relative_path: string;
  caption: string;
  privacy: TikTokPrivacy;
  mode: TikTokPublishMode;
}

export interface TikTokPublishTaskRecord {
  publish_id: string;
  job_id: string;
  relative_path: string;
  filename: string;
  caption: string;
  privacy: TikTokPrivacy;
  mode: TikTokPublishMode;
  status: TikTokPublishStatus;
  detail: string;
  error?: string | null;
  created_at: string;
  updated_at: string;
  published_at?: string | null;
}

export interface TikTokAccountStatusResponse {
  connected: boolean;
  account_name: string;
  last_login_at?: string | null;
  playwright_available: boolean;
  chromium_installed: boolean;
  profile_path: string;
  login_in_progress: boolean;
  login_message: string;
  active_publish?: TikTokPublishTaskRecord | null;
  recent_publishes: TikTokPublishTaskRecord[];
}

export interface TikTokOpenStudioResponse {
  opened_browser: boolean;
  opened_folder: boolean;
  file_path: string;
  studio_url: string;
}
