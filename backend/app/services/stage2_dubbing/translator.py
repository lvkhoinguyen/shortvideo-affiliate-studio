from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import inspect
import json
import re
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import httpx

from app.config import settings
from app.core.offline_translator import translate_text_offline
from app.models.dubbing import TranscriptSegment
from app.services.stage2_dubbing.language_resolver import normalize_lang_code

_LAST_GOOGLE_TS = 0.0


def _strip_literal_newlines_in_json_strings(text: str) -> str:
    """Remove stray unescaped CR/LF inserted inside double-quoted JSON strings by proxies."""
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_string:
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            out.append(ch)
            continue
        if in_string and ch in ("\r", "\n"):
            continue
        out.append(ch)
    return "".join(out)


def _normalize_json_value(val: Any, *, is_key: bool = False) -> Any:
    if isinstance(val, dict):
        return {
            re.sub(r"\s+", "", str(k)): _normalize_json_value(v)
            for k, v in val.items()
        }
    if isinstance(val, list):
        return [_normalize_json_value(item) for item in val]
    if isinstance(val, str):
        if is_key:
            return re.sub(r"\s+", "", val)
        return re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", val).strip()
    return val


def _loads_resilient_json(cleaned: str) -> Any:
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            return json.loads(cleaned, strict=False)
        except json.JSONDecodeError:
            repaired = _strip_literal_newlines_in_json_strings(cleaned)
            return json.loads(repaired, strict=False)


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\[\{].*[\]\}])\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        arr = re.search(r"(\[.*\])", cleaned, re.DOTALL)
        obj = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if arr and (not obj or arr.start() < obj.start()):
            cleaned = arr.group(1)
        elif obj:
            cleaned = obj.group(1)
    data = _loads_resilient_json(cleaned)
    if isinstance(data, dict):
        for key in ("translations", "items", "segments", "results", "data"):
            val = data.get(key)
            if isinstance(val, list):
                data = val
                break
        else:
            list_vals = [v for v in data.values() if isinstance(v, list)]
            if len(list_vals) == 1:
                data = list_vals[0]
            elif "id" in data and "translated_text" in data:
                data = [data]
    if not isinstance(data, list):
        raise ValueError("Expected JSON array from translation model")
    normalized = _normalize_json_value(data)
    return [row for row in normalized if isinstance(row, dict)]


def _load_job_translation_context(job_dir: Path) -> str:
    parts: list[str] = []
    job_file = job_dir / "job.json"
    if job_file.exists():
        try:
            job_data = json.loads(job_file.read_text(encoding="utf-8"))
            src = job_data.get("source_item") or {}
            title = str(src.get("title") or "").strip()
            channel = str(src.get("channel") or "").strip()
            if title:
                parts.append(f"Tiêu đề video gốc: {title}")
            if channel:
                parts.append(f"Tên kênh / tác giả (KHÔNG dịch nghĩa đen): {channel}")
        except Exception:
            pass
    mask_file = job_dir / "mask_regions.json"
    if mask_file.exists():
        try:
            mask_data = json.loads(mask_file.read_text(encoding="utf-8"))
            wm_texts: list[str] = []
            for r in mask_data.get("regions") or []:
                if r.get("kind") in ("watermark", "static_logo"):
                    for txt in r.get("sample_texts") or []:
                        clean = str(txt).strip()
                        if clean and clean not in wm_texts:
                            wm_texts.append(clean)
            if wm_texts:
                parts.append(f"Watermark kênh cần nhận diện là tên riêng: {', '.join(wm_texts[:3])}")
        except Exception:
            pass
    return "\n".join(parts)


def _extract_channel_nicknames(job_dir: Path) -> list[str]:
    """Extract CJK channel nickname stems from job.json so creators' names aren't translated literally."""
    job_file = job_dir / "job.json"
    if not job_file.exists():
        return []
    try:
        job_data = json.loads(job_file.read_text(encoding="utf-8"))
        channel = str((job_data.get("source_item") or {}).get("channel") or "").strip()
    except Exception:
        return []
    if not channel:
        return []

    stems: list[str] = []
    for part in re.findall(r"[\u3400-\u9fff]{2,8}", channel):
        if part not in stems:
            stems.append(part)
        for prefix in ("爱吃", "喜欢", "我是", "阿", "小"):
            if part.startswith(prefix) and 2 <= len(part) - len(prefix) <= 4:
                tail = part[len(prefix) :]
                if tail not in stems:
                    stems.append(tail)
    stems.sort(key=len, reverse=True)
    return stems


_ZH_OCR_TYPO_FIXES: list[tuple[str, str]] = [
    ("宝子间", "宝子问"),
    ("宝宝间", "宝宝问"),
    ("姐妹间", "姐妹问"),
]
_ZH_NICKNAME_FOLLOWERS = r"(?=是|怎么|给|用|来|带|推荐|今天|平时|每天)"


_ZH_SLANG_FIXES: list[tuple[str, str]] = [
    ("有宝子问", "有粉丝问"),
    ("宝子们", "朋友们"),
    ("宝子", "朋友"),
]


def _preprocess_source_segment_text(
    text: str,
    source_code: str,
    nicknames: list[str] | None = None,
) -> str:
    """Normalize OCR typos, slang, Chinese yuan units, and creator nicknames before MT/LLM translation."""
    out = (text or "").strip()
    if not out:
        return out
    if source_code != "zh" and not _CJK_RE.search(out):
        return out

    for wrong, right in _ZH_OCR_TYPO_FIXES:
        out = out.replace(wrong, right)
    for wrong, right in _ZH_SLANG_FIXES:
        out = out.replace(wrong, right)

    out = re.sub(r"(\d+(?:\.\d+)?)\s*块钱", r"\1元人民币", out)
    out = out.replace("块钱", "元人民币")

    for name in sorted(nicknames or [], key=len, reverse=True):
        clean_name = (name or "").strip()
        if len(clean_name) >= 2:
            out = re.sub(re.escape(clean_name) + _ZH_NICKNAME_FOLLOWERS, "我", out)

    return out


_VI_POLISH_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"chất tẩy rửa axit amin", re.IGNORECASE), "sữa rửa mặt amino acid"),
    (re.compile(r"dễ dàng sản xuất dầu|dễ sản xuất dầu", re.IGNORECASE), "rất dễ đổ dầu"),
    (re.compile(r"nửa mẫu ruộng hoa", re.IGNORECASE), "hãng Banmu Huatian"),
    (re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:RMB|nhân dân tệ)\b", re.IGNORECASE), r"\1 tệ"),
    (re.compile(r"\bbảo tử\b", re.IGNORECASE), "các bạn"),
]


def _polish_vietnamese_mt_phrases(text: str) -> str:
    out = text or ""
    for pat, repl in _VI_POLISH_REPLACEMENTS:
        out = pat.sub(repl, out)
    return out


def _has_repetition_collapse(orig_texts: list[str], translated_texts: list[str]) -> bool:
    orig_unique = len({t.strip().lower() for t in orig_texts if t.strip()})
    if len(orig_texts) < 4 or orig_unique < 4 or not translated_texts:
        return False
    tr_unique = len({t.strip().lower() for t in translated_texts if t.strip()})
    return (tr_unique / float(len(translated_texts))) < 0.55


def _is_small_ollama_model(model: str) -> bool:
    return bool(re.search(r":(?:0\.5|1|1\.5|1\.7|2)b\b", (model or "").strip().lower()))


def _build_translation_prompt(
    segments: list[TranscriptSegment],
    source_language: str,
    target_language: str,
    context_hint: str = "",
) -> str:
    items = [
        {
            "id": seg.id,
            "speaker_id": seg.speaker_id,
            "duration_sec": round(max(0.3, seg.end - seg.start), 2),
            "text": seg.text,
        }
        for seg in segments
    ]
    ctx_block = f"Bối cảnh video:\n{context_hint}\n\n" if context_hint.strip() else ""
    return (
        f"Bạn là biên kịch lồng tiếng video ngắn (9:16). Hãy dịch các câu thoại từ ngôn ngữ '{source_language}' "
        f"sang ngôn ngữ đích '{target_language}'.\n"
        f"{ctx_block}"
        "Yêu cầu:\n"
        "1. Dịch tự nhiên, đúng văn phong nói review/kể chuyện TikTok, giữ mạch hội thoại giữa các speaker_id.\n"
        "   Ví dụ tiếng Trung mạng -> tiếng Việt: 宝子/宝宝 -> mấy bạn/bạn ơi; 氨基酸洁面乳 -> sữa rửa mặt amino acid; "
        "容易出油 -> rất dễ đổ dầu; 混油皮 -> da hỗn hợp thiên dầu; 护肤 -> skincare/chăm sóc da.\n"
        "2. Dịch đủ ý từng câu theo dữ liệu gốc, KHÔNG tự bịa câu chào mới; đơn vị tiền Trung Quốc (元/人民币/块钱) dịch là 'tệ', tuyệt đối KHÔNG dịch thành 'đô la'.\n"
        "3. Nếu phụ đề gốc có lỗi chính tả nhỏ do OCR (ví dụ: 宝子间 thay vì 宝子问), hãy tự hiểu đúng theo ngữ cảnh.\n"
        "4. KHÔNG dịch nghĩa đen tên kênh, nickname tác giả (ví dụ tên kênh là 香菜 thì xưng 'mình', không dịch là 'rau mùi').\n"
        "5. Độ dài câu dịch súc tích để đọc vừa khoảng thời lượng `duration_sec` của mỗi đoạn.\n"
        "6. Giữ nguyên tên thương hiệu quốc tế, tên sản phẩm, mã model và hoạt chất/thông số kỹ thuật "
        "(VD: The Ordinary, Hyaluronic Acid, B5, SPF 50+, iPhone 16 Pro, USB-C) — không dịch sát nghĩa tên riêng.\n"
        "7. Trả về DUY NHẤT JSON hợp lệ dạng: "
        '{"translations": [{"id": 0, "translated_text": "..."}]}. Không thêm giải thích.\n\n'
        f"Dữ liệu đầu vào:\n{json.dumps(items, ensure_ascii=False)}"
    )


def _merge_translations(
    segments: list[TranscriptSegment],
    translated_rows: list[dict[str, Any]],
) -> list[TranscriptSegment]:
    by_id = {int(r["id"]): str(r.get("translated_text") or "").strip() for r in translated_rows if "id" in r}
    out: list[TranscriptSegment] = []
    for seg in segments:
        tr = by_id.get(seg.id) or seg.text
        out.append(seg.model_copy(update={"translated_text": tr}))
    return out


def _translate_with_gemini(
    segments: list[TranscriptSegment],
    source_language: str,
    target_language: str,
    context_hint: str = "",
) -> list[TranscriptSegment]:
    from app.core.gemini_client import generate_gemini_text

    prompt = _build_translation_prompt(segments, source_language, target_language, context_hint=context_hint)
    raw_text = generate_gemini_text(prompt, max_tokens=4096, timeout=45.0)
    rows = _extract_json_array(raw_text)
    return _merge_translations(segments, rows)


def _translate_with_groq(
    segments: list[TranscriptSegment],
    source_language: str,
    target_language: str,
    context_hint: str = "",
) -> list[TranscriptSegment]:
    from groq import Groq

    client = Groq(api_key=settings.groq_api_key.strip())
    prompt = _build_translation_prompt(segments, source_language, target_language, context_hint=context_hint)
    completion = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
    )
    content = completion.choices[0].message.content or ""
    rows = _extract_json_array(content)
    return _merge_translations(segments, rows)


_CJK_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def _ollama_model_matches(installed_name: str, wanted: str) -> bool:
    inst = installed_name.strip().lower()
    want = wanted.strip().lower()
    if not inst or not want:
        return False
    if inst == want:
        return True
    if ":" not in want and inst == f"{want}:latest":
        return True
    if inst.split(":", 1)[0] == want:
        return True
    return False


def _is_ollama_reachable(base_url: str, model: str | None = None) -> bool:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        return False
    wanted = (settings.ollama_model if model is None else model).strip()
    if not wanted:
        return False
    try:
        resp = httpx.get(f"{url}/api/tags", timeout=1.2)
        if resp.status_code != 200:
            return False
        payload = resp.json()
        models = payload.get("models") or []
        names = [str(m.get("name") or m.get("model") or "") for m in models if isinstance(m, dict)]
        return any(_ollama_model_matches(name, wanted) for name in names)
    except Exception:
        return False


def _translate_with_ollama(
    segments: list[TranscriptSegment],
    source_language: str,
    target_language: str,
    context_hint: str = "",
) -> list[TranscriptSegment]:
    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()
    target_code = normalize_lang_code(target_language)
    if not base_url or not model:
        raise ValueError("Ollama base URL or model is not configured")

    if _is_small_ollama_model(model):
        if "source_language" in inspect.signature(_translate_with_google_free).parameters:
            drafts = _translate_with_google_free(segments, target_code, source_language=source_language)
        else:
            drafts = _translate_with_google_free(segments, target_code)

        draft_map: dict[int, str] = {}
        for d in drafts:
            txt = (d.translated_text or d.text).strip()
            if target_code == "vi":
                txt = _polish_vietnamese_mt_phrases(txt)
            draft_map[d.id] = _postprocess_translation(txt)

        numbered_lines = "\n".join(f"{seg.id}. {draft_map.get(seg.id, seg.text)}" for seg in segments)
        prompt = (
            f"Hãy biên tập lại các câu thoại dưới đây (ngôn ngữ '{target_language}') cho tự nhiên theo giọng review TikTok, "
            f"giữ nguyên đầy đủ ý và đúng thứ tự số thứ tự ({segments[0].id}. đến {segments[-1].id}.), "
            "mỗi câu 1 dòng, KHÔNG gộp dòng, KHÔNG bỏ dòng, KHÔNG đổi số liệu/đơn vị tiền tệ.\n\n"
            f"{numbered_lines}"
        )
        polished_map: dict[int, str] = {}
        try:
            resp = httpx.post(
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Bạn là biên tập viên lời thoại TikTok. Chỉ trả về đúng danh sách các câu đã biên tập "
                                "theo định dạng '0. ...', mỗi dòng 1 câu. Không giải thích thêm."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "keep_alive": "90s",
                    "options": {
                        "temperature": 0.2,
                        "repeat_penalty": 1.15,
                        "num_ctx": 4096,
                    },
                },
                timeout=90.0,
            )
            resp.raise_for_status()
            data = resp.json()
            content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
            seg_ids = {s.id for s in segments}
            for raw_line in content.splitlines():
                m = re.match(r"^\s*(\d+)\s*[\.\)\-:]\s*(.+)$", raw_line.strip())
                if not m:
                    continue
                sid = int(m.group(1))
                if sid not in seg_ids:
                    continue
                val = m.group(2).strip()
                if target_code == "vi":
                    val = _polish_vietnamese_mt_phrases(val)
                val = _postprocess_translation(val)
                if val:
                    polished_map[sid] = val
        except Exception:
            polished_map = {}

        use_polished = len(polished_map) >= max(1, int(len(segments) * 0.75))
        if use_polished:
            cand_texts = [polished_map.get(s.id, draft_map.get(s.id, s.text)) for s in segments]
            if _has_repetition_collapse([s.text for s in segments], cand_texts):
                use_polished = False
            elif target_code == "vi":
                cjk_lines = sum(
                    1
                    for t in cand_texts
                    if len(_CJK_RE.findall(t)) >= max(2, int(len(t) * 0.35))
                )
                if cjk_lines > max(1, int(len(segments) * 0.3)):
                    use_polished = False

        out_small: list[TranscriptSegment] = []
        for seg in segments:
            chosen = polished_map.get(seg.id) if use_polished else None
            final_txt = chosen or draft_map.get(seg.id) or seg.text
            if target_code == "vi":
                final_txt = _polish_vietnamese_mt_phrases(final_txt)
            final_txt = _postprocess_translation(final_txt)
            out_small.append(seg.model_copy(update={"translated_text": final_txt}))
        return out_small

    all_rows: dict[int, str] = {}
    batch_size = 8
    for start in range(0, len(segments), batch_size):
        batch = segments[start : start + batch_size]
        prompt = _build_translation_prompt(batch, source_language, target_language, context_hint=context_hint)
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Bạn là biên kịch dịch thuật lồng tiếng TikTok chuyên nghiệp. "
                            "Chỉ trả về JSON hợp lệ đúng schema {\"translations\": [{\"id\": 0, \"translated_text\": \"...\"}]}. "
                            "Không giải thích, không viết thêm text ngoài JSON."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "format": "json",
                "keep_alive": "90s",
                "options": {
                    "temperature": 0.25,
                    "repeat_penalty": 1.15,
                    "num_ctx": 4096,
                },
            },
            timeout=90.0,
        )
        resp.raise_for_status()
        data = resp.json()
        content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
        if not content:
            raise ValueError("Ollama returned empty content")
        rows = _extract_json_array(content)
        batch_ids = {s.id for s in batch}
        matched = 0
        for row in rows:
            if "id" not in row:
                continue
            try:
                seg_id = int(row["id"])
            except (TypeError, ValueError):
                continue
            if seg_id not in batch_ids:
                continue
            tr_txt = str(row.get("translated_text") or "").strip()
            if target_code == "vi":
                tr_txt = _polish_vietnamese_mt_phrases(tr_txt)
            tr_txt = _postprocess_translation(tr_txt)
            if tr_txt:
                all_rows[seg_id] = tr_txt
                matched += 1
        if matched < max(1, int(len(batch) * 0.7)):
            raise ValueError(f"Ollama translated only {matched}/{len(batch)} segments in batch")
        batch_tr_texts = [all_rows.get(s.id, "") for s in batch]
        if _has_repetition_collapse([s.text for s in batch], batch_tr_texts):
            raise ValueError("Ollama output collapsed into repeated text")

    if target_code == "vi":
        cjk_lines = sum(
            1
            for s in segments
            if s.id in all_rows and len(_CJK_RE.findall(all_rows[s.id])) >= max(2, int(len(all_rows[s.id]) * 0.35))
        )
        if cjk_lines > max(1, int(len(segments) * 0.3)):
            raise ValueError(f"Ollama left too many untranslated CJK lines ({cjk_lines}/{len(segments)})")

    out: list[TranscriptSegment] = []
    for seg in segments:
        tr = all_rows.get(seg.id) or seg.text
        out.append(seg.model_copy(update={"translated_text": tr}))
    return out


def _google_translate_with_backoff(translator: Any, text: str, timeout_s: float = 12.0) -> str:
    global _LAST_GOOGLE_TS
    last_exc: Exception | None = None
    for attempt in range(4):
        elapsed = time.monotonic() - _LAST_GOOGLE_TS
        if elapsed < 0.35:
            time.sleep(0.35 - elapsed)
        try:
            _LAST_GOOGLE_TS = time.monotonic()
            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(translator.translate, text)
            try:
                res = future.result(timeout=timeout_s)
            except FutureTimeoutError as exc:
                future.cancel()
                executor.shutdown(wait=False, cancel_futures=True)
                raise TimeoutError(f"GoogleTranslator timed out after {timeout_s:.1f}s") from exc
            else:
                executor.shutdown(wait=False)
            return str(res or text).strip()
        except Exception as exc:
            last_exc = exc
            if isinstance(exc, TimeoutError):
                raise
            msg = str(exc).lower()
            if "too many requests" in msg or "429" in msg or "server error" in msg:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
    if last_exc:
        raise last_exc
    return text


def _translate_lines_with_gtx(
    lines: list[str],
    gt_target: str,
    timeout: float = 10.0,
) -> Optional[list[str]]:
    if not lines:
        return []
    joined = "\n".join(lines)
    try:
        resp = httpx.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": "auto",
                "tl": gt_target,
                "dt": "t",
                "q": joined,
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
            return None
        translated_block = "".join(
            str(part[0]) for part in payload[0] if isinstance(part, list) and part and part[0]
        )
        split_lines = [p.strip() for p in translated_block.splitlines()]
        if len(split_lines) == len(lines):
            return split_lines
    except Exception:
        return None
    return None


def _translate_lines_with_clients5(
    lines: list[str],
    gt_target: str,
    timeout: float = 10.0,
) -> Optional[list[str]]:
    if not lines:
        return []
    joined = "\n".join(lines)
    try:
        resp = httpx.post(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "auto", "tl": gt_target},
            data={"q": joined},
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        translated_block = ""
        if isinstance(payload, list) and payload:
            first = payload[0]
            if isinstance(first, list) and first:
                translated_block = str(first[0] or "")
            elif isinstance(first, str):
                translated_block = first
        if not translated_block:
            return None
        split_lines = [p.strip() for p in translated_block.splitlines()]
        if len(split_lines) == len(lines):
            return split_lines
    except Exception:
        return None
    return None


def _translate_with_mymemory(text: str, source_code: str, target_code: str) -> str | None:
    src = "zh-CN" if source_code == "zh" else (source_code or "en")
    tgt = "zh-CN" if target_code == "zh" else target_code
    if src == tgt:
        return text
    try:
        resp = httpx.get(
            f"https://api.mymemory.translated.net/get?q={quote(text)}&langpair={src}|{tgt}",
            timeout=8.0,
        )
        if resp.status_code == 200:
            txt = ((resp.json().get("responseData") or {}).get("translatedText")) or ""
            txt = str(txt).strip()
            if txt and "MYMEMORY WARNING" not in txt.upper():
                return txt
    except Exception:
        pass
    return None


_SENTENCE_STARTER_WORDS = {
    "this", "that", "these", "those", "there", "here", "what", "when", "where", "why", "how",
    "who", "which", "watch", "check", "look", "press", "exact", "tell", "make", "take", "give",
    "get", "try", "trying", "use", "using", "buy", "buying", "click", "tap", "save", "follow",
    "share", "comment", "just", "only", "very", "really", "please", "never", "always", "every",
    "winter", "summer", "spring", "autumn", "morning", "night", "today", "now", "wait", "stop",
    "start", "keep", "need", "want", "love", "like", "apply", "rinse", "wash", "open", "close",
    "discover", "introducing", "meet", "say", "hello", "hey", "hi", "welcome", "my", "your",
    "our", "their", "its", "new", "best", "top", "real", "free", "testing", "unboxing",
    "reviewing", "wearing",
}

_COMMON_EN_PROSE_WORDS = {
    "the", "a", "an", "and", "or", "but", "for", "to", "of", "in", "on", "at", "by", "from", "with",
    "into", "onto", "about", "over", "under", "your", "my", "our", "their", "its", "this", "that",
    "these", "those", "here", "there", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "can", "could", "should", "must", "may",
    "how", "why", "what", "when", "where", "who", "which", "best", "worst", "top", "good", "great",
    "better", "new", "old", "big", "small", "fast", "easy", "simple", "free", "real", "true", "secret",
    "secrets", "way", "ways", "tip", "tips", "trick", "tricks", "guide", "review", "routine", "tutorial",
    "mistake", "mistakes", "reason", "reasons", "thing", "things", "day", "days", "night", "morning",
    "daily", "today", "now", "never", "always", "every", "ever", "just", "only", "very", "really",
    "more", "most", "less", "all", "some", "any", "no", "not", "winter", "summer", "spring", "autumn",
    "skin", "skincare", "hair", "face", "body", "feeling", "feel", "tight", "dull", "dry", "oily",
    "glowing", "smooth", "fresh", "clean", "fix", "save", "money", "time", "life", "make", "use",
    "try", "get", "find", "stop", "start", "keep", "need", "want", "love", "like", "know", "watch",
    "look", "check", "buy", "click", "tap", "follow", "share", "comment", "unboxing", "haul", "shorts",
}

# Title-Case / CamelCase brand or product tokens (e.g. "Ordinary", "iPhone", "Roche-Posay", "CeraVe")
_CAP_WORD = r"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*|[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)"
_CAMEL_BRAND = r"(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)"
_MODEL_CODE = r"(?:[A-Z]{1,4}-\d+[A-Z0-9+-]*|[A-Z]{1,4}\d+[A-Z0-9+]*)"
_SPEC_CONT = rf"(?:\d+(?:\.\d+)?%|\+|&|{_MODEL_CODE}|\d+\+?)"
_BRAND_PHRASE_RE = re.compile(
    rf"\b(?:"
    rf"The\s+{_CAP_WORD}(?:\s+(?:{_CAP_WORD}|{_SPEC_CONT}))*"
    rf"|{_CAMEL_BRAND}(?:\s+(?:{_CAP_WORD}|{_SPEC_CONT}))*"
    rf"|{_CAP_WORD}\s+{_MODEL_CODE}(?:\s+(?:{_CAP_WORD}|{_SPEC_CONT}))*"
    rf"|{_CAP_WORD}(?:\s+{_CAP_WORD})+(?:\s+(?:{_CAP_WORD}|{_SPEC_CONT}))*"
    rf")"
)
_SPEC_TOKEN_RE = re.compile(
    r"(?<!\w)(?:\d+(?:\.\d+)?%\s*\+\s*[A-Z]\d+|SPF\s*\d+\+?|PA\+{1,4}|USB-C|Wi-Fi(?:\s*\d+[A-Za-z]*)?|"
    r"[A-Z]{1,4}-\d+[A-Z0-9+-]*|[A-Z]{1,3}\d+[A-Z0-9+]*|\d+[KkGg]\b|(?:AHA|BHA|PHA|UVA|UVB))(?!\w)"
)
_PLACEHOLDER_RESTORE_RE = re.compile(r"zxq\s*(\d+)\s*qxz", re.IGNORECASE)


def _is_all_caps_shouting(text: str) -> bool:
    alpha = [ch for ch in text if ch.isalpha()]
    if len(alpha) < 8:
        return False
    upper = sum(1 for ch in alpha if ch.isupper())
    return (upper / len(alpha)) >= 0.78


def _has_strong_brand_or_spec_signal(phrase: str) -> bool:
    """True when phrase contains CamelCase (iPhone, CeraVe), hyphenated brand/model (Roche-Posay, WH-1000XM5), or digits."""
    return bool(re.search(r"[a-z][A-Z]|[A-Za-z]+-[A-Za-z0-9]+|\d", phrase))


def _looks_like_title_case_prose(phrase: str) -> bool:
    """Detect Title-Case English prose headlines (e.g. 'Best Morning Skincare Routine For Dry Skin')."""
    if _has_strong_brand_or_spec_signal(phrase):
        return False
    words = [w.lower().strip(".,;:!?\"'()") for w in phrase.split()]
    words = [w for w in words if w and any(ch.isalpha() for ch in w)]
    if not words:
        return True
    # Exclude leading "the" when checking "The <Brand>"
    check_words = words[1:] if len(words) >= 2 and words[0] == "the" else words
    prose_hits = sum(1 for w in check_words if w in _COMMON_EN_PROSE_WORDS)
    if len(check_words) >= 2 and (prose_hits / float(len(check_words))) >= 0.5:
        return True
    if len(check_words) >= 3 and prose_hits >= 2:
        return True
    return False


def _is_title_case_sentence(text: str) -> bool:
    words = [w.strip(".,;:!?\"'()") for w in text.split()]
    alpha_words = [w for w in words if len(w) >= 2 and w[0].isalpha()]
    if len(alpha_words) < 4:
        return False
    cap_count = sum(1 for w in alpha_words if w[0].isupper())
    prose_hits = sum(1 for w in alpha_words if w.lower() in _COMMON_EN_PROSE_WORDS)
    return (cap_count / float(len(alpha_words))) >= 0.75 and prose_hits >= 2


def _protect_untranslatable_spans(text: str, target_code: str) -> tuple[str, dict[str, str]]:
    """
    Replace brand names, multi-word proper nouns, and alphanumeric product/spec codes with
    MT-safe placeholders so free translators don't mistranslate proper nouns (e.g. 'The Ordinary').
    """
    if not text or target_code == "en" or _is_all_caps_shouting(text):
        return text, {}

    # Only run Latin proper-noun protection when ASCII letters are present
    if not any("A" <= ch <= "Z" for ch in text):
        return text, {}

    title_case_sent = _is_title_case_sentence(text)
    mapping: dict[str, str] = {}

    def _register(span: str) -> str:
        idx = len(mapping)
        token = f"ZXQ{idx}QXZ"
        mapping[str(idx)] = span
        return token

    def _brand_repl(m: re.Match[str]) -> str:
        phrase = m.group(0)
        start = m.start()
        prefix = ""

        # If phrase starts at a sentence boundary with a common English starter word (not "The <Brand>"),
        # leave that starter word outside the placeholder so the sentence still translates naturally.
        at_sent_start = start == 0 or bool(re.search(r"[.!?]\s+$", text[:start]))
        tokens = phrase.split()
        if at_sent_start and len(tokens) >= 2 and tokens[0].lower() in _SENTENCE_STARTER_WORDS:
            first_word = tokens[0]
            rest = phrase[len(first_word) :].lstrip()
            rest_words = rest.split()
            # Only protect remainder if it still has >= 2 tokens or a CamelCase/spec token
            has_brand_signal = len(rest_words) >= 2 or any(
                re.search(r"[a-z][A-Z]|\d", w) for w in rest_words
            )
            if not has_brand_signal:
                return phrase
            prefix = first_word + " "
            phrase = rest

        # Never protect Title-Case English prose headlines (e.g. "Best Morning Skincare Routine For Dry Skin")
        if _looks_like_title_case_prose(phrase):
            return m.group(0)
        if title_case_sent and not _has_strong_brand_or_spec_signal(phrase):
            return m.group(0)

        # Avoid protecting a 2-word span where the second token is just "+" or "&"
        cleaned_tokens = [t for t in phrase.split() if t not in ("+", "&")]
        if len(cleaned_tokens) < 2 and not re.search(r"[a-z][A-Z]|\d", phrase):
            return m.group(0)

        # Strip trailing dangling "+" or "&" from the protected span
        trail = ""
        while phrase.endswith((" +", " &")):
            trail = phrase[-2:] + trail
            phrase = phrase[:-2]

        return prefix + _register(phrase) + trail

    protected = _BRAND_PHRASE_RE.sub(_brand_repl, text)

    def _spec_repl(m: re.Match[str]) -> str:
        span = m.group(0)
        if span.upper().startswith("ZXQ") and span.upper().endswith("QXZ"):
            return span
        return _register(span)

    protected = _SPEC_TOKEN_RE.sub(_spec_repl, protected)
    return protected, mapping


def _restore_protected_spans(translated: str, mapping: dict[str, str]) -> Optional[str]:
    """Restore placeholders back into translated text; return None if any placeholder was lost."""
    if not mapping:
        return translated

    found_keys: set[str] = set()

    def _repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in mapping:
            found_keys.add(key)
            return mapping[key]
        return m.group(0)

    restored = _PLACEHOLDER_RESTORE_RE.sub(_repl, translated)
    if len(found_keys) != len(mapping):
        return None
    return restored


def _postprocess_translation(text: str) -> str:
    txt = re.sub(r"\s+", " ", (text or "")).strip()
    txt = re.sub(r"\s+([,.;:!?])", r"\1", txt)
    if txt:
        # Capitalize first alphabetic character if sentence begins lowercase (except brand camelCase like iPhone)
        first_word = txt.split(" ", 1)[0]
        if first_word and first_word[0].islower() and not any(ch.isupper() for ch in first_word[1:]):
            txt = txt[0].upper() + txt[1:]
    return txt


def _translate_with_google_free(
    segments: list[TranscriptSegment],
    target_language: str,
    source_language: str = "en",
) -> list[TranscriptSegment]:
    from deep_translator import GoogleTranslator

    code = normalize_lang_code(target_language)
    src_code = normalize_lang_code(source_language) if source_language else "en"
    gt_target = "zh-CN" if code == "zh" else code
    is_real_dt = getattr(GoogleTranslator, "__module__", "").startswith("deep_translator")
    translator = GoogleTranslator(source="auto", target=gt_target)

    # Normalize each segment to a single line and protect brand/spec spans before MT
    indexed_lines: list[tuple[int, str, str, dict[str, str]]] = []
    results: dict[int, str] = {}
    for idx, seg in enumerate(segments):
        clean = " ".join(seg.text.splitlines()).strip()
        if not clean:
            results[idx] = ""
            continue
        protected, mapping = _protect_untranslatable_spans(clean, code)
        # If the entire segment is just a protected brand/product name (+ punctuation), keep it verbatim!
        stripped_check = _PLACEHOLDER_RESTORE_RE.sub("", protected).strip(" .,;:!?-_()[]\"'")
        if mapping and not stripped_check:
            results[idx] = clean
            continue
        indexed_lines.append((idx, clean, protected, mapping))

    chunks: list[list[tuple[int, str, str, dict[str, str]]]] = []
    cur_chunk: list[tuple[int, str, str, dict[str, str]]] = []
    cur_chars = 0
    for item in indexed_lines:
        if cur_chunk and (len(cur_chunk) >= 25 or cur_chars + len(item[2]) + 1 > 2500):
            chunks.append(cur_chunk)
            cur_chunk = []
            cur_chars = 0
        cur_chunk.append(item)
        cur_chars += len(item[2]) + 1
    if cur_chunk:
        chunks.append(cur_chunk)

    gtx_blocked = False
    clients5_blocked = False
    dt_blocked = False
    mm_blocked = False
    offline_used = False

    def _try_offline(raw_text: str) -> Optional[str]:
        nonlocal offline_used
        try:
            hit = translate_text_offline(raw_text, target_lang=code, source_lang=src_code)
            if hit and hit.strip().lower() != raw_text.strip().lower():
                offline_used = True
                return hit.strip()
        except Exception:
            pass
        return None

    def _translate_single_raw(raw_text: str) -> str:
        nonlocal gtx_blocked, clients5_blocked, dt_blocked, mm_blocked
        if is_real_dt and not clients5_blocked:
            c5_single = _translate_lines_with_clients5([raw_text], gt_target)
            if c5_single is not None and c5_single[0]:
                return c5_single[0]
            clients5_blocked = True
        if is_real_dt and not gtx_blocked:
            gtx_single = _translate_lines_with_gtx([raw_text], gt_target)
            if gtx_single is not None and gtx_single[0]:
                return gtx_single[0]
            gtx_blocked = True
        if not dt_blocked:
            try:
                return _google_translate_with_backoff(translator, raw_text) or raw_text
            except Exception:
                if is_real_dt:
                    dt_blocked = True
        if not mm_blocked:
            mm = _translate_with_mymemory(raw_text, src_code, code)
            if mm and mm.strip().lower() != raw_text.strip().lower():
                return mm
            if is_real_dt:
                mm_blocked = True
        # Final 100% free offline neural translation fallback (Argos Translate)
        offline_hit = _try_offline(raw_text)
        return offline_hit or raw_text

    def _finalize_line(orig: str, raw_tr: str, mapping: dict[str, str]) -> str:
        if mapping:
            restored = _restore_protected_spans(raw_tr, mapping)
            if restored is None:
                # Placeholder lost by MT engine -> re-translate unprotected string cleanly
                restored = _translate_single_raw(orig)
            return _postprocess_translation(restored or orig)
        return _postprocess_translation(raw_tr or orig)

    for chunk in chunks:
        batch_ok = False
        chunk_lines = [prot for _, _, prot, _ in chunk]
        if is_real_dt and not gtx_blocked:
            gtx_lines = _translate_lines_with_gtx(chunk_lines, gt_target)
            if gtx_lines is not None:
                for (seg_idx, orig, _, mapping), tr in zip(chunk, gtx_lines):
                    results[seg_idx] = _finalize_line(orig, tr or orig, mapping)
                batch_ok = True
            else:
                gtx_blocked = True

        if not batch_ok and is_real_dt and not clients5_blocked:
            c5_lines = _translate_lines_with_clients5(chunk_lines, gt_target)
            if c5_lines is not None:
                for (seg_idx, orig, _, mapping), tr in zip(chunk, c5_lines):
                    results[seg_idx] = _finalize_line(orig, tr or orig, mapping)
                batch_ok = True

        if not batch_ok and not dt_blocked:
            joined = "\n".join(chunk_lines)
            try:
                translated_block = _google_translate_with_backoff(translator, joined)
                split_lines = [p.strip() for p in translated_block.splitlines()]
                if len(split_lines) == len(chunk):
                    for (seg_idx, orig, _, mapping), tr in zip(chunk, split_lines):
                        results[seg_idx] = _finalize_line(orig, tr or orig, mapping)
                    batch_ok = True
            except Exception:
                batch_ok = False
                if is_real_dt:
                    dt_blocked = True

        if not batch_ok:
            for seg_idx, orig, prot, mapping in chunk:
                tr = _translate_single_raw(prot)
                results[seg_idx] = _finalize_line(orig, tr, mapping)

    return [
        seg.model_copy(update={"translated_text": results.get(idx, seg.text.strip())})
        for idx, seg in enumerate(segments)
    ]


def translate_segments_cached(
    job_dir: Path,
    asr_hash: str,
    segments: list[TranscriptSegment],
    source_language: str,
    target_language: str,
    *,
    force_retranslate: bool = False,
) -> tuple[list[TranscriptSegment], str, bool]:
    """Translate segments to any target_language with cache keyed by (asr_hash, target_language)."""
    target_code = normalize_lang_code(target_language)
    source_code = normalize_lang_code(source_language)

    tr_dir = job_dir / "translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    cache_file = tr_dir / f"{target_code}.json"

    if not force_retranslate and cache_file.exists():
        try:
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            if payload.get("asr_hash") == asr_hash:
                cached_segs = [TranscriptSegment.model_validate(s) for s in payload.get("segments", [])]
                if len(cached_segs) == len(segments):
                    return cached_segs, str(payload.get("engine") or "cached"), True
        except Exception:
            pass

    if source_code == target_code:
        translated = [s.model_copy(update={"translated_text": s.text}) for s in segments]
        engine = "passthrough"
    else:
        translated = None
        engine = ""
        context_hint = _load_job_translation_context(job_dir)
        nicknames = _extract_channel_nicknames(job_dir)
        working_segments = [
            s.model_copy(update={"text": _preprocess_source_segment_text(s.text, source_code, nicknames)})
            for s in segments
        ]
        if settings.gemini_api_key.strip():
            try:
                translated = _translate_with_gemini(
                    working_segments, source_code, target_language, context_hint=context_hint
                )
                engine = "gemini"
            except Exception:
                translated = None

        if translated is None and settings.groq_api_key.strip():
            try:
                translated = _translate_with_groq(
                    working_segments, source_code, target_language, context_hint=context_hint
                )
                engine = "groq"
            except Exception:
                translated = None

        if (
            translated is None
            and settings.ollama_model.strip()
            and _is_ollama_reachable(settings.ollama_base_url)
        ):
            try:
                translated = _translate_with_ollama(
                    working_segments, source_code, target_language, context_hint=context_hint
                )
                engine = f"ollama:{settings.ollama_model.strip()}"
            except Exception:
                translated = None

        if translated is None:
            if "source_language" in inspect.signature(_translate_with_google_free).parameters:
                translated = _translate_with_google_free(
                    working_segments, target_code, source_language=source_code
                )
            else:
                translated = _translate_with_google_free(working_segments, target_code)
            if target_code == "vi":
                translated = [
                    tr.model_copy(
                        update={"translated_text": _postprocess_translation(_polish_vietnamese_mt_phrases(tr.translated_text))}
                    )
                    for tr in translated
                ]
            engine = "deep_translator"

        # Preserve original segment text while keeping newly translated text
        if translated is not None and len(translated) == len(segments):
            translated = [
                orig.model_copy(update={"translated_text": tr.translated_text})
                for orig, tr in zip(segments, translated)
            ]

    cache_file.write_text(
        json.dumps(
            {
                "asr_hash": asr_hash,
                "source_language": source_code,
                "target_language": target_code,
                "engine": engine,
                "segments": [s.model_dump() for s in translated],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return translated, engine, False
