from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Optional

import librosa
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobRecord
from app.core.media_export import probe_video
from app.models.dubbing import AsrResult, SpeakerProfile, TranscriptSegment
from app.services.stage2_dubbing.gender_pitch import estimate_gender_from_audio
from app.services.stage2_dubbing.language_resolver import normalize_lang_code, pick_default_voice


def extract_mono_audio_16k(source_mp4: Path, out_wav: Path) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(source_mp4),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0 or not out_wav.exists():
        raise RuntimeError(f"Không thể tách audio 16kHz: {proc.stderr[-500:]}")
    return out_wav


def _compute_asr_hash(source_language: str, segments: list[TranscriptSegment]) -> str:
    payload = json.dumps(
        {
            "source_language": source_language,
            "segments": [
                {"start": s.start, "end": s.end, "speaker_id": s.speaker_id, "text": s.text}
                for s in segments
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_NOISE_TAG_RE = re.compile(
    r"^\s*(?:[\[\(]\s*(?:music|applause|laughter|cheering|silence|noise|sound|âm nhạc|nhạc|vỗ tay|cười)\s*[\]\)]|[♪♫♬♩\s.,!?-]+)+\s*$",
    re.IGNORECASE,
)
_SENTENCE_END_CHARS = ".!?。！？"
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_CJK_PUNCT_SPLIT_RE = re.compile(r"[^。！？，；：]+[。！？，；：]*|[。！？，；：]+")
_ABBREV_RE = re.compile(
    r"(?:^|\s)(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|etc|e\.g|i\.e|no|vol|fig|approx)\.$",
    re.IGNORECASE,
)
_CLAUSE_BREAK_RE = re.compile(r"[,;:—–]$")


def _clean_caption_text(raw: str) -> str:
    txt = (raw or "").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    txt = txt.replace("\u200b", "").replace("\ufeff", "")
    # Remove inline YouTube music notes / bracketed stage directions
    txt = re.sub(
        r"\[(?:music|applause|laughter|cheering|silence|âm nhạc|nhạc|vỗ tay|cười)\]",
        " ",
        txt,
        flags=re.IGNORECASE,
    )
    txt = re.sub(r"[♪♫♬♩]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def deoverlap_segments(
    segments: list[TranscriptSegment],
    duration: float = 0.0,
    min_dur: float = 0.15,
) -> list[TranscriptSegment]:
    """Ensure strictly monotonic, non-overlapping segment timestamps clamped to video duration."""
    cleaned: list[TranscriptSegment] = []
    for seg in segments:
        txt = _clean_caption_text(seg.text)
        if not txt or _NOISE_TAG_RE.match(txt):
            continue
        st = max(0.0, float(seg.start))
        en = max(st + min_dur, float(seg.end))
        cleaned.append(seg.model_copy(update={"start": st, "end": en, "text": txt}))

    if not cleaned:
        return []

    cleaned.sort(key=lambda s: (s.start, s.end))

    resolved: list[TranscriptSegment] = []
    for idx, seg in enumerate(cleaned):
        st = seg.start
        en = seg.end
        if resolved:
            prev = resolved[-1]
            # Merge exact duplicate overlapping caption lines
            if abs(st - prev.start) < 0.08 and seg.text.lower() == prev.text.lower():
                continue
            if prev.end > st:
                # Trim previous segment so it ends cleanly before current segment starts
                gap = 0.01 if (st - prev.start) >= (min_dur + 0.02) else 0.0
                new_prev_end = max(prev.start + min_dur, st - gap)
                resolved[-1] = prev.model_copy(update={"end": round(new_prev_end, 3)})
                if st < resolved[-1].end:
                    st = resolved[-1].end
        if idx + 1 < len(cleaned):
            nxt_st = cleaned[idx + 1].start
            if nxt_st > st + min_dur and en > nxt_st:
                gap = 0.01 if (nxt_st - st) >= (min_dur + 0.02) else 0.0
                en = max(st + min_dur, nxt_st - gap)
        if duration > 0:
            max_st = max(0.0, duration - min_dur)
            st = min(st, max_st)
            en = min(duration, max(st + min_dur, en))
        if resolved and st < resolved[-1].end:
            st = resolved[-1].end
            en = max(st + min_dur, en)
            if duration > 0:
                en = min(duration, en)
            if en <= st + 0.02:
                # Append text to previous segment instead of creating zero-duration overlap
                merged_txt = f"{resolved[-1].text} {seg.text}".strip()
                resolved[-1] = resolved[-1].model_copy(update={"text": merged_txt})
                continue
        resolved.append(seg.model_copy(update={"id": len(resolved), "start": round(st, 3), "end": round(en, 3)}))

    return resolved


def _ends_sentence(text: str) -> bool:
    t = text.rstrip(" \"'”’)]")
    if not t:
        return False
    if t[-1] in _SENTENCE_END_CHARS:
        if t.endswith("..."):
            return True
        if _ABBREV_RE.search(t):
            return False
        return True
    return False


def _has_internal_sentence_break(text: str) -> bool:
    """Detect sentence-ending punctuation followed by trailing words inside one segment (e.g. '...dull? Tell' or '好用。每天')."""
    if re.search(r"[。！？]+\s*[^\s]", text):
        return True
    for m in re.finditer(r"([.!?]+)\s+([^\s])", text):
        pos = m.start()
        prefix = text[: pos + 1]
        # Ignore decimals like "2.5" or abbreviations like "Dr. Smith"
        if m.group(1) == "." and pos > 0 and text[pos - 1].isdigit() and m.group(2).isdigit():
            continue
        if _ABBREV_RE.search(prefix):
            continue
        return True
    return False


def _needs_sentence_reflow(raw_segments: list[TranscriptSegment]) -> bool:
    if len(raw_segments) <= 1:
        return False
    ordered = sorted(raw_segments, key=lambda s: (s.start, s.end))
    for i in range(len(ordered) - 1):
        cur, nxt = ordered[i], ordered[i + 1]
        # 1. Overlapping rolling captions (typical YouTube auto-captions)
        if cur.end > nxt.start + 0.05:
            return True
        # 2. Internal sentence break with trailing fragment (e.g. "...dull? Tell" / "me below. The...")
        if _has_internal_sentence_break(cur.text):
            return True
        # 3. Mid-sentence split across consecutive segments with small pause
        gap = nxt.start - cur.end
        nxt_txt = nxt.text.lstrip(" \"'“‘([")
        if gap <= 0.45 and not _ends_sentence(cur.text):
            if cur.text.rstrip().endswith((",", ";", ":", "-", "—")):
                return True
            if nxt_txt and nxt_txt[0].islower():
                return True
    return False


def _tokenize_with_timestamps(
    run_segs: list[TranscriptSegment],
) -> list[tuple[str, float, float, bool]]:
    """
    Convert a contiguous run of non-overlapping segments into (token, start, end, join_with_space) tuples.
    Supports space-delimited, CJK/no-space, and mixed CJK + English scripts without breaking decimals.
    """
    tokens: list[tuple[str, float, float, bool]] = []
    for seg in run_segs:
        text = seg.text.strip()
        if not text:
            continue

        # Split on whitespace first, then split any sub-chunk containing CJK sentence/clause punctuation
        # while keeping ASCII decimals (e.g. "2.5%") intact.
        pieces: list[tuple[str, bool]] = []
        ws_parts = text.split()
        for ws_idx, part in enumerate(ws_parts):
            sub_parts = _CJK_PUNCT_SPLIT_RE.findall(part) if re.search(r"[。！？，；：]", part) else [part]
            for sub_idx, sub in enumerate(sub_parts):
                if not sub:
                    continue
                # Preserve whitespace between space-separated tokens, not inside CJK punctuation splits
                join_space = sub_idx == 0 and (ws_idx > 0 or len(ws_parts) > 1)
                pieces.append((sub, join_space))

        if not pieces:
            continue

        weights = [max(1, len(p)) for p, _ in pieces]
        total_w = float(sum(weights))
        span = max(0.05, seg.end - seg.start)
        cursor = seg.start
        for (piece, join_space), w in zip(pieces, weights):
            dur = span * (w / total_w)
            tokens.append((piece, cursor, cursor + dur, join_space))
            cursor += dur
    return tokens


def _join_tokens(toks: list[tuple[str, float, float, bool]]) -> str:
    if not toks:
        return ""
    out = toks[0][0]
    for tok, _, _, use_space in toks[1:]:
        if not tok:
            continue
        # Never insert an ASCII space between adjacent CJK characters/punctuation
        prev_is_cjk = bool(out) and (bool(_CJK_CHAR_RE.match(out[-1])) or out[-1] in "。！？，；：")
        cur_is_cjk = bool(_CJK_CHAR_RE.match(tok[0])) or tok[0] in "。！？，；："
        if use_space and not (prev_is_cjk and cur_is_cjk):
            out = f"{out} {tok}"
        else:
            out = f"{out}{tok}"
    return out.strip()


def _is_sentence_end_token(tok: str) -> bool:
    cleaned = tok.rstrip("\"'”’)]")
    if not cleaned:
        return False
    if cleaned[-1] not in _SENTENCE_END_CHARS:
        return False
    if cleaned.endswith("..."):
        return True
    if _ABBREV_RE.search(cleaned):
        return False
    # Guard decimals/version strings like "2.5" or ".com"
    if cleaned[-1] == "." and re.match(r"^[A-Za-z]\.$", cleaned):
        return False
    return True


def _split_long_token_group(
    toks: list[tuple[str, float, float, bool]],
    max_words: int = 15,
    max_chars: int = 92,
    max_sec: float = 4.6,
) -> list[list[tuple[str, float, float, bool]]]:
    """Split an overly long single sentence at a natural clause boundary into balanced readable chunks."""
    if not toks:
        return []
    text = _join_tokens(toks)
    dur = toks[-1][2] - toks[0][1]
    if len(toks) <= max_words and len(text) <= max_chars and dur <= max_sec:
        return [toks]
    if len(toks) < 6:
        # Handle overly long unpunctuated CJK/no-space single-token runs by splitting at character midpoint
        if len(toks) == 1 and " " not in text and len(text) > max_chars and bool(_CJK_CHAR_RE.search(text)):
            mid_c = len(text) // 2
            st_t, en_t, js = toks[0][1], toks[0][2], toks[0][3]
            mid_t = st_t + (en_t - st_t) * (mid_c / float(len(text)))
            left_tok = [(text[:mid_c], st_t, mid_t, js)]
            right_tok = [(text[mid_c:], mid_t, en_t, False)]
            return _split_long_token_group(left_tok, max_words, max_chars, max_sec) + _split_long_token_group(
                right_tok, max_words, max_chars, max_sec
            )
        return [toks]

    mid = len(toks) // 2
    best_idx = -1
    best_dist = 10**9

    # 1. Prefer splitting right after clause punctuation (, ; : — –) near the middle
    for i in range(2, len(toks) - 2):
        if _CLAUSE_BREAK_RE.search(toks[i][0]):
            dist = abs((i + 1) - mid)
            if dist < best_dist:
                best_dist = dist
                best_idx = i + 1

    # 2. Otherwise split before a natural conjunction near the middle
    if best_idx < 0:
        conj = {"and", "but", "or", "so", "that", "which", "while", "when", "because", "then", "và", "nhưng", "hoặc", "nên", "mà", "khi", "vì"}
        for i in range(3, len(toks) - 2):
            if toks[i][0].lower().strip(",.;:") in conj:
                dist = abs(i - mid)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = i

    if best_idx < 0:
        best_idx = mid

    left = toks[:best_idx]
    right = toks[best_idx:]
    return _split_long_token_group(left, max_words, max_chars, max_sec) + _split_long_token_group(
        right, max_words, max_chars, max_sec
    )


def reflow_fragmented_segments(
    segments: list[TranscriptSegment],
    *,
    force: bool = False,
    duration: float = 0.0,
) -> list[TranscriptSegment]:
    """
    De-overlap rolling captions and re-segment mid-sentence fragments cleanly along sentence/clause boundaries
    while preserving accurate word-interpolated timestamps. Leaves clean non-fragmented segments intact.
    """
    if not segments:
        return []

    should_reflow = force or _needs_sentence_reflow(segments)
    clean_segs = deoverlap_segments(segments, duration=duration)
    if not should_reflow or len(clean_segs) <= 1:
        return clean_segs

    # Group into pause-delimited continuous speech runs so real silences stay separate
    runs: list[list[TranscriptSegment]] = [[clean_segs[0]]]
    for seg in clean_segs[1:]:
        if seg.start - runs[-1][-1].end > 0.65:
            runs.append([seg])
        else:
            runs[-1].append(seg)

    rebuilt_groups: list[list[tuple[str, float, float, bool]]] = []
    for run in runs:
        toks = _tokenize_with_timestamps(run)
        if not toks:
            continue

        # Split at true sentence boundaries
        sentences: list[list[tuple[str, float, float, bool]]] = []
        cur: list[tuple[str, float, float, bool]] = []
        for tok in toks:
            cur.append(tok)
            if _is_sentence_end_token(tok[0]):
                sentences.append(cur)
                cur = []
        if cur:
            sentences.append(cur)

        # Merge tiny follow-up/orphan sentences (<= 3 tokens and < 1.05s) with neighbor when combined stays compact
        merged_sents: list[list[tuple[str, float, float, bool]]] = []
        for sent in sentences:
            sent_dur = sent[-1][2] - sent[0][1]
            if merged_sents and len(sent) <= 3 and sent_dur < 1.05:
                prev = merged_sents[-1]
                comb_dur = sent[-1][2] - prev[0][1]
                comb_chars = len(_join_tokens(prev)) + 1 + len(_join_tokens(sent))
                if len(prev) + len(sent) <= 13 and comb_chars <= 78 and comb_dur <= 3.8:
                    merged_sents[-1] = prev + sent
                    continue
            merged_sents.append(sent)

        # Split any overlong sentences at natural clause boundaries
        for sent in merged_sents:
            rebuilt_groups.extend(_split_long_token_group(sent))

    out: list[TranscriptSegment] = []
    for idx, grp in enumerate(rebuilt_groups):
        text = _join_tokens(grp)
        if not text:
            continue
        out.append(
            TranscriptSegment(
                id=idx,
                start=round(grp[0][1], 3),
                end=round(max(grp[0][1] + 0.2, grp[-1][2]), 3),
                text=text,
            )
        )

    return deoverlap_segments(out, duration=duration)


def _extract_yt_video_id(url: str) -> Optional[str]:
    m = re.search(r"(?:v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


_VI_HINT_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)


def _infer_title_language_hint(title: str) -> Optional[str]:
    """Infer likely spoken language from the video title script to pick the original YouTube track."""
    txt = (title or "").strip()
    if not txt:
        return None
    if _VI_HINT_RE.search(txt):
        return "vi"
    if re.search(r"[\uac00-\ud7af]", txt):
        return "ko"
    if re.search(r"[\u3040-\u30ff]", txt):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", txt):
        return "zh"
    if re.search(r"[\u0e00-\u0e7f]", txt):
        return "th"
    if re.search(r"[\u0400-\u04ff]", txt):
        return "ru"
    return None


def _try_youtube_transcript(job: JobRecord) -> Optional[tuple[str, list[TranscriptSegment]]]:
    src = job.source_item or {}
    if src.get("platform") != "youtube":
        return None
    vid = src.get("id") or _extract_yt_video_id(str(src.get("url") or ""))
    if not vid:
        return None
    title_hint = _infer_title_language_hint(str(src.get("title") or ""))
    try:
        from youtube_transcript_api import YouTubeTranscriptApi

        ytt_api = YouTubeTranscriptApi()
        transcript_list = list(ytt_api.list(vid))
        chosen = None

        def _matches_hint(t) -> bool:
            return bool(title_hint) and normalize_lang_code(getattr(t, "language_code", "")) == title_hint

        # Priority: manual matching title -> any manual -> auto-generated matching title -> first available
        for pred in (
            lambda t: (not t.is_generated) and _matches_hint(t),
            lambda t: not t.is_generated,
            lambda t: t.is_generated and _matches_hint(t),
            lambda t: True,
        ):
            for t in transcript_list:
                if pred(t):
                    chosen = t
                    break
            if chosen is not None:
                break
        if chosen is None:
            return None

        fetched = chosen.fetch()
        lang = normalize_lang_code(chosen.language_code)
        segs: list[TranscriptSegment] = []
        for idx, item in enumerate(fetched):
            raw_text = getattr(item, "text", None)
            if raw_text is None and isinstance(item, dict):
                raw_text = item.get("text", "")
            text = str(raw_text or "").strip()
            if not text:
                continue
            raw_start = getattr(item, "start", None)
            if raw_start is None and isinstance(item, dict):
                raw_start = item.get("start", 0.0)
            raw_dur = getattr(item, "duration", None)
            if raw_dur is None and isinstance(item, dict):
                raw_dur = item.get("duration", 2.0)
            start = round(float(raw_start if raw_start is not None else 0.0), 3)
            dur = float(raw_dur if raw_dur is not None else 2.0)
            end = round(start + max(dur, 0.3), 3)
            segs.append(TranscriptSegment(id=idx, start=start, end=end, text=text))
        if segs:
            return lang, segs
    except Exception:
        return None
    return None


def _run_faster_whisper(audio_wav: Path) -> tuple[str, list[TranscriptSegment]]:
    from faster_whisper import WhisperModel

    model_name = settings.whisper_model or "small"
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    raw_segments, info = model.transcribe(
        str(audio_wav),
        vad_filter=True,
        beam_size=5,
        condition_on_previous_text=False,
    )
    detected_lang = normalize_lang_code(getattr(info, "language", "en") or "en")

    segments: list[TranscriptSegment] = []
    for idx, seg in enumerate(raw_segments):
        text = (seg.text or "").strip()
        if not text:
            continue
        start = round(float(seg.start), 3)
        end = round(max(float(seg.end), start + 0.25), 3)
        segments.append(TranscriptSegment(id=idx, start=start, end=end, text=text))
    return detected_lang, segments


def _should_prefer_hardsub_ocr(job: JobRecord) -> bool:
    src = job.source_item or {}
    platform = str(src.get("platform") or "").strip().lower()
    if platform in ("bilibili", "douyin", "xiaohongshu"):
        return True
    title = str(src.get("title") or "")
    return bool(_CJK_CHAR_RE.search(title))


def _extract_segment_embedding(samples: np.ndarray, sr: int) -> Optional[np.ndarray]:
    if len(samples) < int(sr * 0.2):
        return None
    audio = np.asarray(samples, dtype=np.float32)
    if float(np.max(np.abs(audio))) < 1e-4:
        return None
    try:
        mfcc = librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=14)
        # Drop C0 (overall loudness) so speaker timbre & pitch drive clustering rather than volume
        mfcc_timbre = mfcc[1:]
        mean_vec = np.mean(mfcc_timbre, axis=1)
        std_vec = np.std(mfcc_timbre, axis=1)
        _, f0, _ = estimate_gender_from_audio(audio, sr)
        f0_feat = float(np.log2(f0 / 165.0) * 12.0) if f0 else 0.0
        gender_hint = 0.0 if f0 is None else (6.0 if f0 >= 165.0 else -6.0)
        emb = np.concatenate([mean_vec, std_vec, [f0_feat * 2.5, f0_feat * 2.5, gender_hint]])
        norm = float(np.linalg.norm(emb))
        return emb / norm if norm > 1e-8 else None
    except Exception:
        return None


def _refine_diarization_by_gender(
    seg_infos: list[tuple[str, Optional[float], float]],
    assignments: list[int],
    max_speakers: int,
) -> list[int]:
    """
    Ensure Male and Female segments are cleanly separated while merging phantom
    single-segment same-gender outliers.
    """
    n = len(assignments)
    if n <= 1:
        return assignments

    labels = list(assignments)
    next_id = max(labels, default=0) + 1

    # 1. Bimodal split when clustering collapsed to 1 speaker but clear male & female segments exist
    if len(set(labels)) == 1 and max_speakers >= 2:
        male_f0s = [f0 for _, f0, conf in seg_infos if f0 is not None and f0 <= 155.0 and conf >= 0.60]
        female_f0s = [f0 for _, f0, conf in seg_infos if f0 is not None and f0 >= 178.0 and conf >= 0.60]
        if male_f0s and female_f0s:
            med_m = float(np.median(male_f0s))
            med_f = float(np.median(female_f0s))
            if (med_f - med_m) >= 35.0:
                thresh = 0.5 * (med_m + med_f)
                new_labels: list[int] = []
                last_lbl = 0
                for _, f0, _ in seg_infos:
                    if f0 is None:
                        new_labels.append(last_lbl)
                    else:
                        lbl = 0 if f0 < thresh else 1
                        new_labels.append(lbl)
                        last_lbl = lbl
                labels = new_labels
                next_id = max(labels) + 1

    # 2. Mixed-gender cluster purity: split any cluster mixing confident male and female segments
    if len(set(labels)) >= 2 and len(set(labels)) < max_speakers:
        for cid in sorted(set(labels)):
            if len(set(labels)) >= max_speakers:
                break
            idxs = [i for i, l in enumerate(labels) if l == cid]
            m_idxs = [i for i in idxs if seg_infos[i][1] is not None and seg_infos[i][1] <= 150.0 and seg_infos[i][2] >= 0.65]  # type: ignore[operator]
            f_idxs = [i for i in idxs if seg_infos[i][1] is not None and seg_infos[i][1] >= 185.0 and seg_infos[i][2] >= 0.65]  # type: ignore[operator]
            if m_idxs and f_idxs:
                med_m = float(np.median([seg_infos[i][1] for i in m_idxs if seg_infos[i][1] is not None]))
                med_f = float(np.median([seg_infos[i][1] for i in f_idxs if seg_infos[i][1] is not None]))
                if (med_f - med_m) >= 35.0:
                    thresh = 0.5 * (med_m + med_f)
                    new_cid = next_id
                    next_id += 1
                    majority_female = len(f_idxs) > len(m_idxs)
                    for i in idxs:
                        f0 = seg_infos[i][1]
                        if f0 is None:
                            continue
                        if majority_female and f0 < thresh:
                            labels[i] = new_cid
                        elif not majority_female and f0 >= thresh:
                            labels[i] = new_cid

    # 3. Merge tiny 1-segment same-gender outlier clusters into nearest same-gender cluster
    changed = True
    while changed and len(set(labels)) >= 2:
        changed = False
        unique_cids = sorted(set(labels))
        cid_stats: dict[int, tuple[int, str, Optional[float]]] = {}
        for cid in unique_cids:
            idxs = [i for i, l in enumerate(labels) if l == cid]
            f0s = [seg_infos[i][1] for i in idxs if seg_infos[i][1] is not None]
            med_f0 = float(np.median(f0s)) if f0s else None
            g_votes = [seg_infos[i][0] for i in idxs]
            dom_g = max(set(g_votes), key=g_votes.count)
            cid_stats[cid] = (len(idxs), dom_g, med_f0)

        for cid in unique_cids:
            cnt, dom_g, med_f0 = cid_stats[cid]
            if cnt != 1 or med_f0 is None:
                continue
            best_target: Optional[int] = None
            best_diff = 22.01
            for other_cid, (o_cnt, o_g, o_f0) in cid_stats.items():
                if other_cid == cid or o_g != dom_g or o_f0 is None:
                    continue
                if o_cnt < cnt:
                    continue
                diff = abs(med_f0 - o_f0)
                if diff <= 22.0 and diff < best_diff:
                    best_diff = diff
                    best_target = other_cid
            if best_target is not None:
                labels = [best_target if l == cid else l for l in labels]
                changed = True
                break

    # 4. Absorb a single-segment minority-gender pitch glitch on monologues (>=5 segments, >=80% dominant gender)
    if len(labels) >= 5 and len(set(labels)) >= 2:
        g_indices: dict[str, list[int]] = {"male": [], "female": []}
        for i, info in enumerate(seg_infos):
            g = info[0]
            if g in g_indices:
                g_indices[g].append(i)
        if len(g_indices["male"]) == 1 and len(g_indices["female"]) >= 4:
            outlier_idx = g_indices["male"][0]
            dom_labels = [labels[i] for i in g_indices["female"]]
            dom_cid = max(set(dom_labels), key=dom_labels.count)
            labels[outlier_idx] = dom_cid
        elif len(g_indices["female"]) == 1 and len(g_indices["male"]) >= 4:
            outlier_idx = g_indices["female"][0]
            dom_labels = [labels[i] for i in g_indices["male"]]
            dom_cid = max(set(dom_labels), key=dom_labels.count)
            labels[outlier_idx] = dom_cid

    return labels


def diarize_segments_cpu(
    samples: np.ndarray,
    sr: int,
    segments: list[TranscriptSegment],
    max_speakers: int = 4,
) -> tuple[list[TranscriptSegment], str]:
    """
    CPU-fast speaker diarization using MFCC + log-F0 embeddings, AgglomerativeClustering,
    and pitch/gender purity refinement.
    """
    if len(segments) <= 1 or max_speakers <= 1:
        return [s.model_copy(update={"speaker_id": "SPEAKER_00"}) for s in segments], "cpu_mfcc_clustering"

    seg_infos: list[tuple[str, Optional[float], float]] = []
    embeddings: list[np.ndarray] = []
    valid_indices: list[int] = []
    for i, seg in enumerate(segments):
        s_idx = max(0, int(seg.start * sr))
        e_idx = min(len(samples), int(seg.end * sr))
        seg_audio = samples[s_idx:e_idx]
        seg_infos.append(estimate_gender_from_audio(seg_audio, sr))
        emb = _extract_segment_embedding(seg_audio, sr)
        if emb is not None:
            embeddings.append(emb)
            valid_indices.append(i)

    if len(embeddings) < 2:
        return [s.model_copy(update={"speaker_id": "SPEAKER_00"}) for s in segments], "cpu_mfcc_clustering"

    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics import silhouette_score
    from sklearn.metrics.pairwise import cosine_distances

    X = np.vstack(embeddings)
    pairwise_dist = cosine_distances(X)
    best_k = 1
    best_score = 0.28  # Require meaningful separation before splitting into multiple speakers
    best_labels = np.zeros(len(embeddings), dtype=int)

    if float(np.max(pairwise_dist)) >= 0.03:
        upper_k = min(max_speakers, len(embeddings))
        for k in range(2, upper_k + 1):
            try:
                model = AgglomerativeClustering(n_clusters=k, metric="cosine", linkage="average")
                labels = model.fit_predict(X)
                if len(set(labels)) < 2:
                    continue
                # Ensure centroids are genuinely distinct
                centroids = np.vstack([X[labels == c].mean(axis=0) for c in sorted(set(labels))])
                centroid_dists = cosine_distances(centroids)
                np.fill_diagonal(centroid_dists, 1.0)
                if float(np.min(centroid_dists)) < 0.025:
                    continue
                score = float(silhouette_score(X, labels, metric="cosine"))
                if score > best_score:
                    best_score = score
                    best_k = k
                    best_labels = labels
            except Exception:
                continue

    # Build full per-segment raw label list before gender refinement
    raw_per_seg: dict[int, int] = {}
    for pos, seg_idx in enumerate(valid_indices):
        raw_per_seg[seg_idx] = int(best_labels[pos])
    full_assignments: list[int] = []
    last_raw = 0
    for i in range(len(segments)):
        lbl = raw_per_seg.get(i, last_raw)
        last_raw = lbl
        full_assignments.append(lbl)

    refined_assignments = _refine_diarization_by_gender(seg_infos, full_assignments, max_speakers)

    if len(set(refined_assignments)) <= 1:
        return [s.model_copy(update={"speaker_id": "SPEAKER_00"}) for s in segments], "cpu_mfcc_clustering"

    # Remap labels sequentially by first appearance
    cluster_map: dict[int, str] = {}
    updated: list[TranscriptSegment] = []
    for seg, raw_lbl in zip(segments, refined_assignments):
        if raw_lbl not in cluster_map:
            cluster_map[raw_lbl] = f"SPEAKER_{len(cluster_map):02d}"
        updated.append(seg.model_copy(update={"speaker_id": cluster_map[raw_lbl]}))

    return updated, "cpu_mfcc_clustering"


def _try_pyannote_diarization(
    audio_wav: Path,
    segments: list[TranscriptSegment],
) -> Optional[list[TranscriptSegment]]:
    token = (settings.hf_token or "").strip()
    if not token:
        return None
    try:
        from pyannote.audio import Pipeline

        pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=token)
        diarization = pipeline(str(audio_wav))
        turns = [(turn.start, turn.end, spk) for turn, _, spk in diarization.itertracks(yield_label=True)]
        if not turns:
            return None

        spk_remap: dict[str, str] = {}
        updated: list[TranscriptSegment] = []
        for seg in segments:
            overlap_totals: dict[str, float] = {}
            for t_start, t_end, raw_spk in turns:
                ov = max(0.0, min(seg.end, t_end) - max(seg.start, t_start))
                if ov > 0:
                    overlap_totals[raw_spk] = overlap_totals.get(raw_spk, 0.0) + ov
            chosen_raw = max(overlap_totals, key=lambda k: overlap_totals[k]) if overlap_totals else "SPK0"
            if chosen_raw not in spk_remap:
                spk_remap[chosen_raw] = f"SPEAKER_{len(spk_remap):02d}"
            updated.append(seg.model_copy(update={"speaker_id": spk_remap[chosen_raw]}))
        return updated
    except Exception:
        return None


def build_speaker_profiles(
    samples: np.ndarray,
    sr: int,
    segments: list[TranscriptSegment],
    source_language: str,
) -> list[SpeakerProfile]:
    by_speaker: dict[str, list[TranscriptSegment]] = {}
    for seg in segments:
        by_speaker.setdefault(seg.speaker_id, []).append(seg)

    profiles: list[SpeakerProfile] = []
    for idx, (spk_id, spk_segs) in enumerate(sorted(by_speaker.items()), start=1):
        slices = []
        for s in spk_segs:
            a = max(0, int(s.start * sr))
            b = min(len(samples), int(s.end * sr))
            if b > a:
                slices.append(samples[a:b])
        concat = np.concatenate(slices) if slices else np.array([], dtype=np.float32)
        gender, median_f0, conf = estimate_gender_from_audio(concat, sr)
        default_voice = pick_default_voice(source_language, gender)
        profiles.append(
            SpeakerProfile(
                speaker_id=spk_id,
                label=f"Người nói {idx} ({'Nam' if gender == 'male' else 'Nữ'})",
                gender=gender,
                median_f0_hz=median_f0,
                gender_confidence=conf,
                voice_id=default_voice,
                segment_count=len(spk_segs),
            )
        )
    return profiles


def analyze_job_asr_and_speakers(
    job: JobRecord,
    job_dir: Path,
    *,
    force_reanalyze: bool = False,
    max_speakers: int = 4,
    prefer_youtube_transcript: bool = True,
) -> AsrResult:
    asr_json_path = job_dir / "asr.json"
    if not force_reanalyze and asr_json_path.exists():
        cached_data = json.loads(asr_json_path.read_text(encoding="utf-8"))
        cached_res = AsrResult.model_validate(cached_data)
        return cached_res.model_copy(update={"cached": True})

    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise FileNotFoundError(f"source.mp4 không tồn tại trong job {job.job_id}")

    meta = job.probe_meta or probe_video(source_mp4)
    duration = float(meta.duration or 0.0)

    audio_raw = job_dir / "audio_raw.wav"
    if meta.audio_codec is not None:
        extract_mono_audio_16k(source_mp4, audio_raw)
        samples, sr = sf.read(str(audio_raw), dtype="float32")
        if samples.ndim > 1:
            samples = np.mean(samples, axis=1)
    else:
        sr = 16000
        samples = np.zeros(max(int(duration * sr), sr), dtype=np.float32)
        sf.write(str(audio_raw), samples, sr)

    asr_engine = "faster_whisper"
    source_lang = "en"
    segments: list[TranscriptSegment] = []

    if prefer_youtube_transcript:
        yt_res = _try_youtube_transcript(job)
        if yt_res:
            source_lang, segments = yt_res
            asr_engine = "youtube_transcript"

    tried_hardsub_ocr = False
    if not segments and _should_prefer_hardsub_ocr(job):
        tried_hardsub_ocr = True
        try:
            from app.services.stage2_dubbing.hardsub_ocr import extract_hardsub_ocr_transcript

            ocr_res = extract_hardsub_ocr_transcript(source_mp4, duration)
            if ocr_res:
                source_lang, segments = ocr_res
                asr_engine = "hardsub_ocr"
        except Exception:
            pass

    if not segments and meta.audio_codec is not None:
        whisper_input = audio_raw
        vocals_wav = job_dir / "vocals.wav"
        if vocals_wav.exists():
            try:
                vocals_16k = job_dir / "audio_vocals_16k.wav"
                extract_mono_audio_16k(vocals_wav, vocals_16k)
                if vocals_16k.exists() and vocals_16k.stat().st_size > 1000:
                    whisper_input = vocals_16k
            except Exception:
                whisper_input = audio_raw

        source_lang, segments = _run_faster_whisper(whisper_input)
        asr_engine = "faster_whisper"

        if source_lang in ("zh", "ja", "ko") and not tried_hardsub_ocr:
            try:
                from app.services.stage2_dubbing.hardsub_ocr import extract_hardsub_ocr_transcript

                ocr_res = extract_hardsub_ocr_transcript(source_mp4, duration)
                if ocr_res:
                    source_lang, segments = ocr_res
                    asr_engine = "hardsub_ocr"
            except Exception:
                pass

    if not segments:
        fallback_title = str((job.source_item or {}).get("title") or "Video ngắn")
        segments = [
            TranscriptSegment(
                id=0,
                start=0.0,
                end=round(min(max(duration, 1.0), 5.0), 3),
                speaker_id="SPEAKER_00",
                text=fallback_title,
            )
        ]
        asr_engine = "title_fallback"

    # De-overlap rolling captions and reflow mid-sentence fragments (e.g. YouTube auto-captions)
    normalized = reflow_fragmented_segments(
        segments,
        force=(asr_engine == "youtube_transcript"),
        duration=duration,
    )
    if normalized:
        segments = normalized
    else:
        fallback_title = str((job.source_item or {}).get("title") or "Video ngắn")
        segments = [
            TranscriptSegment(
                id=0,
                start=0.0,
                end=round(min(max(duration, 1.0), 5.0), 3),
                speaker_id="SPEAKER_00",
                text=fallback_title,
            )
        ]

    # Clamp segment bounds inside video duration while preserving non-overlap
    clamped = deoverlap_segments(segments, duration=duration, min_dur=0.2)
    if not clamped:
        clamped = [
            TranscriptSegment(
                id=0,
                start=0.0,
                end=round(min(max(duration, 1.0), 5.0), 3),
                speaker_id="SPEAKER_00",
                text=segments[0].text,
            )
        ]

    diar_samples = samples
    diar_sr = sr
    diar_wav = audio_raw
    vocals_wav = job_dir / "vocals.wav"
    if meta.audio_codec is not None and vocals_wav.exists():
        try:
            vocals_16k = job_dir / "audio_vocals_16k.wav"
            if not vocals_16k.exists() or vocals_16k.stat().st_mtime < vocals_wav.stat().st_mtime:
                extract_mono_audio_16k(vocals_wav, vocals_16k)
            if vocals_16k.exists() and vocals_16k.stat().st_size > 1000:
                v_samp, v_sr = sf.read(str(vocals_16k), dtype="float32")
                if v_samp.ndim > 1:
                    v_samp = np.mean(v_samp, axis=1)
                if len(v_samp) > 0 and float(np.max(np.abs(v_samp))) > 1e-3:
                    diar_samples = v_samp
                    diar_sr = v_sr
                    diar_wav = vocals_16k
        except Exception:
            diar_samples = samples
            diar_sr = sr
            diar_wav = audio_raw

    diarized = _try_pyannote_diarization(diar_wav, clamped)
    if diarized is not None:
        diarization_engine = "pyannote"
    else:
        diarized, diarization_engine = diarize_segments_cpu(diar_samples, diar_sr, clamped, max_speakers=max_speakers)

    speakers = build_speaker_profiles(diar_samples, diar_sr, diarized, source_lang)
    asr_hash = _compute_asr_hash(source_lang, diarized)

    result = AsrResult(
        job_id=job.job_id,
        source_language=source_lang,
        asr_engine=asr_engine,
        diarization_engine=diarization_engine,
        duration=duration,
        speakers=speakers,
        segments=diarized,
        asr_hash=asr_hash,
        cached=False,
    )
    asr_json_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result
