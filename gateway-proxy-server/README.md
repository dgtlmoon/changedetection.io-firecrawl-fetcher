# The gateway

A small server (Flask, MySQL) between many installs of changedetection.io and a page-fetching API. It holds the real
API key, gives each install its own signed key, and keeps a ledger of the checks each one was given and spent.

## Setting up the Firecrawl fetch method of an install to use it

An install of changedetection.io talks to the gateway with the same plugin as it would to Firecrawl itself,
[changedetection.io-firecrawl-fetcher](../README.md). Two settings point it here, both environment variables of that
install:

```yaml
environment:
  - EXTRA_PACKAGES=changedetection.io-firecrawl-fetcher
  # Where the gateway is, as that install reaches it. Without it the plugin talks to api.firecrawl.dev
  - FIRECRAWL_API_URL=http://firecrawl-gateway
  # The key the gateway made for this install, in place of a Firecrawl key
  - BILLING_KEY=blue-otter.3f9c...
```

| Setting | In an install behind the gateway |
|---|---|
| `FIRECRAWL_API_URL` | The gateway's address. With the compose file here that is `http://firecrawl-gateway` on the network they share. |
| `BILLING_KEY` | Made with `docker compose exec firecrawl-gateway python -m firecrawl_gateway.keys <name>`. One per install. |
| `FIRECRAWL_API_KEY` | Leave it out. The real key lives only in the gateway, and when both are set the plugin sends this one. |

Nothing else differs: watches choose "Firecrawl" as their fetch method the same way, and the plugin's page shows the
checks that this install was given by the gateway in place of the credits of a Firecrawl account. The plugin's other
settings (`FIRECRAWL_COUNTRY`, `FIRECRAWL_WAIT_MS` and so on) work as before and are in the [main README](../README.md#settings).

How to start the gateway, give an install its checks and how checks are counted is in the
[main README](../README.md#the-gateway-one-firecrawl-account-for-many-installs). The rest of this page is its dashboard,
which fetching APIs it can use, and what the ledger is built to survive.

## The dashboard

At the gateway's own address in a browser (`http://localhost:8080/` with the compose file here), any user name and
`GATEWAY_ADMIN_SECRET` as the password.

![The gateway's dashboard: credits this month, credits per day, and each client's checks](https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/gateway.webp)

- **This month**: the credits that all installs used together.
- **Credits per day**, for the last 30 days.
- **Clients**: each install with the checks it has this month, what it used and what is left, and a form to give one
  more checks by hand. A client's name opens its own page, with every grant it still can spend and the ones that
  were taken back.
- **Fetches that failed**, and how many of them the fetching API may have charged for anyway.
- **Same page fetched again within 5 minutes**: the addresses that were fetched and paid for twice in that time, how
  many credits that was and its share of all credits in the last 30 days. Nothing is cached, this is the number to
  decide whether a cache would be worth it. Only the repeats are written down (`firecrawl_gateway_repeat_fetch_log`,
  kept 90 days); the last 5 minutes of addresses are held in memory, so a restart forgets them.

## The log

`docker logs` of the gateway has two lines for each scrape: who asked, from which address and for which page, then
what was answered, how long it took and what it cost.

```
[2026-12-20 17:41:02 +0000] [INFO] scrape asked by blue-otter from 203.0.113.7: https://example.com/prices
[2026-12-20 17:41:09 +0000] [INFO] POST /v2/scrape -> HTTP 200 for blue-otter from 203.0.113.7, site answered 200, 1 credits, 6841 ms
[2026-12-20 17:41:30 +0000] [INFO] POST /v2/scrape -> HTTP 400 for blue-otter from 203.0.113.7, 2 ms: The request waits 32000 ms in total, the most here is 15000 ms
```

Every other request is one line, the health check is left out. A key is never written, and a user and password in a
page's address are taken out. The address is the first of `X-Forwarded-For` when a proxy is in front. With
`GATEWAY_LOG_LEVEL=WARNING` only what went wrong is written.

## Fetching APIs

Towards the installs the gateway always speaks Firecrawl's API (`POST /v2/scrape`, `GET /v2/team/credit-usage`), and
that stays so whatever is behind it.

### Supported now

| API | Page HTML | Screenshot | Visual Selector |
|---|---|---|---|
| [Firecrawl](https://firecrawl.link/leigh) | yes | yes, full page | yes |

**Visual Selector** means: the API can run a script of ours in the page and give back what it returned.
changedetection.io's Visual Selector, and its restock and price detection, need that: a script in the page reports
where every element is. An API without it can still serve plain text watches, and nothing more. Firecrawl does all
three in one call for one credit, which is why it is the first one.

### Planned: more than one, tried in order

The gateway will get a list of providers that are tried in the order you set: the first one that is configured gets
the request, the next one gets it when that fails or the site still refuses. Each provider is one Python class built
on a shared abstract base class (`ApiFetcher`), which says what it can do (screenshot, scripts, country), so a watch
that needs the Visual Selector is never sent to a provider that cannot do it. Each spent check will record which API served it.

### Could be added

Read from each company's public documentation in December 2026, not tried with a real key. Prices and features of
these services change, check before building.

| API | Page HTML | Screenshot | Visual Selector | Note |
|---|---|---|---|---|
| [Bright Data Web Unlocker](https://docs.brightdata.com/products/web-unlocker/introduction) | yes | yes (`data_format: screenshot`) | no, its API has no field for it | Plain text watches only. Their Scraping Browser is a remote Chrome and could, as a much larger integration |
| [ScrapingBee](https://www.scrapingbee.com/documentation/) | yes | yes, full page | yes (`js_scenario` with `evaluate`, values in `evaluate_results`) | The closest match to what Firecrawl gives |
| [ZenRows](https://docs.zenrows.com/fetch/api-reference) | yes | yes | to verify: `js_instructions` runs scripts, whether their return values come back is not clear from the reference | |
| [Scrapfly](https://scrapfly.io/docs/scrape-api/screenshot) | yes | yes | to verify | |
| [Zyte API](https://docs.zyte.com/zyte-api/usage/browser.html) | yes (`browserHtml`) | yes | to verify | |
| [Apify](https://docs.apify.com/api/v2/actor-run-sync-get-dataset-items-post) | yes | to verify | to verify: its stock scraper Actors run a "page function" in the page | One request can run an Actor and return its result (it has to finish in 300 seconds), no Actor of our own is needed. Each call starts a container, so it is slower, and it is billed by compute time, not per page |
| ScraperAPI, Oxylabs Web Unblocker, Decodo, Crawlbase, Scrapingdog, ScrapingAnt | yes | varies | to verify | Not looked at yet |
| Browserless and other hosted Chrome (CDP) | yes | yes | yes, it is a real browser | A browser to drive, not a one-call API: changedetection.io can already connect to these itself |
| A self-hosted [Firecrawl](https://github.com/firecrawl/firecrawl) | yes | yes | yes | Works today: it is the same API, set `FIRECRAWL_API_URL` |

### On the changedetection.io side

The plugin in this repository is the Firecrawl fetcher and stays that. Later there may be a generic fetch method in
changedetection.io for "any page-fetching API", with its own neutral protocol. For now there is one, Firecrawl's, and
the gateway is where other APIs are put behind it.

## What the ledger is built to survive

Counting credits looks simple and is where billing systems usually go wrong. These are the common ways, and what
happens here. Each has a test in [`tests/gateway/test_ledger.py`](../tests/gateway/test_ledger.py), and the suite runs
against real MySQL in CI.

| What goes wrong | Here |
|---|---|
| Many requests at the same moment each see "1 left" and all get through | A check is held from the moment a request is accepted. 12 at once with 3 left: 3 are fetched, 9 get a 402 before anything is fetched |
| A grant is given twice: two requests at month start, a payment notification delivered twice, a retry after a timeout | Each grant has a reference that is unique per client, enforced by the database. The second one changes nothing and says so |
| A stored balance drifts away from the rows it was made from | No balance is stored. It is added up from grants and usages every time |
| Rows are edited to fix a mistake and the history is gone | Grants and usages are only ever added |
| Checks that roll over for ever become a debt you cannot honour | Every grant has an end date. Paid ones last 2 months by default. Free ones are use it or lose it: gone at the end of their month, they never add up |
| Expiring checks are lost because newer ones were spent first | What runs out first is spent first |
| Month boundaries: time zones, December to January, a request that starts before midnight and ends after | Everything is UTC, a grant ends at the first second of a month, and a check is taken from the grants of the moment it is written down |
| A customer upgrades and is given checks for months they did not pay for | Monthly checks are only given from the moment the plan started, was raised from 0, or was turned on again |
| Deleting an account and making it again resets its usage | The ledger rows stay when a client is deleted, the same month's grants cannot be given again |
| A plan raised twice by a double click gives the difference twice | The raise has a reference too. Lowering takes nothing back, it applies from the next month |
| The upstream API reports a cost of 0, a negative number, a fraction or nothing | Never below 0, fractions are rounded up, nothing or nonsense counts as 1 |
| A page costs more than is left | It is written down in full, the part no grant covers has no grant, and the next request gets a 402 |
| The upstream fails and the customer is charged anyway | Only a successful answer is written down, with what the upstream says it charged. Every failure goes to the fetch error log with who, what, how long and the upstream's answer |
| The gateway itself runs out of upstream credits and tells customers that they did | Upstream 401, 402 and 403 become a 502 for the install, never a 402 |
| A top-up is sent for a misspelt name and silently goes to nobody | Refused with a 404 |
| Amounts that do not fit the column | Refused above 100,000,000 |

### Built to get tall

The usages table is by far the biggest, and a few clients write most of it. Its rows are numbers only: a client is its
id, its name is in the clients table and nowhere else. Every reference between tables is a foreign key that the
database enforces (`ON DELETE RESTRICT`), so a row cannot point at a client or grant that is not there, and nothing
the books rest on can be deleted. A removed client keeps its row and is marked as not added.

| What is asked | Index that answers it |
|---|---|
| A client's open grants (every request) | `credit_grants (client_id, expires_at)` |
| What was spent from a grant (every request) | `credit_usages (grant_id, credits)`, the sum is read from the index alone |
| A client's usage in a period | `credit_usages (client_id, at, credits)` |
| Usage per day, all clients | `credit_usages (at)` |

The tests read MySQL's `EXPLAIN` for the first three and fail when one reads the whole table.

There is no migration from the first layout, which had the client's name in every row: start with an empty database.

### Known limits

- **One process.** Who is fetching right now is counted in memory, so the gateway runs as one process (the Dockerfile
  does that). Two copies behind a load balancer could each let the last check through.
- **A cancelled grant only takes back what is left.** Cancelling a grant (a refund, a chargeback) is one row in
  `firecrawl_gateway_cancelled_grants`, the grant's own row is never changed. Checks that were already spent from it
  are not charged to the client's other grants.
- **A timeout can cost you a credit.** If the upstream fetched the page and charged for it but the answer never
  arrived, the install is not charged. Every such fetch is written to the fetch error log
  (`firecrawl_gateway_fetch_error_log`, kept 90 days) and marked "maybe charged". The dashboard counts them, and
  `GET /admin/fetch-errors?maybe_charged=1` lists them to hold against the upstream's own usage.
- **The free checks are per signed key.** Whoever can make keys can make free checks.
