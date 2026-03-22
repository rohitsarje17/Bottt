from __future__ import annotations

from datetime import datetime
from html import unescape
import re
import time
from urllib.parse import parse_qsl, urlparse

import requests

from .amazon_client import (
    extract_min_required_experience_years,
    is_job_allowed_by_experience_blocklist,
)
from .models import BlockedJobInfo, Job, SearchTarget

MICROSOFT_SEARCH_ENDPOINT = "https://apply.careers.microsoft.com/api/pcsx/search"
MICROSOFT_POSITION_DETAILS_ENDPOINT = "https://apply.careers.microsoft.com/api/pcsx/position_details"


def parse_search_target(search_url: str, result_limit: int) -> SearchTarget:
    parsed = urlparse(search_url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))

    params["domain"] = params.get("domain", "microsoft.com")
    params["query"] = params.get("query", "").strip()
    params["start"] = params.get("start", "0")
    params["sort_by"] = params.get("sort_by", "timestamp")
    params["result_limit"] = params.get("result_limit", str(result_limit))

    query = params.get("query", "").strip()
    location = params.get("location", "").strip()
    label_parts = [part for part in [query, location] if part]
    suffix = " | ".join(label_parts) if label_parts else "Search"
    name = f"Microsoft | {suffix}"

    return SearchTarget(source="microsoft", name=name, source_url=search_url, params=params)


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return unescape(value).strip()


def _strip_html_tags(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", value)


def _to_datetime_from_epoch_seconds(value: int | None) -> datetime | None:
    if not isinstance(value, int) or value <= 0:
        return None
    return datetime.fromtimestamp(value)


def _format_posted_date(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.strftime("%B %d, %Y")


def _build_job_url(path: str | None) -> str:
    normalized = _normalize_text(path)
    if normalized.startswith("http"):
        return normalized
    if normalized.startswith("/"):
        return f"https://apply.careers.microsoft.com{normalized}"
    return "https://apply.careers.microsoft.com/careers?domain=microsoft.com"


def _extract_description_short(description_html: str) -> str:
    clean = " ".join(_strip_html_tags(description_html).split())
    if len(clean) <= 280:
        return clean
    return clean[:277] + "..."


def _fetch_position_details(
    session: requests.Session,
    position_id: str,
    domain: str,
    queried_location: str,
) -> dict:
    params = {
        "position_id": position_id,
        "domain": domain,
        "hl": "en",
        "queried_location": queried_location,
    }

    backoff_seconds = 0.8
    for _ in range(3):
        response = session.get(MICROSOFT_POSITION_DETAILS_ENDPOINT, params=params, timeout=30)
        if response.status_code == 429:
            time.sleep(backoff_seconds)
            backoff_seconds *= 2
            continue
        response.raise_for_status()
        payload = response.json()
        return payload.get("data", {}) if isinstance(payload, dict) else {}
    return {}


def fetch_jobs_for_target(
    session: requests.Session,
    target: SearchTarget,
    blocked_experience_years: set[int] | None = None,
) -> tuple[list[Job], list[BlockedJobInfo]]:
    response = session.get(MICROSOFT_SEARCH_ENDPOINT, params=target.params, timeout=30)
    response.raise_for_status()
    payload = response.json()

    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    positions = data.get("positions", []) if isinstance(data, dict) else []

    blocked_years = blocked_experience_years or set()
    should_fetch_details = bool(blocked_years)

    jobs: list[Job] = []
    blocked_jobs: list[BlockedJobInfo] = []
    for item in positions:
        raw_id = item.get("id")
        if raw_id is None:
            continue
        position_id = str(raw_id)

        details: dict = {}
        if should_fetch_details:
            try:
                details = _fetch_position_details(
                    session,
                    position_id=position_id,
                    domain=target.params.get("domain", "microsoft.com"),
                    queried_location=target.params.get("location", ""),
                )
                time.sleep(0.15)
            except requests.exceptions.RequestException:
                details = {}

        job_description = _normalize_text(details.get("jobDescription"))
        min_required_experience_years = extract_min_required_experience_years(job_description, None)

        if blocked_years and not is_job_allowed_by_experience_blocklist(
            basic_qualifications=job_description,
            preferred_qualifications=None,
            blocked_years=blocked_years,
        ):
            blocked_jobs.append(
                BlockedJobInfo(
                    company_name="Microsoft",
                    job_id=f"msft:{position_id}",
                    title=_normalize_text(item.get("name")) or "Untitled",
                    min_required_experience_years=min_required_experience_years,
                    matched_search=target.name,
                )
            )
            continue

        posted_date = _to_datetime_from_epoch_seconds(item.get("postedTs"))
        posted_date_raw = _format_posted_date(posted_date)
        locations = item.get("locations") or []
        location = _normalize_text(locations[0]) if locations else "Unknown"
        title = _normalize_text(item.get("name")) or "Untitled"
        job_url = _build_job_url(item.get("positionUrl"))

        description_short = _extract_description_short(job_description) if job_description else ""
        if not description_short:
            description_short = _normalize_text(item.get("department"))

        jobs.append(
            Job(
                job_id=f"msft:{position_id}",
                title=title,
                location=location,
                posted_date_raw=posted_date_raw,
                posted_date=posted_date,
                job_url=job_url,
                company_name="Microsoft",
                description_short=description_short,
                updated_time_raw="",
                updated_age_minutes=None,
                min_required_experience_years=min_required_experience_years,
                matched_searches=(target.name,),
            )
        )

    return jobs, blocked_jobs
