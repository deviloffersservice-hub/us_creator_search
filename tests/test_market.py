"""The India market settings (MARKET_NAME / MARKET_SUBDOMAIN / follower range) offline."""
import importlib

import pytest

from creator_search import config, rules
from creator_search.linkedin import Author, PostPage


@pytest.fixture
def india(monkeypatch):
    monkeypatch.setattr(config, "MARKET_NAME", "India")
    monkeypatch.setattr(config, "MARKET_SUBDOMAIN", "in")
    monkeypatch.setattr(config, "MIN_FOLLOWERS", 10_000)
    monkeypatch.setattr(config, "MAX_FOLLOWERS", 200_000)


def _page(country, followers, kind="in"):
    return PostPage(url="u", author=Author("A", "a", kind, country, followers), published=None,
                    total_posts=1, text="")


def test_india_creator_in_range_passes(india):
    assert rules.profile_failures(_page("in", 150_000)) == []
    assert rules.location_signal(_page("in", 150_000)) == "India (in.linkedin.com)"


def test_india_rejects_us_profiles_and_out_of_range(india):
    assert rules.profile_failures(_page("www", 50_000)) == ["not India-based (LinkedIn domain: www)"]
    assert rules.profile_failures(_page("in", 7_000)) == ["7,000 followers (outside 10,000-200,000)"]
    assert rules.profile_failures(_page("in", 250_000)) == ["250,000 followers (outside 10,000-200,000)"]


def test_us_defaults_unchanged():
    assert config.MARKET_NAME == "US" and config.MARKET_SUBDOMAIN == "www"
    assert rules.location_signal(_page("www", 20_000)) == "US (www.linkedin.com)"
    assert _page("www", 20_000).author.in_market and not _page("in", 20_000).author.in_market


def test_india_company_pages_follow_indian_companies(india):
    from v2.sources import parse_company_page
    page = """<a href="https://in.linkedin.com/company/razorpay?trk=similar-pages">Razorpay</a>
    <a href="https://www.linkedin.com/company/globex">Globex</a>"""
    assert parse_company_page(page)[1] == ["razorpay"]


def test_india_search_terms_and_companies(monkeypatch):
    from v2 import phrases
    monkeypatch.setattr(config, "MARKET_NAME", "India")
    try:
        p = importlib.reload(phrases)
        terms = p.for_niche("Corporate Finance & Accounting")
        assert terms[:2] == ["chartered accountant", "CA India"]
        assert "CPA India" in terms and "CPA" not in terms  # general terms get "India" added
        assert p.COMPANIES is p.COMPANIES_INDIA
    finally:
        monkeypatch.undo()
        p = importlib.reload(phrases)
    assert p.COMPANIES is p.COMPANIES_US and "chartered accountant" not in p.for_niche("Corporate Finance & Accounting")


class _QualTab:
    def __init__(self, n):
        self._rows = [{"_row": i + 2, "Name": f"P{i}", "Latest Post URL": f"https://x/{i}",
                       "Followers": "20,000", "Status": "Active"} for i in range(n)]
        self.written = {}

    def rows(self):
        return [dict(r) for r in self._rows]

    def set(self, row, values):
        self.written[row] = values

    def flush(self):
        pass


def _recheck(monkeypatch, countries, tab=False):
    import recheck

    want_tab, tab = tab, _QualTab(len(countries))
    pages = iter(countries)

    class _Fetcher:
        def post(self, url):
            return _page(next(pages), 20_000)

    monkeypatch.setattr(recheck, "Sheet", lambda: type("S", (), {"qualified": lambda self: tab})())
    monkeypatch.setattr(recheck, "Fetcher", _Fetcher)
    assert recheck.run(len(countries)) == 0
    return tab if want_tab else {r: v["Status"] for r, v in tab.written.items()}


def test_recheck_marks_a_real_move(india, monkeypatch):
    got = _recheck(monkeypatch, ["in", "www", "in"])
    assert got[3] == "Moved outside India" and got[2] == got[4] == "Inactive"


def test_recheck_stops_when_linkedin_shows_everyone_outside_the_market(india, monkeypatch):
    # 24 Nov 2026: every India profile suddenly on www.linkedin.com; 150 marked "Moved outside India".
    tab = _recheck(monkeypatch, ["in"] + ["www"] * 20, tab=True)
    assert tab.written[2]["Status"] == "Inactive"
    held = [tab.written[r] for r in range(3, 13)]  # the 10 "moved": only stamped, status unchanged
    assert all("Status" not in v and v["Last Checked (IST)"] for v in held)
    assert len(tab.written) == 11  # the rest wait for a later run


def test_recheck_keeps_a_long_run_of_real_moves_to_mixed_countries(india, monkeypatch):
    countries = ["www", "fr", "it", "www", "ae", "uk", "www", "sg", "ca", "www", "au", "in"]
    got = _recheck(monkeypatch, countries)
    assert [got[r] for r in range(2, 13)] == ["Moved outside India"] * 11 and got[13] == "Inactive"


def test_recheck_keeps_the_status_when_a_page_did_not_load(india, monkeypatch):
    # 5 Dec 2026: rate-limited pages were noted as "latest known post is no longer public".
    import recheck
    from creator_search.linkedin import NotFound, Unavailable

    tab = _QualTab(40)

    class _Fetcher:
        def post(self, url):
            n = int(url.rsplit("/", 1)[1])
            if n == 0:
                raise NotFound(url)
            if n == 1 or n >= 5:
                raise Unavailable(url)
            return _page("in", 20_000)

    monkeypatch.setattr(recheck, "Sheet", lambda: type("S", (), {"qualified": lambda self: tab})())
    monkeypatch.setattr(recheck, "Fetcher", _Fetcher)
    monkeypatch.setattr(recheck.config, "RECHECK_MAX_GIVE_UPS", 4)
    assert recheck.run(40) == 0
    assert sorted(tab.written) == list(range(2, 10))  # stopped at the 4th page that did not load
    failed = [tab.written[r] for r in (3, 7, 8, 9)]  # only stamped: status unchanged, retried later
    assert all("Status" not in v and v["Notes"] == "page did not load; not checked" for v in failed)
    assert tab.written[4]["Status"] == "Inactive"
    assert tab.written[2]["Notes"] == "latest known post is no longer public"


def _india_post(slug, country, days_ago=1, related=()):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    aid = int((now - timedelta(days=days_ago)).timestamp() * 1000) << 22
    page = PostPage(url=f"https://www.linkedin.com/posts/{slug}_x-activity-{aid}-ab",
                    author=Author(slug.title(), slug, "in", country, 20_000),
                    published=now - timedelta(days=days_ago), total_posts=50, text="")
    page.related = list(related)
    return page


def test_discover_ignores_a_run_of_pages_on_the_wrong_subdomain(india, monkeypatch, tmp_path):
    # 6 Dec 2026 (India run at 20:06 UTC): LinkedIn showed all 1,000 pages on www.linkedin.com with no
    # related posts; 513 Indian people were remembered as out-of-market for 120 days and ~1,000 good
    # posts as dead ends for 14.
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    pages = {p.url: p for p in (_india_post(f"person{i}", "www", days_ago=5) for i in range(30))}
    sessions = []

    class _Fetcher:
        def __init__(self):
            sessions.append(self)

        def post(self, url):
            return pages[canonical_post_url(url)]

    st = State()
    st.remember("person3", "small", 900)
    st.queue = [[u, discover.K_SEED, "", 0] for u in pages]
    st.save()
    monkeypatch.setattr(discover, "Fetcher", _Fetcher)
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "company_page", lambda *a, **k: ([], []))
    monkeypatch.setattr(discover, "load_seed_file", lambda: [])
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    assert discover.run(target=5, max_pages=100, use_sheet=False, use_search=False) == 0
    st = State.load()
    assert st.current["pages"] == 20 and st.current["wrong_market"]  # one new session, then it stops
    assert len(sessions) == 2
    assert st.seen == {"person3": st.seen["person3"]} and st.seen["person3"][0] == "small"
    assert not st.dead


@pytest.mark.parametrize("control_country, stops", [("in", False), ("pk", True)])
def test_discover_checks_a_known_creator_before_distrusting_a_run_abroad(india, monkeypatch, tmp_path,
                                                                        control_country, stops):
    # 21 Dec 2026: runs of real people in Pakistan were taken for LinkedIn showing the wrong subdomain.
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    pages = {p.url: p for p in (_india_post(f"person{i}", "pk", days_ago=5) for i in range(30))}
    control = _india_post("known", control_country, days_ago=5)
    row = {"_row": 2, "Profile URL": "https://www.linkedin.com/in/known", "Status": "Active",
           "Latest Post URL": control.url, "Last Activity": ""}

    class _Tab:
        def __init__(self, rows):
            self._rows = rows

        def rows(self):
            return self._rows

        def append(self, rows): pass
        def set(self, row_no, update): pass
        def flush(self): pass

    class _Sheet:
        def __init__(self, sheet_id): pass

        def tab(self, name, headers):
            return _Tab([row] if name == v2config.QUALIFIED_TAB else [])

        def known_creators(self, name_prefix=""):
            return {"known"}, {"known"}, []

    everything = {**pages, control.url: control}
    st = State()
    st.queue = [[u, discover.K_SEED, "", 0] for u in pages]
    st.save()
    monkeypatch.setattr(discover, "Sheet", _Sheet)
    monkeypatch.setattr(discover, "Fetcher",
                        lambda: type("F", (), {"post": lambda self, u: everything[canonical_post_url(u)]})())
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "company_page", lambda *a, **k: ([], []))
    monkeypatch.setattr(discover, "load_seed_file", lambda: [])
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    assert discover.run(target=5, max_pages=100, use_sheet=True, use_search=False) == 0
    st = State.load()
    assert st.current["wrong_market"] is stops
    assert st.current["pages"] == (20 if stops else 31)  # 30 people abroad, then the known creator's post
    assert sum(1 for e in st.seen.values() if e[0] == "nonus") == (0 if stops else 30)


def test_discover_still_rejects_single_people_abroad(india, monkeypatch, tmp_path):
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    posts = [_india_post(f"p{i}", "in" if i % 5 == 0 else "www", days_ago=5) for i in range(25)]
    pages = {p.url: p for p in posts}
    st = State()
    st.queue = [[u, discover.K_SEED, "", 0] for u in pages]
    st.save()
    monkeypatch.setattr(discover, "Fetcher", lambda: type("F", (), {"post": lambda self, u: pages[canonical_post_url(u)]})())
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "company_page", lambda *a, **k: ([], []))
    monkeypatch.setattr(discover, "load_seed_file", lambda: [])
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    assert discover.run(target=50, max_pages=100, use_sheet=False, use_search=False) == 0
    st = State.load()
    assert not st.current["wrong_market"] and st.current["found"] == 5
    assert sum(1 for e in st.seen.values() if e[0] == "nonus") == 20


class _BulkTab:
    def __init__(self, rows):
        self._rows, self.written = rows, {}

    def rows(self):
        return self._rows

    def set(self, row_no, update):
        self.written[row_no] = update

    def append(self, rows):
        self.appended = rows

    def flush(self):
        pass


def _verify(monkeypatch, tmp_path, countries):
    from creator_search.sheets import fmt_time, now_ist
    from datetime import timedelta
    from v2 import config as v2config, verify as v2verify
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    posts = [_india_post(f"w{i}", c, days_ago=30) for i, c in enumerate(countries)]
    pages = {p.url: p for p in posts}
    added = fmt_time(now_ist() - timedelta(days=1))
    bulk = _BulkTab([{"_row": i + 2, "Name": p.author.name, "Profile URL": f"https://in.linkedin.com/in/{p.author.slug}",
                      "Status": "Watching", "Source Post URL": p.url, "Added At (IST)": added,
                      "Verified At (IST)": added, "Total Posts": "50"} for i, p in enumerate(posts)])
    qual = _BulkTab([])
    monkeypatch.setattr(v2verify, "Sheet", lambda _id: type("S", (), {
        "tab": lambda self, name, headers: bulk if name == v2config.BULK_TAB else qual})())
    monkeypatch.setattr(v2verify, "Fetcher", lambda: type("F", (), {"post": lambda self, u: pages[u]})())
    assert v2verify.run() == 0
    return {r: v["Status"] for r, v in bulk.written.items()}


def test_verify_leaves_rows_alone_when_linkedin_shows_everyone_outside_the_market(india, monkeypatch, tmp_path):
    got = _verify(monkeypatch, tmp_path, ["in", "in"] + ["www"] * 14)
    assert got == {2: "Watching", 3: "Watching"}  # nobody rejected as "not India-based"


def test_verify_still_rejects_a_real_move(india, monkeypatch, tmp_path):
    got = _verify(monkeypatch, tmp_path, ["in", "ae", "in", "www"])
    assert got == {2: "Watching", 3: "Rejected", 4: "Watching"}  # the last one waits for the next run


@pytest.mark.parametrize("recovers", [False, True])
def test_verify_does_not_judge_a_page_without_the_author_card(india, monkeypatch, tmp_path, recovers):
    # 24-25 Dec 2026: whole sessions without the post count. Rows past their 14 days of watching must
    # not be rejected on such a page; after a few, verify tries one new session, then stops.
    from datetime import timedelta
    from creator_search.sheets import fmt_time, now_ist
    from v2 import config as v2config, verify as v2verify
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "RECHECK_MAX_GIVE_UPS", 3)
    added, checked = fmt_time(now_ist() - timedelta(days=15)), fmt_time(now_ist() - timedelta(days=1))
    pages = {p.url: p for p in (_india_post(f"s{i}", "in", days_ago=30) for i in range(10))}
    bulk = _BulkTab([{"_row": i + 2, "Name": p.author.name, "Profile URL": f"https://in.linkedin.com/in/{p.author.slug}",
                      "Status": "Watching", "Source Post URL": u, "Added At (IST)": added,
                      "Verified At (IST)": checked, "Total Posts": "50"} for i, (u, p) in enumerate(pages.items())])
    sessions = []

    class _Fetcher:
        def __init__(self):
            sessions.append(self)

        def post(self, url):
            p = pages[url]
            good = recovers and len(sessions) > 1
            p.total_posts = p.posts_at_least = 51 if good else None
            if not good and url == list(pages)[1]:
                p.author = Author()  # no author link at all
            return p

    qual = _BulkTab([])
    monkeypatch.setattr(v2verify, "Sheet", lambda _id: type("S", (), {
        "tab": lambda self, name, headers: bulk if name == v2config.BULK_TAB else qual})())
    monkeypatch.setattr(v2verify, "Fetcher", _Fetcher)
    assert v2verify.run() == 0
    assert len(sessions) == 2
    assert all("Status" not in bulk.written[r] for r in (2, 3, 4))
    judged = {r: v["Status"] for r, v in bulk.written.items() if "Status" in v}
    assert judged == ({r: "Qualified" for r in range(5, 12)} if recovers else {})
    assert len(bulk.written) == (10 if recovers else 6)


def test_recheck_does_not_judge_a_page_without_the_author_card(india, monkeypatch):
    # 18-19 Dec 2026: India pages came without the post count (or author link); two runs marked
    # about 145 of 150 creators Inactive.
    import recheck

    tab = _QualTab(6)
    from creator_search.sheets import fmt_time, now_ist
    for r in tab._rows:
        r["Total Posts"], r["Last Checked (IST)"] = "100", fmt_time(now_ist())

    def page(n):
        p = _page("in", 20_000)
        if n == 0:
            p.total_posts = 101  # a normal page: posted since the last check
        elif n == 1:
            p.total_posts = None  # stripped
        elif n == 2:
            p.author.country = ""  # stripped: no author link
        elif n == 3:
            p.total_posts, p.posts_at_least = None, 3000  # "3000+ Posts": a real page
        return p

    class _Fetcher:
        def post(self, url):
            return page(int(url.rsplit("/", 1)[1]))

    monkeypatch.setattr(recheck, "Sheet", lambda: type("S", (), {"qualified": lambda self: tab})())
    monkeypatch.setattr(recheck, "Fetcher", _Fetcher)
    assert recheck.run(6) == 0
    w = tab.written
    assert w[2]["Status"] == "Active"
    assert "Status" not in w[3] and w[3]["Notes"] == "page showed no post count; not checked"
    assert "Status" not in w[4] and w[4]["Notes"] == "page showed no author link; not checked"
    assert w[5]["Status"] == "Inactive" and w[6]["Status"] == "Inactive"


@pytest.mark.parametrize("recovers", [False, True])
def test_discover_keeps_posts_when_linkedin_leaves_off_related_posts(india, monkeypatch, tmp_path, recovers):
    # 22 Dec 2026 (India runs at 15:36 and 18:36 UTC): 1,000 pages each without one related post, and
    # about 1,700 good posts were put aside as dead ends for 14 days.
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(v2config, "NO_RELATED_LIMIT", 10)
    pages = {p.url: p for p in (_india_post(f"person{i}", "in", days_ago=5) for i in range(30))}
    for p in pages.values():
        p.author.followers = 900
    card = _india_post("company", "in", days_ago=5)
    card.author.kind = "company"
    sessions, read = [], []

    class _Fetcher:
        def __init__(self):
            sessions.append(self)

        def post(self, url):
            read.append(canonical_post_url(url))
            page = {**pages, card.url: card}[read[-1]]
            page.related = [card] if recovers and len(read) == 11 else []
            return page

    st = State()
    st.queue = [[u, discover.K_CANDIDATE if i % 2 else discover.K_SEED, "", 0] for i, u in enumerate(pages)]
    st.save()
    monkeypatch.setattr(card, "reactions", 0, raising=False)
    monkeypatch.setattr(discover, "Fetcher", _Fetcher)
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "company_page", lambda *a, **k: ([], []))
    monkeypatch.setattr(discover, "load_seed_file", lambda: [])
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    assert discover.run(target=5, max_pages=100, use_sheet=False, use_search=False) == 0
    st = State.load()
    assert st.current["no_related"] and len(sessions) == 2
    queued = {q[0]: q[1] for q in st.queue}
    assert discover.K_CANDIDATE not in [queued[u] for u in read[:10]]  # already judged: read again for related posts
    assert all(st.seen[pages[u].author.slug][0] == "small" for u in read[:10])
    if recovers:
        assert len(read) == 31 and set(queued) == set(read[:10])  # the rest of the run went on as usual
        assert not set(read[:10]) & set(st.dead) and len(st.dead) == 20
    else:
        assert len(read) == 20 and set(queued) == set(pages) and not st.dead  # stopped, nothing lost


def test_discover_does_not_read_the_same_posts_every_run(india, monkeypatch, tmp_path):
    # 23-24 Dec 2026: posts that showed related posts came back every hour, so India runs spent
    # about 800 of 1,000 pages on the same posts and found nobody.
    import time
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    posts = [_india_post(f"person{i}", "in", days_ago=5) for i in range(20)]
    for i, p in enumerate(posts):
        p.author.followers = 900
        p.reactions = 0
        p.related = [posts[i ^ 1]]  # pairs that lead to each other
    pages = {p.url: p for p in posts}
    read = []

    class _Fetcher:
        def post(self, url):
            read.append(canonical_post_url(url))
            return pages[read[-1]]

    monkeypatch.setattr(discover, "Fetcher", _Fetcher)
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "load_seed_file", lambda: list(pages))  # offered again every run

    def crawl():
        read.clear()
        assert discover.run(target=5, max_pages=10, use_sheet=False, use_search=False) == 0
        return set(read)

    first, second = crawl(), crawl()
    assert len(first) == len(second) == 10 and not first & second  # the second run goes deeper
    assert crawl() == set()
    st = State.load()
    st.read = {u: int(time.time()) - (v2config.READ_POST_DAYS * 86400 + 60) for u in st.read}
    monkeypatch.setattr(State, "prune", lambda self: None)
    st.save()
    assert len(crawl()) == 10  # days later they may show other people


@pytest.mark.parametrize("known_posts", [30, 3])
def test_discover_limits_pages_spent_abroad_while_known_creators_posts_wait(india, monkeypatch, tmp_path, known_posts):
    # 28-29 Dec 2026: posts from abroad and companies led to more of their kind and filled up to 940 of
    # 1,000 pages (0-4 creators found), while known creators' older posts were never reached.
    from creator_search.linkedin import canonical_post_url
    from v2 import config as v2config, discover
    from v2.state import State
    monkeypatch.setattr(v2config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(v2config, "COMPANY_EVERY", 10**6)
    monkeypatch.setattr(v2config, "OTHER_MAX_PAGES", 5)
    abroad = {p.url: p for p in (_india_post(f"abroad{i}", ["us", "uk"][i % 2], days_ago=5) for i in range(20))}
    known = {p.url: p for p in (_india_post(f"known{i}", "in", days_ago=30) for i in range(known_posts))}
    filler = _india_post("filler", "in", days_ago=40)
    filler.reactions = 0
    pages, read = {**abroad, **known}, []
    for p in pages.values():
        p.author.followers = 900
        p.related = [filler]  # (a page without related posts would count as a dead end)

    class _Fetcher:
        def post(self, url):
            read.append(canonical_post_url(url))
            return pages.get(read[-1], filler)

    st = State()
    st.queue = [[u, discover.K_OTHER, "", 50] for u in abroad] + [[u, discover.K_KNOWN, "", 0] for u in known]
    st.save()
    monkeypatch.setattr(discover, "Fetcher", _Fetcher)
    monkeypatch.setattr(discover, "topic_post_urls", lambda *a, **k: [])
    monkeypatch.setattr(discover, "load_seed_file", lambda: [])
    assert discover.run(target=5, max_pages=20, use_sheet=False, use_search=False) == 0
    assert len(read) == 20 and all(u in abroad for u in read[:5])
    n_abroad = sum(u in abroad for u in read)
    if known_posts == 30:
        assert n_abroad == 5
    else:
        assert set(known) <= set(read[5:9]) and n_abroad >= 16  # nothing else left: back to them
    assert set(abroad) - set(read) <= {q[0] for q in State.load().queue}  # set aside, not lost


@pytest.mark.parametrize("recovers", [False, True])
def test_recheck_tries_a_new_session_when_pages_are_stripped(india, monkeypatch, recovers):
    # 29 Dec 2026: two India runs re-checked 2 and 6 of 150 creators; verify had just read good pages.
    import recheck

    tab, sessions = _QualTab(10), []
    for r in tab._rows:
        r["Total Posts"] = "100"

    class _Fetcher:
        def __init__(self):
            sessions.append(self)

        def post(self, url):
            p = _page("in", 20_000)
            p.total_posts = 100 if recovers and len(sessions) > 1 else None
            return p

    monkeypatch.setattr(recheck, "Sheet", lambda: type("S", (), {"qualified": lambda self: tab})())
    monkeypatch.setattr(recheck, "Fetcher", _Fetcher)
    monkeypatch.setattr(recheck.config, "RECHECK_MAX_GIVE_UPS", 3)
    assert recheck.run(10) == (0 if recovers else 1)
    assert len(sessions) == 2
    judged = [r for r, v in tab.written.items() if "Status" in v]
    assert judged == (list(range(5, 12)) if recovers else [])
    assert len(tab.written) == (10 if recovers else 6)
