# Runbook: TargetDown

**Fires when** Prometheus cannot scrape a target (`up == 0`) for 30 s. Severity `page`.
While `TargetDown{job="payments"}` fires, checkout alerts are **inhibited** in Alertmanager
(they are a consequence, not a second problem).

## Check

```promql
up
changes(process_start_time_seconds[1h])
```

```bash
docker compose ps
docker compose logs --tail 50 <service>
```

```logql
{service="shop"} | json | upstream_error != ""      # what users see while payments is down
```

## Fix

* Container stopped/crashed → `docker compose start <service>` / `docker compose up -d <service>`.
* Starts but crashes again → logs; roll back to the previous version.
* Check `slo:checkout_burn_rate:5m` afterwards.
