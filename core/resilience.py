"""Failure handling shared by every network and state path.

The tower's weakest point is not strategy, it is what happens when a call fails.
Before this module:

* `_req` had no retry, so a single blip lost an order or a whole bot's pass;
* HTTP failures came back as a *dict* while callers iterated the result as a *list*,
  so one timeout crashed `sync_protection` outright;
* an unreadable positions list silently bypassed the position cap, which is the one
  check that stops 90 bots deploying 90x size at a single tick;
* empty price data raised `IndexError` from `_eval` despite its "never raises"
  docstring, killing the bot mid-loop.

Design rules here:

1. **A read failure is never fatal.** Callers get `[]` plus a recorded error.
2. **A transient failure is retried** with backoff and jitter; a permanent one
   (4xx) is not.
3. **A broken dependency trips a circuit breaker** so a dead broker fails the pass
   quickly instead of stalling it for minutes on every bot.
4. **Nothing is silently swallowed** — every degraded path is countable, because an
   invisible fallback is how the naked-crypto-positions bug survived.
"""
import os
import random
import time

# --- tunables (env-overridable so tests can compress them) -------------------
RETRIES = int(os.environ.get("TOWER_HTTP_RETRIES", "4"))
BACKOFF = float(os.environ.get("TOWER_HTTP_BACKOFF", "0.6"))     # seconds, doubled
MAX_BACKOFF = float(os.environ.get("TOWER_HTTP_MAX_BACKOFF", "8"))
BREAKER_THRESHOLD = int(os.environ.get("TOWER_BREAKER_THRESHOLD", "8"))
BREAKER_COOLDOWN = float(os.environ.get("TOWER_BREAKER_COOLDOWN", "60"))

# status codes worth retrying: rate limit, and every server-side fault
TRANSIENT = frozenset({408, 425, 429, 500, 502, 503, 504})


class Breaker:
    """Trip after N consecutive infrastructure failures, recover after a cooldown.

    Scoped per process on purpose: a fresh cron pass starts closed, so the breaker
    can never leave the tower permanently unable to trade.
    """

    def __init__(self, threshold=BREAKER_THRESHOLD, cooldown=BREAKER_COOLDOWN):
        self.threshold = threshold
        self.cooldown = cooldown
        self.fails = 0
        self.opened_at = 0.0
        self.trips = 0

    def is_open(self):
        if not self.opened_at:
            return False
        if time.time() - self.opened_at >= self.cooldown:
            self.reset()          # half-open: let the next call through
            return False
        return True

    def record(self, ok):
        if ok:
            self.reset()
        else:
            self.fails += 1
            if self.fails >= self.threshold and not self.opened_at:
                self.opened_at = time.time()
                self.trips += 1

    def reset(self):
        self.fails = 0
        self.opened_at = 0.0

    def __repr__(self):
        return (f"Breaker(fails={self.fails}, open={bool(self.opened_at)}, "
                f"trips={self.trips})")


BREAKER = Breaker()


class Degraded:
    """Counts degraded reads so a pass can report them instead of hiding them."""

    def __init__(self):
        self.events = []

    def record(self, what, detail):
        self.events.append({"what": what, "detail": str(detail)[:160]})

    def take(self):
        out = self.events
        self.events = []
        return out

    def __len__(self):
        return len(self.events)


DEGRADED = Degraded()


def is_transient(status):
    return status in TRANSIENT


def backoff_delay(attempt, retry_after=None):
    """Exponential backoff with full jitter, so 90 bots do not retry in lockstep."""
    if retry_after:
        try:
            return min(float(retry_after), MAX_BACKOFF)
        except (TypeError, ValueError):
            pass
    return min(BACKOFF * (2 ** attempt), MAX_BACKOFF) * (0.5 + random.random() / 2)


def as_list(value, what="list", default=None):
    """Coerce a broker read into a list, whatever came back.

    Returns `default` (an empty list) for error dicts, None and malformed shapes,
    recording the degradation. Callers can then always iterate safely.
    """
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if "_error" in value:
            DEGRADED.record(what, f"{value.get('_error')} {value.get('_body', '')}")
        else:
            DEGRADED.record(what, f"unexpected dict keys {sorted(value)[:4]}")
        return [] if default is None else default
    DEGRADED.record(what, f"unexpected {type(value).__name__}")
    return [] if default is None else default


def ok(value):
    """True when a broker response is a real payload rather than an error dict."""
    return not (isinstance(value, dict) and "_error" in value)
