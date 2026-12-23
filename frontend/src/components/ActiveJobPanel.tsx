import { ArrowRight, CheckCircle2, Film, ShieldCheck } from "lucide-react";
import type { JobRecord } from "../types/api";

interface ActiveJobPanelProps {
  job: JobRecord | null;
  onProceedStage2?: () => void;
}

export function ActiveJobPanel({ job, onProceedStage2 }: ActiveJobPanelProps) {
  if (!job || !job.probe_meta) return null;
  const meta = job.probe_meta;
  const videoUrl = `/api/jobs/${encodeURIComponent(job.job_id)}/media/source.mp4`;

  return (
    <div className="rounded-xl border border-[#10B981]/35 bg-[#1A1D24] p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
          <h2 className="text-sm font-semibold text-[#F4F5F7]">
            Job sẵn sàng: <span className="font-mono text-[#10B981]">{job.job_id}</span>
          </h2>
        </div>
        <span className="inline-flex items-center gap-1 rounded-full border border-[#10B981]/30 bg-[#10B981]/10 px-2.5 py-0.5 font-mono text-[11px] text-[#10B981]">
          <ShieldCheck className="h-3.5 w-3.5" />
          ffprobe 9:16 Verified
        </span>
      </div>

      <div className="flex flex-col gap-4 sm:flex-row">
        <div className="w-full shrink-0 overflow-hidden rounded-lg border border-white/[0.08] bg-[#0D0E11] sm:w-40">
          <video
            key={videoUrl}
            src={videoUrl}
            controls
            playsInline
            className="aspect-[9/16] w-full object-contain"
          />
        </div>

        <div className="flex min-w-0 flex-1 flex-col justify-between gap-3">
          <div className="min-w-0">
            <p className="break-words text-sm font-semibold text-[#F4F5F7]">
              {job.source_item?.title || "source.mp4"}
            </p>
            <p className="mt-1 break-all text-xs text-[#8E95A5]">
              Lưu tại: <code className="break-all text-[#F4F5F7]">data/jobs/{job.job_id}/source.mp4</code>
            </p>

            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              <span className="rounded-md border border-white/[0.08] bg-[#222630] px-2.5 py-1 font-mono text-[#F4F5F7]">
                {meta.width}x{meta.height} ({meta.aspect_ratio})
              </span>
              <span className="rounded-md border border-white/[0.08] bg-[#222630] px-2.5 py-1 font-mono text-[#F4F5F7]">
                {meta.duration}s &bull; {meta.fps} fps
              </span>
              <span className="rounded-md border border-[#FF5A36]/30 bg-[#FF5A36]/10 px-2.5 py-1 font-mono text-[#FFB4A3]">
                {meta.video_codec.toUpperCase()} / {meta.pix_fmt}
              </span>
              <span className="rounded-md border border-white/[0.08] bg-[#222630] px-2.5 py-1 font-mono text-[#8E95A5]">
                {meta.audio_codec ? meta.audio_codec.toUpperCase() : "NO AUDIO"}
              </span>
              {meta.has_faststart && (
                <span className="rounded-md border border-[#10B981]/30 bg-[#10B981]/10 px-2.5 py-1 font-mono text-[#10B981]">
                  +faststart
                </span>
              )}
            </div>
          </div>

          <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.08] bg-[#14161B] px-3.5 py-2.5 text-xs text-[#8E95A5]">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <Film className="h-4 w-4 shrink-0 text-[#FF5A36]" />
              <span className="min-w-0">
                Stage 1 hoàn tất. Chuyển sang Stage 2 để dịch, phân biệt người nói &amp; lồng tiếng.
              </span>
            </div>
            {onProceedStage2 && (
              <button
                type="button"
                onClick={onProceedStage2}
                className="studio-btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
              >
                Tiếp tục Stage 2
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
