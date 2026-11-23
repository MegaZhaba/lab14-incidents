# Postmortem — Checkout failures after payments 1.1.0 and a 2-minute payments outage

| | |
|---|---|
| **Date** | 2026-11-23 (reproduced on the ShopLab stack, times in UTC) |
| **Duration** | **14:31:43 – 14:53:40 = 22 min** of customer impact (plus 1 min 50 s full checkout outage inside it) |
| **Severity** | SEV-2 — checkout partially broken for 22 min, fully broken for ~2 min |
| **Status** | Resolved (rollback to payments 1.0.0) |
| **Author / owner of actions** | MegaZhaba |
| **Blameless** | this document describes how the system allowed the failure, not who caused it |

Evidence: [`evidence/final.txt`](evidence/final.txt), [`evidence/timeline.log`](evidence/timeline.log),
[`evidence/webhook-all.log`](evidence/webhook-all.log), screenshots `screenshots/final-*.png`.

## Summary

At 14:31 payments **1.1.0** was deployed; its new unionpay client rejects the KZT currency, so **every unionpay
payment** failed with 500 and the shop answered **502 "payment failed"** to those customers (~10 % of checkouts).
At 14:46 the payments service was **stopped for ~2 minutes**, and during that time **all** checkouts failed with
"payments unreachable". The fast-burn SLO alert paged 4.5 minutes after the deploy, `TargetDown` paged during the
outage, and the rollback to 1.0.0 at 14:53 brought the error ratio back to 0.

## Impact

```promql
sum(increase(http_requests_total{job="shop",route="/api/checkout",status=~"5.."}[24m]))   @14:55  → 289
sum(increase(http_requests_total{job="shop",route="/api/checkout"}[24m]))                  @14:55  → 1665
sum(rate(http_requests_total{job="shop",route="/api/checkout"}[1h]))                                → 1.12 checkouts/s
```

| | value |
|---|---|
| failed checkouts | **289 of 1 665 (17.4 %)** — all as HTTP 502 from the shop |
| … caused by the unionpay/KZT bug (14:31:46 – 14:53:30) | **143** — 100 % unionpay customers (`sum by (card)` → only `unionpay`) |
| … caused by the outage "payments unreachable" (14:46:44 – 14:48:34) | **145** — **every** customer: visa 89, mastercard 42, unionpay 14 |
| duration | 22 min partial, ~1 min 50 s total |
| **error budget (30 days, 99.5 %)** | budget = 0.5 % × (1.12/s × 2 592 000 s) ≈ **14 490 failed checkouts** ≈ **216 min** of full outage. 289 failures = 289 / 1.12 / 60 ≈ **4.3 "full-outage minutes"** → **≈ 2.0 % of the monthly budget** in 22 minutes |
| for context: the whole lab day (12:56–15:03, three 1.1.0 runs) | 702 failed of 8 674 checkouts (8.1 %) → ≈ 4.8 % of the monthly budget |
| data exposure | payments 1.1.0 wrote the **full 16-digit card number** into **1 366** log lines in this window (`sum by (version) (count_over_time({service="payments"} \|~ "[0-9]{16}" \| json [24m]))` → only `version="1.1.0"`) |

## Timeline (UTC)

| time | event | evidence |
|---|---|---|
| 14:31:43 | **Deploy** payments 1.1.0 (`PAYMENTS_VERSION=1.1.0 docker compose up -d payments`) | `evidence/timeline.log`; `changes(process_start_time_seconds{job="payments"}[1h])` = 4 at 14:55 (14:21 rollback, **14:31 deploy**, 14:48 start, 14:53 rollback) |
| 14:31:46 | **First error**: payments 500, `card=unionpay`, "currency KZT not supported by the new unionpay client" | `{service="payments"} \| json \| status>=500` (first line, forward) |
| 14:33:00 | `HighErrorRatio{job="payments"}` pending | `ALERTS{alertstate="pending"}` |
| 14:34:45 | `CheckoutErrorBudgetFastBurn` pending | `ALERTS` |
| 14:35:45 | `CheckoutErrorBudgetFastBurn` **firing** | `ALERTS{alertname="CheckoutErrorBudgetFastBurn",alertstate="firing"}` |
| **14:36:12** | **First alert = first useful alert**: `/pager [FIRING] CheckoutErrorBudgetFastBurn … 15.7x too fast` | `docker compose logs -t webhook` |
| 14:38:26 / 14:39:31 | `/tickets HighErrorRatio` payments 11.1 %, shop 2.9 % | webhook |
| 14:46:44 | **Outage**: `docker compose stop payments`; first shop 502 `upstream_error: Name or service not known` | `{service="shop"} \| json \| upstream_error!=""` (first line) |
| 14:47:25 | `TargetDown{job="payments"}` firing (`up{job="payments"} == 0` at 14:47:30) | `ALERTS`, `up` |
| 14:47:51 | `/pager [FIRING] TargetDown {job: payments} :: payments is down` | webhook |
| 14:48:34 | payments started again (still 1.1.0); last "payments unreachable" line 14:48:34.7; `up` = 1 at 14:48:40 | timeline, LogQL (last line, backward) |
| 14:52:51 | `/pager [RESOLVED] TargetDown` | webhook |
| **14:53:40** | **Rollback** to payments 1.0.0 (`docker compose up -d payments`) | timeline, `changes(process_start_time_seconds…)` |
| 14:53:30 | last payments 500 (just before the old container was replaced) | LogQL (last line, backward) |
| 14:54:50 | FastBurn stops firing (5m window clean) | `ALERTS` |
| **14:56:12** | **Resolved**: `/pager [RESOLVED] CheckoutErrorBudgetFastBurn` | webhook |
| 14:58:26 / 14:59:31 | `/tickets [RESOLVED] HighErrorRatio` payments / shop | webhook |
| 15:03:00 | checkout 5xx in the last 5 min = **0**, `slo:checkout_errors:ratio_rate5m` = 0 | PromQL |

![checkout rate by status, up{payments}, firing alerts](screenshots/final-timeline.png)
![payments restarts](screenshots/final-restarts.png)
![shop logs: payments unreachable](screenshots/final-loki-unreachable.png)

## Detection

* **Which alert told us first?** `CheckoutErrorBudgetFastBurn` (page) at **14:36:12**, 4.5 min after the deploy,
  with the right summary ("15.7x too fast") and a runbook link that says "recent deploy → roll back".
  *Caveat (honest):* it was this fast only because the 1h window still contained errors from the previous 1.1.0
  run (Task 2). From a clean state, a 10 % failure gives burn ≈ 21 and needs `60 min × 14.4 / 21 ≈ 41 min`
  to page (measured in Task 2: 23.5 min with a partly "dirty" window).
* **Second useful alert:** `TargetDown{job="payments"}` (page) at 14:47:51 — it named the cause of the total outage
  directly ("payments is down"), 67 s after the stop.
* **Noise?** Almost none with the new configuration — 4 FIRING notifications for the whole incident instead of
  the ~40 `ErrorsDetected` pages the starter config produced for the same kind of incident:
  * `HighErrorRatio` for payments and shop (tickets) repeated what the SLO alert said; useful for the owning team,
    not for the pager — correct to have them as tickets.
  * `CheckoutErrorBudgetSlowBurn` was **already firing** from the earlier incident (since 13:31) and therefore did
    **not** notify again — it neither helped nor hurt, but it shows that a still-firing alert hides a *new*
    incident of the same kind.
  * The inhibition rule (TargetDown payments → mute checkout alerts) had nothing to suppress: the checkout alerts
    were already notified before the outage and their repeat interval had not elapsed.

## Root cause

1. **Bug in payments 1.1.0:** the new unionpay client does not support the KZT currency. Every unionpay payment
   returns 500; the shop maps any upstream error to 502 for the customer.
   ```promql
   sum by (job, route, status) (rate(http_requests_total{status=~"5.."}[5m]))
   # → payments /api/pay 500 (cause) and shop /api/checkout 502 (symptom); nothing on 1.0.0
   ```
   ```logql
   sum by (card) (count_over_time({service="payments"} | json | status >= 500 [24m]))   → unionpay 143, nothing else
   sum by (msg) (count_over_time({service="payments"} | json | level="ERROR" | msg != "request" [24m]))
                                                     → "currency KZT not supported by the new unionpay client" 143
   sum by (upstream_status) (count_over_time({service="shop"} | json | status=502 | upstream_status!="" [24m]))  → 500: 143
   ```
   Only 1.1.0 errors: the ratio goes to 0 after the rollback (`slo:checkout_errors:ratio_rate5m` = 0 at 15:03).
2. **Single point of failure:** payments runs as one container with no redundancy; while it was stopped
   (14:46:44–14:48:34) the shop could not resolve `payments` and failed **all** checkouts (145, all card types):
   ```logql
   sum by (card) (count_over_time({service="shop"} | json | upstream_error!="" [24m]))   → visa 89, mastercard 42, unionpay 14
   ```
   ```promql
   up{job="payments"}   # 0 at 14:47:30
   ```
   After the restart the service came back on the same broken 1.1.0 — the restart fixed the outage, not the bug.

**How the system allowed it:** the release went to 100 % of traffic at once, with no test for the unionpay/KZT
combination (10 % of our customers), no canary comparing error ratios of the old and new version, and no automatic
rollback on SLO burn. The same release also started logging full card numbers — there is no log-redaction guard
or check in CI that would have caught it.

## What went well

* The SLO burn-rate page fired within 4.5 min, with the burn rate in the text and a runbook pointing at "roll back".
* `TargetDown` immediately identified the cause of the full outage.
* One query by `request_id` and one `sum by (card)` LogQL query gave the root cause (unionpay + KZT message) in
  minutes; metrics showed who **causes** (payments 500) and who **returns** (shop 502) the errors.
* Rollback is a single command and was effective within seconds; the error ratio went to 0.
* No alert storm: 4 FIRING notifications for the whole incident (starter config: one page per label combination every minute).

## What went badly

* 22 minutes of failing unionpay checkouts before the rollback — detection was fast, mitigation was not automatic.
* On a clean 1h window the page would have come only after ~40 min — the fast-burn alert is slow for a 10 % partial failure.
* The fast-burn alert **flapped** earlier the same day (resolved 14:15, re-fired 14:18) because the 5m window is
  noisy at ~1 checkout/s.
* A still-firing slow-burn alert from the earlier incident hid the new one (no new notification).
* Stopping payments caused a full checkout outage: one instance, no retries, no queue/fallback.
* Card numbers were written to logs and are now stored in Loki for 7 days (`retention_period: 168h`).

## Action items

| # | action | type | owner | priority |
|---|---|---|---|---|
| 1 | **Canary release for payments** (from week 12): send 5–10 % of traffic to the new version and compare its 5xx ratio with the old one per `version`; block promotion if it is higher | **prevent** | MegaZhaba | P1 |
| 2 | **Contract/integration test** for every card type × currency (incl. `unionpay` + `KZT`) in the payments CI pipeline | **prevent** | MegaZhaba | P1 |
| 3 | **Log redaction**: payments logs only the last 4 digits of the card number; CI test fails on `[0-9]{16}` in log output; delete already-stored lines from Loki (delete API / shorter retention for payments) | **prevent** | MegaZhaba | P1 |
| 4 | **Deploy-aware alert**: `5xx ratio by version` of payments > 2 % for 3 min within 30 min after a deploy (`changes(process_start_time_seconds[30m]) > 0`) → page; closes the 40-minute gap of the 1h burn window for partial failures | **detect** | MegaZhaba | P2 |
| 5 | Add `keep_firing_for: 5m` (or a 10m short window) to `CheckoutErrorBudgetFastBurn` to stop flapping at low traffic | **detect** | MegaZhaba | P2 |
| 6 | **Automatic rollback** of payments when `CheckoutErrorBudgetFastBurn` fires within 1 h of a payments deploy | **mitigate** | MegaZhaba | P2 |
| 7 | Run payments with ≥ 2 replicas + a retry with backoff in shop (only for connection errors), so a single stopped instance does not fail all checkouts | **mitigate** | MegaZhaba | P2 |
| 8 | Add a `version` label/series to the dashboard (`sum by (version)` from logs, or a `build_info` metric) so deploys are visible as annotations | **detect** | MegaZhaba | P3 |
