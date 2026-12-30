"""v2 settings. Every value can be overridden with an environment variable of the same name."""
import os
from pathlib import Path

from creator_search.config import _float, _int

# v2 is the main pipeline (since 2026-10-26) and writes to the main sheet. The experiment sheet it
# used before is still read so nobody found there is added twice; v2.migrate copies its creators over.
MAIN_SHEET_ID = os.environ.get("MAIN_SHEET_ID", "1GdZxogrK0wYMXcWGC3tbelUrEZE39foweCHNBbK-6-w")
EXPERIMENT_SHEET_ID = os.environ.get("EXPERIMENT_SHEET_ID", "1zHA9Rm3tniFflGhO8w-1ZGKsXaFBiFVktasFvI-TYBk")
V2_SHEET_ID = os.environ.get("V2_SHEET_ID", MAIN_SHEET_ID)  # where v2 writes
BULK_TAB = os.environ.get("V2_BULK_TAB", "Bulk")
QUALIFIED_TAB = os.environ.get("V2_QUALIFIED_TAB", "Qualified")
RUN_LOG_TAB = os.environ.get("V2_RUN_LOG_TAB", "Run Log")
# Duplicate check by name only looks at tabs whose title starts with this ("" = every tab). The India
# run sets "India " so a US creator's name can't block a different Indian creator with the same name;
# profile links are still checked against every tab.
NAME_TABS_PREFIX = os.environ.get("V2_NAME_TABS_PREFIX", "")

STATE_DIR = Path(os.environ.get("V2_STATE_DIR", ".v2state"))

# Discovery budget per hourly run: about 25 minutes of fetching, leaving room for verify and recheck.
TARGET = _int("V2_TARGET", 100)
MAX_PAGES = _int("V2_MAX_PAGES", 1000)
NICHES_PER_RUN = _int("V2_NICHES_PER_RUN", 6)
NICHE_SLOT_OFFSET = _int("V2_NICHE_SLOT_OFFSET", 3)  # shifts which niches get lanes in a given hour
LANE_SHARE = _float("V2_LANE_SHARE", 0.7)
LANE_DEPTH = _int("V2_LANE_DEPTH", 3)
LANE_MIN_SEEDS = _int("V2_LANE_MIN_SEEDS", 20)  # below this, also use older topic-page posts
PHRASES_PER_NICHE = _int("V2_PHRASES_PER_NICHE", 8)
SEARCH_QUERIES = _int("V2_SEARCH_QUERIES", 45)
SEARCH_UPFRONT = _int("V2_SEARCH_UPFRONT", 6)  # searches before crawling (one per lane), the rest spread out
SEARCH_EVERY_PAGES = _int("V2_SEARCH_EVERY_PAGES", 25)  # then one search every N pages (~45 seconds)
TOPIC_SUBPAGES = _int("V2_TOPIC_SUBPAGES", 2)
COMPANY_EVERY = _int("V2_COMPANY_EVERY", 5)  # every Nth page is a company page (fresh posts + similar companies)
COMPANY_REVISIT_HOURS = _int("V2_COMPANY_REVISIT_HOURS", 24)

# Memory of people already checked: skip re-fetching them for a while.
SEEN_TTL_DAYS = {"small": 30, "big": 60, "nonus": 120, "company": 120, "stale": 7, "added": 3650, "known": 30}
QUEUE_MAX = _int("V2_QUEUE_MAX", 20000)
# LinkedIn shows no related posts on a post under about 3 days old. Such a post by someone in the
# market is read again in a later run, once it is this old, so its related posts aren't lost.
RELATED_AFTER_DAYS = _float("V2_RELATED_AFTER_DAYS", 3.5)
LATER_MAX = _int("V2_LATER_MAX", 3000)
# Posts read only for their related posts (by known creators, abroad or companies) that showed none
# are not read again for this long: India runs re-read the same ~850 such posts every hour.
DEAD_POST_DAYS = _int("V2_DEAD_POST_DAYS", 14)
DEAD_MAX = _int("V2_DEAD_MAX", 60000)
# Posts that did show related posts are not read again for this long either. Without it the best-ranked
# posts of known creators came up again every hour, and about 800 of each India run's 1,000 pages led to
# the same people (23-24 Dec 2026: 3 creators in 9 runs). After that their related posts may have changed.
READ_POST_DAYS = _int("V2_READ_POST_DAYS", 3)
# Fresh posts by people abroad and companies outrank older posts of known creators, and each one leads to
# more of its kind. On 28-29 Dec 2026 they filled up to 940 of an India run's 1,000 pages (0-4 creators
# found) while tens of thousands of known creators' posts waited. After this many such pages in a run,
# the rest wait until nothing else is left. (300 at first; on 29 Dec 2026 stretches of such pages still
# took a third of the pages and gave 15 of 308 creators, a tenth of what the other pages gave.)
OTHER_MAX_PAGES = _int("V2_OTHER_MAX_PAGES", 50)
SNAPSHOT_MINUTES = _int("V2_SNAPSHOT_MINUTES", 60)  # verify reuses page data this fresh

# Watching: check often while new (prolific people post daily), then every few hours.
WATCH_FAST_HOURS = _int("V2_WATCH_FAST_HOURS", 2)
WATCH_FAST_FOR_HOURS = _int("V2_WATCH_FAST_FOR_HOURS", 48)
WATCH_SLOW_HOURS = _int("V2_WATCH_SLOW_HOURS", 4)
WATCH_MAX = _int("V2_WATCH_MAX", 450)  # Watching rows due for a re-check, per run
# Verify stops re-checking Watching rows after this long (Pending rows come first and are always done),
# so a run stays inside its hour when LinkedIn is slow; the rest wait for the next run, oldest first.
VERIFY_MAX_MINUTES = _float("V2_VERIFY_MAX_MINUTES", 15)

# Discover stops fetching after this long even if it has pages left, so a run stays inside its hour
# when LinkedIn is throttling (10 Dec 2026: 65 throttled pages stretched 1,000 pages from 25 to 43
# minutes and the run took 58). The unread posts stay in the queue for the next run.
DISCOVER_MAX_MINUTES = _float("V2_DISCOVER_MAX_MINUTES", 30)

# At times LinkedIn shows every profile on another subdomain for a while (24 Nov and 6 Dec 2026: all
# India profiles on www.linkedin.com), so everyone looks out-of-market. After this many people in a
# row on the same other subdomain, discover and verify stop trusting the pages (discover first opens a
# known creator's post: if that one still shows in the market, the people are simply abroad).
WRONG_MARKET_STREAK = _int("V2_WRONG_MARKET_STREAK", 10)

# At times LinkedIn leaves the related posts off every page (22 Dec 2026: two India runs read 1,000 pages
# each without one, and about 1,700 good posts were put aside as dead ends). When a run's first this many
# posts old enough to show some all show none, discover forgets that and starts a new session; if it
# happens again, it stops. A normal run sees hundreds of related posts in its first 50 pages.
NO_RELATED_LIMIT = _int("V2_NO_RELATED_LIMIT", 100)

RECHECK_PER_RUN = _int("V2_RECHECK_PER_RUN", 150)
ALERT_AFTER_EMPTY_RUNS = _int("V2_ALERT_AFTER_EMPTY_RUNS", 3)

# A related-post card's follower count rejects someone without fetching their post only when it is
# clearly out of range (under 80% of the minimum or over 120% of the maximum).
CARD_MARGIN_LOW = _float("V2_CARD_MARGIN_LOW", 0.8)
CARD_MARGIN_HIGH = _float("V2_CARD_MARGIN_HIGH", 1.2)

# Creator check (v2.creators): scores the people in CREATOR_SOURCE_TAB on how much of a creator they are
# (lifetime posts, posting pace, reactions and comments) and keeps the result in CREATOR_SCORE_TAB.
CREATOR_SOURCE_TAB = os.environ.get("CREATOR_SOURCE_TAB", "India not in DB")
CREATOR_SCORE_TAB = os.environ.get("CREATOR_SCORE_TAB", "India Creator Scores")
CREATOR_CHECK_PER_RUN = _int("CREATOR_CHECK_PER_RUN", 1200)  # post pages opened per run (~1.4 s each)
CREATOR_MAX_MINUTES = _float("CREATOR_MAX_MINUTES", 90)  # stop opening pages after this, save, finish
CREATOR_RESCORE_DAYS = _int("CREATOR_RESCORE_DAYS", 7)
CREATOR_RETRY_HOURS = _int("CREATOR_RETRY_HOURS", 3)  # after a page failed to load
CREATOR_FLUSH_EVERY = _int("CREATOR_FLUSH_EVERY", 50)  # results written to the sheet every N creators

# India creator emails (v2/emails.py): public collab emails of the Strong/Possible creators.
CREATOR_EMAIL_TAB = os.environ.get("CREATOR_EMAIL_TAB", "India Creator Emails")
CREATOR_EMAIL_TARGET = _int("CREATOR_EMAIL_TARGET", 500)  # stop once this many emails are found
CREATOR_EMAIL_PER_RUN = _int("CREATOR_EMAIL_PER_RUN", 600)  # people searched per run
