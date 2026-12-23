import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  FolderOpen,
  KeyRound,
  Loader2,
  Save,
  SlidersHorizontal,
  X,
} from "lucide-react";
import {
  getSystemSettings,
  openOutputFolder,
  updateSystemSettings,
} from "../api/client";
import type { SystemSettingsPayload, SystemSettingsResponse } from "../types/api";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

const EMPTY_FORM: SystemSettingsPayload = {
  gemini_api_key: "",
  gemini_base_url: "",
  gemini_model: "",
  groq_api_key: "",
  elevenlabs_api_key: "",
  elevenlabs_model: "eleven_flash_v2_5",
  meta_ad_access_token: "",
  meta_ad_country: "VN",
  pexels_api_key: "",
  pixabay_api_key: "",
  douyin_cookie: "",
  bilibili_cookie: "",
  instagram_cookie: "",
  pinterest_cookie: "",
  tiktok_cookie: "",
  xiaohongshu_cookie: "",
  opencut_url: "http://localhost:3000",
  opencut_dir: "",
  whisper_model: "small",
  ollama_base_url: "http://127.0.0.1:11434",
  ollama_model: "qwen2.5:1.5b",
  ollama_vision_model: "qwen3-vl:2b-instruct",
  data_dir: "data",
};

export function SettingsModal({ open, onClose, onSaved }: SettingsModalProps) {
  const [form, setForm] = useState<SystemSettingsPayload>(EMPTY_FORM);
  const [meta, setMeta] = useState<SystemSettingsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showSecrets, setShowSecrets] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setStatusMsg(null);
    setErrorMsg(null);
    void getSystemSettings()
      .then((res) => {
        setMeta(res);
        setForm({
          gemini_api_key: res.gemini_api_key,
          gemini_base_url: res.gemini_base_url || "",
          gemini_model: res.gemini_model || "",
          groq_api_key: res.groq_api_key,
          elevenlabs_api_key: res.elevenlabs_api_key || "",
          elevenlabs_model: res.elevenlabs_model || "eleven_flash_v2_5",
          meta_ad_access_token: res.meta_ad_access_token,
          meta_ad_country: res.meta_ad_country || "VN",
          pexels_api_key: res.pexels_api_key || "",
          pixabay_api_key: res.pixabay_api_key || "",
          douyin_cookie: res.douyin_cookie,
          bilibili_cookie: res.bilibili_cookie,
          instagram_cookie: res.instagram_cookie || "",
          pinterest_cookie: res.pinterest_cookie || "",
          tiktok_cookie: res.tiktok_cookie || "",
          xiaohongshu_cookie: res.xiaohongshu_cookie || "",
          opencut_url: res.opencut_url || "http://localhost:3000",
          opencut_dir: res.opencut_dir,
          whisper_model: res.whisper_model || "small",
          ollama_base_url: res.ollama_base_url || "http://127.0.0.1:11434",
          ollama_model: res.ollama_model || "qwen2.5:1.5b",
          ollama_vision_model: res.ollama_vision_model ?? "qwen3-vl:2b-instruct",
          data_dir: res.data_dir || "data",
        });
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : "Không tải được cấu hình .env.");
      })
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await updateSystemSettings(form);
      setMeta(updated);
      setStatusMsg("Đã lưu trực tiếp vào .env và áp dụng ngay cho Desktop Studio.");
      onSaved?.();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không lưu được cài đặt.");
    } finally {
      setSaving(false);
    }
  };

  const secretType = showSecrets ? "text" : "password";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-white/12 bg-[#1A1D24] shadow-[0_16px_48px_rgba(0,0,0,0.65)]">
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#14161B] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#FF5A36]/15 text-[#FF5A36]">
              <SlidersHorizontal className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-[#F4F5F7]">
                Cài đặt API Key, Cookie &amp; Đường dẫn Desktop (.env)
              </h2>
              <p className="font-mono text-[11px] text-[#8E95A5]">
                {meta?.env_file_path || ".env"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setShowSecrets((s) => !s)}
              className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs"
            >
              {showSecrets ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              {showSecrets ? "Ẩn key" : "Hiện key"}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-[#8E95A5] hover:bg-white/[0.06] hover:text-[#F4F5F7]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <form onSubmit={(e) => void handleSave(e)} className="flex min-h-0 flex-1 flex-col">
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
          {loading ? (
            <div className="flex items-center justify-center py-12 text-xs text-[#8E95A5]">
              <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#FF5A36]" />
              Đang đọc cấu hình hiện tại...
            </div>
          ) : (
            <>
              {errorMsg && (
                <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                  {errorMsg}
                </div>
              )}
              {statusMsg && (
                <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
                  <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
                  <span>{statusMsg}</span>
                </div>
              )}

              <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#14161B] p-4">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#8E95A5]">
                  <KeyRound className="h-3.5 w-3.5 text-[#FF5A36]" />
                  AI Models &amp; Ads API
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">GEMINI_API_KEY (Vision &amp; Storyboard)</span>
                    <input
                      type={secretType}
                      value={form.gemini_api_key}
                      onChange={(e) => setForm({ ...form, gemini_api_key: e.target.value })}
                      placeholder="AIza... hoặc sk-ant-..."
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">GROQ_API_KEY (Llama Storyboard Fallback)</span>
                    <input
                      type={secretType}
                      value={form.groq_api_key}
                      onChange={(e) => setForm({ ...form, groq_api_key: e.target.value })}
                      placeholder="gsk_..."
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">GEMINI_BASE_URL (Proxy URL, tùy chọn)</span>
                    <input
                      type="text"
                      value={form.gemini_base_url}
                      onChange={(e) => setForm({ ...form, gemini_base_url: e.target.value })}
                      placeholder="https://1gw.gwai.cloud (để trống nếu dùng Google AIza)"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">GEMINI_MODEL (Tùy chọn)</span>
                    <input
                      type="text"
                      value={form.gemini_model}
                      onChange={(e) => setForm({ ...form, gemini_model: e.target.value })}
                      placeholder="gemini-4-neon hoặc gemini-2.5-flash"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">META_AD_ACCESS_TOKEN</span>
                    <input
                      type={secretType}
                      value={form.meta_ad_access_token}
                      onChange={(e) => setForm({ ...form, meta_ad_access_token: e.target.value })}
                      placeholder="Tùy chọn (có Playwright fallback)"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)] gap-2">
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8E95A5]">META_AD_COUNTRY</span>
                      <input
                        type="text"
                        value={form.meta_ad_country}
                        onChange={(e) => setForm({ ...form, meta_ad_country: e.target.value })}
                        placeholder="VN"
                        className="studio-input h-[34px] w-full px-3 py-1.5 font-mono text-xs uppercase"
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="truncate text-[#8E95A5]">WHISPER_MODEL</span>
                      <select
                        value={form.whisper_model}
                        onChange={(e) => setForm({ ...form, whisper_model: e.target.value })}
                        className="studio-input h-[34px] w-full px-2.5 py-1.5 font-mono text-xs"
                      >
                        <option value="tiny">tiny</option>
                        <option value="base">base</option>
                        <option value="small">small (Khuyên dùng)</option>
                        <option value="medium">medium</option>
                      </select>
                    </label>
                  </div>
                </div>
              </div>

              <div className="space-y-3 rounded-xl border border-sky-500/25 bg-[#14161B] p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-sky-300">
                  AI Local Miễn Phí (Ollama · Không cần API Key)
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">OLLAMA_BASE_URL</span>
                    <input
                      type="text"
                      value={form.ollama_base_url}
                      onChange={(e) => setForm({ ...form, ollama_base_url: e.target.value })}
                      placeholder="http://127.0.0.1:11434"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">OLLAMA_MODEL</span>
                    <select
                      value={form.ollama_model}
                      onChange={(e) => setForm({ ...form, ollama_model: e.target.value })}
                      className="studio-input h-[34px] w-full px-2.5 py-1.5 font-mono text-xs"
                    >
                      <option value="qwen2.5:0.5b">qwen2.5:0.5b (Siêu nhẹ · ~400MB)</option>
                      <option value="qwen2.5:1.5b">qwen2.5:1.5b (Khuyên dùng máy vừa · ~1GB)</option>
                      <option value="qwen2.5:3b">qwen2.5:3b (Thông minh hơn · ~2GB)</option>
                    </select>
                  </label>
                  <label className="space-y-1 text-xs sm:col-span-2">
                    <span className="text-[#8E95A5]">OLLAMA_VISION_MODEL (Soi khung hình để chống che sai UI / chữ tiêu đề / logo giả)</span>
                    <select
                      value={form.ollama_vision_model}
                      onChange={(e) => setForm({ ...form, ollama_vision_model: e.target.value })}
                      className="studio-input h-[34px] w-full px-2.5 py-1.5 font-mono text-xs"
                    >
                      <option value="qwen3-vl:2b-instruct">qwen3-vl:2b-instruct (Vision AI soi khung hình · Nhẹ ~1.8GB · Khuyên dùng)</option>
                      <option value="qwen2.5vl:3b">qwen2.5vl:3b (Vision AI ~3.2GB)</option>
                      <option value="">Tắt Vision AI (chỉ dùng quy tắc + Text LLM)</option>
                    </select>
                  </label>
                </div>
                <p className="text-[11px] leading-snug text-[#8E95A5]">
                  Tự động dùng Ollama khi chưa nhập Gemini/Groq key để dịch ngữ cảnh TikTok tự nhiên hơn và soi trực tiếp khung hình ở Stage 3 trước khi che. Nếu tắt Ollama, hệ thống sẽ tự rơi về quy tắc + Google Translate miễn phí.
                </p>
              </div>

              <div className="space-y-3 rounded-xl border border-amber-500/25 bg-[#14161B] p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-amber-300">
                  ElevenLabs AI Voice (Tùy chọn · Giọng siêu tự nhiên cho TikTok)
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">ELEVENLABS_API_KEY</span>
                    <input
                      type={secretType}
                      value={form.elevenlabs_api_key}
                      onChange={(e) => setForm({ ...form, elevenlabs_api_key: e.target.value })}
                      placeholder="sk_... (để trống nếu dùng VieNeu offline miễn phí)"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">ELEVENLABS_MODEL</span>
                    <select
                      value={form.elevenlabs_model}
                      onChange={(e) => setForm({ ...form, elevenlabs_model: e.target.value })}
                      className="studio-input h-[34px] w-full px-2.5 py-1.5 font-mono text-xs"
                    >
                      <option value="eleven_flash_v2_5">eleven_flash_v2_5 (Khuyên dùng VI · Rẻ 50%)</option>
                      <option value="eleven_v3">eleven_v3 (Biểu cảm cao nhất)</option>
                      <option value="eleven_turbo_v2_5">eleven_turbo_v2_5</option>
                      <option value="eleven_multilingual_v2">eleven_multilingual_v2</option>
                    </select>
                  </label>
                </div>
                <p className="text-[11px] leading-snug text-[#8E95A5]">
                  Lưu ý bản quyền: gói Free (10.000 credit/tháng) chỉ dùng phi thương mại. Để chạy TikTok Shop Affiliate thương mại, hãy dùng gói Starter trở lên hoặc giữ mặc định <strong className="text-[#E3E5EA]">VieNeu-TTS offline</strong> miễn phí không giới hạn.
                </p>
              </div>

              <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#14161B] p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#8E95A5]">
                  Stock Video API Miễn Phí (Sạch chữ, không watermark)
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">PEXELS_API_KEY (pexels.com/api)</span>
                    <input
                      type={secretType}
                      value={form.pexels_api_key}
                      onChange={(e) => setForm({ ...form, pexels_api_key: e.target.value })}
                      placeholder="Miễn phí khi đăng ký Pexels API"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">PIXABAY_API_KEY (pixabay.com/api/docs)</span>
                    <input
                      type={secretType}
                      value={form.pixabay_api_key}
                      onChange={(e) => setForm({ ...form, pixabay_api_key: e.target.value })}
                      placeholder="Miễn phí khi đăng ký Pixabay API"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                </div>
              </div>

              <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#14161B] p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#8E95A5]">
                  Cookie Nguồn Video Mạng Xã Hội (Tùy chọn)
                </div>
                <div className="grid gap-3">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">DOUYIN_COOKIE</span>
                    <input
                      type={secretType}
                      value={form.douyin_cookie}
                      onChange={(e) => setForm({ ...form, douyin_cookie: e.target.value })}
                      placeholder="Dán cookie trình duyệt douyin.com nếu bị chặn tìm kiếm"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">BILIBILI_COOKIE (SESSDATA=...)</span>
                    <input
                      type={secretType}
                      value={form.bilibili_cookie}
                      onChange={(e) => setForm({ ...form, bilibili_cookie: e.target.value })}
                      placeholder="Giúp lấy chất lượng 1080p cao nhất từ Bilibili B站"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">PINTEREST_COOKIE (Tìm kiếm Pinterest)</span>
                    <input
                      type={secretType}
                      value={form.pinterest_cookie}
                      onChange={(e) => setForm({ ...form, pinterest_cookie: e.target.value })}
                      placeholder="Tùy chọn nếu tìm kiếm Pinterest bị chặn xác minh (dán link pin không cần)"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">INSTAGRAM_COOKIE (Reels riêng tư / giới hạn)</span>
                    <input
                      type={secretType}
                      value={form.instagram_cookie}
                      onChange={(e) => setForm({ ...form, instagram_cookie: e.target.value })}
                      placeholder="Tùy chọn nếu link Instagram Reels yêu cầu đăng nhập"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">TIKTOK_COOKIE (Tùy chọn cho link TikTok giới hạn)</span>
                    <input
                      type={secretType}
                      value={form.tiktok_cookie}
                      onChange={(e) => setForm({ ...form, tiktok_cookie: e.target.value })}
                      placeholder="Tùy chọn nếu tải link TikTok cần phiên đăng nhập"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">XIAOHONGSHU_COOKIE (Tùy chọn cho link 小红书 / RED)</span>
                    <input
                      type={secretType}
                      value={form.xiaohongshu_cookie}
                      onChange={(e) => setForm({ ...form, xiaohongshu_cookie: e.target.value })}
                      placeholder="Tùy chọn nếu link Xiaohongshu / xhslink.com yêu cầu đăng nhập"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                </div>
              </div>

              <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#14161B] p-4">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#8E95A5]">
                  OpenCut &amp; Thư mục Output
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">OPENCUT_URL</span>
                    <input
                      type="text"
                      value={form.opencut_url}
                      onChange={(e) => setForm({ ...form, opencut_url: e.target.value })}
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8E95A5]">OPENCUT_DIR (local path)</span>
                    <input
                      type="text"
                      value={form.opencut_dir}
                      onChange={(e) => setForm({ ...form, opencut_dir: e.target.value })}
                      placeholder="D:\OpenCut"
                      className="studio-input w-full px-3 py-2 font-mono text-xs"
                    />
                  </label>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-[#0E0F12] px-3 py-2 text-xs">
                  <div className="min-w-0">
                    <span className="text-[#8E95A5]">Thư mục lưu Job &amp; Video: </span>
                    <span className="font-mono text-[#F4F5F7]">{meta?.jobs_dir_path || "data/jobs"}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void openOutputFolder()}
                    className="studio-btn-ghost inline-flex items-center gap-1.5 px-2.5 py-1 text-xs"
                  >
                    <FolderOpen className="h-3.5 w-3.5 text-[#FF5A36]" />
                    Mở trong Explorer
                  </button>
                </div>
              </div>
            </>
          )}

          </div>

          <div className="flex shrink-0 items-center justify-end gap-2 border-t border-white/[0.08] bg-[#14161B] px-5 py-3">
            <button
              type="button"
              onClick={onClose}
              className="studio-btn-ghost px-4 py-2 text-xs"
            >
              Đóng
            </button>
            <button
              type="submit"
              disabled={loading || saving}
              className="studio-btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs disabled:opacity-50"
            >
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              Lưu cài đặt (.env)
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
