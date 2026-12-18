"""Measure Telegram Bot API RTT and the current mihomo AUTO node."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import quote

import aiohttp
from aiogram import Bot

from config import Config
from database.models import VpnLatencySample
from database.queries import Repo
from database.vpn_database import sqlite_bundle_bytes
from utils.formatting import esc
from utils.logging import TOKEN_RE, log_extra
from utils.telegram_session import make_telegram_session
from utils.time import format_dt_compact, format_dt_full, format_dt_iso, now_utc, parse_iso, to_iso
from utils.timeouts import await_or_abandon, reset_bot_session
from utils.uptime import host_uptime_seconds

logger = logging.getLogger(__name__)

NODE_PREFIX_RE = re.compile(r"^(s\d+)\s+\|")

# Labels match mihomo-proxy subscription prefixes (s1 | …) and the names
# the proxy uses when a node is not prefixed with sN.
SUBSCRIPTION_LABELS = {
    "sub1": "VLESS / все конфиги",
    "sub2": "Shadowsocks+All",
    "sub3": "VLESS / mobile",
    "sub4": "CIDR / белые списки",
    "sub5": "SNI / белые списки",
    "black": "Чёрные списки",
    "paid": "Платная",
    "white": "Белые списки",
    "compatible": "COMPATIBLE",
}

_UNRESOLVED_SUBSCRIPTIONS = frozenset({"", "unknown", "—", "-", "неизвестно"})

_SUMMARY_EVERY = 30  # 30 × 10s ≈ 5 minutes
_GROUP_NOW_HOPS = 5


def subscription_from_node_name(name: str) -> str:
    """Subscription key stored with a sample.

    `s3 | …` stays sub3. Newer mihomo names carry the subscription in the
    text (`Платная | …`, `ЧЕРНЫЕ СПИСКИ`, `БЕЛЫЕ СПИСКИ | CIDR`) instead of
    that prefix. Those used to collapse into one `unknown` bucket.
    """
    match = NODE_PREFIX_RE.match(name)
    if match:
        return f"sub{int(match.group(1)[1:])}"
    folded = name.casefold()
    parts = [part.strip() for part in name.split("|") if part.strip()]
    part_keys = [part.casefold() for part in parts]
    if "белые списки" in folded or "white lists" in folded:
        if "sni" in part_keys:
            return "sub5"
        if "cidr" in part_keys:
            return "sub4"
        return "white"
    if "черные списки" in folded or "black lists" in folded:
        return "black"
    head = part_keys[0] if part_keys else ""
    if head == "платная":
        return "paid"
    if head == "compatible":
        return "compatible"
    if parts:
        return "name:" + parts[0]
    return "unknown"


def parse_node(now: str | None) -> tuple[str | None, str | None]:
    """Return (node_name, subscription like sub3) from mihomo AUTO.now."""
    if not now or not str(now).strip():
        return None, None
    name = str(now).strip()
    return name, subscription_from_node_name(name)


def effective_subscription(subscription: str | None, node_name: str | None) -> str | None:
    """Subscription to show. Old rows kept the node name and stored `unknown`."""
    if subscription and subscription not in _UNRESOLVED_SUBSCRIPTIONS:
        return subscription
    if node_name and str(node_name).strip():
        return subscription_from_node_name(str(node_name).strip())
    return None


def subscription_label(subscription: str | None) -> str:
    if not subscription or subscription in _UNRESOLVED_SUBSCRIPTIONS:
        return "неизвестно"
    if subscription.startswith("name:"):
        return subscription[5:] or "неизвестно"
    return SUBSCRIPTION_LABELS.get(subscription, subscription)


def _iso_to_dt(value: str | None):
    if not value:
        return None
    try:
        return parse_iso(value)
    except ValueError:
        return None


def format_vpn_log(samples: list[dict], start: str, end: str, tz_name: str = "UTC") -> str:
    ok = sum(1 for sample in samples if sample.get("ok") in (True, 1))
    fail = len(samples) - ok
    start_dt = _iso_to_dt(start)
    end_dt = _iso_to_dt(end)
    start_human = format_dt_full(start_dt, tz_name) if start_dt else start
    end_human = format_dt_full(end_dt, tz_name) if end_dt else end
    rows: list[tuple[str, ...]] = []
    for sample in samples:
        raw = str(sample.get("measured_at") or "—")
        measured = _iso_to_dt(raw if raw != "—" else None)
        human = format_dt_compact(measured, tz_name) if measured else "—"
        status = "ok" if sample.get("ok") in (True, 1) else "FAIL"
        ms = sample.get("latency_ms")
        ms_s = f"{ms}ms" if ms is not None else "—"
        error = str(sample.get("error") or "—")
        node = str(sample.get("node_name") or "—")
        sub = subscription_label(effective_subscription(sample.get("subscription"), sample.get("node_name")))
        rows.append((human, status, ms_s, error, node, sub, raw))
    headers = ("время", "статус", "пинг", "ошибка", "нода", "подписка", "ISO")
    widths = [len(title) for title in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    widths[0] = max(widths[0], 19)
    right_align = {2}

    def fmt(cells: tuple[str, ...]) -> str:
        parts = []
        for i, cell in enumerate(cells):
            parts.append(f"{cell:>{widths[i]}}" if i in right_align else f"{cell:<{widths[i]}}")
        return "  ".join(parts)

    lines = [
        f"VPN logs  {start_human} — {end_human}  ({tz_name})",
        f"ISO  {start} .. {end}",
        f"samples: {len(samples)}  ok: {ok}  fail: {fail}",
        "",
        fmt(headers),
    ]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines) + "\n"


def vpn_samples_as_dicts(samples: list[VpnLatencySample]) -> list[dict]:
    result: list[dict] = []
    for sample in samples:
        result.append(
            {
                "measured_at": sample.measured_at,
                "ok": bool(sample.ok),
                "latency_ms": sample.latency_ms,
                "node_name": sample.node_name,
                "subscription": sample.subscription,
                "error": sample.error,
            }
        )
    return result


def sanitize_error(exc: BaseException) -> str:
    text = TOKEN_RE.sub("***", f"{type(exc).__name__}: {exc}")
    return text[:300]


def format_byte_size(n: int) -> str:
    mb = n / (1024 * 1024)
    if mb >= 10:
        return f"{mb:.0f} МБ"
    if mb >= 1:
        return f"{mb:.1f} МБ"
    kb = n / 1024
    if kb >= 1:
        return f"{kb:.0f} КБ"
    return f"{n} Б"


def make_probe_bot(config: Config) -> Bot:
    """Separate Bot/session for getMe probes so a hung ping cannot kill polling."""
    session = make_telegram_session(
        config.effective_telegram_proxy_url,
        float(config.vpn_monitor_timeout_seconds),
    )
    return Bot(token=config.bot_token, session=session)


async def measure_bot_latency(bot: Bot, timeout: float) -> tuple[bool, int, str | None]:
    started = time.monotonic()
    try:
        await await_or_abandon(bot.get_me(), timeout, name="bot.get_me")
        latency_ms = int((time.monotonic() - started) * 1000)
        return True, latency_ms, None
    except TimeoutError:
        latency_ms = int((time.monotonic() - started) * 1000)
        await reset_bot_session(bot)
        return False, latency_ms, "timeout"
    except Exception as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return False, latency_ms, sanitize_error(exc)


async def _mihomo_proxy_payload(
    session: aiohttp.ClientSession, base: str, headers: dict[str, str], name: str
) -> tuple[dict | None, str | None]:
    url = f"{base}/proxies/{quote(name, safe='')}"
    async with session.get(url, headers=headers) as resp:
        if resp.status == 401:
            return None, "mihomo_unauthorized"
        if resp.status != 200:
            return None, f"mihomo_http_{resp.status}"
        data = await resp.json(content_type=None)
    if not isinstance(data, dict):
        return None, "mihomo_no_now"
    return data, None


async def fetch_auto_now(config: Config) -> tuple[str | None, str | None]:
    """Current AUTO node from mihomo. Second value is an error, not a subscription.

    Follows nested groups (AUTO → FAST/BACKUP → leaf) so the sample stores the node,
    not the inner group name.
    """
    if not config.use_proxy:
        return None, None
    if not config.mihomo_api_secret:
        return None, "mihomo_secret_missing"
    base = config.mihomo_api_url.rstrip("/")
    name = config.mihomo_proxy_group.strip()
    timeout = aiohttp.ClientTimeout(total=3)
    headers = {"Authorization": f"Bearer {config.mihomo_api_secret}"}
    last_now: str | None = None
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for _ in range(_GROUP_NOW_HOPS):
                data, error = await _mihomo_proxy_payload(session, base, headers, name)
                if error:
                    return (last_now, None) if last_now else (None, error)
                now = data.get("now")
                if not isinstance(now, str) or not now.strip():
                    return (last_now, None) if last_now else (None, "mihomo_no_now")
                last_now = now.strip()
                if last_now == name or not isinstance(data.get("all"), list):
                    return last_now, None
                name = last_now
    except asyncio.TimeoutError:
        return None, "mihomo_timeout"
    except aiohttp.ClientError as exc:
        return None, f"mihomo_unreachable:{type(exc).__name__}"
    except Exception as exc:
        return None, sanitize_error(exc)
    return last_now, None


def _probe_timed_out(error: str | None) -> bool:
    if not error:
        return False
    return any(part == "timeout" for part in error.split("; "))


class VpnMonitor:
    def __init__(self, config: Config, probe_bot: Bot | None = None) -> None:
        self.config = config
        self._probe_bot = probe_bot
        self._ticks = 0
        self._ok = 0
        self._fail = 0
        self._latencies: list[int] = []
        self._attempt = 0
        self._recorded_attempt = 0
        self._open: dict | None = None
        self._record_lock = asyncio.Lock()

    def _probe(self, bot: Bot) -> Bot:
        return self._probe_bot if self._probe_bot is not None else bot

    async def reset_probe(self) -> None:
        """Replace the probe Bot so the next tick does not reuse a hung SOCKS session."""
        old = self._probe_bot
        self._probe_bot = make_probe_bot(self.config)
        if old is not None:
            await reset_bot_session(old)

    def _start_attempt(self) -> int:
        self._attempt += 1
        return self._attempt

    async def _commit(self, attempt: int, repo: Repo, sample: dict) -> bool:
        async with self._record_lock:
            if attempt <= self._recorded_attempt:
                return False
            await repo.insert_vpn_sample(
                sample["measured_at"],
                sample["ok"],
                sample["latency_ms"],
                sample["node_name"],
                sample["subscription"],
                sample["error"],
                host_uptime_seconds(),
            )
            self._recorded_attempt = attempt
            self._ticks += 1
            if sample["ok"]:
                self._ok += 1
                if sample["latency_ms"] is not None:
                    self._latencies.append(sample["latency_ms"])
            else:
                self._fail += 1
            self._flush_summary()
        if _probe_timed_out(sample.get("error")):
            waited = (sample.get("latency_ms") or 0) / 1000
            logger.warning("VPN probe failed: no answer after %.1fs", waited)
        return True

    async def commit_timeout(self, repo: Repo, waited_s: float) -> None:
        """Store the open attempt as a failure when the whole tick is abandoned."""
        open_attempt = self._open
        if not open_attempt:
            return
        snapshot = dict(open_attempt)
        parts = [part for part in (snapshot.get("mihomo_error"), "timeout") if part]
        await self._commit(
            int(snapshot["attempt"]),
            repo,
            {
                "measured_at": snapshot["measured_at"],
                "ok": False,
                "latency_ms": int(waited_s * 1000),
                "node_name": snapshot.get("node_name"),
                "subscription": snapshot.get("subscription"),
                "error": "; ".join(parts),
            },
        )

    def _flush_summary(self) -> None:
        if self._ticks % _SUMMARY_EVERY != 0:
            return
        avg = round(sum(self._latencies) / len(self._latencies)) if self._latencies else None
        log_extra(
            logger,
            logging.INFO,
            "vpn_monitor_summary",
            ticks=self._ticks,
            ok=self._ok,
            fail=self._fail,
            avg_ms=avg,
        )
        self._ok = 0
        self._fail = 0
        self._latencies = []

    async def tick(self, bot: Bot, repo: Repo) -> dict:
        attempt = self._start_attempt()
        measured_at = to_iso(now_utc())
        self._open = {
            "attempt": attempt,
            "measured_at": measured_at,
            "node_name": None,
            "subscription": None,
            "mihomo_error": None,
        }
        if self.config.use_proxy:
            node_raw, mihomo_error = await fetch_auto_now(self.config)
            node_name, subscription = parse_node(node_raw)
        else:
            node_name, subscription, mihomo_error = None, None, None
        self._open["node_name"] = node_name
        self._open["subscription"] = subscription
        self._open["mihomo_error"] = mihomo_error
        ok, latency_ms, bot_error = await measure_bot_latency(
            self._probe(bot), self.config.vpn_monitor_timeout_seconds
        )
        error_parts = [part for part in (mihomo_error, bot_error) if part]
        error = "; ".join(error_parts) if error_parts else None
        sample = {
            "measured_at": measured_at,
            "ok": ok,
            "latency_ms": latency_ms,
            "node_name": node_name,
            "subscription": subscription,
            "error": error,
        }
        await self._commit(attempt, repo, sample)
        return sample


async def ping_status_line(repo: Repo, config: Config) -> str:
    """One HTML line for the service panel."""
    vpn = repo.db.vpn_db
    size = sqlite_bundle_bytes(vpn.path) if vpn is not None else 0
    tail = f"база {format_byte_size(size)} / {format_byte_size(config.vpn_db_max_bytes)}"
    if not config.vpn_monitor_enabled:
        return f"Замеры пинга: выключены · {tail}"
    sample: VpnLatencySample | None = await repo.latest_vpn_sample()
    every = f"каждые {config.vpn_monitor_interval_seconds} с"
    if sample is None:
        return f"Замеры пинга: ещё нет · {every} · {tail}"
    ping = f"{sample.latency_ms} мс" if sample.ok and sample.latency_ms is not None else "нет ответа"
    when = format_dt_iso(sample.measured_at, config.timezone)
    if config.use_proxy:
        node = esc(sample.node_name) if sample.node_name else "нода неизвестна"
        return f"Пинг: {ping} · {node} · {when} · {every} · {tail}"
    return f"Пинг: {ping} · {when} · {every} · {tail}"
