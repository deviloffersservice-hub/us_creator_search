"""Sheets layer against an in-memory stand-in for gspread (no network)."""
import re

from gspread.utils import a1_to_rowcol

from creator_search import sheets


class FakeWS:
    def __init__(self, title, values=None):
        self.title, self.values = title, [list(r) for r in (values or [])]

    def row_values(self, n):
        return self.values[n - 1] if len(self.values) >= n else []

    def _put(self, row, col, val):
        while len(self.values) < row:
            self.values.append([])
        r = self.values[row - 1]
        while len(r) < col:
            r.append("")
        r[col - 1] = val

    def update(self, values, range_name, value_input_option=None):
        row, col = a1_to_rowcol(range_name)
        for i, vals in enumerate(values):
            for j, v in enumerate(vals):
                self._put(row + i, col + j, v)

    def freeze(self, rows):
        pass

    def get_all_values(self):
        return [[str(c) for c in r] for r in self.values]

    def append_rows(self, rows, **kw):
        self.values.extend([list(r) for r in rows])

    def batch_update(self, data, value_input_option=None):
        for d in data:
            self.update(d["values"], d["range"])


class FakeBook:
    def __init__(self, tabs):
        self.tabs = tabs

    def worksheets(self):
        return list(self.tabs.values())

    def values_batch_get(self, ranges, params=None):
        return {"valueRanges": [{"values": self.tabs[re.sub(r"^'|'$", "", r)].values} for r in ranges]}


def test_tab_creates_headers_and_round_trips():
    ws = FakeWS("Bulk")
    tab = sheets.Tab(ws, sheets.BULK_HEADERS)
    assert ws.values[0] == sheets.BULK_HEADERS
    tab.append([{"Name": "Jane", "Status": "Pending", "Followers": 12000}])
    rows = tab.rows()
    assert rows[0]["Name"] == "Jane" and rows[0]["_row"] == 2
    tab.set(2, {"Status": "Qualified", "Reason": "posted on 2026-10-20"})
    tab.flush()
    assert tab.rows()[0]["Status"] == "Qualified"


def test_tab_adds_missing_headers_without_touching_existing_columns():
    ws = FakeWS("Bulk", [["Name", "Custom column"], ["Jane", "keep me"]])
    tab = sheets.Tab(ws, ["Name", "Status"])
    assert tab.headers == ["Name", "Custom column", "Status"]
    assert tab.rows()[0]["Custom column"] == "keep me"


def test_known_creators_reads_links_hyperlinks_and_name_columns():
    book = FakeBook({
        "US Active Creators 5K-10K": FakeWS("US Active Creators 5K-10K", [
            ["100 US LinkedIn creators | 5K-10K"],
            ["", "#", "Creator", "Profile"],
            ["", "1", "Jane Doe", "https://www.linkedin.com/in/Jane-Doe/"],
            ["", "2", '=HYPERLINK("https://www.linkedin.com/in/john%2Dsmith","John Smith")', ""],
            ["", "3", "Name Only Person", "https://www.linkedin.com/posts/nameonly_hi-activity-7516240991830376448-XUsn"],
        ]),
    })
    s = sheets.Sheet.__new__(sheets.Sheet)
    s.book = book
    slugs, names, posts = s.known_creators()
    assert posts == ["https://www.linkedin.com/posts/nameonly_hi-activity-7516240991830376448-XUsn"]
    assert {"jane-doe", "john-smith"} <= slugs
    assert {"janedoe", "johnsmith", "nameonlyperson"} <= names


def test_time_format_round_trip():
    t = sheets.now_ist().replace(second=0, microsecond=0)
    assert sheets.parse_time(sheets.fmt_time(t)) == t


def test_known_creators_takes_names_only_from_tabs_with_the_prefix():
    book = FakeBook({
        "Qualified": FakeWS("Qualified", [["Name", "Profile URL"], ["Rahul Sharma", "https://www.linkedin.com/in/rahul-us/"]]),
        "India Qualified": FakeWS("India Qualified", [["Name", "Profile URL"], ["Priya Nair", "https://in.linkedin.com/in/priya-n/"]]),
    })
    s = sheets.Sheet.__new__(sheets.Sheet)
    s.book = book
    slugs, names, _ = s.known_creators(name_prefix="India ")
    assert {"rahul-us", "priya-n"} <= slugs  # profile links count from every tab
    assert "priyanair" in names and "rahulsharma" not in names


class _Resp:
    def __init__(self, code):
        self.status_code, self.text = code, ""

    def json(self):
        return {"error": {"code": self.status_code, "message": "Internal error encountered.", "status": "INTERNAL"}}


def _flaky_tab(monkeypatch, failures, code=500, error=None):
    """A tab whose cell writes fail `failures` times with a Google error before working."""
    import gspread

    monkeypatch.setattr(sheets.time, "sleep", lambda s: None)
    ws = FakeWS("Qualified")
    tab = sheets.Tab(ws, sheets.QUALIFIED_HEADERS)
    tab.append([{"Name": "Jane", "Status": "Active"}])
    real, left = ws.batch_update, [failures]

    def batch_update(data, value_input_option=None):
        if left[0] > 0:
            left[0] -= 1
            raise error or gspread.exceptions.APIError(_Resp(code))
        real(data, value_input_option)

    ws.batch_update = batch_update
    tab.set(2, {"Status": "Inactive"})
    return tab


def test_flush_tries_again_when_google_has_a_passing_error(monkeypatch):
    # 12 Nov 2026: one "500 Internal error encountered" crashed the twice-daily re-check.
    tab = _flaky_tab(monkeypatch, failures=2)
    tab.flush()
    assert tab.rows()[0]["Status"] == "Inactive"


def test_flush_tries_again_when_google_aborts_the_operation(monkeypatch):
    # 19 Dec 2026: "[409]: The operation was aborted" crashed India verify.
    tab = _flaky_tab(monkeypatch, failures=2, code=409)
    tab.flush()
    assert tab.rows()[0]["Status"] == "Inactive"


def test_flush_tries_again_when_google_drops_the_connection(monkeypatch):
    # 13 Nov 2026: "Remote end closed connection without response" crashed the re-check.
    import requests

    tab = _flaky_tab(monkeypatch, failures=2, error=requests.exceptions.ConnectionError("aborted"))
    tab.flush()
    assert tab.rows()[0]["Status"] == "Inactive"


def test_flush_keeps_the_writes_when_google_stays_down(monkeypatch):
    import gspread
    import pytest

    tab = _flaky_tab(monkeypatch, failures=99)
    with pytest.raises(gspread.exceptions.APIError):
        tab.flush()
    assert len(tab._pending) == 1  # not lost: a later flush can still send them


def test_flush_does_not_retry_a_real_mistake(monkeypatch):
    import gspread
    import pytest

    tab = _flaky_tab(monkeypatch, failures=1, code=400)
    with pytest.raises(gspread.exceptions.APIError):
        tab.flush()


def test_flush_retry_sends_the_cell_ranges_unchanged(monkeypatch):
    # 23 Nov 2026: gspread prefixes each range with the tab name in place, so after a dropped
    # connection the retry sent "'India Qualified'!'India Qualified'!D9243" and Google said 400.
    import requests

    monkeypatch.setattr(sheets.time, "sleep", lambda s: None)
    ws = FakeWS("Qualified")
    tab = sheets.Tab(ws, sheets.QUALIFIED_HEADERS)
    tab.append([{"Name": "Jane", "Status": "Active"}])
    real, sent = ws.batch_update, []

    def batch_update(data, value_input_option=None):
        for d in data:  # what gspread does before sending
            assert "!" not in d["range"], d["range"]
            d["range"] = f"'{ws.title}'!{d['range']}"
        sent.append(data)
        if len(sent) == 1:
            raise requests.exceptions.ConnectionError("aborted")
        real([{**d, "range": d["range"].split("!")[-1]} for d in data], value_input_option)

    ws.batch_update = batch_update
    tab.set(2, {"Status": "Inactive"})
    tab.flush()
    assert len(sent) == 2 and tab.rows()[0]["Status"] == "Inactive"


def test_opening_the_sheet_tries_again_when_google_drops_the_connection(monkeypatch):
    # 13 Dec 2026: "Connection reset by peer" while opening the sheet crashed India discover and recheck.
    import requests

    monkeypatch.setattr(sheets.time, "sleep", lambda s: None)
    calls = []

    class FakeClient:
        def open_by_key(self, key):
            calls.append(key)
            if len(calls) < 3:
                raise requests.exceptions.ConnectionError("Connection reset by peer")
            return "book"

    monkeypatch.setattr(sheets, "_client", lambda: FakeClient())
    assert sheets.Sheet("abc").book == "book"
    assert calls == ["abc"] * 3


def _flaky_append(monkeypatch, headers, lands, code=503):
    """A tab whose first append fails with a Google error, after (lands) or before adding the rows."""
    import gspread

    monkeypatch.setattr(sheets.time, "sleep", lambda s: None)
    ws = FakeWS("Bulk")
    tab = sheets.Tab(ws, headers)
    real, calls = ws.append_rows, []

    def append_rows(rows, **kw):
        calls.append(rows)
        if len(calls) > 1 or lands:
            real(rows, **kw)
        if len(calls) == 1:
            raise gspread.exceptions.APIError(_Resp(code))

    ws.append_rows = append_rows
    return tab, calls


def test_append_tries_again_without_ever_adding_rows_twice(monkeypatch):
    # 24 Dec 2026: "[503]: The service is currently unavailable" lost a whole India discover run.
    people = [{"Name": n, "Profile URL": f"https://www.linkedin.com/in/{n}/"} for n in ("jane", "raj")]
    for lands, sends in ((False, 2), (True, 1)):
        tab, calls = _flaky_append(monkeypatch, sheets.BULK_HEADERS, lands)
        tab.append(people)
        assert [r["Name"] for r in tab.rows()] == ["jane", "raj"]
        assert len(calls) == sends


def test_append_does_not_retry_what_it_cannot_check_or_a_real_mistake(monkeypatch):
    import gspread
    import pytest

    for headers, code in ((["Run At", "Pages"], 503), (sheets.BULK_HEADERS, 400)):
        tab, calls = _flaky_append(monkeypatch, headers, lands=False, code=code)
        with pytest.raises(gspread.exceptions.APIError):
            tab.append([{"Run At": "x", "Profile URL": "https://www.linkedin.com/in/jane/"}])
        assert len(calls) == 1
