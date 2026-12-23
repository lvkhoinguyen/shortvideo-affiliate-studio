from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.config import settings
from app.models.media import VideoMeta


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobRecord(BaseModel):
    job_id: str
    created_at: str
    updated_at: str
    status: str = "created"
    current_stage: str = "stage1"
    source_item: Optional[dict[str, Any]] = None
    probe_meta: Optional[VideoMeta] = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    stage_hashes: dict[str, str] = Field(default_factory=dict)


class JobStore:
    def __init__(self, jobs_root: Optional[Path] = None) -> None:
        self.jobs_root = jobs_root or settings.jobs_path
        self.jobs_root.mkdir(parents=True, exist_ok=True)

    def get_job_dir(self, job_id: str) -> Path:
        safe_id = Path(job_id).name
        if safe_id != job_id or not safe_id:
            raise ValueError(f"Invalid job_id: {job_id}")
        return self.jobs_root / safe_id

    def get_artifact_path(self, job_id: str, filename: str) -> Path:
        job_dir = self.get_job_dir(job_id)
        target = (job_dir / filename).resolve()
        if not str(target).startswith(str(job_dir.resolve())):
            raise ValueError("Unsafe artifact path")
        return target

    def create_job(
        self,
        *,
        job_id: Optional[str] = None,
        source_item: Optional[dict[str, Any]] = None,
    ) -> JobRecord:
        jid = job_id or f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        job_dir = self.get_job_dir(jid)
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "variants").mkdir(exist_ok=True)
        now = _utc_now_iso()
        record = JobRecord(
            job_id=jid,
            created_at=now,
            updated_at=now,
            status="created",
            current_stage="stage1",
            source_item=source_item,
        )
        self.save_job(record)
        return record

    def save_job(self, record: JobRecord) -> JobRecord:
        job_dir = self.get_job_dir(record.job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        record.updated_at = _utc_now_iso()
        manifest_path = job_dir / "job.json"
        manifest_path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        return record

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        try:
            manifest_path = self.get_job_dir(job_id) / "job.json"
        except ValueError:
            return None
        if not manifest_path.exists():
            return None
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return JobRecord.model_validate(data)

    def list_jobs(self, limit: int = 50) -> list[JobRecord]:
        records: list[JobRecord] = []
        if not self.jobs_root.exists():
            return records
        for child in self.jobs_root.iterdir():
            if child.is_dir():
                manifest = child / "job.json"
                if manifest.exists():
                    try:
                        records.append(JobRecord.model_validate_json(manifest.read_text(encoding="utf-8")))
                    except Exception:
                        continue
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return records[:limit]

    def delete_job(self, job_id: str) -> bool:
        try:
            job_dir = self.get_job_dir(job_id)
        except ValueError:
            return False
        if not job_dir.exists():
            return False
        shutil.rmtree(job_dir, ignore_errors=True)
        return True
