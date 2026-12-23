import type { VoiceOption } from "../types/api";

interface VoiceSelectOptionsProps {
  voices: VoiceOption[];
  currentVoiceId?: string;
}

function formatVoiceLabel(v: VoiceOption): string {
  const genderTag = v.gender === "male" ? "Nam" : "Nữ";
  const display =
    v.provider === "vieneu" ||
    v.provider === "vieneu_clone" ||
    v.provider === "elevenlabs" ||
    v.provider === "edge_style"
      ? v.friendly_name
      : v.short_name;
  return `[${genderTag}] ${display}`;
}

export function VoiceSelectOptions({ voices, currentVoiceId }: VoiceSelectOptionsProps) {
  const cloned = voices.filter((v) => v.provider === "vieneu_clone");
  const vieneu = voices.filter((v) => v.provider === "vieneu");
  const elevenlabs = voices.filter((v) => v.provider === "elevenlabs");
  const edgeStyle = voices.filter((v) => v.provider === "edge_style");
  const edge = voices.filter(
    (v) =>
      v.provider !== "vieneu" &&
      v.provider !== "vieneu_clone" &&
      v.provider !== "elevenlabs" &&
      v.provider !== "edge_style"
  );
  const hasCurrent = !currentVoiceId || voices.some((v) => v.short_name === currentVoiceId);

  return (
    <>
      {!hasCurrent && currentVoiceId && (
        <option value={currentVoiceId} className="bg-[#1A1D24] text-[#F4F5F7]">
          {currentVoiceId}
        </option>
      )}
      {cloned.length > 0 && (
        <optgroup label="Giọng Clone của bạn (VieNeu)" className="bg-[#1A1D24] text-emerald-300">
          {cloned.map((v) => (
            <option key={v.short_name} value={v.short_name} className="bg-[#1A1D24] text-[#F4F5F7]">
              {formatVoiceLabel(v)}
            </option>
          ))}
        </optgroup>
      )}
      {vieneu.length > 0 && (
        <optgroup label="VieNeu-TTS Offline (Giọng người thật 48kHz)" className="bg-[#1A1D24] text-[#FFB4A3]">
          {vieneu.map((v) => (
            <option key={v.short_name} value={v.short_name} className="bg-[#1A1D24] text-[#F4F5F7]">
              {formatVoiceLabel(v)}
            </option>
          ))}
        </optgroup>
      )}
      {elevenlabs.length > 0 && (
        <optgroup label="ElevenLabs AI (Giọng siêu tự nhiên · Đa ngôn ngữ)" className="bg-[#1A1D24] text-sky-300">
          {elevenlabs.map((v) => (
            <option key={v.short_name} value={v.short_name} className="bg-[#1A1D24] text-[#F4F5F7]">
              {formatVoiceLabel(v)}
            </option>
          ))}
        </optgroup>
      )}
      {edgeStyle.length > 0 && (
        <optgroup
          label="Edge-TTS Giọng Biểu Cảm (Review / Kể chuyện / Tin tức)"
          className="bg-[#1A1D24] text-amber-300"
        >
          {edgeStyle.map((v) => (
            <option key={v.short_name} value={v.short_name} className="bg-[#1A1D24] text-[#F4F5F7]">
              {formatVoiceLabel(v)}
            </option>
          ))}
        </optgroup>
      )}
      {edge.length > 0 && (
        <optgroup label="Edge-TTS (Microsoft)" className="bg-[#1A1D24] text-[#8E95A5]">
          {edge.map((v) => (
            <option key={v.short_name} value={v.short_name} className="bg-[#1A1D24] text-[#F4F5F7]">
              {formatVoiceLabel(v)}
            </option>
          ))}
        </optgroup>
      )}
    </>
  );
}
