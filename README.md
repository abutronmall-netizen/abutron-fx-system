# Abutron FX system export

Scrubbed, secret-free copy of the Abutron FX trading platform source and configuration, exported from the production server on 16 Dec 2026 (SAST). The folder layout mirrors the server paths (`opt/...`, `etc/...`, `root/...`, `var/www/...`, `usr/local/sbin/...`).

**Private repository. Do not make public.**

## What was scrubbed
- Every value whose key looks secret (PASSWORD, PASS, TOKEN, SECRET, KEY, API, HASH, LOGIN, AUTH, COOKIE, SESSION, PHONE, ACCOUNT/ACCT, EMAIL ...) in env/config/unit/JSON files is replaced by `<REDACTED>`; key names are kept.
- 7-8 digit account numbers are masked as `<num>`, email addresses as `<email>`, the server IP as `<server-ip>`.
- Not exported at all: broker credential files, Telegram/WhatsApp sessions, SSH/TLS keys, htpasswd, sealed vault files, databases, logs, market data, backups, venvs, node_modules, Wine/MT5 terminal directories, compiled binaries.
- Because of redaction this tree documents the system and its logic; it is not directly deployable without re-supplying secrets.

## Components and the services that run them
| Path | What it is | systemd unit(s) (etc/systemd/system) |
|---|---|---|
| `opt/abutron-tg` | Telegram signal copier (eddi is the only enabled channel), sizing/zone logic | `abutron-tg-copier.service` |
| `opt/abutron-whatsapp` | Read-only WhatsApp group reader (Naardie, log only) | `abutron-whatsapp-reader.service` |
| `opt/abutron-naardie-close` | Closes copier gold trades when the Naardie "close gold in profits" message appears | `abutron-naardie-close.service` |
| `opt/abutron-research-os`, `opt/abutron-research-cycle` | Research OS (multi-timeframe planner/executor), signal generators and the research cycle (`rc/`) | `abutron-research-os*.service`, `abutron-research-cycle.service`, `abutron-rc-*.service`, `abutron-ros-*.service` |
| `opt/abutron-ic-demo-trading` | IC Markets demo trader and MQL5 EA (`mql5/AbutronICDemoTraderV1.mq5`) | `abutron-ic-demo-9310.service`, `abutron-ic-demo-9839.service` (+ `-confirm`) |
| `opt/abutron-smc`, `opt/abutron-setup-alerts` | Smart-money-concepts bot and setup alerts | `abutron-setup-alerts.service` and SMC units |
| `opt/abutron-mom-h4-gold` | MOM-H4 gold strategy | `abutron-mom-h4-gold-9310/9839.service` |
| `opt/abutron-jm-ros-3304`, `opt/abutron-ros-live` | JustMarkets / live Research OS runners | `abutron-jm-ros-3304.service`, `abutron-um-ros-9516.service` |
| `opt/abutron-learner`, `opt/abutron-ros-autolearn`, `opt/abutron-news-filter`, `opt/abutron-lot-ladder` | Learner, news calendar filter, lot ladder | `abutron-learner.service`, `abutron-news-calendar-fetch.service` |
| `opt/abutron-ultima-guard` | Guard bot for the former Ultima account (Ultima is now disconnected; kept for history only) | `abutron-ultima-guard.service` (disabled) |
| `opt/abutron-ic-scalp-paper` | Scalp paper trader | `abutron-ic-scalp-paper@.service` |
| `opt/abutron-v9-brain`, `opt/abutron-v9-native-runtime` | V9 brain and native runtime (current release sources only) | various `abutron-v9-*` units |
| `opt/abutron-research` | Research tools (quant-entry, tick-intelligence, native-evidence) | - |
| `opt/abutron-mcp`, `opt/abutron-dcmcp`, `var/lib/abutron-mcp` | MCP/ops helper services and read-only publishers | `abutron-mcp-*.service`, `abutron-apex11-*` |
| `opt/abutron-callisto-*` | Per-account Callisto configs | - |
| `opt/apex-client-portal`, `opt/apex-signup`, `opt/apex/deriv-portal`, `opt/apex/runtime`, `opt/apex-client-mt5`, `opt/apex-mt5-private`, `opt/apex-smc-shadow-v1`, `opt/apex/native-order-bridge-v*` | Client portal, signup, APEX runtime / UI, native order bridge | `abutron-apex-*.service` |
| `opt/abutron/v7`, `opt/abutron/client-mt5-template*`, `opt/abutron/deriv-*`, `opt/abutron/fpmarkets-mql-bootstrap-v1` | V7 platform, MT5 client templates (EA/config sources), Deriv observers | - |
| `var/www/abutron-v7`, `var/www/apex-landing`, `var/www/abutron-recovery` | Static web front ends (large built bundles omitted) | served by Caddy |
| `etc/abutron` | Per-service environment files (values redacted) | referenced by units |
| `etc/caddy` | Caddy reverse-proxy site config | `caddy.service` |
| `etc/systemd/system` | All Abutron/APEX units, timers and drop-ins | - |
| `root` | Helper/ops scripts (e.g. `ic-restart.sh`, the guarded IC restart script) | - |
| `usr/local/sbin` | Ops scripts invoked by units | - |

## Notes
- `/root/ABUTRON-FX-V9` and `/opt/abutron-v9-native-market-v3` are separate git repos already pushed to `abutronmall-netizen/ABUTRON-FX-V9`; they are not duplicated here.
- Dated QA/staging/release snapshot directories under `/opt` (issue*-qa, v9-fp13-p*, apex-client-mt5-handoff-*, etc.) and third-party upstream clones/vendor trees are intentionally left out.
