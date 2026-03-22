from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SearchTarget:
    source: str
    name: str
    source_url: str
    params: dict[str, str]


@dataclass(frozen=True)
class Job:
    job_id: str
    title: str
    location: str
    posted_date_raw: str
    posted_date: datetime | None
    job_url: str
    company_name: str
    description_short: str
    updated_time_raw: str
    updated_age_minutes: int | None
    min_required_experience_years: int | None
    matched_searches: tuple[str, ...]


@dataclass(frozen=True)
class BlockedJobInfo:
    company_name: str
    job_id: str
    title: str
    min_required_experience_years: int | None
    matched_search: str
