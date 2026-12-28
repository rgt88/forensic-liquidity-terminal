# Forensic and Liquidity Terminal

The site itself is in Indonesian, with a plain-language summary on every company page and a reading guide.

Accounting-quality and liquidity screen for **every company on the Indonesia Stock Exchange** (945 at the last update). It lives entirely in this repository: GitHub Actions fetches free data and runs the tests, GitHub Pages shows the result. No server, no database, no paid API.

Site: https://rgt88.github.io/forensic-liquidity-terminal/

This project is not connected to any bank, broker or exchange. Ratings come from fixed rules, not from an analyst. Nothing here is investment advice.

## Set it up once

1. **Settings > Pages > Build and deployment > Source**: choose **GitHub Actions**. (The free plan needs a public repository.)
2. **Actions > Refresh research > Run workflow**.

If a run failed at `deploy` before step 1, run it again.

If the save step is refused, open **Settings > Actions > General > Workflow permissions** and choose **Read and write permissions**. If `main` is protected, let `github-actions[bot]` bypass the rule.

| Job | Permission | Why |
|---|---|---|
| all | `contents: read` | default |
| `build` | `contents: write` | saves statements to `main` and prices to the `prices` branch |
| `deploy` | `pages: write`, `id-token: write` | publishes to Pages |
| `continue` | `actions: write` | starts the next run while companies still lack statements |

Pull requests run the tests, override validation and a dry run. They cannot fetch, save or deploy.

## How data arrives

- **Prices**: all companies, every weekday at 17:43 WIB, in batches. GitHub can start a scheduled run late or drop it, so there are backups at 19:17, 21:38 and 05:52. Saved in the branch `prices`, which always holds one commit.
- **Financial statements**: up to 40 minutes per run, about 900 companies. Missing ones first, then the oldest. Yahoo has no full statements for roughly 290 small companies, but it has a twelve-month summary for most of those (see *Tiers* below). Saved in `data/statements`, so a restated year shows up as a Git diff.
- **An edit pushed to `main`** republishes in minutes from saved data, without calling Yahoo.

The first version was filled from two sibling projects: prices from `rgt88/idx-lite`, annual figures for 126 large companies from `rgt88/nilai-wajar`. Both came from Yahoo. The full statements replace those imports first.

## Layout

```
.github/workflows/refresh_research.yml   daily run, manual run, pull-request checks
config/
  universe.json        companies, sector, and model: bank, financial or corporate
  markets.json         exchange adapters: suffix, tick table, tickets, free-float minimum
  thresholds.json      every limit and weight, used by Python and the browser
  valuation.json       discount rates, growth, peer-multiple settings
data/
  overrides/           numbers typed by people, reviewed in Git
  statements/          last good statements per company
  listed_shares.json   official share counts, used when Yahoo's are wrong
  concentration.json   exchange list of highly concentrated ownership
src/research/          schema, connectors, forensics, microstructure, scoring, exporter
tools/                 rebuilds the company list and the two data files above
docs/                  the site, plain HTML, CSS and JavaScript
tests/                 unit tests, two adversarial fixtures, workflow dry run
```

`docs/data` is built by each run and deployed directly. It is not committed.

## Run it locally

```bash
pip install -r requirements.txt
export PYTHONPATH=src
python -m pytest
mkdir -p data/prices && git fetch origin prices && git archive FETCH_HEAD | tar -x -C data/prices
python -m research refresh --offline     # from saved data
python -m research refresh --budget 10   # live, ten minutes of statements
python -m research demo                  # synthetic companies instead
python -m http.server -d docs            # then open http://localhost:8000
```

## Rules

**Tiers.** Every company gets the fullest treatment its data allows.

| Tier | Data | Result |
|---|---|---|
| full | Statements for the latest twelve months | All tests. Every rating is possible |
| basic | Only Yahoo's twelve-month summary, or too few inputs for the full test set | Three short tests (profit, cash, debt). Can be Neutral or Underweight, never Overweight |
| none | No accounts, or accounts older than 230 days | Price and liquidity only, no rating |

**Cross-check and trust.** Net income and equity (plus revenue, debt and operating cash flow for non-financial companies) built from the statements are compared with Yahoo's own twelve-month summary. A gap above 25% lowers trust to low and blocks Overweight. The two sets come from the same provider, so agreement shows the arithmetic is right. It does not prove the filing is. Trust is high (complete, current, matching), medium (something is missing or could not be compared) or low.

**Kill-switches.** Each is tripped, clear or *not assessed*. Not assessed never counts as clear.

| Switch | Trips when |
|---|---|
| `KS_CASH_DIVERGENCE` | CFO / net income is under 0.7x now and in at least one more of the last three periods, counting only periods with positive net income |
| `KS_GOVERNANCE_OVERRIDE` | An override file records a qualified opinion, free float under 7.5%, pledging over 50%, related parties owing over 50% of receivables, suspension or special monitoring, or a forced flag |
| `KS_LIQUIDITY_TRAP` | Ticket is over 25% of ADTV_20D. Also trips on a price-and-volume spike when the ticket is over 25% of the traded value that came *before* it |

Two or more tripped switches block Overweight, whatever the scores say.

The second liquidity rule goes beyond the original brief. A pump inflates the average that the 25% rule relies on, so the plain rule passes exactly the stock it should stop. See `SYN-PUMP` in the tests.

A tripped switch is a reason to read the filing. It is not evidence of wrongdoing: land banking, project timing or a working-capital build can trip the cash switch honestly.

**Forensic score, 0 to 100.** Missing inputs lower it. Below 50% found, the company drops to the basic tier.

| Corporate | | Bank | | Other financial | |
|---|---|---|---|---|---|
| Cash conversion | 30 | Gross NPL | 30 | Equity / assets | 40 |
| Accruals | 25 | Capital | 25 | Steady profit | 35 |
| Working capital | 15 | Provisioning | 25 | Debt / equity | 25 |
| Free cash flow | 15 | Loans / deposits | 20 | | |
| Refinancing | 15 | | | | |

Cash-flow tests are not used for banks, insurers, lenders and brokers, whose loans and deposits run through operating cash.

**Execution score, 0 to 100.** Ticket size 40, stability of trading 20, ATR extension 15, continuity 15, trend 10. A spike pattern caps it at 40.

**Period.** Everything uses the latest twelve months (TTM), built from the four newest quarters or from FY + 9M - prior 9M. The balance sheet is the newest quarter. The last full year is a fallback, used only for figures Yahoo has no complete quarters for, and the site then names the older period. A company whose newest accounts are more than 230 days old gets no rating.

**Accruals.** `(net income - CFO - core investing cash flow) / average total assets`. When the excess comes only from investment, the result is "watch", not "fail".

**Rating.** Composite is 60% forensic and 40% execution. Overweight needs 70 or more, a base case at least 15% above the price, and fewer than two tripped switches.

**Valuation.** A rough range, not a forecast.

- Corporates: EV/EBITDA less net debt and minorities. Bear, base and bull are the 25th percentile, median and 75th percentile of the sector's companies that trade at least $50,000 a day. A sector with fewer than eight usable companies borrows the whole market's.
- Banks and other financials: justified P/B with a 13.2% cost of equity and 6.5% long-term growth.
- When neither works, the range uses the P/B quartiles of liquid companies in the sector. It is marked as rough and never affects the rating.
- No range is shown when the formula has no meaning, for example when debt exceeds the value of the business.

## Add a filing or a governance flag

1. Copy `data/overrides/_template.json` to `data/overrides/<TICKER>.json`, or extend the existing file.
2. Replace every placeholder and delete the parts you do not need. `source`, `reviewed_by` and `reviewed_on` are required.
3. Open a pull request, or edit on GitHub directly. An invalid file fails the check.

Details that matter:

- `unit` multiplies the values. Use `1000000` when the report is in Rp million.
- `currency` must match the reporting currency. About 100 IDX companies report in USD.
- For a 9M report use `"basis": "ytd", "months": 9`. The twelve-month figure needs this year's 9M, last year's 9M and last year's full year.
- `npl_gross`, `car` and `ldr` are fractions: 2.7% is `0.027`.

**Banks need `npl_gross` plus `car` or `ldr` for the full test set**, because Yahoo has none of them. Without those a bank gets the basic tier. Fifteen banks have an override file. Most of the figures come from press coverage of the September 2026 results and still need checking against the filings. SUPA's NPL is from June, and BTPS has CAR only.

Governance is "not assessed" for every company until someone writes a review.

## New listings and delistings

The company list is a snapshot, so it does not grow by itself. To update it, run the commands at the top of `tools/import_idx_lite.py` without `--seed` and commit the result. For another exchange, copy a block in `config/markets.json`.

To use your own prices, save `data/prices_csv/<TICKER>.csv` with date, open, high, low, close and volume.

## Limits to know about

- **Yahoo is unofficial and can block GitHub's servers.** The site then keeps the last saved data and says how old it is.
- **Everything here is public, including the fetched data.** Yahoo's terms limit redistribution.
- Yahoo's IDX statements have gaps and mistakes. Check any flagged company against its filing.
- Exit cost is an estimate: half a tick plus daily volatility times the square root of the ticket's share of ADTV. It ignores auto-rejection limits, crossing deals and the order book.
- ADTV is close times volume, so it can include negotiated trades.
- IDX rules in `config/markets.json` are as of December 2026: Rp1 minimum price, 15% free-float minimum with transition deadlines from March 2027 to March 2029.

The site font is Archivo, under the SIL Open Font License in `docs/assets/fonts`.
