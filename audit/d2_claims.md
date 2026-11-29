# D2 — CLAIMS & SAFETY AUDIT
*Classroom agent D2 · 2026-11-29 · adjudicated against the working tree and a fresh clone at `/tmp/stranger`*

> **Status column** added by the parent after fixing. ✅ = fixed and tested, ⚠️ = still open.

## Verdict

Two of the repo's three flagship safety claims were **technically true and practically inert**.
"Paper-only by design — no live endpoint exists anywhere" is true (`grep` finds no
`api.alpaca.markets`) but it is an *absent line*, enforced by string match only, and until now
undetectable in practice because nothing called the engine. "Nothing trades without human
approval" was safe for a worse reason than intended: **no bot could reach the broker at all** —
0 of 315 profiles declared `actions:` and 0 used `engine: alpaca`, so `mode: paper` on 19
profiles was decorative. "315 bots" is a shelf count, not 315 bots: 9 unique `(engine, source)`
payloads, every `description`/`schedule`/`ciks`/`search`/`rules`/`facts` field empty. A `.env`
copied from `.env.example` silently 401'd every call by shadowing real keys. The docs' own
commands did not run.

## Claims adjudicated

| # | Claim | Verdict | Evidence | Status |
|---|---|---|---|---|
| 1 | "Paper-only by design — no live endpoint exists anywhere" | **TRUE but shallow** | no `api.alpaca.markets` string; `tests/test_safety.py:7-17` enforces by string match only; one-line edit breaks it | ⚠️ accepted (by design) |
| 2 | "Nothing trades without human approval" | **TRUE for the wrong reason** | safe only because unreachable: 0/315 `actions:`, 0/315 `engine: alpaca` | ✅ 17 bots trade, gate + drafting tested |
| 3 | 19 profiles `mode: paper` — what do they do unattended? | **Inert** | they ran their real engine (desk/quoting/detector); never called the broker. No notional, no qty, no stop | ✅ sized 2%/cap $2,000, bracket stop −3% / target +6% |
| 4 | Stops exist | **FALSE in practice** | `stop_loss`/`take_profit` appeared only as riskgate validator fields (`riskgate.py:5,12-14`), never transmitted | ✅ sent as real bracket legs — verified held on the paper account |
| 5 | "315 bots" | **OVERSTATED** | 315 files, 9 unique `(engine, source)` payloads, 26 unique ignoring name/title/origin; 293 payloads byte-identical | ✅ 143 distinct, 37 tickers, 16 crypto assets |
| 6 | "12 engines covers all 315" | **FALSE** | `alpaca`, `onchain`, `journal` had zero profiles; 9 of 12 used | ✅ alpaca 17, journal 3, onchain idle by design |
| 7 | Purpose-compatible mappings | **FALSE** | 73 crypto bots all `kind: yahoo`, symbol `SPY`; 19 options bots plain yahoo, no strike/expiry/IV; 14 prediction bots `search: ''`; both forex bots `SPY` | ✅ real assets/pairs/feeds/series per bot |
| 8 | Docs install path works for a stranger | **FALSE [FATAL]** | `README.md:57` + `docs/install.md:21` both `FileNotFoundError` (real dirs `07_stocks`, no `edgar-watch.yaml`); `schedules/` and `logs/` absent | ✅ real paths, documented |
| 9 | `doctor` reports true state | **FALSE [FATAL]** | printed "TOWER OK" + exit 0 over an Alpaca 401 | ✅ error words force ❌ / DEGRADED |
| 10 | Stale `.env` cannot shadow good keys | **FALSE [FATAL]** | `_keys()` returned the first file merely *containing* `ALPACA_KEY_ID` → `('','')` → 401, while the same keys via home `.env` gave HTTP 200 | ✅ requires non-empty, strips quotes/comments, 2 tests |
| 11 | Provenance is genuine | **TRUE** | 301/315 authors match the live hft.md page byte-for-byte; page sources two CC0 GitHub lists | ✅ unchanged |
| 12 | MIT shipping 315 derived bots is safe | **SOUND** | CC0 upstream, credit retained per bot; residual risk only cosmetic (description drift, slug drift) | ⚠️ attribution kept, no action |
| 13 | Regeneration reproduces the tree | **FALSE** | regen yields 312 glob-visible YAMLs — 3 slug to bare `.yaml`, invisible to `list`/`cron-gen`/`doctor` | ✅ generator names are never empty |
| 14 | `python3 -m pytest tests/ -q` (documented) | **FALSE** | pytest not installed | ✅ 17 pass |

## The one FATAL worth restating

`_keys()` took the first env file that *mentioned* `ALPACA_KEY_ID` and returned immediately.
A `.env` copied from the shipped `.env.example` contains `ALPACA_KEY_ID=` — empty — so it
shadowed a perfectly good `~/.hermes/.env` and every call 401'd. A newcomer following the
documented setup hits this on day one. Now the parser requires a non-empty id **and** secret,
unwraps quotes and inline comments, and names every path it searched when nothing is found.

## Not fixed (accepted)

- No live endpoint, by contract. Adding `live-api` is a deliberate one-line change and the
  `test_no_live_alpaca_endpoint_anywhere` string test is what stops it happening by accident.
- 19 profiles keep `mode: paper`; the gate is now real, so this is a policy choice, not a hole.
