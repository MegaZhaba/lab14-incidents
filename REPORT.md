# Lab 14 — Observability: incidents, alerts, SLOs and logs — REPORT

**Variant A.** Stack: the ShopLab compose stack from the task (9 services, all Up).
All times are **UTC, 2026-11-23**. Raw outputs of every query are in [`evidence/`](evidence/),
the exact deploy/rollback times in [`evidence/timeline.log`](evidence/timeline.log).

How the queries were run: in Grafana **Explore** / Prometheus UI (screenshots) and from the CLI with
[`tools/q.py`](tools/q.py) — a 40-line wrapper over `/api/v1/query` (Prometheus) and
`/loki/api/v1/query[_range]` (Loki) — so that the numbers can be pasted into the report as text.

## Experiment timeline

| Time (UTC) | Event | Config |
|---|---|---|
| 12:56:22 | `docker compose up -d --build`, payments **1.0.0** | starter rules + routing (phase A1) |
| 13:11:42 | `PAYMENTS_VERSION=1.1.0 docker compose up -d payments` | starter (phase A2) |
| 13:26:43 | `docker compose up -d payments` (rollback to 1.0.0); new `rules.yml` + `alertmanager.yml` + `/-/reload` | fixed (phase B1) |
| 13:41:45 | deploy payments **1.1.0** — Task 2 SLO run (40 min) | fixed (phase B2) |
| 14:21:42 | `docker compose up -d payments` — rollback to 1.0.0 (end of Task 2) | fixed |
| 14:31:43 / 14:46:44 / 14:48:34 / 14:53:40 | Final Challenge: deploy 1.1.0 → `docker compose stop payments` → `start` → rollback 1.0.0 | fixed |

```
12:56      13:11:42      13:26:43        13:41:45                       14:21:4x   14:31     14:46-14:48   14:53
  |  1.0.0   |   1.1.0     |   1.0.0       |        1.1.0 (40 min)        |  1.0.0   | 1.1.0 |  DOWN  |1.1.0| 1.0.0
  |<-- starter alerts ---->|<------------------- fixed rules + routing ------------------------------------------>
  |    Task 3 "before"     |  Task 3 "after" (30 min) ...|
                                           |<-------- Task 2 --------------->|          |<---- Final Challenge ---->|
```

---

## Task 1 — "Search is slow"

### 1.1 Percentiles vs average per route (PromQL)

```promql
histogram_quantile(0.50, sum by (route, le) (rate(http_request_duration_seconds_bucket{job="shop"}[5m])))
histogram_quantile(0.95, sum by (route, le) (rate(http_request_duration_seconds_bucket{job="shop"}[5m])))
histogram_quantile(0.99, sum by (route, le) (rate(http_request_duration_seconds_bucket{job="shop"}[5m])))
sum by (route) (rate(http_request_duration_seconds_sum{job="shop"}[5m]))
  / sum by (route) (rate(http_request_duration_seconds_count{job="shop"}[5m]))            # average
```

Result at 13:11:00 (payments 1.0.0, so only latency matters here) — [`evidence/task1.txt`](evidence/task1.txt):

| route | average | p50 | p95 | p99 |
|---|---|---|---|---|
| `/api/search` | **0.136 s** | **0.042 s** | **1.46 s** | 2.29 s |
| `/api/checkout` | 0.059 s | 0.062 s | 0.096 s | 0.099 s |

![p50, p95, average per route](screenshots/task1-p50-p95-avg.png)

* **Average 136 ms and p50 42 ms** for search look perfect.
* **p95 = 1.46 s**: every 20th search takes ~1.5 s. Checkout is fast at every percentile, so **the slow route is `/api/search`**.

### 1.2 Share of slow searches (> 0.5 s) — from the `le="0.5"` bucket

```promql
1 - sum(rate(http_request_duration_seconds_bucket{job="shop",route="/api/search",le="0.5"}[5m]))
  / sum(rate(http_request_duration_seconds_count{job="shop",route="/api/search"}[5m]))
```

| window | share of `/api/search` slower than 0.5 s |
|---|---|
| 5m @13:11 | **8.3 %** |
| 14m (`increase`) | **8.6 %** |

![share of slow searches](screenshots/task1-slow-share.png)

The full bucket distribution over 14 minutes shows **two separate populations** — nothing between 0.1 s and 0.75 s:

```
le=0.025   245     le=0.5   2026
le=0.05   1496     le=0.75  2026
le=0.1    2026     le=1.0   2046    <- slow ones start here
le=0.25   2026     le=2.5   2216 = +Inf   (190 slow of 2216 = 8.6 %)
```

So: ~91 % of searches are answered in 20–100 ms, ~9 % take 0.9–1.5 s. "Search sometimes hangs" is exactly that 9 %.

### 1.3 What the slow requests have in common (LogQL)

```logql
{service="shop"} | json | path="/api/search" and duration_ms > 500
{service="shop"} | json | path="/api/search" and duration_ms > 500 | line_format "{{.duration_ms}}ms  q={{.query}}"
```

```
13:10:55.631 [shop] 1283.8ms  q=book shoes book lamp tea bag
13:10:57.307 [shop] 1122.7ms  q=book phone lamp pen shoes bag
13:11:00.281 [shop] 1038.4ms  q=lamp bag pen phone phone laptop
13:11:08.164 [shop] 1293.6ms  q=pen book pen laptop chair phone
13:11:11.425 [shop] 1216.7ms  q=lamp shoes shoes tea lamp shoes
```

Fast searches, for comparison: `q=tea` 47 ms, `q=bag tea` 58 ms, `q=chair shoes` 32 ms.

**Pattern:** every slow search is a **long query — 6 words, longer than 20 characters**. Short queries (1–2 words) are never slow.

![slow searches in Grafana Explore](screenshots/task1-loki-slow-searches.png)

### 1.4 Bonus — proving the pattern with one LogQL metric query

```logql
sum by (long) (count_over_time({service="shop"} | json | path="/api/search"
  | label_format long=`{{ if gt (len .query) 20 }}yes{{ else }}no{{ end }}` [14m]))

avg by (long) (avg_over_time({service="shop"} | json | path="/api/search"
  | label_format long=`{{ if gt (len .query) 20 }}yes{{ else }}no{{ end }}` | unwrap duration_ms [14m]))

sum by (long) (count_over_time({service="shop"} | json | path="/api/search" and duration_ms > 500
  | label_format long=`{{ if gt (len .query) 20 }}yes{{ else }}no{{ end }}` [14m]))
```

| `long` (len(query) > 20) | searches | share | avg `duration_ms` | min / max ms | slow (> 500 ms) |
|---|---|---|---|---|---|
| `no` | 2022 | 91.5 % | **40.3** | 20.4 / 66.8 | **0** |
| `yes` | 189 | 8.5 % | **1179.2** | 928.5 / 1434.3 | **189 (all)** |

The split is perfect: **100 % of long queries are slow and 0 % of short ones** — and 8.5 % long queries is exactly the 8.6 % share from the histogram bucket. Logs agree with metrics.

![bonus: avg duration by long](screenshots/task1-loki-bonus-avg-by-long.png)

### Explain

**Why does the average look fine while some users wait more than a second?**
The average is dominated by the majority. 91.5 % of requests take ~40 ms and 8.5 % take ~1.2 s:
`0.915·0.040 + 0.085·1.18 ≈ 0.137 s` — exactly the 136 ms we measured. One number cannot describe a
**bimodal** distribution: a mean of 136 ms is a latency that *no real request ever had*. The p50 is even
worse at hiding it: as long as fewer than 50 % of requests are slow, the median stays at the "fast" mode (42 ms).
Only a tail percentile (p95/p99) or "share above a threshold" lands inside the slow population.
And it is not "some rare user": a user who makes ~12 searches a session will almost certainly hit a slow one
(`1 − 0.915^12 ≈ 66 %`), and those are the users with the most specific (longest) queries.

**Why do you need both metrics and logs to answer "why"?**
Metrics are cheap aggregates with **low-cardinality labels** (`route`, `status`): they answer *where* (route
`/api/search`), *when* and *how much* (p95 1.46 s, 8.6 %), and they can be alerted on. But a metric has no
place for the query text — `query` as a label would create a time series per unique search string.
Logs keep the **high-cardinality details of each event** (`query`, `request_id`, `card`), so they answer
*what these requests have in common* (6-word queries). Metrics told us which haystack to search, logs found the needle;
then a LogQL metric query turned the log finding back into a number (100 % vs 0 %) that proves it.

---

## Task 2 — An SLO for checkout and burn-rate alerts

### 2.1 Error budget

SLO: **99.5 %** of checkouts succeed over **30 days** → error budget = **0.5 %**.

```
30 days = 30 × 24 × 60 = 43 200 minutes
error budget = 43 200 × 0.005 = 216 minutes  = 3 h 36 min of "checkout fully down" per 30 days
```

(At ~1 checkout/s that is also ≈ 0.005 × 2.6 M ≈ 13 000 failed checkouts per 30 days.)

Burn rate = error ratio / 0.005. Burn rate 1 spends exactly the budget in 30 days; 14.4 spends 2 % of it
in 1 hour (whole budget in 50 h); 6 spends 5 % in 6 hours (whole budget in 5 days).

### 2.2 Recording rules (5m, 30m, 1h, 6h) — `monitoring/rules.yml`

```yaml
- name: slo-checkout-recording
  rules:
    - record: slo:checkout_errors:ratio_rate5m
      expr: |
        (sum(rate(http_requests_total{job="shop",route="/api/checkout",status=~"5.."}[5m])) or vector(0))
          / sum(rate(http_requests_total{job="shop",route="/api/checkout"}[5m]))
    - record: slo:checkout_errors:ratio_rate30m   # same with [30m]
    - record: slo:checkout_errors:ratio_rate1h    # same with [1h]
    - record: slo:checkout_errors:ratio_rate6h    # same with [6h]
    - record: slo:checkout_burn_rate:1h
      expr: slo:checkout_errors:ratio_rate1h / 0.005
    - record: slo:checkout_burn_rate:5m
      expr: slo:checkout_errors:ratio_rate5m / 0.005
```

`or vector(0)`: while there are no 5xx at all the numerator series does not exist and the ratio would be
*empty* instead of *0* — the dashboard would show "No data" exactly when everything is fine.

### 2.3 The two burn-rate alerts

```yaml
- alert: CheckoutErrorBudgetFastBurn
  expr: |
    slo:checkout_errors:ratio_rate1h / 0.005 > 14.4
      and
    slo:checkout_errors:ratio_rate5m / 0.005 > 14.4
  for: 1m
  labels: { severity: page, slo: checkout-availability }
  annotations:
    summary: "Checkout burns its error budget {{ $value | printf \"%.1f\" }}x too fast (1h window, threshold 14.4x)"
    runbook_url: "https://github.com/MegaZhaba/lab14-incidents/blob/main/runbooks/checkout-slo.md"

- alert: CheckoutErrorBudgetSlowBurn
  expr: |
    slo:checkout_errors:ratio_rate6h / 0.005 > 6
      and
    slo:checkout_errors:ratio_rate30m / 0.005 > 6
  for: 5m
  labels: { severity: ticket, slo: checkout-availability }
  annotations:
    summary: "Checkout burns its error budget {{ $value | printf \"%.1f\" }}x too fast (6h window, threshold 6x)"
    runbook_url: "https://github.com/MegaZhaba/lab14-incidents/blob/main/runbooks/checkout-slo.md"
```

Runbook: [`runbooks/checkout-slo.md`](runbooks/checkout-slo.md). `promtool check rules` → `SUCCESS: 10 rules found`
([`evidence/promtool-check.txt`](evidence/promtool-check.txt)).

### 2.4 The run: payments 1.1.0 from 13:41:45 to 14:21:42 (40 min)

```promql
slo:checkout_burn_rate:5m      slo:checkout_burn_rate:1h
slo:checkout_errors:ratio_rate30m / 0.005      slo:checkout_errors:ratio_rate6h / 0.005
ALERTS{alertname=~"Checkout.*"}
```

Values ([`evidence/task2.txt`](evidence/task2.txt)):

| time | min. after deploy | burn 5m | burn 1h | burn 30m | burn 6h | alert state |
|---|---|---|---|---|---|---|
| 13:41:00 | — (1.0.0) | 0 | 8.2 | 12.1 | 8.2 | SlowBurn firing (from the 13:11–13:26 run) |
| 13:44:00 | 2 | 10.7 | 8.8 | 12.3 | 8.8 | |
| 13:46:45 | 5 | **21.4** | 9.4 | 11.6 | 9.4 | 5m window is "red", 1h is not |
| 13:50:00 | 8 | 19.8 | 10.3 | 12.0 | 10.3 | |
| 13:55:00 | 13 | 17.6 | 10.8 | 10.2 | 10.8 | |
| 14:00:00 | 18 | 26.2 | 12.9 | 13.2 | 12.1 | |
| **14:04:15** | 22.5 | 22.9 | **14.40** | 16.4 | 12.7 | **FastBurn → pending** |
| **14:05:15** | 23.5 | 21.3 | **14.68** | 17.0 | 12.7 | **FastBurn → firing** (`for: 1m`) |
| 14:05:42 | 24 | | | | | **notification to `/pager`** |

Error ratio of checkout at that moment (the query from the task):

```promql
sum(rate(http_requests_total{job="shop",route="/api/checkout",status=~"5.."}[1h]))
  / sum(rate(http_requests_total{job="shop",route="/api/checkout"}[1h]))         # = 0.0736 → 7.36 % → burn 14.7
```

Webhook:

```
13:32:17 /tickets [FIRING] CheckoutErrorBudgetSlowBurn {'severity': 'ticket', 'slo': 'checkout-availability'} :: Checkout burns its error budget 10.4x too fast (6h window, threshold 6x)
14:05:42 /pager   [FIRING] CheckoutErrorBudgetFastBurn {'severity': 'page', 'slo': 'checkout-availability'} :: Checkout burns its error budget 14.7x too fast (1h window, threshold 14.4x)
14:15:42 /pager   [RESOLVED] CheckoutErrorBudgetFastBurn ... :: ... 16.2x too fast   <- flap: the 5m burn dipped below 14.4 for a moment
14:18:37 /pager   [FIRING]   CheckoutErrorBudgetFastBurn ... :: ... 16.0x too fast
--- 14:21:42 rollback to 1.0.0 ---
14:25:01 /tickets [RESOLVED] HighErrorRatio {'job': 'shop'} ...
14:28:06 /tickets [RESOLVED] HighErrorRatio {'job': 'payments'} ...
```

**Which alert fired and when:**
* `CheckoutErrorBudgetSlowBurn` (ticket) — pending 13:26:50, **firing 13:31:50** — caused by the *first* 1.1.0 run
  (13:11–13:26, starter-config phase) which was still inside the 30m and 6h windows (burn 10.4×).
* `CheckoutErrorBudgetFastBurn` (page) — pending 14:04:15, **firing 14:05:15, paged at 14:05:42**,
  **23.5 minutes after the deploy**, with **burn rate 14.7** (1h) / 21.3 (5m).
* After the rollback at 14:21:42 the fast-burn alert stopped firing at **14:24:20** (2.5 min later) although
  `slo:checkout_burn_rate:1h` was still **14.66** at 14:25 — the 5m window (8.8 at 14:25, 0 soon after) ended it.
  This is exactly why the short window exists.
* **Finding — a flap:** at 14:15 the fast burn resolved and re-fired at 14:18. With only ~1 checkout/s and ~10 %
  failures there are ~30 failures per 5 minutes, so the 5m burn rate is noisy (15…31, see the graph) and dipped
  under 14.4 for a few evaluations. Fix for the next iteration: `keep_firing_for: 5m` on the alert
  (Prometheus ≥ 2.42), or a longer short window (e.g. 10m) for low-traffic SLOs.

![burn rates and ALERTS](screenshots/task2-burn-rate.png)
![Prometheus alerts](screenshots/task2-prometheus-alerts.png)
![Alertmanager](screenshots/task2-alertmanager.png)

### Explain

**Why alert on the burn rate instead of "error ratio > 0.5 %"?**
"Ratio > 0.5 %" is a threshold without time: it fires on a 2-minute blip that costs 0.05 % of the monthly budget
(noise), and it treats 0.6 % and 60 % the same. The SLO is defined over **30 days**; what matters is *how fast we
spend the budget* and *when it will run out*. Burn rate answers that directly: at 14.4× the budget is gone in
~2 days → wake somebody; at 6× in 5 days → a ticket is enough; at 1.2× — nothing, we are within the promise.
It ties the urgency (page vs ticket) to the business impact and gives the same alert meaning for any SLO.

**Why two windows per alert?**
* The **long window** (1h / 6h) gives **significance**: the alert fires only when a meaningful part of the budget
  (2 % / 5 %) is actually spent — a short spike cannot do that.
* The **short window** (5m / 30m) gives **reset speed** and "is it *still* happening?": after the rollback the 1h
  ratio stays high for up to an hour, but the 5m ratio drops to 0 within minutes, so `A and B` becomes false and
  the alert **resolves soon after the fix** instead of paging for another hour.
  It also stops an alert from firing for an incident that is already over.
Together: few false positives (long), fast recovery (short) — the Google SRE workbook "multiwindow, multi-burn-rate".

**Why did (or didn't) the fast-burn alert fire soon after the deploy, although the error ratio jumped at once?**
It did **not** fire soon — it fired after **23.5 minutes**. The 5m burn rate jumped to ~21 in 5 minutes, but the
alert needs **both** windows, and the 1h ratio is an average over the last hour: right after a deploy most of that
hour is healthy traffic. With an error ratio of ≈ 10.6 % (burn ≈ 21) the 1h burn reaches 14.4 only when
`14.4 / 21 ≈ 68 %` of the hour is "bad" → **≈ 41 minutes** after a clean start. Here it took only 23.5 min
because the hour still contained the first 1.1.0 run (13:11–13:26) — the 1h burn started at 8.2 instead of 0.
That is the designed trade-off: 14.4× over 1h means "2 % of the budget already spent", so the detection time
for a given error ratio is `1h × 14.4 / burn`. A total outage (100 % errors, burn 200) would page after
`60 × 14.4 / 200 ≈ 4.3 min`; a 10 % partial failure takes ~40 min. Faster detection for partial failures would
need a lower long-window threshold or a shorter long window (more noise) — or a deploy-specific check (canary).

---

## Task 3 — The noisy alert

### 3.1 "Before": starter config, 15 min payments 1.0.0 + 15 min payments 1.1.0

Starter rule and routing (kept in [`evidence/rules.starter.yml`](evidence/rules.starter.yml),
[`evidence/alertmanager.starter.yml`](evidence/alertmanager.starter.yml)):

```yaml
- alert: ErrorsDetected
  expr: rate(http_requests_total{status=~"5.."}[1m]) > 0      # ANY 5xx in the last minute, per label set
  labels: { severity: page }                                   # ... and it pages
route: { group_by: ["..."], group_wait: 0s, group_interval: 10s, repeat_interval: 1m }
```

```bash
docker compose logs -t --no-log-prefix webhook > evidence/webhook-phaseA.log
grep -c FIRING  # per window, see the table
```

Webhook output (excerpt, full log in [`evidence/webhook-phaseA.log`](evidence/webhook-phaseA.log)):

```
12:56:42 /everyone [FIRING]   ErrorsDetected {'job': 'shop', 'route': '/api/search', 'status': '500', ...} :: errors!!!
12:57:52 /everyone [FIRING]   ErrorsDetected {'job': 'shop', 'route': '/api/search', 'status': '500', ...} :: errors!!!
12:58:02 /everyone [RESOLVED] ErrorsDetected {'job': 'shop', 'route': '/api/search', 'status': '500', ...} :: errors!!!
12:59:02 /everyone [FIRING]   ErrorsDetected {'job': 'shop', 'route': '/api/search', 'status': '500', ...} :: errors!!!
...
13:11:57 /everyone [FIRING]   ErrorsDetected {'job': 'shop', 'route': '/api/checkout', 'status': '502', ...} :: errors!!!
13:12:02 /everyone [FIRING]   ErrorsDetected {'job': 'payments', 'route': '/api/pay', 'status': '500', ...} :: errors!!!
...  every minute, until the rollback
```

| window | notifications | FIRING | RESOLVED | content |
|---|---|---|---|---|
| A1: 12:56–13:11, payments 1.0.0 | 16 | 10 | 6 | `/api/search 500` flapping (the ~0.5 % random search errors) |
| A2: 13:11–13:26, payments 1.1.0 | 48 | 41 | 7 | 15× `/api/checkout 502`, 15× `/api/pay 500`, 11× `/api/search 500` + 7 resolved |
| **total, 30 min** | **64** | **51** | 13 | **all with `severity: page`, all with the text `errors!!!`** |

**Which of them needed a human?** Exactly **one problem** in 30 minutes: at 13:11:57 checkouts started to fail
after the deploy. Even that one was sent as **two different alerts** (shop 502 and payments 500 — cause and
symptom, not grouped) and then **repeated every minute** (30 notifications for one incident). The other 34
notifications (search 500 FIRING/RESOLVED flapping) are noise: 0.5 % random errors on search that nobody
should act on. So: **2 of 64 were useful (3 %), 62 were noise**; the summary `errors!!!` tells nothing
(no service, no number, no runbook) — at 3 a.m. that is a reason to mute the channel, which is what happened.

### 3.2 The new alert (replaces `ErrorsDetected`)

```yaml
- alert: HighErrorRatio
  expr: |
    (
      sum by (job) (rate(http_requests_total{status=~"5.."}[5m]))       # per SERVICE, not per label set
        / sum by (job) (rate(http_requests_total[5m]))                    # a RATIO, not "any error"
    ) > 0.02
    and
    sum by (job) (rate(http_requests_total[5m])) > 0.1                    # minimum traffic
  for: 5m                                                                 # must last, no flapping
  labels: { severity: ticket }
  annotations:
    summary: "{{ $labels.job }}: {{ $value | humanizePercentage }} of requests fail with 5xx (5m, threshold 2 %)"
    runbook_url: "https://github.com/MegaZhaba/lab14-incidents/blob/main/runbooks/high-error-ratio.md"
```

Why each part:

| part | what it fixes |
|---|---|
| ratio `5xx / all` > 2 % | one error out of 10 000 requests is not a problem; the normal search noise is ~0.35 % of shop traffic |
| `sum by (job)` | one alert **per service**, not one per method/route/status/instance combination |
| `rate > 0.1 req/s` | a near-idle service (1 error of 3 requests = 33 %) cannot page anybody |
| `for: 5m` | a short spike does not fire, and FIRING/RESOLVED flapping disappears |
| `summary` with the number + `runbook_url` | the notification says *what, where, how bad* and *what to do* |
| `severity: ticket` | the user-facing impact on checkout is covered by the SLO burn-rate alerts (Task 2) which **page**; this one is for the service owner |

### 3.3 The new routing

```yaml
route:
  receiver: tickets
  group_by: [alertname, job]    # one notification per problem
  group_wait: 30s               # alerts that start together arrive in ONE message
  group_interval: 5m            # changes to an existing group at most every 5 min
  repeat_interval: 4h           # a still-firing alert reminds every 4h, not every minute
  routes:
    - matchers: ['severity="page"']
      receiver: pager           # /pager — only what needs a human now
      repeat_interval: 1h
receivers:
  - { name: pager,   webhook_configs: [{ url: http://webhook:8080/pager,   send_resolved: true }] }
  - { name: tickets, webhook_configs: [{ url: http://webhook:8080/tickets, send_resolved: true }] }
inhibit_rules:
  - source_matchers: ['alertname="TargetDown"', 'job="payments"']
    target_matchers: ['alertname=~"CheckoutErrorBudget.*|HighErrorRatio"']
```

```bash
docker run --rm -v "$PWD/monitoring:/m" --entrypoint promtool prom/prometheus:v3.16.0 check rules /m/rules.yml       # SUCCESS: 10 rules found
docker run --rm -v "$PWD/monitoring:/m" --entrypoint amtool prom/alertmanager:v0.35.0 check-config /m/alertmanager.yml  # SUCCESS
curl -X POST localhost:9090/-/reload ; curl -X POST localhost:9093/-/reload        # done at 13:26:43
```

### 3.4 "After": the same 30 minutes (15 min 1.0.0 from 13:26:43, 15 min 1.1.0 from 13:41:45)

Full log: [`evidence/webhook-phaseB.log`](evidence/webhook-phaseB.log)

```
13:31:43 /pager   [RESOLVED] ErrorsDetected {... 'route': '/api/pay', 'status': '500'} :: errors!!!       <- tail of the OLD rule
13:31:43 /pager   [RESOLVED] ErrorsDetected {... 'route': '/api/checkout', 'status': '502'} :: errors!!!  <- tail of the OLD rule
13:32:17 /tickets [FIRING] CheckoutErrorBudgetSlowBurn {'slo': 'checkout-availability'} :: Checkout burns its error budget 10.4x too fast (6h window, threshold 6x)
13:48:06 /tickets [FIRING] HighErrorRatio {'job': 'payments'} :: payments: 10.82% of requests fail with 5xx (5m, threshold 2 %)
13:50:01 /tickets [FIRING] HighErrorRatio {'job': 'shop'} :: shop: 3.785% of requests fail with 5xx (5m, threshold 2 %)
```

(At the moment of the reload, 13:26:43, Alertmanager still held the 3 old `ErrorsDetected` alerts: it sent them
once more and then RESOLVED them when Prometheus stopped re-sending them — 5 transition lines, not counted
as "new config".)

| | **before** (starter) | **after** (new rules + routing) |
|---|---|---|
| notifications in 30 min | **64** | **3** (+5 lines of the old alert dying out) |
| FIRING | 51 | 3 |
| to the pager (`severity: page`) | **51** (everything paged) | **0** in this window (fast burn fired later, see Task 2) |
| during the 15 min on 1.0.0 (healthy) | 16 (search noise) | **1** — `CheckoutErrorBudgetSlowBurn`: a **real** finding (the budget burnt by the first 1.1.0 run at 13:11–13:26 was still in the 30m/6h windows) |
| during the 15 min on 1.1.0 | 48 | 2 (one per service: payments 10.8 %, shop 3.8 %), each once |
| repeats of the same alert | every 1 min | none (repeat 4h / 1h) |
| text | `errors!!!` | service, value, threshold, window, runbook link |
| search 0.5 % noise | 21 FIRING + 13 RESOLVED | **0** |

![Prometheus alerts after the fix](screenshots/task3-after-prometheus-alerts.png)
![Alertmanager after the fix](screenshots/task3-after-alertmanager.png)

### Explain

**What is alert fatigue and why is it dangerous?**
Alert fatigue is what happens to people who receive many alerts that do not need action: they stop reading
them, mute the channel, add filters, acknowledge without looking. It is dangerous because the alerting system
is then **effectively off** — but everybody believes it is on. Here the real incident (checkout failing for
every unionpay customer) arrived as notification #17 in a stream that had already shown 16 meaningless ones,
in a muted channel, with the same text `errors!!!` as the noise. The signal is drowned; MTTD grows from
minutes to "when customers call support". It also burns out the on-call people.

**What makes an alert actionable?**
1. It reflects **user impact or imminent impact** (a ratio/SLO burn, not "an error happened").
2. It requires a **human decision now** (otherwise it is a ticket or a dashboard, not a page).
3. It is **specific**: which service, what value vs threshold, since when (`summary` with the number).
4. It says **what to do**: `runbook_url` with queries and the first mitigation (roll back).
5. It is **deduplicated and stable**: one notification per problem (`group_by`), `for:` against flapping,
   sensible `repeat_interval`, routed by severity to the right channel.
If an alert fires and the correct reaction is "ignore it", the alert is wrong and must be changed or deleted.

**Why does a single 500 on `/api/search` not deserve a page?**
Because it is not a problem a human can or should fix at night: search has a background error rate of ~0.5 %
(`random() < 0.005` in the black box), the client can just retry, and one error out of thousands of requests
does not hurt any SLO. Paging is expensive (wakes a person); it must be reserved for **sustained, user-visible
degradation** — e.g. the error ratio is above the budget for minutes, or the error budget burns 14× too fast.
A single error is a data point for a dashboard; a *ratio over time* is a signal.

---

## Task 4 — Follow one checkout across two services

Raw output: [`evidence/task4.txt`](evidence/task4.txt). Payments 1.1.0 was deployed at 13:11:42.

### 4.1 A failing checkout in shop's logs

```logql
{service="shop"} | json | status=502
```

```json
{"ts": "2026-11-23T13:11:55.699+00:00", "level": "ERROR", "service": "shop", "version": "1.0.0", "msg": "request",
 "request_id": "8a3cc098003f457d", "method": "POST", "path": "/api/checkout", "status": 502, "duration_ms": 70.5,
 "card": "unionpay", "upstream_status": 500}
```

![shop 502](screenshots/task4-shop-502.png)

### 4.2 All lines of that request, from both services, with one query

```logql
{service=~"shop|payments"} |= "8a3cc098003f457d"
```

```
13:11:55.698 [payments] {"level": "ERROR", "service": "payments", "version": "1.1.0",
                         "msg": "currency KZT not supported by the new unionpay client", "request_id": "8a3cc098003f457d"}
13:11:55.698 [payments] {"level": "ERROR", "service": "payments", "version": "1.1.0", "msg": "request",
                         "request_id": "8a3cc098003f457d", "path": "/api/pay", "status": 500, "duration_ms": 67.7,
                         "card": "unionpay", "amount": 44756, "card_number": "8557547396308977"}
13:11:55.700 [shop]     {"level": "ERROR", "service": "shop", "version": "1.0.0", "msg": "request",
                         "request_id": "8a3cc098003f457d", "path": "/api/checkout", "status": 502, "duration_ms": 70.5,
                         "card": "unionpay", "upstream_status": 500}
```

Read bottom-up it is the whole story: shop answered **502** because payments answered **500**, and payments
answered 500 because **its new (1.1.0) unionpay client does not support KZT**.
(And — a side finding — payments 1.1.0 writes the **full card number** into the log.)

![one request id, two services](screenshots/task4-request-id-both-services.png)

### 4.3 My own request with a chosen ID

```bash
curl -si -X POST localhost:8000/api/checkout -H 'X-Request-ID: lab-megazhaba-1' \
  -H 'Content-Type: application/json' -d '{"card":"unionpay","amount":1000,"card_number":"4000000000000000"}'
```

```
HTTP/1.1 502 BAD GATEWAY
X-Request-ID: lab-megazhaba-1
{"error":"payment failed","order":"failed"}
```

```logql
{service=~"shop|payments"} |= "lab-megazhaba-1"
```

```
13:12:09.152 [payments] ... "msg": "currency KZT not supported by the new unionpay client", "request_id": "lab-megazhaba-1"
13:12:09.152 [payments] ... "msg": "request", "request_id": "lab-megazhaba-1", "path": "/api/pay", "status": 500, ...
13:12:09.154 [shop]     ... "msg": "request", "request_id": "lab-megazhaba-1", "path": "/api/checkout", "status": 502, ...
```

![own request id](screenshots/task4-own-request-id.png)

### 4.4 Where the ID is passed on — and what breaks without it

`app/app.py`:

```python
39:    g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]   # take it, or make a new one
51:    response.headers["X-Request-ID"] = g.request_id                                 # give it back to the caller
86:    req = urllib.request.Request(f"{PAYMENTS_URL}/api/pay", data=json.dumps(order).encode(),
87:                                 headers={"Content-Type": "application/json",
88:                                          "X-Request-ID": g.request_id})  # pass it on!   <-- this line
```

Line 88 propagates the ID from shop to payments. Without it, payments' line 39 would generate a **new
random ID**. I checked this by calling payments without the header (as shop would without line 88):

```bash
docker compose exec -T shop python -c '... urllib.request.Request("http://payments:8000/api/pay", ..., headers={"Content-Type": "application/json"}) ...'
# payments answered X-Request-ID: 5f0bd1a2ea3b4b0b   <- an ID nobody upstream knows
```

What would break: the query in 4.2 would return **only the shop line**. The payments lines (with the actual
error message "currency KZT not supported") would exist, but nothing would link them to the customer's
`request_id` — you would have to guess by timestamp and card type, which under ~3 req/s and several
concurrent failures is unreliable. The customer's screenshot (with the ID from the response header) would lead
only to "502 payment failed" — the *symptom*, never the *cause*.

### 4.5 Why `service` is a Loki label but `request_id` is not

```bash
curl -s localhost:3100/loki/api/v1/labels
{"status":"success","data":["service","service_name"]}
curl -s localhost:3100/loki/api/v1/label/service/values
{"status":"success","data":["alertmanager","alloy","grafana","loki","payments","prometheus","shop","webhook"]}
```

Loki indexes **only labels**; every unique label combination is a separate **stream** (its own chunks and index
entries). `service` has 8 values — 8 streams, small index, and `{service="shop"}` immediately selects the right
chunks. `request_id` is unique **per request**: in 15 minutes shop alone logged ≈ 3 400 of them. As a label it
would create a new stream for each request (1-line chunks, huge index, slow ingestion and queries) — the
cardinality explosion. Loki even refused to do it inside a query:

```
count(sum by (request_id) (count_over_time({service="shop"} | json [15m])))
→ maximum number of series (500) reached for a single query; consider reducing query cardinality ...
```

So the rule is: **labels = few values that you select by** (service, env, level at most);
**high-cardinality values stay in the log line** and are found with a line filter `|= "…"` or
`| json | request_id="…"` *after* the label selector has narrowed the search.

### Explain

**How does a `request_id` turn logs from two services into one story?**
Each service only sees its own half: shop knows the customer and the 502, payments knows the real error.
The `request_id` is a **correlation key** generated once at the edge (or taken from the client), returned to the
customer in `X-Request-ID`, and carried in every downstream call and every log line. One `|=` filter then joins
the halves into a timeline: request → payments error → payments 500 → shop 502. It works across any number of
services as long as **every hop passes it on**.

**What would a trace add?**
A trace (OpenTelemetry/Tempo/Jaeger) is the same correlation key made structural: a `trace_id` plus a **span**
per operation with parent→child links, start time and duration. On top of the log join it gives:
* **timing breakdown** — of shop's 70.5 ms, 67.7 ms were spent waiting for payments (a waterfall view),
  impossible to see reliably from two log timestamps;
* the **call tree** (fan-out, retries, parallel calls), not just a flat list of lines;
* **automatic propagation** (W3C `traceparent`) by instrumentation libraries — no hand-written line 88 to forget;
* links from metrics to examples (**exemplars**: click a p95 spike → open a slow trace) and from traces to logs.
Logs still keep the details (error text, business fields); traces show **where the time and the failure** are in the chain.

---

## Task 5 — The dashboard, as code

Dashboard **ShopLab — RED** (uid `shoplab-red`) lives in [`dashboards/shoplab.json`](dashboards/shoplab.json)
and is loaded by the file provider (`monitoring/grafana/dashboards/provider.yml` → folder **lab14**).

```
┌──────────── RED — on-call: is something broken right now, and where? ─────────────┐
│ Request rate by service/route │ 5xx error ratio by service │ p95 (+p50) by route   │
│ req/s                         │ percentunit                │ s                     │
├──────── SLO — owner / business: are we keeping the promise? ──────────────────────┤
│ Checkout burn rate 5m/30m/1h/6h, lines at 6 and 14.4 │ Success ratio 1h │ Failed 1h│
├──────── Logs — engineer debugging: what exactly fails? ───────────────────────────┤
│ {service=~"shop|payments"} | json | level="ERROR"                                  │
└────────────────────────────────────────────────────────────────────────────────────┘
```

| # | panel | query | unit |
|---|---|---|---|
| 1 | Request rate by service / route | `sum by (job, route) (rate(http_requests_total[1m]))` | `reqps` |
| 2 | 5xx error ratio by service | `sum by (job) (rate(http_requests_total{status=~"5.."}[5m])) / sum by (job) (rate(http_requests_total[5m]))` | `percentunit` |
| 3 | p95 latency by route | `histogram_quantile(0.95, sum by (job, route, le) (rate(http_request_duration_seconds_bucket[5m])))` (+ p50) | `s` |
| 4 | Checkout burn rate | `slo:checkout_burn_rate:1h`, `slo:checkout_burn_rate:5m`, `…ratio_rate6h / 0.005`, `…ratio_rate30m / 0.005`; thresholds **6** (orange) and **14.4** (red) drawn as `line+area` | `none` |
| 5 | Errors in logs (Loki) | `{service=~"shop\|payments"} \| json \| level="ERROR"` | — |
| 6 | Checkout success ratio (1h) | `1 - slo:checkout_errors:ratio_rate1h` (red below 99.5 %) | `percentunit` |
| 7 | Failed checkouts (last 1h) | `sum(increase(http_requests_total{job="shop",route="/api/checkout",status=~"5.."}[1h])) or vector(0)` | `none` |

All time-series panels have `min: 0` (y-axis from 0), table legends with *last* and *max*.

![ShopLab — RED during the Task 2 run](screenshots/task5-dashboard.png)

What the screenshot (14:07, payments 1.1.0) shows: rate is normal; the 5xx ratio of payments ~9–15 % and shop
~3–5 % with a gap at 13:27–13:41 (1.0.0); p95 search ~1.5 s all the time (Task 1); the 1h burn rate has just crossed
the red 14.4 line (the page at 14:05); 92.4 % of checkouts succeeded in the last hour (314 failed); the logs panel
shows the full story of each failure (shop 502 ← payments 500 ← "currency KZT not supported by the new unionpay
client") — and full card numbers (a second problem).

**Proof that it loads by itself after `docker compose down && docker compose up -d`** (done at 15:05, after all other
evidence was collected — [`evidence/task5-reload.txt`](evidence/task5-reload.txt)):

```
$ docker compose down
 Network shoplab_default Removed
$ docker compose up -d
$ curl -s 'localhost:3000/api/search?query=ShopLab'
[{"uid":"shoplab-red","title":"ShopLab — RED", ..., "folderTitle":"lab14", ...}]
$ curl -s localhost:3000/api/dashboards/uid/shoplab-red     # title, panels (incl. 3 rows), provisioned?
ShopLab — RED 10 provisioned= True shoplab.json
```

The final state during the Final Challenge (14:25–15:03) — the outage is the 5m burn-rate spike to ~98:

![dashboard during the final challenge](screenshots/final-dashboard.png)

### Explain

**Why keep dashboards in git instead of only in Grafana?**
* **Reproducible / disaster-proof:** Grafana here has no persistent volume — `docker compose down` deletes every
  dashboard clicked together in the UI. From git it comes back automatically, identical, on every environment
  (laptop, staging, prod, a new cluster).
* **Review and history:** a change of a query or threshold goes through a pull request; `git log`/`git blame`
  show who changed the burn-rate line and why; a broken dashboard can be reverted.
* **Consistency with alerts:** the panels use the **same recording rules** (`slo:checkout_burn_rate:1h`) and
  the same thresholds (6, 14.4) as `rules.yml` in the same repo — they cannot silently drift apart.
* **Reuse and automation:** templating, generating from code (the JSON here was generated by a script),
  linking from runbooks to a stable `uid`.

**Who is each row of the dashboard for?**
* **Row 1 — RED (on-call engineer, SRE):** "is something broken *right now*, and *where*?" — rate, errors,
  duration per service/route. First screen during an incident; it showed shop vs payments and search latency.
* **Row 2 — SLO (service owner, product/business, management):** "are we keeping the promise to customers and how
  much budget is left?" — burn rate with page/ticket lines, success ratio, failed checkouts. Used for
  prioritisation (features vs reliability) and to judge incident impact.
* **Row 3 — Logs (the engineer debugging / developer):** "*what exactly* fails and why?" — error lines with
  `request_id`, card, upstream status and the error message, one click from the metrics above.

---

## Final Challenge

See [`POSTMORTEM.md`](POSTMORTEM.md).
