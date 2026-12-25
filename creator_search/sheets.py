"""Google Sheets access via a service account (gspread)."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime

import gspread
import requests
from gspread.utils import absolute_range_name, rowcol_to_a1

from . import config
from .linkedin import POST_URL_RE, normalize_slug

log = logging.getLogger(__name__)

BULK_HEADERS = [
    "Added At (IST)", "Name", "Profile URL", "Niche", "Followers", "Total Posts",
    "Newest Post Seen", "Source Post URL", "Location Signal", "Status", "Reason",
    "Verified At (IST)",
]
QUALIFIED_HEADERS = [
    "Name", "Profile URL", "Niche", "Followers", "Total Posts", "Last Activity",
    "Latest Post URL", "Status", "First Qualified (IST)", "Last Checked (IST)", "Notes",
]

PROFILE_RE = re.compile(r"linkedin\.com/in/([^/\"'?#\s,)]+)", re.I)
QUEUE_HEADERS = ["Post URL", "Priority", "Niche"]
TIME_FMT = "%Y-%m-%d %H:%M"


def now_ist() -> datetime:
    return datetime.now(config.IST)


def fmt_time(dt: datetime | None) -> str:
    return dt.astimezone(config.IST).strftime(TIME_FMT) if dt else ""


def fmt_date(dt: datetime | None) -> str:
    return dt.astimezone(config.IST).strftime("%Y-%m-%d") if dt else ""


def parse_time(text: str) -> datetime | None:
    """Parses what fmt_time / fmt_date wrote (interpreted as IST)."""
    text = (text or "").strip()
    for fmt in (TIME_FMT, "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=config.IST)
        except ValueError:
            pass
    return None


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _client() -> gspread.Client:
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw:
        return gspread.service_account_from_dict(json.loads(raw))
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "service_account.json")
    return gspread.service_account(filename=path)


RETRY_STATUS = {409, 429, 500, 502, 503, 504}  # 409: "The operation was aborted" (a clash with another write)
RETRY_WAITS = (5, 20, 60)  # seconds between attempts


def _retry(call, *args, **kwargs):
    """Runs a Google Sheets call, trying again when Google answers with a passing error
    (rate limit, "Internal error encountered" or "The operation was aborted") or drops the connection without answering.
    Only for calls that are safe to repeat:
    reads, and writes that set fixed cells. Appends could add rows twice: see Tab.append."""
    for wait in (*RETRY_WAITS, None):
        try:
            return call(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            code = getattr(e, "code", None) or getattr(getattr(e, "response", None), "status_code", None)
            if wait is None or code not in RETRY_STATUS:
                raise
            log.warning("Google Sheets answered %s; trying again in %ds", code, wait)
            time.sleep(wait)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if wait is None:
                raise
            log.warning("Google Sheets connection failed (%s); trying again in %ds", type(e).__name__, wait)
            time.sleep(wait)


class Tab:
    """A worksheet addressed by header names. Writes are RAW so values never get reformatted."""

    def __init__(self, ws: gspread.Worksheet, headers: list[str]):
        self.ws = ws
        current = ws.row_values(1)
        if not any(current):
            ws.update(values=[headers], range_name="A1", value_input_option="RAW")
            ws.freeze(rows=1)
            current = list(headers)
        missing = [h for h in headers if h not in current]
        if missing:
            current = current + missing
            col_count = getattr(ws, "col_count", len(current))
            if col_count < len(current):
                ws.add_cols(len(current) - col_count)
            ws.update(values=[current], range_name="A1", value_input_option="RAW")
        self.headers = current
        self._pending: list[dict] = []

    def rows(self) -> list[dict]:
        values = _retry(self.ws.get_all_values)
        out = []
        for i, row in enumerate(values[1:], start=2):
            if not any(row):
                continue
            rec = {h: (row[j] if j < len(row) else "") for j, h in enumerate(self.headers)}
            rec["_row"] = i
            out.append(rec)
        return out

    def append(self, records: list[dict]):
        if not records:
            return
        rows = [[r.get(h, "") for h in self.headers] for r in records]
        # 24 Dec 2026: one "503 service is currently unavailable" here lost an hour's 68 creators.
        # An append that failed may still have reached the sheet, so look for its profiles before
        # sending it again. Tabs without profile links can't be checked: one attempt only.
        links = {str(r.get("Profile URL") or "") for r in records}
        checkable = "Profile URL" in self.headers and "" not in links
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            if attempts > 1 and links <= {r["Profile URL"] for r in self.rows()}:
                log.warning("the rows did reach the sheet; not adding them again")
                return
            self.ws.append_rows(rows, value_input_option="RAW", insert_data_option="INSERT_ROWS",
                                table_range="A1")

        _retry(send) if checkable else send()

    def set(self, row: int, values: dict):
        for key, val in values.items():
            col = self.headers.index(key) + 1
            self._pending.append({"range": rowcol_to_a1(row, col), "values": [[val]]})

    def flush(self):
        # Chunked so a long run never sends one giant request.
        while self._pending:
            chunk = self._pending[:500]
            # gspread rewrites each "range" in place to "'Tab'!A1", so a retry must send fresh
            # copies: re-sending the same dicts gave "'Tab'!'Tab'!A1" and a 400 (23 Nov 2026).
            _retry(lambda: self.ws.batch_update([dict(d) for d in chunk], value_input_option="RAW"))
            self._pending = self._pending[500:]  # dropped only once Google has them


class Sheet:
    def __init__(self, sheet_id: str = config.SHEET_ID):
        # Opening the sheet is a read, so a dropped connection here is retried too
        # (13 Dec 2026: a reset during the TLS handshake failed both India discover and recheck).
        self.book = _retry(_client().open_by_key, sheet_id)

    def tab(self, title: str, headers: list[str]) -> Tab:
        try:
            ws = self.book.worksheet(title)
        except gspread.WorksheetNotFound:
            log.info("creating tab %r", title)
            ws = self.book.add_worksheet(title=title, rows=1000, cols=len(headers))
        return Tab(ws, headers)

    def bulk(self) -> Tab:
        return self.tab(config.BULK_TAB, BULK_HEADERS)

    def qualified(self) -> Tab:
        return self.tab(config.QUALIFIED_TAB, QUALIFIED_HEADERS)

    def queue(self) -> Tab:
        return self.tab(config.QUEUE_TAB, QUEUE_HEADERS)

    def replace_queue(self, entries: list[tuple]):
        tab = self.queue()
        tab.ws.batch_clear(["A2:C"])
        tab.ws.resize(rows=max(len(entries) + 1, 2))
        if entries:
            tab.ws.update(values=[list(e) for e in entries], range_name="A2", value_input_option="RAW")

    def known_creators(self, name_prefix: str = "") -> tuple[set[str], set[str], list[str]]:
        """Every LinkedIn profile slug, creator name and post URL already anywhere in the spreadsheet.

        Reads formulas too, so =HYPERLINK("https://linkedin.com/in/x", "Name") cells count.
        Names come from columns headed like "Name"/"Creator" in any tab (incl. the GPT tabs).
        Post URLs (from every tab except the crawl queue) are used as crawl seeds.
        name_prefix: only take names from tabs whose title starts with it ("" = every tab).
        """
        titles = [ws.title for ws in self.book.worksheets()]
        resp = _retry(self.book.values_batch_get, [absolute_range_name(t) for t in titles],
                      params={"valueRenderOption": "FORMULA"})
        slugs, names, posts = set(), set(), []
        for title, vr in zip(titles, resp.get("valueRanges", [])):
            rows = vr.get("values", [])
            name_col, header_row = None, None
            for i, row in enumerate(rows[:15]):
                for j, cell in enumerate(row):
                    if re.fullmatch(r"\s*(creator\s*)?(full\s*)?name\s*|\s*creator\s*", str(cell), re.I):
                        name_col, header_row = j, i
                        break
                if name_col is not None:
                    break
            for i, row in enumerate(rows):
                for cell in row:
                    for m in PROFILE_RE.finditer(str(cell)):
                        slugs.add(normalize_slug(m.group(1)))
                    if title != config.QUEUE_TAB:
                        posts += POST_URL_RE.findall(str(cell))
                if (name_col is not None and i > header_row and name_col < len(row)
                        and title.startswith(name_prefix)):
                    cell = str(row[name_col])
                    hyper = re.search(r'HYPERLINK\([^,]+,\s*"([^"]+)"', cell, re.I)
                    n = normalize_name(hyper.group(1) if hyper else cell)
                    if n:
                        names.add(n)
        log.info("already in sheet: %d profile links, %d names, %d post links", len(slugs), len(names), len(posts))
        return slugs, names, list(dict.fromkeys(posts))
