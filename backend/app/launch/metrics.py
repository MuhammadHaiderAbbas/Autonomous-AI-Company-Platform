"""Launch metrics, computed only from what was actually recorded: anonymous page-view and app-open counters and
waitlist signups. Nothing is estimated here."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppOpen, Launch, PageView, WaitlistSignup


async def totals(session: AsyncSession, launch_ids: list[Any]) -> dict[Any, tuple[int, int, int]]:
    """{launch_id: (visits, signups, app opens)} for several launches."""
    if not launch_ids:
        return {}
    visits = dict((await session.execute(
        select(PageView.launch_id, func.coalesce(func.sum(PageView.views), 0))
        .where(PageView.launch_id.in_(launch_ids)).group_by(PageView.launch_id)
    )).all())
    signups = dict((await session.execute(
        select(WaitlistSignup.launch_id, func.count())
        .where(WaitlistSignup.launch_id.in_(launch_ids)).group_by(WaitlistSignup.launch_id)
    )).all())
    opens = dict((await session.execute(
        select(AppOpen.launch_id, func.coalesce(func.sum(AppOpen.opens), 0))
        .where(AppOpen.launch_id.in_(launch_ids)).group_by(AppOpen.launch_id)
    )).all())
    return {i: (int(visits.get(i, 0)), int(signups.get(i, 0)), int(opens.get(i, 0))) for i in launch_ids}


async def launch_metrics(session: AsyncSession, launch: Launch, days: int = 30) -> dict[str, Any]:
    today = datetime.now(UTC).date()
    start = today - timedelta(days=days - 1)
    visit_rows = (await session.execute(
        select(PageView.day, PageView.source, PageView.views).where(PageView.launch_id == launch.id)
    )).all()
    signup_day = func.date(func.timezone("UTC", WaitlistSignup.created_at))
    signup_rows = (await session.execute(
        select(signup_day, WaitlistSignup.source, func.count())
        .where(WaitlistSignup.launch_id == launch.id).group_by(signup_day, WaitlistSignup.source)
    )).all()

    open_rows = (await session.execute(
        select(AppOpen.day, AppOpen.source, AppOpen.opens).where(AppOpen.launch_id == launch.id)
    )).all()

    by_day: dict[date, dict[str, int]] = {start + timedelta(days=i): {"visits": 0, "signups": 0, "app_opens": 0}
                                          for i in range(days)}
    by_source: dict[str, dict[str, int]] = {}
    total_visits = total_signups = 0
    for day, source, views in visit_rows:
        total_visits += views
        if day in by_day:
            by_day[day]["visits"] += views
        by_source.setdefault(source, {"visits": 0, "signups": 0})["visits"] += views
    for day, source, count in signup_rows:
        total_signups += count
        if day in by_day:
            by_day[day]["signups"] += count
        by_source.setdefault(source, {"visits": 0, "signups": 0})["signups"] += count

    app_sources: dict[str, int] = {}
    total_opens = 0
    for day, source, opens in open_rows:
        total_opens += opens
        if day in by_day:
            by_day[day]["app_opens"] += opens
        app_sources[source] = app_sources.get(source, 0) + opens

    def rate(signups: int, visits: int) -> float | None:
        return round(signups / visits, 4) if visits else None

    with_message = (await session.execute(
        select(func.count()).where(WaitlistSignup.launch_id == launch.id, WaitlistSignup.message != "")
    )).scalar_one()
    unanswered = (await session.execute(
        select(func.count()).where(WaitlistSignup.launch_id == launch.id, WaitlistSignup.message != "",
                                   WaitlistSignup.reply_status == "none")
    )).scalar_one()
    return {
        "visits": total_visits,
        "signups": total_signups,
        "conversion_rate": rate(total_signups, total_visits),
        "signup_goal": launch.signup_goal,
        "goal_progress": round(min(1.0, total_signups / launch.signup_goal), 4) if launch.signup_goal else None,
        "messages": with_message,
        "unanswered_messages": unanswered,
        "days_live": (today - launch.published_at.astimezone(UTC).date()).days + 1 if launch.published_at else 0,
        "app_opens": total_opens,
        "app_days_live": (today - launch.app_published_at.astimezone(UTC).date()).days + 1
        if launch.app_published_at else 0,
        "app_sources": [{"source": s, "opens": n}
                        for s, n in sorted(app_sources.items(), key=lambda kv: (-kv[1], kv[0]))],
        "by_day": [{"day": d.isoformat(), **v} for d, v in sorted(by_day.items())],
        "by_source": sorted(({"source": s, **v, "conversion_rate": rate(v["signups"], v["visits"])}
                             for s, v in by_source.items()), key=lambda r: (-r["visits"], -r["signups"], r["source"])),
    }
