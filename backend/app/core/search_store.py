from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.config import settings
from app.models.search import (
    Platform,
    ReviewStatus,
    SearchCollectionItem,
    SearchCollectionRecord,
    SearchCollectionSummary,
    SearchRequest,
    SearchResponse,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _summarize_record(record: SearchCollectionRecord) -> SearchCollectionSummary:
    pending = 0
    approved = 0
    rejected = 0
    downloaded = 0
    for entry in record.items:
        if entry.review_status == "approved":
            approved += 1
        elif entry.review_status == "rejected":
            rejected += 1
        else:
            pending += 1
        if entry.job_id:
            downloaded += 1

    return SearchCollectionSummary(
        collection_id=record.collection_id,
        topic=record.topic,
        query=record.query,
        created_at=record.created_at,
        updated_at=record.updated_at,
        platforms=record.platforms,
        total_count=len(record.items),
        pending_count=pending,
        approved_count=approved,
        rejected_count=rejected,
        downloaded_count=downloaded,
    )


class SearchCollectionStore:
    """File-backed store for persisted Stage 1 topic search collections and review queues."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = root or settings.search_lists_path
        self.root.mkdir(parents=True, exist_ok=True)

    def _get_file_path(self, collection_id: str) -> Path:
        safe_id = Path(collection_id).name
        if safe_id != collection_id or not safe_id:
            raise ValueError(f"Invalid collection_id: {collection_id}")
        target = (self.root / f"{safe_id}.json").resolve()
        if not str(target).startswith(str(self.root.resolve())):
            raise ValueError("Unsafe collection path")
        return target

    def save_collection(self, record: SearchCollectionRecord) -> SearchCollectionRecord:
        path = self._get_file_path(record.collection_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        record.updated_at = _utc_now_iso()
        path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        return record

    def get_collection(self, collection_id: str) -> Optional[SearchCollectionRecord]:
        try:
            path = self._get_file_path(collection_id)
        except ValueError:
            return None
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return SearchCollectionRecord.model_validate(data)

    def create_or_append_from_search(
        self,
        req: SearchRequest,
        response: SearchResponse,
    ) -> SearchCollectionRecord:
        now = _utc_now_iso()
        if req.collection_id:
            existing = self.get_collection(req.collection_id)
            if existing is not None:
                seen_keys = {(entry.item.platform, entry.item.id) for entry in existing.items}
                for item in response.items:
                    key = (item.platform, item.id)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    existing.items.append(
                        SearchCollectionItem(
                            item=item,
                            review_status="pending",
                            note="",
                            added_at=now,
                        )
                    )
                for plat in req.platforms:
                    if plat not in existing.platforms:
                        existing.platforms.append(plat)
                if response.cn_query_used and not existing.cn_query_used:
                    existing.cn_query_used = response.cn_query_used
                existing.platform_status.update(response.platform_status)
                return self.save_collection(existing)

        cid = f"list_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        topic = (req.collection_topic or req.query or "Top Facebook Ads").strip()
        if len(topic) > 120:
            topic = topic[:117] + "..."

        wrapped_items = [
            SearchCollectionItem(
                item=item,
                review_status="pending",
                note="",
                added_at=now,
            )
            for item in response.items
        ]
        record = SearchCollectionRecord(
            collection_id=cid,
            topic=topic,
            query=req.query,
            cn_query_used=response.cn_query_used,
            platforms=list(req.platforms),
            country=req.country,
            fb_ad_type=req.fb_ad_type,
            fb_sort_by=req.fb_sort_by,
            created_at=now,
            updated_at=now,
            platform_status=dict(response.platform_status),
            items=wrapped_items,
        )
        return self.save_collection(record)

    def list_collections(self, limit: int = 50) -> list[SearchCollectionSummary]:
        records: list[SearchCollectionRecord] = []
        if not self.root.exists():
            return []
        for path in self.root.glob("*.json"):
            try:
                records.append(SearchCollectionRecord.model_validate_json(path.read_text(encoding="utf-8")))
            except Exception:
                continue
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return [_summarize_record(rec) for rec in records[:limit]]

    def update_collection(
        self,
        collection_id: str,
        *,
        topic: Optional[str] = None,
        remove_rejected: bool = False,
    ) -> Optional[SearchCollectionRecord]:
        record = self.get_collection(collection_id)
        if record is None:
            return None
        if topic is not None and topic.strip():
            record.topic = topic.strip()
        if remove_rejected:
            record.items = [entry for entry in record.items if entry.review_status != "rejected"]
        return self.save_collection(record)

    def update_item(
        self,
        collection_id: str,
        platform: Platform,
        item_id: str,
        *,
        review_status: Optional[ReviewStatus] = None,
        note: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> Optional[SearchCollectionItem]:
        record = self.get_collection(collection_id)
        if record is None:
            return None
        target: Optional[SearchCollectionItem] = None
        for entry in record.items:
            if entry.item.platform == platform and entry.item.id == item_id:
                if review_status is not None:
                    entry.review_status = review_status
                if note is not None:
                    entry.note = note
                if job_id is not None:
                    entry.job_id = job_id
                target = entry
                break
        if target is None:
            return None
        self.save_collection(record)
        return target

    def bulk_update_review(
        self,
        collection_id: str,
        review_status: ReviewStatus,
        keys: Optional[set[tuple[Platform, str]]] = None,
    ) -> Optional[SearchCollectionRecord]:
        record = self.get_collection(collection_id)
        if record is None:
            return None
        for entry in record.items:
            if keys is None or (entry.item.platform, entry.item.id) in keys:
                entry.review_status = review_status
        return self.save_collection(record)

    def delete_collection(self, collection_id: str) -> bool:
        try:
            path = self._get_file_path(collection_id)
        except ValueError:
            return False
        if not path.exists():
            return False
        path.unlink(missing_ok=True)
        return True

    def export_csv(
        self,
        record: SearchCollectionRecord,
        status_filter: str = "all",
    ) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "review_status",
                "platform",
                "id",
                "title",
                "channel",
                "duration",
                "resolution",
                "views",
                "upload_date",
                "url",
                "note",
                "job_id",
            ]
        )
        for entry in record.items:
            if status_filter != "all" and entry.review_status != status_filter:
                continue
            it = entry.item
            res = f"{it.width}x{it.height}" if it.width and it.height else ""
            writer.writerow(
                [
                    entry.review_status,
                    it.platform,
                    it.id,
                    it.title,
                    it.channel,
                    it.duration_formatted or f"{it.duration:.1f}s",
                    res,
                    it.views_formatted or (str(it.views) if it.views is not None else ""),
                    it.upload_date,
                    it.url,
                    entry.note,
                    entry.job_id or "",
                ]
            )
        return "\ufeff" + buf.getvalue()
