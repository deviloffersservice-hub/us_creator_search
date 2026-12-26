"""v2 verify: check every Pending row (and Watching rows that are due) in the v2 sheet.

Same rules and decisions as v1 (verify.decide). Differences:
  * a Pending row discovered within the last hour is checked against the page data discovery just
    downloaded, instead of fetching the same page again (saves ~1 LinkedIn request per creator)
  * Watching rows are re-checked every 2 hours for their first 48 hours (prolific people post daily,
    so they qualify sooner), then every 4 hours
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta, timezone

from creator_search import config as v1config, niches, rules
from creator_search.linkedin import Author, Blocked, Fetcher, NotFound, PostPage, normalize_slug, profile_url, to_int
from creator_search.sheets import PROFILE_RE, Sheet, fmt_date, fmt_time, now_ist, parse_time
from recheck import _stripped
from verify import decide  # v1's decision logic, unchanged

from . import config
from .discover import V2_BULK_HEADERS, V2_QUALIFIED_HEADERS
from .state import State

log = logging.getLogger("v2.verify")


def watch_due(row: dict, now: datetime) -> bool:
    added = parse_time(row.get("Added At (IST)", "")) or now
    checked = parse_time(row.get("Verified At (IST)", "")) or added
    young = now - added < timedelta(hours=config.WATCH_FAST_FOR_HOURS)
    gap = config.WATCH_FAST_HOURS if young else config.WATCH_SLOW_HOURS
    return now - checked >= timedelta(hours=gap)


def rows_to_check(rows: list[dict], now: datetime) -> list[dict]:
    pending = [r for r in rows if r.get("Status", "").strip() in ("", "Pending")]
    watching = [r for r in rows if r.get("Status", "").strip() == "Watching" and watch_due(r, now)]
    watching.sort(key=lambda r: parse_time(r.get("Verified At (IST)", "")) or now)
    return [r for r in pending + watching[: config.WATCH_MAX] if r.get("Source Post URL")]


def page_from_snapshot(snap: dict) -> PostPage:
    published = datetime.fromisoformat(snap["published"]) if snap.get("published") else None
    author = Author(name=snap.get("name", ""), slug="", kind=snap.get("kind", ""), country=snap.get("country", ""),
                    followers=snap.get("followers"))
    return PostPage(url=snap.get("url", ""), author=author, published=published,
                    total_posts=snap.get("total_posts"), text="")


def out_of_time(started: float, is_pending: bool, now: float | None = None) -> bool:
    """True once verify has used its time budget; Pending rows are always checked."""
    return not is_pending and (now or time.time()) - started > config.VERIFY_MAX_MINUTES * 60


def run() -> int:
    st = State.load()
    started = time.time()
    sheet = Sheet(config.V2_SHEET_ID)
    bulk = sheet.tab(config.BULK_TAB, V2_BULK_HEADERS)
    qual = sheet.tab(config.QUALIFIED_TAB, V2_QUALIFIED_HEADERS)
    already = {normalize_slug(m.group(1)) for r in qual.rows() if (m := PROFILE_RE.search(r.get("Profile URL", "")))}
    now = datetime.now(timezone.utc)
    todo = rows_to_check(bulk.rows(), now)
    log.info("%d rows to verify", len(todo))

    fetcher = Fetcher()
    counts = {"Qualified": 0, "Rejected": 0, "Watching": 0}
    reused = fetched = 0
    new_qualified, blocked = [], False
    held: list[tuple] = []  # rows whose page shows them outside the market, not written yet
    wrong_market = False
    stripped = in_session = 0  # pages LinkedIn served without the author card: all, and in this session
    new_session = False

    def settle(row: dict, slug: str | None, page: PostPage):
        status, reason, activity, newest = decide(page, row, slug, now)
        counts[status] += 1
        a = page.author
        bulk.set(row["_row"], {
            "Name": a.name or row.get("Name", ""),
            "Followers": a.followers if a.followers is not None else "",
            "Total Posts": page.total_posts if page.total_posts is not None else row.get("Total Posts", ""),
            "Newest Post Seen": fmt_date(newest), "Location Signal": rules.location_signal(page),
            "Status": status, "Reason": reason, "Verified At (IST)": fmt_time(now_ist()),
        })
        if status == "Qualified" and slug and slug not in already:
            already.add(slug)
            new_qualified.append({
                "Name": a.name or row.get("Name", ""), "Profile URL": profile_url(slug),
                "Niche": row.get("Niche") or niches.OTHER, "Followers": a.followers,
                "Total Posts": page.total_posts if page.total_posts is not None else "",
                "Last Activity": fmt_date(activity), "Latest Post URL": row["Source Post URL"],
                "Status": "Active", "First Qualified (IST)": fmt_time(now_ist()),
                "Last Checked (IST)": fmt_time(now_ist()), "Notes": reason, "Found Via": row.get("Found Via", ""),
            })

    for i, row in enumerate(todo, 1):
        m = PROFILE_RE.search(row.get("Profile URL", ""))
        slug = normalize_slug(m.group(1)) if m else None
        snap = st.snapshots.get(slug or "")
        is_pending = row.get("Status", "").strip() in ("", "Pending")
        if out_of_time(started, is_pending):
            log.info("time budget used; %d Watching rows left for the next run", len(todo) - i + 1)
            break
        try:
            if is_pending and snap and time.time() - snap.get("t", 0) <= config.SNAPSHOT_MINUTES * 60:
                page = page_from_snapshot(snap)
                page.author.slug = slug
                reused += 1
            else:
                page = fetcher.post(row["Source Post URL"])
                fetched += 1
        except NotFound:
            bulk.set(row["_row"], {"Status": "Rejected", "Reason": "post deleted or not public",
                                   "Verified At (IST)": fmt_time(now_ist())})
            counts["Rejected"] += 1
            continue
        except Blocked as e:
            log.error("LinkedIn stopped serving pages (%s); %d rows left for the next run", e, len(todo) - i + 1)
            blocked = True
            break

        why = _stripped(page, to_int(row.get("Total Posts")))
        if not why and page.author.followers is None:
            why = "page showed no follower count"
        if why:
            # 24-25 Dec 2026: whole sessions came without the post count. Such a page can't show a new
            # post, so judging it could reject a good creator for good. Status stays; back of the queue.
            bulk.set(row["_row"], {"Verified At (IST)": fmt_time(now_ist())})
            stripped += 1
            in_session += 1
            if in_session >= v1config.RECHECK_MAX_GIVE_UPS:
                if new_session:
                    log.error("LinkedIn still serves stripped pages (%s); %d rows left for the next run",
                              why, len(todo) - i)
                    break
                log.warning("%d stripped pages (%s); starting a new session", in_session, why)
                fetcher, new_session, in_session = Fetcher(), True, 0
            continue

        if page.author.is_person and not page.author.in_market:
            # Everyone in Bulk was in the market when found, and a move abroad is rare: hold the row
            # until someone in the market follows. A long run on one subdomain is LinkedIn showing
            # profiles there (see WRONG_MARKET_STREAK), not real moves.
            held.append((row, slug, page))
            if len(held) >= config.WRONG_MARKET_STREAK and len({h[2].author.country for h in held}) == 1:
                log.error("the last %d people all show up on %s.linkedin.com: LinkedIn is likely showing "
                          "profiles there; leaving them and the other %d rows for the next run",
                          len(held), page.author.country, len(todo) - i)
                held, wrong_market = [], True
                break
            continue
        for h in held:
            settle(*h)
        held = []
        settle(row, slug, page)
        if i % 25 == 0:
            bulk.flush()
    if held:
        log.info("%d rows show up outside %s; left for the next run to confirm", len(held), v1config.MARKET_NAME)
    bulk.flush()
    qual.append(new_qualified)
    if stripped:
        log.warning("%d pages came without the author card; those rows keep their status", stripped)
    log.info("done: %s; %d added to Qualified; %d checked from fresh page data, %d pages fetched",
             counts, len(new_qualified), reused, fetched)
    st.current.update({"verified": sum(counts.values()), **{k.lower(): v for k, v in counts.items()},
                       "verify_reused": reused, "verify_fetched": fetched, "verify_blocked": blocked, "verify_wrong_market": wrong_market,
                       "verify_stripped": stripped,
                       "verify_minutes": round((time.time() - started) / 60, 1)})
    st.save()
    return 2 if blocked and not sum(counts.values()) else 0


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(run())


if __name__ == "__main__":
    main()
