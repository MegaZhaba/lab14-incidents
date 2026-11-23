# Runbook: CheckoutErrorBudgetFastBurn / CheckoutErrorBudgetSlowBurn

**SLO:** 99.5 % of `POST /api/checkout` requests succeed (non-5xx), measured over 30 days.
**Error budget:** 0.5 % of checkouts = **216 minutes** of full outage per 30 days.

| Alert | Condition | Severity | Meaning |
|---|---|---|---|
| `CheckoutErrorBudgetFastBurn` | burn rate > 14.4 over **1h and 5m** | `page` | 2 % of the monthly budget gone in 1 hour; the whole budget in ~2 days |
| `CheckoutErrorBudgetSlowBurn` | burn rate > 6 over **6h and 30m** | `ticket` | 5 % of the budget gone in 6 hours; the whole budget in ~5 days |

`burn rate = checkout error ratio / 0.005`

## 1. Confirm (1 min)

```promql
slo:checkout_burn_rate:5m                      # still burning right now?
slo:checkout_burn_rate:1h
sum by (job, route, status) (rate(http_requests_total{status=~"5.."}[5m]))
```

Dashboard: Grafana → lab14 → **ShopLab — RED**, row *SLO*.

## 2. Find who causes it (shop answers 502 when payments fails)

```promql
sum by (job, status) (rate(http_requests_total{route=~"/api/checkout|/api/pay", status=~"5.."}[5m]))
up{job="payments"}
changes(process_start_time_seconds{job="payments"}[1h])   # was there a deploy/restart?
```

```logql
{service="shop"} | json | status=502 | line_format "{{.request_id}} card={{.card}} upstream={{.upstream_status}}{{.upstream_error}}"
{service="payments"} | json | level="ERROR" | msg != "request"
sum by (card) (count_over_time({service="payments"} | json | status >= 500 [10m]))
```

* `upstream_status=500` → payments answers with errors → look at payments logs, its version (`{service="payments"} | json | line_format "{{.version}}"`).
* `upstream_error=...` → payments unreachable → see `TargetDown`, `docker compose ps payments`.

## 3. Mitigate (first stop the bleeding, debug later)

* A deploy of payments happened recently → **roll back**: `docker compose up -d payments` (default 1.0.0).
* Payments down → `docker compose start payments` / `docker compose logs payments`.
* Tell support which customers are affected (e.g. one card type).

## 4. Verify

`slo:checkout_burn_rate:5m` back to ~0 within 5 minutes; the alert resolves (the 1h window keeps it high for a while — that is expected, the 5m window makes it resolve).

## 5. Afterwards

Write a postmortem if > 5 % of the monthly budget was spent (`increase(...)` over the incident window).
