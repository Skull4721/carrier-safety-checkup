# Carrier Safety Checkup

[![CI](https://github.com/Skull4721/carrier-safety-checkup/actions/workflows/ci.yml/badge.svg)](https://github.com/Skull4721/carrier-safety-checkup/actions/workflows/ci.yml)

Type a USDOT number and get a plain-English safety report card for a trucking company,
built from public FMCSA (Federal Motor Carrier Safety Administration) data.

> **Informational only.** This tool summarizes public FMCSA data, which can be incomplete
> or out of date. It is not an official safety rating. Always verify a carrier on
> FMCSA's official [SAFER site](https://safer.fmcsa.dot.gov) before making decisions.

![Report card for a carrier with serious problems](docs/report-grade-f.png)

## The problem

Shippers, freight brokers and truck drivers all need to size up a trucking company
quickly. A broker wants to know if a carrier is legal to haul a load and is not a fraud.
A shipper wants to know if a carrier keeps its trucks in safe shape. A driver looking at a
job wants to know if the company gets its drivers placed out of service.

FMCSA publishes the raw facts, but they are spread across several pages and written in
regulator codes: `allowedToOperate: N`, `commonAuthorityStatus: I`, `vehicleOosRate`.
Turning that into a decision takes experience. This tool does that step and shows its
work: every point taken off the grade has a sentence explaining why.

I have driven trucks for a living, so this is a problem I have seen from the driver's
seat.

## Features

- **Report card**: operating status, authority, entity type, power units and drivers,
  liability insurance on file, safety rating, crashes in the last 24 months, and
  vehicle/driver/hazmat out-of-service (OOS) rates compared with the national averages.
- **Red flags** called out on their own:
  - not allowed to operate, or an out-of-service order
  - inactive or revoked operating authority, inactive USDOT number
  - very new registration (under 180 days), a common sign of double-brokering fraud
  - OOS rates more than 1.5x the national average
  - fatal crashes in the last 24 months
  - fleet size that does not match inspection history (for example 60 trucks and zero
    roadside inspections)
  - required liability insurance missing or below the minimum
- **Explained grade**: start at 100, each finding adds or removes points, A-F letter.
  Any red flag limits the grade to C or lower, and a carrier that is not allowed to
  operate always gets an F.
- **"Data as of" timestamp** and the data source on every report.
- **Resilience**: SQLite response cache with a TTL, retries with exponential backoff and
  jitter, `Retry-After` handling for HTTP 429, a client-side request throttle, a circuit
  breaker per upstream host, and graceful degradation that shows the last saved report
  with its age when FMCSA is down.
- **Input validation** that accepts the ways people actually type DOT numbers
  (`USDOT 1234567`, `DOT# 1,234,567`) and explains mistakes, such as pasting an MC number.
- **Two front ends** on one core package: a Streamlit web app and a CLI with text or
  JSON output.
- **Demo mode** with six fictional carriers, one per scenario, clearly labeled in the UI
  and CLI output. Demo mode runs through the same HTTP, cache and circuit-breaker code as
  live mode, and has a switch that simulates an FMCSA outage.

## Screenshots

| Clean carrier (A) | FMCSA outage: saved copy shown with its age |
| --- | --- |
| ![Grade A report](docs/report-grade-a.png) | ![Outage fallback](docs/outage-saved-copy.png) |

All screenshots use the fictional demo carriers.

## Quick start (demo mode, about 2 minutes)

You need Python 3.11 or newer.

**Mac / Linux**

```bash
git clone https://github.com/Skull4721/carrier-safety-checkup.git
cd carrier-safety-checkup
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run streamlit_app.py
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/Skull4721/carrier-safety-checkup.git
cd carrier-safety-checkup
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run streamlit_app.py
```

The app opens at http://localhost:8501. With no API key set it starts in demo mode.
Click a demo carrier in the sidebar, then turn on **Simulate FMCSA outage** and look the
same carrier up again to see the fallback.

### CLI

```bash
python -m carrier_checkup --list-demo          # show the demo USDOT numbers
python -m carrier_checkup 99000004 --demo      # text report card
python -m carrier_checkup "USDOT 99000006" --demo --json
python -m carrier_checkup 1234567 --live       # real data, needs FMCSA_WEBKEY
```

Exit codes: `0` success, `2` invalid input, `3` carrier not found, `4` FMCSA unavailable
with no saved copy, `5` configuration problem (for example a missing or rejected key).

| Demo USDOT | Scenario | Expected grade |
| --- | --- | --- |
| 99000001 | Established fleet, clean record | A |
| 99000002 | Average carrier with a few cautions | B |
| 99000003 | Registered 74 days ago, almost no history | C (red flag caps the grade) |
| 99000004 | High OOS rates, fatal crash, Conditional rating | F |
| 99000005 | Not allowed to operate, authority revoked, no insurance | F |
| 99000006 | 60 trucks reported, zero inspections | C (red flag caps the grade) |

Demo USDOT numbers are eight digits starting with 99, well above the range FMCSA has
issued, so they cannot point at a real company. Names end in "(DEMO)".

## Live mode

1. Get a free webKey from the [FMCSA QCMobile developer site](https://mobile.fmcsa.dot.gov/QCDevsite/)
   and create a key.
2. Optional: get a free Socrata app token from data.transportation.gov for higher rate
   limits on the census lookup.
3. Copy `.env.example` to `.env` or set the variables in your shell:

   ```bash
   export FMCSA_WEBKEY=your-key          # PowerShell: $env:FMCSA_WEBKEY="your-key"
   export CARRIER_CHECKUP_MODE=live
   ```

The cache lives at `~/.cache/carrier-checkup/cache.sqlite3` unless you set
`CARRIER_CHECKUP_CACHE`.

### Deploy to Streamlit Community Cloud

1. Push this repo to GitHub.
2. On [share.streamlit.io](https://share.streamlit.io), choose **Create app**, pick the
   repo and branch, and set the main file to `streamlit_app.py`. Streamlit installs
   `requirements.txt` automatically.
3. Under **Advanced settings > Secrets**, paste:

   ```toml
   FMCSA_WEBKEY = "your-key"
   SOCRATA_APP_TOKEN = "optional-token"
   ```

   Leave the secrets empty to publish the demo-only version.
4. Deploy. The app reads `st.secrets` at start-up and copies these keys into the
   environment. The cache uses the container's disk, which Streamlit Cloud resets when
   the app restarts, so the cache there is a short-term speed-up, not long-term storage.

## Architecture

```mermaid
flowchart LR
    subgraph UI["Front ends"]
        ST[streamlit_app.py]
        CLI[cli.py]
    end
    subgraph Core["carrier_checkup (pure logic)"]
        DOT[dot.py<br/>validate input]
        PARSE[parsing.py<br/>raw JSON to CarrierProfile]
        GRADE[grading.py<br/>rules, points, grade]
        RENDER[render.py<br/>text / JSON]
    end
    SVC[service.py<br/>CheckupService]
    subgraph Providers["CarrierDataProvider"]
        LIVE[LiveFmcsaProvider]
        FIX[FixtureProvider]
    end
    subgraph Resilience
        CACHE[(SQLite cache<br/>TTL + stale window)]
        CB[Circuit breakers]
        RETRY[Retry + backoff<br/>429 Retry-After]
    end
    QC[FMCSA QCMobile API]
    SOC[data.transportation.gov<br/>Company Census File]
    FT[FixtureTransport<br/>demo HTTP + outage switch]

    ST --> SVC
    CLI --> SVC
    CLI --> RENDER
    SVC --> DOT
    SVC --> LIVE
    SVC --> FIX
    SVC --> PARSE --> GRADE
    LIVE --> CACHE
    LIVE --> CB --> RETRY
    RETRY --> QC
    RETRY --> SOC
    RETRY -. demo mode .-> FT
```

- `carrier_checkup/` holds all logic. `dot.py`, `parsing.py`, `grading.py` and
  `render.py` are pure functions with no network, disk or clock access, so they are easy
  to test.
- `providers/` holds the `CarrierDataProvider` protocol and its two implementations.
  Every provider returns the same raw "bundle" (QCMobile carrier JSON, QCMobile authority
  JSON, Census File row), so parsing and grading do not care where data came from.
- `service.py` wires validation, a provider, parsing and grading together.
- `streamlit_app.py` and `cli.py` only handle input and display.

### Request flow in live mode

1. A cache entry younger than the TTL (12 hours by default) is returned with no network
   call.
2. Otherwise the provider calls QCMobile `/carriers/{dot}` (required), then
   `/carriers/{dot}/authority` and the Census File row (both optional). Each call goes
   through the circuit breaker for its host, a throttle (at most one request every
   0.25 s), and up to 4 attempts with exponential backoff and full jitter. HTTP 429
   honors `Retry-After`. Timeouts, network errors, 5xx and non-JSON "maintenance" pages
   are retried. 401/403 (bad key) and 404 are not retried and do not trip the breaker.
3. If the required call fails, or its breaker is open, the provider returns the last
   saved copy (up to 7 days old) marked stale, with the reason and age shown to the user.
4. If an optional source fails, the report is still produced with a note, for example
   "Census data was unavailable, so company age was not checked."
5. Only when there is no usable saved copy does the user get an "unavailable" error.

The webKey is sent as a query parameter because that is how QCMobile works. It is never
written to error messages or logs; a test checks this.

## Grading rules

| Check | Finding | Points |
| --- | --- | --- |
| Operating status | Not allowed to operate | -100, always F |
| | Status not reported | -5 |
| | USDOT number inactive | -30 |
| Authority | No active authority, at least one inactive (revoked) | -40 |
| | No for-hire authority at all (private carrier) | 0, info |
| Registration age | Under 180 days | -15, red flag |
| | 180-364 days | -5 |
| Insurance | Required liability insurance not on file | -25 |
| | On file but below the required amount | -15 |
| Safety rating | Unsatisfactory / Conditional | -30 / -10 |
| | Not rated | 0 (most carriers are never rated) |
| OOS rates | Over 1.5x national average (vehicle, driver / hazmat) | -15 / -10 |
| | Above national average | -5 |
| | Fewer than 5 inspections | 0, "not enough data" |
| Crashes (24 months) | Any fatal crash | -15 |
| | Over 0.25 crashes per power unit / over 0.10 | -10 / -5 |
| Fleet vs inspections | 10+ power units and zero inspections | -10, red flag |
| | 25+ units and under 0.1 inspections per unit | -5 |
| | Over 25 inspections per unit (fleet understated) | -5 |
| Registration | MCS-150 out of date (over 24 months) | -5 |

Grades: A 90+, B 80+, C 70+, D 60+, F below 60. All thresholds live in one
`GradingRules` dataclass.

### National averages

The QCMobile carrier record carries FMCSA's current national OOS averages
(`vehicleOosRateNationalAverage` and related fields), and the report uses those when
present. If a record does not include them, the tool falls back to the figures FMCSA
showed on its SMS carrier profile pages as of 02/22/2026: **vehicle 23.2%, driver 6.4%,
hazmat 4.4%** (source: FMCSA SMS "Out of Service Rates" table, US national average,
[ai.fmcsa.dot.gov/SMS](https://ai.fmcsa.dot.gov/SMS/)). Each report says which source it
used.

## Testing

```bash
pip install -r requirements-dev.txt
ruff check . && ruff format --check .
pytest --cov
```

At the time of writing the suite has 223 tests and covers 98.6% of the
`carrier_checkup` package (line and branch). The Streamlit app is exercised by four
`AppTest` smoke tests but is not counted in the coverage number. Warnings are treated as
errors, which caught several unclosed SQLite connections during development.

What the tests cover:

- **Grading**: every rule, its boundaries (179 vs 180 days, exactly 1.5x the average,
  exactly 0.25 crashes per unit), the red-flag grade cap, score clamping.
- **Parsing**: strings-as-numbers, `Y`/`N` flags, five date formats, missing fields,
  `content: null`, conflicting authority data, both spellings of the operate flag.
- **Live provider** with `httpx.MockTransport` and a fake clock (no real network or
  sleeping): fresh and expired cache, backoff timing, `Retry-After`, throttle, retry
  limits, stale fallback with age, stale window expiry, breaker open / half-open /
  recovery, 404 vs 401/403 vs other 4xx, optional sources failing, key never leaking.
- **Input validation**: 27 accepted and rejected input shapes.
- **CLI**: text and JSON output, all exit codes, `python -m carrier_checkup` end to end.
- **Demo**: each fixture produces its expected grade and red flags.

CI runs lint, tests (failing under 85% coverage) and a CLI smoke test on every push and
pull request with GitHub Actions. No secrets are needed.

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.11+ |
| HTTP | httpx (retries, timeouts, circuit breaker) |
| Web UI | Streamlit |
| Data | Public FMCSA carrier data, SQLite cache with offline fallback |
| Quality | pytest + coverage, Ruff |
| CI | GitHub Actions |

## Project layout

```text
carrier_checkup/           DOT number handling, data providers, caching, grading and CLI
carrier_checkup/fixtures/  Saved FMCSA responses for demo and offline mode
streamlit_app.py           Streamlit web app
docs/                      Screenshots
tests/                     pytest suite, including network-failure and resilience tests
```

## What CI checks

Every push and pull request runs [GitHub Actions](.github/workflows/ci.yml):

- **Test**: Lint; Test; CLI smoke test (demo data)

## Design decisions and trade-offs

- **Rules, not a model.** A points table is less clever than a statistical model but
  every grade can be explained in a sentence, and a user can disagree with a specific
  rule. For a tool people use to make money decisions, explainability matters more.
- **Red flags cap the grade.** A three-truck carrier registered two months ago loses only
  15 points, which would still be a B. A B next to a fraud warning sends the wrong
  message, so any red flag limits the grade to C.
- **Not rated is neutral.** Most carriers have never had a compliance review. Penalizing
  "not rated" would punish small honest carriers.
- **The cache stores raw FMCSA data, not finished reports.** Changing a grading rule
  takes effect immediately, even for cached carriers.
- **The cache never deletes on read.** The provider decides what is "fresh" and what is
  still acceptable as a fallback. That split is what makes the outage fallback possible.
- **Circuit breaker per host.** If the Census service is down, QCMobile lookups keep
  working and the report just skips the company-age check.
- **SQLite over Redis.** One file, no server, works on a laptop and on Streamlit Cloud.
  It would need replacing for several app instances sharing a cache.
- **Demo mode runs the real HTTP code.** A fake transport answers FMCSA-shaped URLs from
  fixtures, so the demo shows the actual retry, cache and breaker behavior instead of a
  separate code path.
- **Relative dates in fixtures.** Fixture dates are written as "N days ago" tokens so the
  "very new carrier" scenario stays new whenever the demo runs.

## Limitations

- **Not verified against the live API from my build environment.** Outbound calls to
  FMCSA and data.transportation.gov were blocked where this was built, so the live
  provider is tested only with recorded-format fake responses. Field names come from
  FMCSA's QCMobile documentation and data.transportation.gov's Company Census File
  schema; QCMobile's documentation does not list every field, so a few names
  (for example the insurance and crash fields) follow commonly published response
  examples. The parser treats every field as optional, so a renamed field shows up as
  "not reported" rather than a crash.
- **24-month windows come from FMCSA's own summary.** The tool does not recompute crash
  or inspection counts from the raw inspection and crash files.
- **OOS comparisons ignore carrier type.** A dump-truck fleet and a dry-van fleet are
  compared with the same national average.
- **Registration date is the USDOT add date** from the Census File, not the date
  operating authority was granted. They are often close but not always.
- **Crash data does not show fault.** A fatal crash where the carrier was not at fault
  still counts. The report says so.
- **Single-process cache.** The breaker and throttle are per process.

## Ideas for later

- Add the Licensing & Insurance dataset for authority grant dates, insurance carrier
  names and pending revocations.
- Show SMS BASIC percentiles from the QCMobile `/basics` endpoint.
- Name search (QCMobile `/carriers/name/{name}`) and MC/docket lookup.
- Compare against peers of similar fleet size instead of one national average.
- "Watch list": re-check saved carriers daily and alert when authority or insurance
  changes.
- A small FastAPI endpoint so other tools (a TMS, a load board) can call the checker.

## Data sources

- FMCSA QCMobile API: <https://mobile.fmcsa.dot.gov/QCDevsite/docs/qcApi>
- Company Census File (dataset `az4n-8mr2`): <https://data.transportation.gov>
- FMCSA SMS national OOS averages: <https://ai.fmcsa.dot.gov/SMS/>
- Official carrier lookup for verification: <https://safer.fmcsa.dot.gov>

This project is not affiliated with or endorsed by FMCSA or the U.S. Department of
Transportation.

## License

MIT
