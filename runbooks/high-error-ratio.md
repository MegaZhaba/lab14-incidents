# Runbook: HighErrorRatio

**Fires when** more than **2 %** of a service's requests return 5xx for **5 minutes**, and the service gets
at least 0.1 req/s (an idle service with 1 error out of 2 requests does not count).
**Severity:** `ticket` — the user-facing promise is guarded by the checkout SLO alerts (`page`);
this one tells the owning team that their service is unhealthy.

## Check

```promql
sum by (job) (rate(http_requests_total{status=~"5.."}[5m])) / sum by (job) (rate(http_requests_total[5m]))
sum by (job, route, status) (rate(http_requests_total{status=~"5.."}[5m]))
```

```logql
{service="<job>"} | json | level="ERROR"
sum by (path, status) (count_over_time({service="<job>"} | json | status >= 500 [10m]))
```

## Typical causes

| Pattern | Likely cause | Action |
|---|---|---|
| `shop` 502 on `/api/checkout` + `payments` 500 on `/api/pay` | payments bug (e.g. after a release) | roll back payments, see `checkout-slo.md` |
| `shop` 502 with `upstream_error` in logs | payments unreachable | see `target-down.md` |
| `shop` 500 on `/api/search` at ~0.5 % | known background noise — will not reach 2 % | nothing |

## Escalate

If the ratio keeps growing or checkout burn-rate alerts fire too — treat it as an incident.
