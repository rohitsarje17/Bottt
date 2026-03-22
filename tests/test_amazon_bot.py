from datetime import datetime
from pathlib import Path

from amazon_job_bot.amazon_client import (
    is_job_allowed_by_experience_blocklist,
    parse_amazon_posted_date,
    parse_search_target,
    parse_updated_age_minutes,
)
from amazon_job_bot.config import Settings
from amazon_job_bot.models import Job
from amazon_job_bot.service import (
    AmazonJobBotService,
    build_job_signature,
    detect_job_changes,
    format_daily_summary_for_target,
    format_blocked_jobs_message,
    merge_jobs,
    serialize_job,
)
from amazon_job_bot.models import BlockedJobInfo
from amazon_job_bot.state_store import BotState


def test_parse_search_target_uses_base_query_and_location_for_name() -> None:
    search_url = (
        "https://www.amazon.jobs/en/search?offset=0&result_limit=10&sort=recent"
        "&loc_query=India&base_query=SDE-1"
    )
    target = parse_search_target(search_url, result_limit=25)

    assert target.name == "SDE-1 | India"
    assert target.params["result_limit"] == "25"
    assert target.params["sort"] == "recent"


def test_parse_amazon_posted_date_handles_extra_spaces() -> None:
    dt = parse_amazon_posted_date("January  7, 2026")
    assert dt == datetime(2026, 1, 7)


def test_merge_jobs_deduplicates_and_sorts_descending() -> None:
    older = Job(
        job_id="123",
        title="SDE",
        location="India",
        posted_date_raw="January 7, 2026",
        posted_date=datetime(2026, 1, 7),
        job_url="https://www.amazon.jobs/en/jobs/123/sde",
        company_name="Amazon",
        description_short="old",
        updated_time_raw="3 days",
        updated_age_minutes=4320,
        min_required_experience_years=1,
        matched_searches=("A",),
    )
    newer_same_id = Job(
        job_id="123",
        title="SDE",
        location="India",
        posted_date_raw="January 9, 2026",
        posted_date=datetime(2026, 1, 9),
        job_url="https://www.amazon.jobs/en/jobs/123/sde",
        company_name="Amazon",
        description_short="new",
        updated_time_raw="2 hours",
        updated_age_minutes=120,
        min_required_experience_years=1,
        matched_searches=("B",),
    )
    another = Job(
        job_id="999",
        title="SDE-1",
        location="India",
        posted_date_raw="January 8, 2026",
        posted_date=datetime(2026, 1, 8),
        job_url="https://www.amazon.jobs/en/jobs/999/sde-1",
        company_name="Amazon",
        description_short="desc",
        updated_time_raw="1 day",
        updated_age_minutes=1440,
        min_required_experience_years=1,
        matched_searches=("C",),
    )

    merged = merge_jobs([older, another, newer_same_id])

    assert [job.job_id for job in merged] == ["123", "999"]
    assert set(merged[0].matched_searches) == {"A", "B"}


def test_parse_updated_age_minutes() -> None:
    assert parse_updated_age_minutes("44 minutes") == 44
    assert parse_updated_age_minutes("about 2 hours") == 120
    assert parse_updated_age_minutes("25 days") == 25 * 24 * 60


def test_detect_job_changes_flags_updated_when_age_resets() -> None:
    job = Job(
        job_id="abc",
        title="SDE-1",
        location="India",
        posted_date_raw="January 1, 2026",
        posted_date=datetime(2026, 1, 1),
        job_url="https://www.amazon.jobs/en/jobs/abc/sde-1",
        company_name="Amazon",
        description_short="same",
        updated_time_raw="about 2 hours",
        updated_age_minutes=120,
        min_required_experience_years=1,
        matched_searches=("SDE-1 | India",),
    )
    previous_meta = {
        "abc": {
            "signature": build_job_signature(job),
            "updated_age_minutes": 5 * 24 * 60,
        }
    }

    new_jobs, updated_jobs, _ = detect_job_changes([job], previous_meta)

    assert len(new_jobs) == 0
    assert len(updated_jobs) == 1


def test_daily_summary_is_grouped_per_search() -> None:
    target_one = parse_search_target(
        "https://www.amazon.jobs/en/search?base_query=SDE-1&loc_query=India", result_limit=25
    )
    job = Job(
        job_id="1",
        title="SDE-1",
        location="Bangalore, India",
        posted_date_raw="March 20, 2026",
        posted_date=datetime(2026, 3, 20),
        job_url="https://www.amazon.jobs/en/jobs/1/sde-1",
        company_name="Amazon",
        description_short="desc",
        updated_time_raw="2 hours",
        updated_age_minutes=120,
        min_required_experience_years=1,
        matched_searches=("SDE-1 | India",),
    )

    message = format_daily_summary_for_target(target_one, [job], limit=6)

    assert "Amazon daily summary | Search Query: SDE-1 | Location: India" in message
    assert "Updated on:" in message


def test_experience_filter_rejects_two_plus_and_above() -> None:
    basic = "- 3+ years of non-internship professional software development experience"
    preferred = "- 2+ years of full software development life cycle experience"
    assert is_job_allowed_by_experience_blocklist(basic, preferred, blocked_years={2, 3, 4}) is False


def test_experience_filter_accepts_one_plus_or_unspecified() -> None:
    basic_one_plus = "- 1+ years of non-internship professional software development experience"
    preferred_generic = "- Bachelor's degree in computer science or equivalent"
    assert is_job_allowed_by_experience_blocklist(basic_one_plus, preferred_generic, blocked_years={2, 3, 4}) is True

    basic_unspecified = "- Experience programming with at least one software programming language"
    assert is_job_allowed_by_experience_blocklist(basic_unspecified, preferred_generic, blocked_years={2, 3, 4}) is True


def test_blocked_message_grouped_with_company_counts_and_all_ids() -> None:
    blocked = [
        BlockedJobInfo(
            company_name="Amazon",
            job_id="A1",
            title="Role A1",
            min_required_experience_years=2,
            matched_search="SDE",
        ),
        BlockedJobInfo(
            company_name="Amazon",
            job_id="A2",
            title="Role A2",
            min_required_experience_years=3,
            matched_search="SDE",
        ),
        BlockedJobInfo(
            company_name="Microsoft",
            job_id="M1",
            title="Role M1",
            min_required_experience_years=2,
            matched_search="Software Engineer",
        ),
    ]

    message = format_blocked_jobs_message(blocked)

    assert message is not None
    assert "blocked 2 Amazon jobs" in message
    assert "blocked 1 Microsoft jobs" in message
    assert "• Amazon: 2" in message
    assert "• Microsoft: 1" in message
    assert "A1" in message and "A2" in message and "M1" in message
    assert "2+ years" in message and "3+ years" in message


class _DummyTelegram:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_text(self, message: str) -> None:
        self.messages.append(message)


def _build_settings(state_file: Path, search_url: str) -> Settings:
    return Settings(
        telegram_bot_token="test-token",
        telegram_chat_id="test-chat",
        timezone="Asia/Kolkata",
        check_interval_minutes=15,
        daily_summary_hour=20,
        daily_summary_minute=0,
        daily_summary_jobs_per_search=5,
        blocked_experience_years=(2, 3, 4),
        amazon_result_limit=25,
        microsoft_result_limit=25,
        state_file=state_file,
        initial_bootstrap_silent=True,
        clear_state_on_start=False,
        amazon_search_urls=(search_url,),
        microsoft_search_urls=(),
    )


def test_daily_summary_includes_interval_alerted_jobs_and_clears_state(tmp_path: Path) -> None:
    target = parse_search_target(
        "https://www.amazon.jobs/en/search?base_query=SDE-1&loc_query=India",
        result_limit=25,
    )
    alerted_job = Job(
        job_id="daily-interval-1",
        title="SDE-1 (Interval Alert)",
        location="Bangalore, India",
        posted_date_raw="March 20, 2026",
        posted_date=datetime(2026, 3, 20),
        job_url="https://www.amazon.jobs/en/jobs/daily-interval-1/sde-1",
        company_name="Amazon",
        description_short="desc",
        updated_time_raw="2 hours",
        updated_age_minutes=120,
        min_required_experience_years=1,
        matched_searches=(target.name,),
    )

    settings = _build_settings(
        state_file=tmp_path / "state.json",
        search_url="https://www.amazon.jobs/en/search?base_query=SDE-1&loc_query=India",
    )
    service = AmazonJobBotService(settings)
    service._telegram = _DummyTelegram()
    service._targets = [target]
    service._collect_jobs_by_target = lambda: ([(target, [])], [])
    service._state = BotState(
        seen_job_ids=set(),
        job_meta={},
        last_daily_summary_date=None,
        interval_alerted_jobs_by_target={
            f"{target.source}:{target.name}": [serialize_job(alerted_job)],
        },
    )

    service.send_daily_summary()

    assert any("SDE-1 (Interval Alert)" in message for message in service._telegram.messages)
    assert service._state.interval_alerted_jobs_by_target == {}
    assert service._state.last_daily_summary_date is not None
