# US LinkedIn creator search

Finds US-based LinkedIn creators with **5,000–100,000 followers** who have **posted in the last
14 days**, in any niche. Results go into the Google Sheet
[US LinkedIn Tech Creators](https://docs.google.com/spreadsheets/d/1GdZxogrK0wYMXcWGC3tbelUrEZE39foweCHNBbK-6-w/edit).
It's free: no LinkedIn login, no paid APIs, and it runs on GitHub Actions.

> **Since 2026-10-26 the hourly pipeline is v2** (`v2/`, workflow **Creator pipeline v2**). In
> side-by-side runs it found more creators per page than the original scripts below (v2: 48 from
> 600 pages; v1: 6 and 40 from 1,100). Yields swing a lot from run to run, so compare over a day.
> [v2/README.md](v2/README.md) explains what it does differently. The original v1 workflow is kept
> for manual runs only. The twice-daily `recheck.yml` still runs.

| Step (every hour) | What it does |
|---|---|
| `python -m v2.discover` | Adds up to 100 new creators to the **Bulk** tab as `Pending`, from up to 1,000 public post pages |
| `python -m v2.verify` | Checks every `Pending` row and due `Watching` row → `Qualified` / `Rejected` / `Watching`; copies qualified ones to **Qualified** |
| `python -m v2.recheck` | Re-checks the 150 least recently checked creators in **Qualified** → `Active` / `Inactive` / `Out of range` |
| `python -m v2.runlog` | Adds one row per run to the **Run Log** tab, and fails the run (so GitHub emails you) if LinkedIn blocks it or 3 runs in a row find nobody |

**How "every hour" works:** GitHub's own scheduler drops most hourly runs, so the pipeline runs as a
**chain**. Each run first queues the next one, which waits until an hour after this run started. A
crash therefore can't break the chain. A cron entry every 3 hours restarts the chain if it ever
stops. To restart it by hand, go to **Actions → Creator pipeline v2 → Run workflow** (leave
"chained" ticked). To stop it, disable that workflow in the Actions tab.

No duplicates: before adding anyone, the script reads **every tab** in the spreadsheet,
including the GPT-made tabs. It skips anyone whose LinkedIn profile link is already
anywhere in the sheet, or whose name already appears in a Name/Creator column.

## How it works without logging in

LinkedIn blocks logged-out visitors from profile pages, but it serves **public post pages**
(`linkedin.com/posts/...`) to anyone. Each post page contains:

- **Exact follower count** of the author (from LinkedIn's own page data)
- **Exact post time**: the number in every post URL is a timestamp
- **Total number of posts** the author has made
- **~10 "More Relevant Posts"** by other people. Each one links to its author's profile, and that
  link's subdomain gives their country: `www.linkedin.com/in/...` = **United States**, while
  `uk.`, `in.`, `ca.` and so on are other countries.

`bulk_add.py` crawls from post to post and follows US people it hasn't seen. It saves its position
in the **Crawl Queue** tab so the next run carries on from there.

**Covering every niche and role.** `creator_search/niches.py` defines about 35 niches and roles:
HR & People Ops, Recruiting, Venture Capital & Investors, Founders, Software Engineering, AI,
Data, Cybersecurity, Product, Design, Corporate Finance & Accounting, Investing & Personal
Finance, Banking & Fintech, Marketing, Sales, Customer Success, Leadership, Career, Consulting,
Operations & Supply Chain, Project Management, Healthcare, Science, Education, Real Estate,
Legal, Retail & E-commerce, Hospitality, Sustainability, Writing, Communication, Productivity,
Wellness, Personal Branding and DEI.

Discovery runs in **niche lanes**. Each run takes the next **6 niches in a fixed rotation**, so all
35 are covered every ~6 hours, several times a day. Each lane gets an equal share of 70% of the
run's page budget and starts from fresh posts in its niche:

- a web search for the niche's phrases (posts from the past week)
- recent posts on LinkedIn's public topic pages (`linkedin.com/top-content/recruitment-hr/` and so on)
- crawl-queue posts saved under that niche by earlier runs

A lane then follows LinkedIn's related posts for up to 3 hops. LinkedIn picks related posts by
topic, so the lane stays inside its niche. The remaining 30% goes to a general lane (the saved
crawl queue, qualified creators' posts, post links in the sheet, `seeds.txt`), which also uses
any budget a niche lane doesn't need. There are no per-niche caps or quotas to tune.

To add a niche or role, add an entry to `NICHES` with keywords, search phrases and (optionally)
LinkedIn topic pages.

**The activity check** (`verify.py`): a creator qualifies right away if we can see a post from the
last 14 days. If the newest post we can see is older, the creator stays `Watching`. Their total
post count is checked again on later runs (at most every 4 hours), and if it has gone up,
they've posted since the last check, so they're `Qualified`. After 14 days with no new post
they're `Rejected` as inactive. `recheck.py` uses the same post-count signal to keep the
Qualified tab up to date.

## Limits to know about

- **Location** is LinkedIn's own country assignment, shown by the profile link's domain
  (www = US). It's the only location signal available without logging in, and city/state
  aren't visible. Watch for rare edge cases, like someone whose LinkedIn region is still the US
  after moving abroad.
- **Post count goes up** for new posts and probably reposts too, so a repost may count as
  activity.
- If LinkedIn starts blocking GitHub's servers, the scripts stop politely and leave rows
  `Pending` for the next run. The run log in the Actions tab will say so.
- The free DuckDuckGo search that adds extra seed posts is often rate-limited. The crawler
  doesn't depend on it.

## Current setup

- Google Cloud project: `creator-search-962321` (owned by singhadi.aditya24@gmail.com)
- Service account: `creator-bot@creator-search-962321.iam.gserviceaccount.com`. It needs **Editor**
  access on the sheet, and its JSON key goes in the `GOOGLE_SERVICE_ACCOUNT_JSON` repo secret.

## Switch to India (11 Nov 2026, 10:00 IST)

From that moment, without anyone doing anything:

- **US:** no new US creators and no hourly chain. `experiment-v2.yml` keeps running every 4 hours
  in "watch" mode, which only re-checks the Watching rows (they can still qualify), and
  `recheck.yml` keeps the US Qualified statuses up to date twice a day.
- **India:** `india-v2.yml` starts its own hourly chain. Same pipeline, with these rules: LinkedIn
  shows the creator as India-based (`in.linkedin.com`), 5,000-200,000 followers, a post in the
  last 14 days. It writes to the `India Bulk`, `India Qualified` and `India Run Log` tabs of the
  same sheet (created on the first run) and re-checks India Qualified rows every hour. It uses
  India search terms and Indian company pages (`v2/phrases.py`, `seeds_india.txt`).

India has far fewer creators in range than the US, so its crawl is tuned to keep going:

- LinkedIn shows no related posts on a post under ~3 days old. Such posts are remembered and read
  again once they are 3.5 days old (both markets; `V2_RELATED_AFTER_DAYS`).
- A post that did show related posts is not read again for 3 days (both markets; `V2_READ_POST_DAYS`),
  so each run goes deeper into the queue instead of re-reading the best-ranked posts.
- India's web searches cover the past month (`SEARCH_TIMELIMIT: m`), not the past week.
- India follows people whose newest seen post is up to 90 days old (`MAX_SEEN_POST_AGE_DAYS: 90`).
  They still only qualify after posting within 14 days: until then they wait in Watching.

On 4 Nov a 120-page India test run found 20 creators in 33 pages (13 had posted in the last 14
days); before these changes it found 0-7 in 90-120 pages.

The market is set by environment variables, so the same code serves both: `MARKET_NAME`,
`MARKET_SUBDOMAIN`, `MIN_FOLLOWERS`, `MAX_FOLLOWERS`, `SEARCH_REGION`, `SEEDS_FILE`, `V2_BULK_TAB`,
`V2_QUALIFIED_TAB`, `V2_RUN_LOG_TAB`, `V2_NAME_TABS_PREFIX`. The switch time is `SWITCH_AT` /
`START_AT` in the two workflows.

## India creator check (for outreach)

Having 5,000+ followers and one recent post doesn't make someone a creator. `python -m v2.creators`
(workflow **India creator check**, hourly) scores everyone in the **India not in DB** tab and keeps
the result in **India Creator Scores**, best first. Filter that tab on **Tier** for the outreach list.

| Part of the score | Points | From |
|---|---|---|
| Lifetime posts | 30 | the author card on their post page ("3000+" counts as 3,000) |
| Posting pace | 25 | posts per week, from post counts recorded at least 3 days apart |
| Best reactions | 30 | the most reactions seen on any of their posts |
| Best comments | 15 | the most comments seen on any of their posts |

Unknown parts are left out of the score, not counted as zero. Tiers:

- **Strong:** score 60+ and an audience (50+ reactions or 10+ comments on a post)
- **Possible:** score 35+ and 15+ reactions or 5+ comments
- **Not a creator:** engagement was read and is too low. This is mostly people who post a lot
  that nobody reacts to.
- **Needs check:** not enough known yet (engagement not read, or their newest post is under 2 days old)
- **Organisation?:** the name looks like a company or association using a personal profile

A good creator is never dropped because of a problem on our side. A page that fails to load keeps
the previous result and is retried 3 hours later. A dead post link falls back to the person's other
known links. A changed profile link is still recognised. Best reactions/comments only go up.
Results are written by profile link, so sorting or filtering the tab by hand mid-run is safe.

In a 120-person live test (17 Nov), 19 were Strong, 32 Possible and 69 Not a creator. All 120 pages
loaded and engagement was read on every one.

Limits: reactions and comments usually come from one post per person (the one the finder saw), so
treat "Not a creator" near the thresholds as "probably". Public pages don't show emails.

## Setup (one time, about 10 minutes)

### 1. Create a Google service account (free)
The scripts need their own Google login to write to the sheet.

1. Go to <https://console.cloud.google.com/>, then **Select a project → New project** (any name).
2. Go to **APIs & Services → Library**, search for **Google Sheets API**, and click **Enable**.
3. Go to **IAM & Admin → Service Accounts → Create service account**. Give it any name and skip the
   optional role steps.
4. Open the new service account, then go to **Keys → Add key → Create new key → JSON**. A `.json`
   file downloads.
   - If Google says *"Service account key creation is disabled"*, that's an organisation policy on
     the anchors.in Google Workspace. Either ask the Workspace admin to allow it for this project,
     or create the project with a personal Gmail account instead.
5. Copy the `client_email` from the JSON file (it looks like `name@project.iam.gserviceaccount.com`).

### 2. Share the sheet with it
Open the spreadsheet, click **Share**, paste that `client_email`, and set it to **Editor**.

### 3. Add the key to GitHub
In this repo, go to **Settings → Secrets and variables → Actions → New repository secret**:
- Name: `GOOGLE_SERVICE_ACCOUNT_JSON`
- Value: the **entire contents** of the downloaded JSON file

Then delete the JSON file from your computer, or keep it somewhere safe. Never commit it.

### 4. Turn it on
GitHub only runs scheduled workflows from the repository's **default branch**. Right now that's
`claude/gallant-edison-hjrvij`, because it was the first branch pushed to this empty repo. If you
later create `main`, merge this code into it and make `main` the default. To test right away, go to
**Actions → Creator pipeline (bulk add + verify) → Run workflow**. Tick **Dry run** to just crawl
and print results without touching the sheet.

## Running locally

```bash
pip install -r requirements.txt
export GOOGLE_SERVICE_ACCOUNT_JSON="$(cat service_account.json)"
python bulk_add.py --target 20      # add 20 creators
python verify.py                    # verify Pending/Watching rows
python recheck.py --limit 50        # recheck 50 qualified creators
python bulk_add.py --no-sheet --target 10   # dry run: print, don't touch the sheet
python -m pytest                    # offline tests
```

All thresholds (followers range, 14 days, 100 per run, delays, and so on) are in
`creator_search/config.py`, and each can be overridden with an environment variable of the same name.

## What to expect

Measured on a test run: one bulk run opens about 375–500 post pages and finds 100 new
US creators with 5K–100K followers in about 10 minutes (median about 10K followers). On that run:

- About 10–20% had a post from the last 14 days, so they're `Qualified` straight away.
- The rest had a post visible from the last 15–30 days (anyone older isn't added). They start as `Watching`, and the
  prolific ones (many have 1,000+ posts in total) move to `Qualified` on a later run once
  their post count goes up.
- Anyone with no new post after 14 days of checks is `Rejected` with the reason given.

Niche tags come from each creator's post text, so they're a best guess. LinkedIn doesn't show
job titles to logged-out visitors.

## Scale and GitHub Actions

The repo is public, so GitHub Actions minutes are free and unlimited. Hourly runs mean:

- up to **2,400 new creators a day** go into Bulk (100 per run × 24 runs). That's about 70,000 rows a
  month, and a Google Sheet holds at most 10 million cells, so after several months move old
  Bulk rows (Rejected ones especially) into an archive sheet.
- about 12,000 logged-out LinkedIn page views a day, spread across GitHub's servers. If LinkedIn
  starts blocking, runs stop politely and pick up again next hour. The run log says so.
- the daily recheck covers up to 2,000 qualified creators per day, least recently checked first.

If the **Actions** tab shows nothing after a change to the workflow files, check **Settings →
Actions → General** and make sure Actions are allowed for this repository.

## India creator emails (for outreach)

`v2/emails.py` (workflow **India creator emails**, started by hand) finds a public contact email for the
Strong, then Possible, creators in **India Creator Scores** and writes them to **India Creator Emails**.
It searches the web for each creator and keeps an address only when it shows in the search snippet of
that creator's own LinkedIn profile (or, if it clearly looks like theirs, one of their own posts).
Runs chain until the target (default 5000, i.e. as many as it can find) is reached or everyone has
been searched; a schedule every 3 hours restarts the chain if it stopped. Confidence **High** = the
address has part of their name or a collab word; **Check** = on their own profile, but look before
sending. Status **Not found** = their profile showed with no email; **Page not found** = only
namesakes came up, even when searching by their profile link; **Error** = the search engines
answered nothing (throttled), so they are searched again in a later run.
