# lab14-incidents — ShopLab observability lab

**Variant: A** (Task 1 search latency · Task 2 checkout SLO + burn-rate alerts · Task 3 noisy alert ·
Task 4 request tracing across services · Task 5 dashboard as code) + Final Challenge.

* Report with all queries, results, screenshots and answers: [`REPORT.md`](REPORT.md) (PDF: [`REPORT.pdf`](REPORT.pdf))
* Postmortem of the reproduced night: [`POSTMORTEM.md`](POSTMORTEM.md) (PDF: [`POSTMORTEM.pdf`](POSTMORTEM.pdf))

## Start the stack

```bash
mkdir -p dashboards runbooks
docker compose up -d --build
docker compose ps                      # 9 services, all Up
docker compose logs -f webhook         # notifications appear here (/pager, /tickets)
```

| UI | URL |
|---|---|
| Prometheus | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |
| Grafana (no login, local only) | http://localhost:3000 → Dashboards → lab14 → **ShopLab — RED** |
| Loki API | http://localhost:3100 |

Release of payments:

```bash
PAYMENTS_VERSION=1.1.0 docker compose up -d payments   # deploy
docker compose up -d payments                          # roll back to 1.0.0
```

## What is in the repo

| Path | What |
|---|---|
| `compose.yaml`, `app/` | the ShopLab stack exactly as given (black box) |
| `monitoring/rules.yml` | **final** rules: checkout SLO recording rules, fast/slow burn alerts, `HighErrorRatio` (replaces `ErrorsDetected`), `TargetDown` |
| `monitoring/alertmanager.yml` | **final** routing: `severity=page → /pager`, everything else → `/tickets`, grouping, inhibition |
| `dashboards/shoplab.json` | Grafana dashboard **ShopLab — RED**, auto-provisioned |
| `runbooks/` | one runbook per alert (`runbook_url` of every alert points here) |
| `evidence/` | raw query outputs, webhook logs, timeline of deploys/rollbacks, the starter configs (`*.starter.yml`) |
| `screenshots/` | Prometheus / Alertmanager / Grafana screenshots used in the report |
| `tools/` | helpers used to produce the evidence: `q.py` (PromQL/LogQL from CLI), `shot.js`/`promshot.sh` (screenshots) |

## Validate configs

```bash
docker run --rm -v "$PWD/monitoring:/m" --entrypoint promtool prom/prometheus:v3.16.0 check rules /m/rules.yml
docker run --rm -v "$PWD/monitoring:/m" --entrypoint amtool prom/alertmanager:v0.35.0 check-config /m/alertmanager.yml
curl -X POST localhost:9090/-/reload ; curl -X POST localhost:9093/-/reload
```

## Stop

```bash
docker compose down -v
docker image rm shoplab-app:1
```
