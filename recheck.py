"""Daily re-check of the Qualified tab: are these creators still active and in range?

For each creator (least recently checked first) the latest known post page is fetched:
  * follower count is refreshed (must still be in MIN_FOLLOWERS-MAX_FOLLOWERS)
  * the author card's total post count is compared with the last check; if it went up,
    the creator has posted since then, so their last activity is at least that recent
  * bulk_add.py also records any newer post it sees by a qualified creator
Status becomes Active, Inactive (no activity seen in 14 days) or Out of range.
Rows are never deleted, so a creator who starts posting again flips back to Active.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from creator_search import config, niches, rules
from creator_search.linkedin import Blocked, Fetcher, NotFound, Unavailable, to_int
from creator_search.sheets import Sheet, fmt_date, fmt_time, now_ist, parse_time

log = logging.getLogger("recheck")

# When this many re-checked creators in a row all show up on the same other subdomain, LinkedIn is
# showing profiles there, not people moving (24 Nov 2026: every India profile suddenly on
# www.linkedin.com, and one run marked 150 creators "Moved outside India"). Real moves come in
# short runs of mixed countries (the US tab has runs of 6: fr, it, in, be, ca...).
MOVED_STREAK_LIMIT = 10


def _stripped(page, prev_posts) -> str:
    """Why this page can't be judged, or "". On 18-19 Dec 2026 LinkedIn served India pages without the
    author card for a while: no post count (and some without an author link, "now on .linkedin.com"),
    so two runs marked about 145 of 150 creators Inactive, most of them falsely."""
    if not page.author.country:
        return "page showed no author link"
    if (prev_posts is not None and page.total_posts is None and page.posts_at_least is None
            and not rules.recent(page.published)):
        return "page showed no post count"
    return ""


def run(limit: int) -> int:
    sheet = Sheet()
    qual = sheet.qualified()
    rows = qual.rows()
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(key=lambda r: parse_time(r.get("Last Checked (IST)", "")) or epoch)
    rows = rows[:limit]
    log.info("rechecking %d creators", len(rows))

    fetcher = Fetcher()
    tally: dict[str, int] = {}
    blocked = False
    gave_up = 0
    new_session = False
    held: list[tuple[int, str, dict, str]] = []  # a run of "moved" rows, written once it looks real
    held_countries: set[str] = set()

    def write(row_no: int, status: str, update: dict, line: str):
        tally[status.split(" (")[0]] = tally.get(status.split(" (")[0], 0) + 1
        qual.set(row_no, update)
        log.info("%s", line)

    for i, row in enumerate(rows, 1):
        checked_at = now_ist()
        prev_checked = parse_time(row.get("Last Checked (IST)", ""))
        last_activity = parse_time(row.get("Last Activity", ""))
        prev_posts = to_int(row.get("Total Posts"))
        followers = to_int(row.get("Followers"))
        notes = []
        update: dict = {}
        try:
            if not row.get("Latest Post URL"):
                raise NotFound("no post URL on row")
            page = fetcher.post(row["Latest Post URL"])
            if (why := _stripped(page, prev_posts)):
                raise Unavailable(why)
        except Unavailable as e:
            # Rate-limited or a network error, not a missing post (5 Dec 2026: a throttled run noted
            # "no longer public" on live posts), or a stripped page (see _stripped). Status stays;
            # to the back of the queue for a retry.
            why = str(e) if str(e).startswith("page showed") else "page did not load"
            gave_up += 1
            qual.set(row["_row"], {"Last Checked (IST)": fmt_time(checked_at), "Notes": f"{why}; not checked"})
            log.warning("[%d/%d] %s: %s; status stays", i, len(rows), row.get("Name"), why)
            if gave_up >= config.RECHECK_MAX_GIVE_UPS and why.startswith("page showed") and not new_session:
                # Stripped pages come per session (29 Dec 2026: two India runs re-checked 2 and 6 of 150
                # creators, right after verify read 450 good pages), so try one new session first.
                log.warning("%d pages did not load or were stripped; starting a new session", gave_up)
                fetcher, new_session, gave_up = Fetcher(), True, 0
                continue
            if gave_up >= config.RECHECK_MAX_GIVE_UPS:
                log.error("LinkedIn is throttling (%d pages did not load or were stripped); %d creators left for the next run",
                          gave_up, len(rows) - i)
                blocked = True
                break
            continue
        except NotFound:
            page = None
            notes.append("latest known post is no longer public")
        except Blocked as e:
            log.error("LinkedIn stopped serving pages (%s); %d creators left for tomorrow", e, len(rows) - i + 1)
            blocked = True
            break

        if page:
            a = page.author
            followers = a.followers if a.followers is not None else followers
            update["Followers"] = followers if followers is not None else ""
            if page.published and (last_activity is None or page.published > last_activity):
                last_activity = page.published
            if page.total_posts is not None:
                update["Total Posts"] = page.total_posts
                if prev_posts is not None and page.total_posts > prev_posts and prev_checked:
                    # They posted after the previous check: activity is at least that recent.
                    if last_activity is None or prev_checked > last_activity:
                        last_activity = prev_checked
                    notes.append(f"posted since {fmt_date(prev_checked)} ({prev_posts:,} -> {page.total_posts:,} posts)")
            if not a.in_market:
                notes.append(f"profile now on {a.country}.linkedin.com")
            if row.get("Niche") not in niches.ALL:  # tagged before the current niche list existed
                update["Niche"] = niches.classify(f"{page.text} {niches.text_from_post_url(page.url)}")

        if page and not page.author.in_market:
            status = f"Moved outside {config.MARKET_NAME}"
        elif not rules.followers_ok(followers):
            status = f"Out of range ({followers:,} followers)" if followers is not None else "Out of range"
        elif not rules.recent(last_activity):
            status = "Inactive"
        else:
            status = "Active"
        update.update({
            "Last Activity": fmt_date(last_activity),
            "Status": status,
            "Last Checked (IST)": fmt_time(checked_at),
            "Notes": "; ".join(notes),
        })
        line = f"[{i}/{len(rows)}] {row.get('Name')} -> {status} {'; '.join(notes)}"
        if page and not page.author.in_market:
            held.append((row["_row"], status, update, line))
            held_countries.add(page.author.country)
            if len(held) < MOVED_STREAK_LIMIT:
                continue
            if len(held_countries) == 1:
                log.error("the last %d creators all show up on %s.linkedin.com: LinkedIn is likely showing "
                          "profiles there, not real moves; their status stays, and the other %d wait for a "
                          "later run", len(held), page.author.country, len(rows) - i)
                for row_no, _, upd, _ in held:  # to the back of the queue, so the re-check can't get stuck
                    qual.set(row_no, {"Last Checked (IST)": upd["Last Checked (IST)"],
                                      "Notes": f"shown on {page.author.country}.linkedin.com; not trusted"})
                held, held_countries = [], set()
                break
            # mixed countries: real moves
        for h in held:
            write(*h)
        held, held_countries = [], set()
        if not (page and not page.author.in_market):
            write(row["_row"], status, update, line)
        if i % 25 == 0:
            qual.flush()

    for h in held:
        write(*h)
    qual.flush()
    log.info("done: %s", tally)
    return 1 if blocked and not tally else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=config.RECHECK_MAX_PER_RUN)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(run(args.limit))


if __name__ == "__main__":
    main()
