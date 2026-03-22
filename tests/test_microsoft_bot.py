from __future__ import annotations

from datetime import datetime

from amazon_job_bot.microsoft_client import fetch_jobs_for_target, parse_search_target


class DummyResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class DummySession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params: dict | None = None, timeout: int = 30) -> DummyResponse:
        self.calls.append((url, params or {}))

        if url.endswith("/api/pcsx/search"):
            return DummyResponse(
                200,
                {
                    "status": 200,
                    "data": {
                        "positions": [
                            {
                                "id": 123,
                                "displayJobId": "200001",
                                "name": "Software Engineer",
                                "locations": ["India, Karnataka, Bangalore"],
                                "postedTs": 1767225600,
                                "department": "Engineering",
                                "positionUrl": "/careers/job/123",
                            }
                        ]
                    },
                },
            )

        if url.endswith("/api/pcsx/position_details"):
            return DummyResponse(
                200,
                {
                    "status": 200,
                    "data": {
                        "jobDescription": (
                            "Minimum of 3 years of software development experience with Python and services."
                        )
                    },
                },
            )

        raise AssertionError(f"Unexpected URL {url}")


def test_parse_microsoft_search_target() -> None:
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer"
        "&start=0&location=India&sort_by=timestamp&filter_include_remote=1",
        result_limit=25,
    )

    assert target.source == "microsoft"
    assert target.params["domain"] == "microsoft.com"
    assert target.params["query"] == "Software Engineer"
    assert target.name.startswith("Microsoft | ")


def test_fetch_microsoft_jobs_blocks_by_experience() -> None:
    session = DummySession()
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer"
        "&start=0&location=India&sort_by=timestamp&filter_include_remote=1",
        result_limit=25,
    )

    jobs, blocked = fetch_jobs_for_target(
        session,
        target,
        blocked_experience_years={2, 3, 4},
    )

    assert jobs == []
    assert len(blocked) == 1
    assert blocked[0].company_name == "Microsoft"
    assert blocked[0].job_id == "msft:123"
    assert blocked[0].min_required_experience_years == 3


def test_fetch_microsoft_jobs_when_not_blocked() -> None:
    session = DummySession()
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer"
        "&start=0&location=India&sort_by=timestamp&filter_include_remote=1",
        result_limit=25,
    )

    jobs, blocked = fetch_jobs_for_target(
        session,
        target,
        blocked_experience_years={7, 8, 9},
    )

    assert blocked == []
    assert len(jobs) == 1
    job = jobs[0]
    assert job.company_name == "Microsoft"
    assert job.job_id == "msft:123"
    assert job.title == "Software Engineer"
    assert job.posted_date == datetime.fromtimestamp(1767225600)
    assert job.min_required_experience_years == 3
    assert job.job_url == "https://apply.careers.microsoft.com/careers/job/123"
