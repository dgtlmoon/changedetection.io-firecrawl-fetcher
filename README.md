<p align="center">
  <a href="https://firecrawl.link/leigh">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/firecrawl-light-wordmark.svg">
      <img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/firecrawl-wordmark.svg" alt="Firecrawl" height="56">
    </picture>
  </a>
</p>

<h1 align="center">Firecrawl fetcher for changedetection.io</h1>

<p align="center">
  For tough to fetch web-pages.<br>
  A fetch method for <a href="https://changedetection.io">changedetection.io</a> that gets the page through <a href="https://firecrawl.link/leigh">Firecrawl</a>.
</p>

<p align="center">
  <a href="https://firecrawl.link/leigh"><b>New to Firecrawl? Get 10% off your first purchase with this link.</b></a>
</p>

<p align="center">
  <a href="https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher/actions/workflows/test.yml"><img src="https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <a href="https://pypi.org/project/changedetection.io-firecrawl-fetcher/"><img src="https://img.shields.io/pypi/v/changedetection.io-firecrawl-fetcher?color=FA5D19" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/licence-Apache--2.0-262626" alt="Apache-2.0">
</p>

[![The Firecrawl page in changedetection.io: checks left, checks per day and which watches used them](https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/overview.webp)](https://firecrawl.link/leigh)

## What it does

Some sites answer a monitor with "403 Access denied", a captcha or an empty page, whatever browser or proxy you give it.
[Firecrawl](https://firecrawl.link/leigh) runs browsers that can usually fetch those pages. This plugin adds it to
[changedetection.io](https://changedetection.io) as one more fetch method, next to the built-in ones:

- **Pick it per watch**, only for the pages that need it. Everything else about the watch stays as it is: filters,
  triggers, notifications, history.
- **Screenshots and the [Visual Selector](https://changedetection.io/tutorials)** work, and so does
  [restock and price detection](https://changedetection.io/tutorials). Browser Steps do not: Firecrawl gets one page, it
  does not click through a site.
- **One check is one Firecrawl credit**, also with the screenshot. The page is always fetched fresh, never from
  Firecrawl's cache.
- **A page in the sidebar** shows how many checks are left and how many each watch used. With fewer than 300 left a
  red "!" blinks on its icon. That is learned when a check goes through Firecrawl, opening a page asks Firecrawl nothing.

### A blocked watch offers the switch

When a watch is refused with a 403 or 429, or its browser is cut off without an answer (`ERR_HTTP2_PROTOCOL_ERROR`,
"Browser did not finish navigating"), its row in the watch list offers Firecrawl right there:

[![A watch with "403 (Access denied) received" offers "Enable Firecrawl" in the watch list](https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/blocked-watch.webp)](https://firecrawl.link/leigh)

The link makes Firecrawl the fetch method of that watch and checks it again right away. A message says so, and how
many Firecrawl fetch credits remain. Firecrawl is also one of the choices in every watch's **Request** tab, with its
flame, next to the built-in ones.

## Install

You need [changedetection.io](https://github.com/dgtlmoon/changedetection.io) 0.71.4 or newer and a Firecrawl API key
([get one here](https://firecrawl.link/leigh), there is a free plan, and new users get 10% off their first purchase
with this link).

With Docker, in your `docker-compose.yml`:

```yaml
services:
  changedetection:
    image: ghcr.io/dgtlmoon/changedetection.io
    environment:
      - EXTRA_PACKAGES=changedetection.io-firecrawl-fetcher
      - FIRECRAWL_API_KEY=fc-your-key
```

Without Docker:

```bash
pip install changedetection.io-firecrawl-fetcher
FIRECRAWL_API_KEY=fc-your-key changedetection.io -d /path/to/datastore
```

Then open a watch, **Edit**, the **Request** tab, and choose **Firecrawl - for tough to fetch web-pages**.

Installed without a key? The Firecrawl page in the sidebar tells you what to set.

## Settings

All of them are environment variables.

| Variable | What it is for |
|---|---|
| `FIRECRAWL_API_KEY` | Your Firecrawl API key (starts with `fc-`). The only one that is needed. |
| `FIRECRAWL_API_URL` | Where the Firecrawl API is. Default `https://api.firecrawl.dev`. Change it for a self-hosted Firecrawl or for the gateway below. |
| `FIRECRAWL_COUNTRY` | Two letter country to fetch from, for example `US` or `DE`. Default: Firecrawl decides. Also on the Firecrawl page, "Firecrawl country", where the name is typed and picked from a list: what is chosen there comes first. |
| `FIRECRAWL_PROXY` | `basic`, `enhanced` or `auto`. Default is `auto`: Firecrawl tries `basic` first and `enhanced` when that fails. |
| `FIRECRAWL_WAIT_MS` | Milliseconds to let the page settle before it is read. Default `2000`. |
| `FIRECRAWL_FALLBACK_STATUS_CODES` | For example `403,429`: which answers the switch below acts on. Default `403`. Setting it also switches it on, until the switch on the page is saved. |

### Automatically switch to Firecrawl on 403

A switch on the Firecrawl page, off by default. With it on, a check of any watch that a site refuses is tried again
through Firecrawl straight away. If Firecrawl gets the page, the watch's fetch method is set to Firecrawl, so its next
checks go straight there without being refused first. If Firecrawl is refused too, the watch stays as it is. The
Firecrawl page lists every watch that was switched this way, each with a "Switch back". With the switch off, only the
watches that have Firecrawl as their fetch method use it.

Under it, "Also add to `Firecrawl` group" puts every watch that is switched this way in a group named "Firecrawl", which
is made when there is none, so they are easy to find in the watch list. "Switch back" takes the watch out of it again.
It is on when you turn the switch on. Where the switch was already on before this option existed, it is off until you
tick it.

**To be implemented:** switching only after two or more 403s or 429s in a row, so that one refused check does not use
a Firecrawl check. changedetection.io does not keep what its earlier fetches of a watch answered, so this first needs a
fetch log in changedetection.io itself, as its own pull request there.

### Sites that always go through Firecrawl

For sites you already know are tough to fetch, put a text file named `firecrawl-hosts.txt` in the datastore, one
hostname per line. `*` and `?` are wildcards, `#` starts a comment:

```
*.amazon.*
www.costco.com
*.example-shop.com     # also example-shop.com itself
```

A watch whose address matches is fetched through Firecrawl from its first check, without being refused first,
whatever fetch method the watch has. Only the fetch method is overridden: the watch's processor (text, restock and
price, or a plugin's) and its other settings work as before. The watch itself is not changed, so taking a line out
of the file puts those watches back on their own fetch method. The file is read again when it
changes, no restart, and the Firecrawl page lists the patterns in use. Without the file nothing happens.

## For an assistant (MCP)

With changedetection.io's MCP server switched on, the plugin adds two tools to it. Both only read.

| Tool | What it answers |
|---|---|
| `firecrawl_status` | Is Firecrawl set up, how many credits are left, when more come, and how many monitors use it. |
| `firecrawl_usage` | Which monitors used how many credits, per monitor and per day, and how long what is left lasts at the rate of the last week. `watch` for one monitor, `days` to look further back (up to 60). |

There is no tool that fetches a page through Firecrawl: an assistant could spend your credits on addresses that are
not monitors. A monitor is moved to Firecrawl with changedetection.io's own `update_watch` tool.

### Use Firecrawl's price when the page has none

A second switch on the Firecrawl page, on by default, for restock and price watches. changedetection.io reads a
product's price from the data a shop puts in its page for search engines. Some shops, Amazon among them, put none
there, so the watch gets no price. With it on, Firecrawl is also asked for its own reading of the product
(price, currency, in stock) in the same check, at no extra credit, and that is used when the page itself gave nothing.

What the page says itself always comes first. Firecrawl's reading can be wrong, most of all on a page that shows no
price for the product but has prices of other things on it: compare it with the page when you set a watch up. A product
with variants at different prices gets no price from it, only whether any variant is in stock.

## Good to know

- **When the credits run out**, a watch on Firecrawl keeps being checked and says "Out of Firecrawl credits" as its
  error, in the watch list too, until there are more. It is not quietly fetched another way: the "Access denied" page
  of the site would be saved as if it were the page, and you would be told about a change that never happened.
- **The API key is never shown or logged.** The overview shows its first characters, error messages have it removed.
- **"Enable Firecrawl" in the watch list** needs a changedetection.io with the `watch_list_error_actions` plugin hook.
  On an older one everything else works, and you choose the fetch method in the watch's settings. It is not offered
  when there is no key or no checks are left.
- **When this plugin is removed**, the watches that have Firecrawl as their fetch method are checked with
  changedetection.io's plain fetcher. Nothing is changed in them: set their fetch method yourself, or put the plugin
  back and they use Firecrawl again.
- Only two calls of the Firecrawl API are used: `POST /v2/scrape` and `GET /v2/team/credit-usage`. Anything that
  answers those the same way works as `FIRECRAWL_API_URL`.

## The gateway: one Firecrawl account for many installs

Run many installs of changedetection.io and you do not want your Firecrawl key in every one of them. The `gateway-proxy-server/`
directory is a small server (Flask, MySQL) that sits between them and Firecrawl:

- **The real key stays in the gateway.** Each install gets its own key, `BILLING_KEY`, which is its name signed by the
  gateway's secret. A leaked one can spend that install's checks and nothing more, and can be turned off.
- **It speaks Firecrawl's API**, the same two calls. An install only needs `FIRECRAWL_API_URL` and `BILLING_KEY`.
- **It only passes on what this plugin sends**: other options, formats and actions are refused, timeouts are capped,
  and there is a limit on fetches at the same time, per install and in all.
- **It keeps a ledger**: what each install was given and what it spent.

[![The gateway's dashboard: credits this month, credits per day, and each client's checks](https://raw.githubusercontent.com/dgtlmoon/changedetection.io-firecrawl-fetcher/master/docs/gateway.webp)](https://firecrawl.link/leigh)

Setting up an install to use it, and the dashboard, are also in [`gateway-proxy-server/README.md`](gateway-proxy-server/README.md),
with which fetching APIs it can sit in front of and what its ledger is built to survive.

### Start it

```bash
cd gateway-proxy-server
cp .env.example .env      # your Firecrawl key, and three secrets: openssl rand -hex 32
docker compose up -d      # the gateway and its MySQL
```

The dashboard is at `http://localhost:8080/` (any user name, `GATEWAY_ADMIN_SECRET` as the password). Keep the gateway
on a private network, it is not meant to face the internet.

### Give an install its checks

```bash
# 1. Say how many checks a month it has. Sending it again sets it again, it never adds up
curl -X PUT http://localhost:8080/admin/clients/blue-otter \
     -H "Authorization: Bearer $GATEWAY_ADMIN_SECRET" -H 'Content-Type: application/json' \
     -d '{"monthly_checks": 3000, "manage_url": "https://example.com/account"}'

# 2. Make its key
docker compose exec firecrawl-gateway python -m firecrawl_gateway.keys blue-otter
# blue-otter.3f9c...
```

```yaml
# 3. In that install
environment:
  - EXTRA_PACKAGES=changedetection.io-firecrawl-fetcher
  - FIRECRAWL_API_URL=http://firecrawl-gateway
  - BILLING_KEY=blue-otter.3f9c...
```

The key is `name.HMAC-SHA256(name, GATEWAY_SIGNING_SECRET)`, so whatever starts your installs can make it without
asking the gateway. `manage_url` is optional: it becomes the "Get more checks" button in that install.

### An install that wants more checks

An install that was given a `BILLING_KEY` shows a link to get a Firecrawl account and a field for its own Firecrawl key, on its
Firecrawl page. With a key saved there, its checks go straight to Firecrawl with that key, not to the gateway, and are paid for by
that account. The key is asked about at Firecrawl before it is saved, is kept in the install's datastore and is not shown again.
"remove key" puts the install back on the gateway.

### How checks are counted

Two tables, and neither is ever changed after a row is written:

| Table | One row is |
|---|---|
| `firecrawl_gateway_credit_grants` | checks that were given: how many, why (`free`, `plan`, `topup`, `adjustment`), a reference, when they run out, a comment |
| `firecrawl_gateway_credit_usages` | checks that were spent: how many, from which grant, when, what the site answered, a comment |

What an install has left is always added up from those rows, no balance is stored anywhere. The rules:

- **Monthly checks** are given the first time an install asks in a month. They can be spent in that month and the next
  (`GATEWAY_PAID_CHECKS_LAST_MONTHS=2`), so what is not used rolls over once. A month without any request rolls over too.
- **Free checks** (`GATEWAY_FREE_CHECKS_MONTH`, off by default) are given the same way, to every install with a signed
  key, also one that nobody added. They are gone at the end of the month.
- **What runs out first is spent first**, so nothing runs out that could have been used.
- **A grant is given once.** Each has a reference that is unique for its install (`free:2027-01`, `plan:2027-01`, the id
  of a payment). The database refuses the same one twice, so two requests at the same moment or a payment notification
  that arrives twice cannot give checks twice.
- **Raising** the monthly checks gives the difference at once. **Lowering** takes nothing back, the next month is the
  first with the lower number.
- A page that is still blocked (Firecrawl charges nothing) costs nothing. Months are calendar months in UTC.

A top-up, safe to send more than once:

```bash
curl -X POST http://localhost:8080/admin/clients/blue-otter/grants \
     -H "Authorization: Bearer $GATEWAY_ADMIN_SECRET" -H 'Content-Type: application/json' \
     -d '{"amount": 500, "reference": "payment-8812", "comment": "500 extra checks"}'
```

### The gateway's API

| | |
|---|---|
| `POST /v2/scrape`, `GET /v2/team/credit-usage` | For the installs, as Firecrawl's. `402` when an install has no checks left, with the body Firecrawl gives a team that is out of credits (`code: "insufficient_credits"`, `requested_credits`, `remaining_credits`, `resets_at`), plus `manage_url`. |
| `PUT /admin/clients/<name>` | `{"monthly_checks", "manage_url", "disabled"}`: make or set. |
| `GET` / `DELETE /admin/clients/<name>` | Read or remove. The ledger rows stay. |
| `POST /admin/clients/<name>/grants` | `{"amount", "reference", "comment", "months", "source"}`: give checks once. |
| `GET /admin/clients/<name>/grants` | What can still be spent, grant by grant, and what was cancelled. |
| `DELETE /admin/clients/<name>/grants/<id>` | `{"comment"}`: take a grant back after a refund or chargeback. What is left of it can no longer be spent, what was spent stays spent. Also a button on the dashboard, on the client's page. |
| `GET /admin/clients`, `GET /admin/stats` | Everybody, and the month's totals to compare with Firecrawl's own. |
| `GET /admin/fetch-errors` | Every fetch that did not end with a page, the newest first. `?maybe_charged=1`: the ones Firecrawl may have charged for although no answer arrived. |
| `GET /admin/repeat-fetches` | The addresses that were fetched and paid for again within 5 minutes, over the last 30 days: how often, and the credits it cost. |
| `GET /` | The dashboard: usage, a form to give any client checks, and the failed fetches. `GET /healthz` for health checks. |

Settings: `FIRECRAWL_GATEWAY_DATABASE_URL`, `FIRECRAWL_API_KEY`, `GATEWAY_SIGNING_SECRET` and `GATEWAY_ADMIN_SECRET` are needed.
The others, with their defaults, are at the top of [`gateway-proxy-server/firecrawl_gateway/__init__.py`](gateway-proxy-server/firecrawl_gateway/__init__.py).

## Tests

```bash
pip install -e . -r gateway-proxy-server/requirements.txt pytest
pytest tests/unit tests/gateway          # against a fake Firecrawl, no key needed
```

| Tests | What runs |
|---|---|
| `tests/unit` | The Firecrawl client and the usage log. |
| `tests/gateway` | The gateway and its ledger. In CI with real MySQL 8.0 and 8.4 (`GATEWAY_TEST_DATABASE_URL`). |
| `tests/app` | Real checks of real watches inside the `dgtlmoon/changedetection.io:latest` image, installed the way a user installs it. |
| `tests/live` | The real Firecrawl API, nightly and on master, when the `FIRECRAWL_LIVE_API_KEY` secret is set. Use a free account without billing details for it. |

CI also builds the gateway image and starts it from the example `docker-compose.yml`.

## Translations

The plugin ships its own translations and shows them in the language chosen in changedetection.io. German is the
first one. How to change a text or add a language is in
[`changedetectionio_firecrawl_fetcher/translations/README.md`](changedetectionio_firecrawl_fetcher/translations/README.md).

## Styles

The plugin's stylesheet is SCSS in `changedetectionio_firecrawl_fetcher/styles/scss`. It is built to
`changedetectionio_firecrawl_fetcher/static/firecrawl-fetcher.css`, the file that is shipped and that changedetection.io
serves and links on every page. After a change to the SCSS, build it and commit both:

```bash
cd changedetectionio_firecrawl_fetcher/styles && npm install && npm run build
```

## Licence and names

Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).

Firecrawl and its logo belong to their owner and are used here to say what this plugin connects to. This project is
not made or endorsed by Firecrawl. changedetection.io, its name and logo are not covered by the code's licence either.

The links to Firecrawl on this page are referral links: signing up through them supports changedetection.io, at no
cost to you.

Made for [changedetection.io](https://changedetection.io), web page change detection and monitoring.
