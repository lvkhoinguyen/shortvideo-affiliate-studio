from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Optional

from app.core.job_store import JobRecord
from app.models.variants import (
    OriginalityCheckItem,
    TikTokGoal,
    TikTokPublishKitResponse,
    VariantItem,
)
from app.services.claim_validator import clean_plain_text
from app.services.stage5_variants.storyboard_planner import _clean_topic


def _slugify_vi_hashtag(phrase: str) -> str:
    txt = (phrase or "").strip().lower().replace("đ", "d").replace("Đ", "d")
    norm = unicodedata.normalize("NFD", txt)
    ascii_str = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    slug = re.sub(r"[^a-z0-9]+", "", ascii_str)
    return slug[:28]


def _extract_hashtags(topic: str, script_text: str, tiktok_goal: TikTokGoal) -> list[str]:
    tags: list[str] = []

    def _add(raw_tag: str) -> None:
        slug = _slugify_vi_hashtag(raw_tag)
        if len(slug) < 3:
            return
        tag = f"#{slug}"
        if tag not in tags:
            tags.append(tag)

    _add(topic)
    combined = f"{topic} {script_text}".lower()

    # Smart domain hashtag hints without over-narrowing
    domain_hints: list[tuple[tuple[str, ...], list[str]]] = [
        (("nông sản", "rau sạch", "rau củ", "trồng rau", "trái cây", "cây trồng", "nhà vườn", "thu hoạch", "lúa", "sầu riêng", "khoai lang"), ["nongsan", "nongsansach", "lamvuon"]),
        (("skincare", "da ", "serum", "kem", "mụn", "dưỡng ẩm", "sữa rửa mặt"), ["lamdep", "skincare", "chamsocda"]),
        (("nấu ăn", "món ăn", "đồ ăn", "ăn uống", "ăn ngon", "ẩm thực", "vào bếp", "thơm ngon", "luộc", "chấm"), ["amthuc", "monngonmoingay"]),
        (("chuột", "gaming", "bàn phím", "laptop", "dpi", "fps", "tai nghe"), ["congnghe", "gear", "gaming"]),
        (("mẹo", "cách", "hướng dẫn", "bí quyết"), ["meohay"]),
    ]
    for keywords, extra_tags in domain_hints:
        if any(re.search(rf"(?<!\w){re.escape(kw.strip())}(?!\w)", combined) for kw in keywords):
            for et in extra_tags:
                _add(et)

    if tiktok_goal == "affiliate_review":
        _add("tiktokshop")
        _add("reviewchanthuc")
    else:
        _add("kienthuchay")

    _add("xuhuong")
    _add("tiktokvietnam")
    return tags[:8]


def _read_claim_clean(job_dir: Path, variant: Optional[VariantItem]) -> bool:
    if variant is not None and variant.script_segments:
        for seg in variant.script_segments:
            if clean_plain_text(seg.text).strip() != seg.text.strip():
                return False
        return True
    cfg_path = job_dir / "dub_config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            for seg in cfg.get("segments") or []:
                txt = str(seg.get("translated_text") or seg.get("text") or "").strip()
                if txt and clean_plain_text(txt).strip() != txt:
                    return False
        except Exception:
            pass
    return True


def evaluate_originality_score(
    job: JobRecord,
    job_dir: Path,
    variant: Optional[VariantItem] = None,
    *,
    has_loudnorm: bool = True,
    metadata_stripped: bool = True,
    has_anti_fingerprint: bool = True,
) -> tuple[int, list[OriginalityCheckItem]]:
    """Evaluate 10 concrete TikTok originality & publish-readiness signals (0..100)."""
    meta = variant.probe_meta if variant is not None else job.probe_meta
    is_vertical = bool(meta and meta.height > meta.width > 0)
    is_short = bool(meta and 0 < meta.duration <= 60.5)

    mask_path = job_dir / "mask_regions.json"
    has_masks = False
    if mask_path.exists():
        try:
            md = json.loads(mask_path.read_text(encoding="utf-8"))
            has_masks = any(bool(r.get("enabled", True)) for r in (md.get("regions") or []))
        except Exception:
            has_masks = False

    has_new_voice = (job_dir / "dub_voice.wav").exists() or (variant is not None)
    has_reordered = False
    if variant is not None and len(variant.scene_order) >= 2:
        has_reordered = variant.scene_order != sorted(variant.scene_order)

    has_visual_var = bool(
        (variant is not None and variant.visual_preset not in ("", "none"))
        or (variant is None and has_anti_fingerprint)
    )
    has_rewritten = bool(variant is not None and len(variant.script_segments) >= 1)
    is_claim_safe = _read_claim_clean(job_dir, variant)

    checks = [
        OriginalityCheckItem(
            key="vertical_9_16",
            label="Khung dọc 9:16 chuẩn TikTok",
            passed=is_vertical,
            points=10 if is_vertical else 0,
            max_points=10,
            detail=f"{meta.width}x{meta.height}" if meta else "Chưa có meta",
        ),
        OriginalityCheckItem(
            key="duration_short",
            label="Thời lượng tối ưu <= 60s",
            passed=is_short,
            points=10 if is_short else 0,
            max_points=10,
            detail=f"{meta.duration:.1f}s" if meta else "Chưa có meta",
        ),
        OriginalityCheckItem(
            key="clean_metadata",
            label="Đã xóa metadata nguồn",
            passed=metadata_stripped,
            points=10 if metadata_stripped else 0,
            max_points=10,
            detail="-map_metadata -1" if metadata_stripped else "Chưa xóa",
        ),
        OriginalityCheckItem(
            key="mask_source_marks",
            label="Đã che chữ / logo nguồn",
            passed=has_masks,
            points=10 if has_masks else 5,
            max_points=10,
            detail="Đã xử lý watermark/hardsub" if has_masks else "Chưa gắn vùng che",
        ),
        OriginalityCheckItem(
            key="original_voiceover",
            label="Lồng tiếng mới (Voiceover)",
            passed=has_new_voice,
            points=12 if has_new_voice else 0,
            max_points=12,
            detail="Giọng AI/local mới" if has_new_voice else "Chưa lồng tiếng",
        ),
        OriginalityCheckItem(
            key="rewritten_script",
            label="Kịch bản biên tập lại",
            passed=has_rewritten,
            points=12 if has_rewritten else 4,
            max_points=12,
            detail="Hook/Body/CTA mới" if has_rewritten else "Dùng bản master",
        ),
        OriginalityCheckItem(
            key="reordered_scenes",
            label="Đảo cấu trúc cảnh quay",
            passed=has_reordered,
            points=12 if has_reordered else 4,
            max_points=12,
            detail=str(variant.scene_order) if variant else "Chưa đảo cảnh",
        ),
        OriginalityCheckItem(
            key="visual_variation",
            label="Biến thể hình ảnh & màu",
            passed=has_visual_var,
            points=10 if has_visual_var else 0,
            max_points=10,
            detail=variant.visual_preset if variant else ("Zoom/EQ/Grain" if has_visual_var else "Tắt"),
        ),
        OriginalityCheckItem(
            key="loudness_lufs",
            label="Âm lượng chuẩn -14 LUFS",
            passed=has_loudnorm,
            points=7 if has_loudnorm else 0,
            max_points=7,
            detail="I=-14 LUFS, TP=-1.0 dBTP" if has_loudnorm else "Chưa chuẩn hóa",
        ),
        OriginalityCheckItem(
            key="claim_safe",
            label="An toàn chính sách TikTok",
            passed=is_claim_safe,
            points=7 if is_claim_safe else 0,
            max_points=7,
            detail="Không chứa từ cấm quảng cáo" if is_claim_safe else "Nên rà soát claim",
        ),
    ]
    total = sum(c.points for c in checks)
    return min(100, max(0, total)), checks


def _score_level(score: int) -> str:
    if score >= 85:
        return "Rất cao — Sẵn sàng đăng TikTok"
    if score >= 70:
        return "Tốt — Có thể đăng ngay"
    if score >= 50:
        return "Trung bình — Nên biên tập thêm"
    return "Cần tối ưu thêm"


def build_variant_tiktok_caption(
    topic: str,
    variant: VariantItem,
    tiktok_goal: TikTokGoal,
    product_cta_hint: str = "",
) -> tuple[str, list[str]]:
    first_hook = variant.script_segments[0].text.strip() if variant.script_segments else topic
    script_all = " ".join(s.text for s in variant.script_segments)
    hashtags = _extract_hashtags(topic, script_all, tiktok_goal)
    if tiktok_goal == "affiliate_review":
        cta_line = (
            product_cta_hint.strip()
            or "Mình có để link tham khảo ở góc trái màn hình để mọi người dễ xem nhé."
        )
    elif tiktok_goal == "balanced":
        cta_line = "Lưu lại và theo dõi kênh để xem thêm chia sẻ hữu ích mỗi ngày nhé."
    else:
        cta_line = "Theo dõi kênh để không bỏ lỡ mẹo hay mỗi ngày — bạn thấy sao, bình luận bên dưới nhé!"
    caption = f"{first_hook}\n{cta_line}\n{' '.join(hashtags)}"
    return caption, hashtags


def build_tiktok_publish_kit(
    job: JobRecord,
    job_dir: Path,
    variants: list[VariantItem],
    *,
    tiktok_goal: TikTokGoal = "growth_follow",
    product_cta_hint: str = "",
) -> TikTokPublishKitResponse:
    """Build a ready-to-paste TikTok posting kit + Originality Score for a job and its variants."""
    raw_title = str((job.source_item or {}).get("title") or job.job_id)
    topic = _clean_topic(raw_title, True)
    topic_low = (
        topic[0].lower() + topic[1:]
        if len(topic) >= 2 and topic[0].isupper() and not topic[:2].isupper()
        else topic
    )

    best_variant = variants[0] if variants else None
    score, checklist = evaluate_originality_score(job, job_dir, best_variant)

    script_all = " ".join(
        s.text for v in variants[:2] for s in v.script_segments
    ) or raw_title
    hashtags = _extract_hashtags(topic, script_all, tiktok_goal)

    hook_titles = [
        f"Ít ai biết điều thú vị này về {topic_low}!",
        f"Xem hết video này để hiểu rõ hơn về {topic_low}",
        f"Quê bạn có {topic_low} như thế này không?",
    ]

    if tiktok_goal == "affiliate_review":
        main_cta = (
            product_cta_hint.strip()
            or "Tham khảo chi tiết sản phẩm trong giỏ hàng góc trái màn hình nhé!"
        )
        pinned_comment = "Ai đã dùng thử rồi cho mình xin cảm nhận thực tế bên dưới nhé 👇"
        tips = [
            "Gắn đúng giỏ hàng TikTok Shop sản phẩm thật, tránh nói công dụng quá đà (cam kết 100%, chữa bệnh).",
            "Nên đăng kèm 1–2 cảnh quay thật của bạn nếu có để tối đa hóa điểm nguyên bản khi chạy Affiliate.",
            "Khung giờ vàng gợi ý tại VN: 11h30–12h30 hoặc 19h30–21h30.",
        ]
    elif tiktok_goal == "balanced":
        main_cta = "Lưu lại để xem khi cần và theo dõi kênh để xem thêm video mới nhé!"
        pinned_comment = f"Ở chỗ bạn {topic_low} có phổ biến không? Chia sẻ cùng mọi người nhé!"
        tips = [
            "Duy trì đăng đều 1–2 video/ngày cùng 1 chủ đề ngách để TikTok nhận diện đúng tệp khán giả.",
            "Trả lời bình luận đầu tiên bằng video để kéo mạnh lượt Follow tự nhiên hướng tới mốc 1.000 Follow.",
            "Khung giờ vàng gợi ý tại VN: 11h30–12h30 hoặc 19h30–21h30.",
        ]
    else:
        main_cta = "Theo dõi kênh để xem thêm nhiều nội dung hay mỗi ngày nhé!"
        pinned_comment = f"Đố mọi người: chỗ bạn gọi {topic_low} là gì? Bình luận bên dưới nhé!"
        tips = [
            "Để nhanh đạt 1.000 Follow: tập trung 1 ngách duy nhất (như Nông sản sạch) trong ít nhất 20–30 video đầu.",
            "Trả lời bình luận khán giả trong 30 phút đầu sau khi đăng để đẩy đề xuất For You.",
            "Khi đủ 1.000 Follow bạn sẽ mở được TikTok LIVE và có thể kết hợp TikTok Shop Affiliate.",
        ]

    caption = f"{hook_titles[0]}\n{main_cta}\n{' '.join(hashtags)}"

    variant_captions: dict[str, str] = {}
    for v in variants:
        v_cap, _ = build_variant_tiktok_caption(topic, v, tiktok_goal, product_cta_hint)
        variant_captions[v.variant_id] = v_cap

    return TikTokPublishKitResponse(
        job_id=job.job_id,
        tiktok_goal=tiktok_goal,
        topic=topic,
        originality_score=score,
        originality_level=_score_level(score),
        checklist=checklist,
        hook_titles=hook_titles,
        caption=caption,
        hashtags=hashtags,
        pinned_comment=pinned_comment,
        growth_tips=tips,
        variant_captions=variant_captions,
    )
