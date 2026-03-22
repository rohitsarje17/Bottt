from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timedelta
import hashlib
from zoneinfo import ZoneInfo

import requests
from apscheduler.schedulers.background import BackgroundScheduler

from .amazon_client import (
    fetch_jobs_for_target as fetch_amazon_jobs_for_target,
    parse_search_target as parse_amazon_search_target,
)
from .config import Settings
from .microsoft_client import (
    fetch_jobs_for_target as fetch_microsoft_jobs_for_target,
    parse_search_target as parse_microsoft_search_target,
)
from .models import BlockedJobInfo, Job, SearchTarget
from .state_store import BotState, StateStore
from .telegram_client import TelegramClient

logger = logging.getLogger(__name__)


def merge_jobs(raw_jobs: list[Job]) -> list[Job]:
    merged: dict[str, Job] = {}
    matched: dict[str, set[str]] = {}

    for job in raw_jobs:
        matched.setdefault(job.job_id, set()).update(job.matched_searches)
        current = merged.get(job.job_id)
        if current is None:
            merged[job.job_id] = job
            continue

        current_dt = current.posted_date or datetime.min
        candidate_dt = job.posted_date or datetime.min
        if candidate_dt > current_dt:
            merged[job.job_id] = job

    output: list[Job] = []
    for job_id, job in merged.items():
        output.append(
            Job(
                job_id=job_id,
                title=job.title,
                location=job.location,
                posted_date_raw=job.posted_date_raw,
                posted_date=job.posted_date,
                job_url=job.job_url,
                company_name=job.company_name,
                description_short=job.description_short,
                updated_time_raw=job.updated_time_raw,
                updated_age_minutes=job.updated_age_minutes,
                min_required_experience_years=job.min_required_experience_years,
                matched_searches=tuple(sorted(matched[job_id])),
            )
        )

    output.sort(key=lambda item: item.posted_date or datetime.min, reverse=True)
    return output


def _format_experience_line(job: Job) -> str:
    if isinstance(job.min_required_experience_years, int):
        return f"Experience required: {job.min_required_experience_years}+ years"
    return "Experience required: Not specified"


def _dedupe_blocked_jobs(blocked_jobs: list[BlockedJobInfo]) -> list[BlockedJobInfo]:
    deduped: dict[str, BlockedJobInfo] = {}
    for blocked in blocked_jobs:
        existing = deduped.get(blocked.job_id)
        if existing is None:
            deduped[blocked.job_id] = blocked
            continue

        existing_exp = existing.min_required_experience_years
        candidate_exp = blocked.min_required_experience_years
        if isinstance(candidate_exp, int) and (
            not isinstance(existing_exp, int) or candidate_exp < existing_exp
        ):
            deduped[blocked.job_id] = blocked
    return list(deduped.values())


def _blocked_reason_label(blocked: BlockedJobInfo) -> str:
    if isinstance(blocked.min_required_experience_years, int):
        return f"{blocked.min_required_experience_years}+ years"
    return "Unknown"


def _chunk_joined_ids(ids: list[str], max_line_chars: int = 240) -> list[str]:
    if not ids:
        return []

    lines: list[str] = []
    current = ids[0]
    for job_id in ids[1:]:
        candidate = f"{current}, {job_id}"
        if len(candidate) <= max_line_chars:
            current = candidate
            continue
        lines.append(current)
        current = job_id
    lines.append(current)
    return lines


def format_blocked_jobs_message(blocked_jobs: list[BlockedJobInfo]) -> str | None:
    if not blocked_jobs:
        return None

    deduped = sorted(
        _dedupe_blocked_jobs(blocked_jobs),
        key=lambda item: (item.company_name.lower(), item.job_id),
    )

    by_company: dict[str, list[BlockedJobInfo]] = {}
    for blocked in deduped:
        by_company.setdefault(blocked.company_name, []).append(blocked)

    company_summary = ", ".join(
        f"blocked {len(items)} {company} jobs" for company, items in sorted(by_company.items())
    )
    lines = [f"🚫 Blocked by experience filter ({len(deduped)} total): {company_summary}"]

    for company, items in sorted(by_company.items()):
        lines.append(f"\n• {company}: {len(items)}")

        by_reason: dict[str, list[str]] = {}
        for blocked in items:
            by_reason.setdefault(_blocked_reason_label(blocked), []).append(blocked.job_id)

        for reason in sorted(by_reason.keys(), key=lambda item: (item == "Unknown", item)):
            ids = sorted(set(by_reason[reason]))
            lines.append(f"  - {reason}: {len(ids)}")
            for id_chunk in _chunk_joined_ids(ids):
                lines.append(f"    IDs: {id_chunk}")

    return "\n".join(lines)


def format_new_openings_message(company_name: str, search_query: str, jobs: list[Job]) -> str:
    lines = [f"🆕 New {company_name} openings ({search_query}): {len(jobs)}"]
    for job in jobs:
        posted = job.posted_date_raw or "Unknown date"
        lines.append(f"\n• {job.title}")
        lines.append(f"  Location: {job.location}")
        lines.append(f"  {_format_experience_line(job)}")
        lines.append(f"  Posted: {posted}")
        lines.append(f"  Apply: {job.job_url}")
    return "\n".join(lines)


def format_updated_openings_message(company_name: str, search_query: str, jobs: list[Job]) -> str:
    lines = [f"🔄 {company_name} openings updated ({search_query}): {len(jobs)}"]
    now = datetime.now()
    for job in jobs:
        posted = job.posted_date_raw or "Unknown date"
        updated = _updated_on_text(job, now)
        lines.append(f"\n• {job.title}")
        lines.append(f"  Location: {job.location}")
        lines.append(f"  {_format_experience_line(job)}")
        lines.append(f"  Posted: {posted}")
        lines.append(f"  Updated on: {updated}")
        lines.append(f"  Apply: {job.job_url}")
    return "\n".join(lines)


def format_daily_summary_for_target(target: SearchTarget, jobs: list[Job], limit: int) -> str:
    now = datetime.now()
    company = target.source.title()
    query = target.params.get("base_query", "").strip() or "(empty query)"
    if target.source == "microsoft":
        query = target.params.get("query", "").strip() or "(empty query)"
    location = target.params.get("loc_query", "").strip()
    if target.source == "microsoft":
        location = target.params.get("location", "").strip()

    heading = f"📌 {company} daily summary | Search Query: {query}"
    if location:
        heading = f"{heading} | Location: {location}"
    lines = [heading]

    if not jobs:
        lines.append("No jobs found for this search right now.")
        return "\n".join(lines)

    top_jobs = sorted(jobs, key=lambda item: _latest_activity_datetime(item, now), reverse=True)[:limit]
    for index, job in enumerate(top_jobs, start=1):
        activity_line = _latest_activity_line(job, now)
        lines.append(f"\n{index}) {job.title}")
        lines.append(f"   Location: {job.location}")
        lines.append(f"   {_format_experience_line(job)}")
        lines.append(f"   {activity_line}")
        lines.append(f"   Link: {job.job_url}")
    return "\n".join(lines)


def format_daily_summary_message(
    sections: list[tuple[SearchTarget, list[Job]]],
    blocked_jobs: list[BlockedJobInfo],
) -> str:
    parts: list[str] = []
    blocked = format_blocked_jobs_message(blocked_jobs)
    if blocked:
        parts.append(blocked)

    for target, jobs in sections:
        parts.append(format_daily_summary_for_target(target, jobs, limit=5))

    return "\n\n".join(parts)


def build_job_signature(job: Job) -> str:
    raw = "||".join(
        [
            job.title,
            job.location,
            job.posted_date_raw,
            job.job_url,
            job.company_name,
            job.description_short,
            ",".join(sorted(job.matched_searches)),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def serialize_job(job: Job) -> dict[str, str | int | None | list[str]]:
    return {
        "job_id": job.job_id,
        "title": job.title,
        "location": job.location,
        "posted_date_raw": job.posted_date_raw,
        "posted_date": job.posted_date.isoformat() if job.posted_date else None,
        "job_url": job.job_url,
        "company_name": job.company_name,
        "description_short": job.description_short,
        "updated_time_raw": job.updated_time_raw,
        "updated_age_minutes": job.updated_age_minutes,
        "min_required_experience_years": job.min_required_experience_years,
        "matched_searches": list(job.matched_searches),
    }


def deserialize_job(payload: dict[str, str | int | None | list[str]]) -> Job:
    posted_date_raw = payload.get("posted_date")
    posted_date = datetime.fromisoformat(posted_date_raw) if isinstance(posted_date_raw, str) else None

    matched_searches = payload.get("matched_searches")
    matched_tuple = tuple(matched_searches) if isinstance(matched_searches, list) else tuple()

    updated_age = payload.get("updated_age_minutes")
    experience_years = payload.get("min_required_experience_years")

    return Job(
        job_id=str(payload.get("job_id", "")),
        title=str(payload.get("title", "")),
        location=str(payload.get("location", "")),
        posted_date_raw=str(payload.get("posted_date_raw", "")),
        posted_date=posted_date,
        job_url=str(payload.get("job_url", "")),
        company_name=str(payload.get("company_name", "")),
        description_short=str(payload.get("description_short", "")),
        updated_time_raw=str(payload.get("updated_time_raw", "")),
        updated_age_minutes=updated_age if isinstance(updated_age, int) else None,
        min_required_experience_years=experience_years if isinstance(experience_years, int) else None,
        matched_searches=matched_tuple,
    )


def merge_sections_with_interval_alerted_jobs(
    sections: list[tuple[SearchTarget, list[Job]]],
    interval_alerted_jobs_by_target: dict[str, list[dict[str, str | int | None | list[str]]]],
) -> list[tuple[SearchTarget, list[Job]]]:
    merged_sections: list[tuple[SearchTarget, list[Job]]] = []
    for target, jobs in sections:
        target_key = f"{target.source}:{target.name}"
        tracked_payloads = interval_alerted_jobs_by_target.get(target_key, [])
        tracked_jobs = [deserialize_job(payload) for payload in tracked_payloads]
        merged_sections.append((target, merge_jobs([*jobs, *tracked_jobs])))
    return merged_sections


def _latest_activity_datetime(job: Job, now: datetime) -> datetime:
    posted_dt = job.posted_date or datetime.min
    if isinstance(job.updated_age_minutes, int):
        updated_dt = now - timedelta(minutes=job.updated_age_minutes)
        if updated_dt > posted_dt:
            return updated_dt
    return posted_dt


def _latest_activity_line(job: Job, now: datetime) -> str:
    posted_dt = job.posted_date or datetime.min
    posted_raw = job.posted_date_raw or "Unknown date"
    if isinstance(job.updated_age_minutes, int):
        updated_dt = now - timedelta(minutes=job.updated_age_minutes)
        if updated_dt > posted_dt:
            return f"Updated on: {_format_month_day_ordinal(updated_dt)}"
    return f"Posted on: {posted_raw}"


def _updated_on_text(job: Job, now: datetime) -> str:
    if isinstance(job.updated_age_minutes, int):
        updated_dt = now - timedelta(minutes=job.updated_age_minutes)
        return _format_month_day_ordinal(updated_dt)
    return job.updated_time_raw or "Unknown"


def _format_month_day_ordinal(value: datetime) -> str:
    day = value.day
    if 11 <= day % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{value.strftime('%B')} {day}{suffix}, {value.year}"


def detect_job_changes(
    jobs: list[Job],
    previous_meta: dict[str, dict[str, str | int | None]],
) -> tuple[list[Job], list[Job], dict[str, dict[str, str | int | None]]]:
    new_jobs: list[Job] = []
    updated_jobs: list[Job] = []
    next_meta: dict[str, dict[str, str | int | None]] = dict(previous_meta)

    for job in jobs:
        signature = build_job_signature(job)
        current_age = job.updated_age_minutes
        meta = previous_meta.get(job.job_id)

        if meta is None:
            new_jobs.append(job)
            next_meta[job.job_id] = {
                "signature": signature,
                "updated_age_minutes": current_age,
            }
            continue

        previous_signature = meta.get("signature")
        previous_age = meta.get("updated_age_minutes")

        has_content_change = previous_signature != signature
        has_fresher_update_age = (
            isinstance(previous_age, int)
            and isinstance(current_age, int)
            and current_age + 5 < previous_age
        )

        if has_content_change or has_fresher_update_age:
            updated_jobs.append(job)

        next_meta[job.job_id] = {
            "signature": signature,
            "updated_age_minutes": current_age,
        }

    return new_jobs, updated_jobs, next_meta


class AmazonJobBotService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._timezone = ZoneInfo(settings.timezone)
        self._session = requests.Session()
        self._targets: list[SearchTarget] = []
        self._targets.extend(
            parse_amazon_search_target(url, result_limit=settings.amazon_result_limit)
            for url in settings.amazon_search_urls
        )
        self._targets.extend(
            parse_microsoft_search_target(url, result_limit=settings.microsoft_result_limit)
            for url in settings.microsoft_search_urls
        )
        self._telegram = TelegramClient(settings.telegram_bot_token, settings.telegram_chat_id)
        self._state_store = StateStore(settings.state_file)

        if settings.clear_state_on_start and settings.state_file.exists():
            settings.state_file.unlink()
            logger.info("Cleared previous state on startup: %s", settings.state_file)

        self._state = self._state_store.load()

        self._scheduler = BackgroundScheduler(timezone=self._timezone)
        self._stop_requested = False

    def run(self) -> None:
        amazon_count = len([target for target in self._targets if target.source == "amazon"])
        microsoft_count = len([target for target in self._targets if target.source == "microsoft"])
        logger.info(
            "Loaded %s search targets (Amazon=%s, Microsoft=%s)",
            len(self._targets),
            amazon_count,
            microsoft_count,
        )
        self._bootstrap_or_poll_once()

        self._scheduler.add_job(
            self.poll_and_notify,
            trigger="interval",
            minutes=self._settings.check_interval_minutes,
            id="poll_jobs",
            max_instances=1,
            coalesce=True,
        )
        self._scheduler.add_job(
            self.send_daily_summary,
            trigger="cron",
            hour=self._settings.daily_summary_hour,
            minute=self._settings.daily_summary_minute,
            id="daily_summary",
            max_instances=1,
            coalesce=True,
        )
        self._scheduler.start()

        signal.signal(signal.SIGINT, self._handle_stop_signal)
        signal.signal(signal.SIGTERM, self._handle_stop_signal)

        logger.info(
            "Bot is running: check every %s min, daily summary at %02d:%02d (%s)",
            self._settings.check_interval_minutes,
            self._settings.daily_summary_hour,
            self._settings.daily_summary_minute,
            self._settings.timezone,
        )
        while not self._stop_requested:
            time.sleep(1)

        self._scheduler.shutdown(wait=False)
        logger.info("Bot stopped")

    def _handle_stop_signal(self, signum: int, _frame: object) -> None:
        logger.info("Received signal %s, stopping...", signum)
        self._stop_requested = True

    def _collect_all_jobs(self) -> tuple[list[Job], list[BlockedJobInfo]]:
        all_jobs: list[Job] = []
        blocked_jobs: list[BlockedJobInfo] = []
        for target in self._targets:
            try:
                jobs, blocked_for_target = self._fetch_jobs_for_target(target)
                all_jobs.extend(jobs)
                blocked_jobs.extend(blocked_for_target)
                logger.info("Fetched %s jobs from search: %s", len(jobs), target.name)
            except Exception as error:
                if isinstance(error, requests.exceptions.RequestException):
                    logger.warning("Failed to fetch jobs for '%s': %s", target.name, error)
                else:
                    logger.exception("Failed to fetch jobs for '%s': %s", target.name, error)
        return merge_jobs(all_jobs), blocked_jobs

    def _collect_jobs_by_target(self) -> tuple[list[tuple[SearchTarget, list[Job]]], list[BlockedJobInfo]]:
        sections: list[tuple[SearchTarget, list[Job]]] = []
        blocked_jobs: list[BlockedJobInfo] = []
        for target in self._targets:
            jobs: list[Job] = []
            try:
                jobs, blocked_for_target = self._fetch_jobs_for_target(target)
                blocked_jobs.extend(blocked_for_target)
                logger.info("Fetched %s jobs for daily summary: %s", len(jobs), target.name)
            except Exception as error:
                if isinstance(error, requests.exceptions.RequestException):
                    logger.warning("Failed to fetch summary jobs for '%s': %s", target.name, error)
                else:
                    logger.exception("Failed to fetch summary jobs for '%s': %s", target.name, error)
            sections.append((target, jobs))
        return sections, blocked_jobs

    def _fetch_jobs_for_target(self, target: SearchTarget) -> tuple[list[Job], list[BlockedJobInfo]]:
        blocked_years = set(self._settings.blocked_experience_years)
        if target.source == "microsoft":
            return fetch_microsoft_jobs_for_target(
                self._session,
                target,
                blocked_experience_years=blocked_years,
            )
        return fetch_amazon_jobs_for_target(
            self._session,
            target,
            blocked_experience_years=blocked_years,
        )

    @staticmethod
    def _target_state_key(target: SearchTarget) -> str:
        return f"{target.source}:{target.name}"

    def _track_interval_alerted_jobs(self, target: SearchTarget, jobs: list[Job]) -> bool:
        if not jobs:
            return False

        target_key = self._target_state_key(target)
        existing_payloads = self._state.interval_alerted_jobs_by_target.get(target_key, [])
        by_job_id: dict[str, dict[str, str | int | None | list[str]]] = {}

        for payload in existing_payloads:
            job_id = payload.get("job_id")
            if isinstance(job_id, str) and job_id:
                by_job_id[job_id] = payload

        changed = False
        for job in jobs:
            payload = serialize_job(job)
            if by_job_id.get(job.job_id) != payload:
                changed = True
            by_job_id[job.job_id] = payload

        if not changed and len(existing_payloads) == len(by_job_id):
            return False

        self._state.interval_alerted_jobs_by_target[target_key] = list(by_job_id.values())
        return True

    def _bootstrap_or_poll_once(self) -> None:
        jobs, blocked_jobs = self._collect_all_jobs()
        if not self._state.seen_job_ids:
            logger.info("No state found; bootstrapping with %s existing jobs", len(jobs))
            self._state.seen_job_ids.update(job.job_id for job in jobs)
            for job in jobs:
                self._state.job_meta[job.job_id] = {
                    "signature": build_job_signature(job),
                    "updated_age_minutes": job.updated_age_minutes,
                }
            self._state_store.save(self._state)

            if not self._settings.initial_bootstrap_silent and jobs:
                sections, blocked_for_summary = self._collect_jobs_by_target()
                self._telegram.send_text(
                    "✅ Job bot started. Current latest jobs:\n\n"
                    + format_daily_summary_message(sections, blocked_for_summary)
                )
            return

        self.poll_and_notify(preloaded=(jobs, blocked_jobs))

    def poll_and_notify(self, preloaded: tuple[list[Job], list[BlockedJobInfo]] | None = None) -> None:
        if preloaded is None:
            jobs, blocked_jobs = self._collect_all_jobs()
        else:
            jobs, blocked_jobs = preloaded
        new_jobs, updated_jobs, next_meta = detect_job_changes(jobs, self._state.job_meta)

        if not new_jobs and not updated_jobs:
            logger.info("No new or updated jobs found")
            self._state.job_meta = next_meta
            self._state_store.save(self._state)
            return

        self._state.seen_job_ids.update(job.job_id for job in new_jobs)
        self._state.job_meta = next_meta
        self._state_store.save(self._state)
        tracked_state_changed = False

        blocked_message = format_blocked_jobs_message(blocked_jobs)
        if blocked_message:
            self._telegram.send_text(blocked_message)

        if new_jobs:
            logger.info("Found %s new jobs", len(new_jobs))
            for target in self._targets:
                scoped = [job for job in new_jobs if target.name in job.matched_searches][:10]
                if not scoped:
                    continue
                new_message = format_new_openings_message(target.source.title(), target.name, scoped)
                self._telegram.send_text(new_message)
                tracked_state_changed = self._track_interval_alerted_jobs(target, scoped) or tracked_state_changed

        if updated_jobs:
            logger.info("Found %s updated jobs", len(updated_jobs))
            for target in self._targets:
                scoped = [job for job in updated_jobs if target.name in job.matched_searches][:10]
                if not scoped:
                    continue
                updated_message = format_updated_openings_message(target.source.title(), target.name, scoped)
                self._telegram.send_text(updated_message)
                tracked_state_changed = self._track_interval_alerted_jobs(target, scoped) or tracked_state_changed

        if tracked_state_changed:
            self._state_store.save(self._state)

    def send_daily_summary(self) -> None:
        now = datetime.now(tz=self._timezone)
        today_key = StateStore.today_key(now.date())
        if self._state.last_daily_summary_date == today_key:
            logger.info("Daily summary already sent for %s", today_key)
            return

        sections, blocked_jobs = self._collect_jobs_by_target()
        sections = merge_sections_with_interval_alerted_jobs(
            sections,
            self._state.interval_alerted_jobs_by_target,
        )
        blocked_message = format_blocked_jobs_message(blocked_jobs)
        if blocked_message:
            self._telegram.send_text(blocked_message)

        for target, jobs in sections:
            message = format_daily_summary_for_target(
                target,
                jobs,
                limit=self._settings.daily_summary_jobs_per_search,
            )
            self._telegram.send_text(message)

        self._state.last_daily_summary_date = today_key
        self._state.interval_alerted_jobs_by_target = {}
        self._state_store.save(self._state)
        logger.info("Daily summary sent")
