from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import ConfigError, VPN_DB_MAX_BYTES, load_config
from database.database import Database
from database.vpn_database import sqlite_bundle_bytes
from services.jobs import setup_scheduler, vpn_monitor_job, vpn_monitor_job_timeout
from services.vpn_monitor import VpnMonitor, parse_node, ping_status_line
from tests.conftest import make_config


def test_parse_node_reads_subscription_from_the_name():
    assert parse_node("s3 | Cyprus | [BL]-01")[1] == "sub3"
    assert parse_node("Платная | 🇦🇹 №4 LTE x7 трафик")[1] == "paid"
    black = "🏴 ЧЕРНЫЕ СПИСКИ 🏴 BLACK LISTS | Mobile-150 | 🇸🇪 Sweden | [BL]-02"
    assert parse_node(black)[1] == "black"
    white = "🏳️ БЕЛЫЕ СПИСКИ 🏳️ WHITE LISTS | CIDR | Полная • Full | 🇩🇪 Germany | [*CIDR]-04"
    assert parse_node(white)[1] == "sub4"
    sni = "🏳️ БЕЛЫЕ СПИСКИ 🏳️ WHITE LISTS | SNI | 🇩🇪 Germany"
    assert parse_node(sni)[1] == "sub5"
    assert parse_node(None) == (None, None)
    assert parse_node("   ") == (None, None)


def test_vpn_monitor_config_defaults(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setenv("SUPERADMIN_TELEGRAM_ID", "1")
    for name in (
        "PROXY_MODE",
        "TELEGRAM_PROXY_URL",
        "VPN_MONITOR_ENABLED",
        "VPN_MONITOR_INTERVAL_SECONDS",
        "VPN_MONITOR_TIMEOUT_SECONDS",
        "VPN_DB_PATH",
        "VPN_DB_MAX_MB",
        "MIHOMO_API_SECRET",
        "MIHOMO_API_URL",
        "MIHOMO_PROXY_GROUP",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("config.load_dotenv", lambda: None)

    cfg = load_config()
    assert cfg.proxy_mode == "direct"
    assert cfg.use_proxy is False
    assert cfg.effective_telegram_proxy_url is None
    assert cfg.vpn_monitor_enabled is False
    assert cfg.vpn_monitor_interval_seconds == 10
    assert cfg.vpn_monitor_timeout_seconds == 8
    assert cfg.vpn_db_max_bytes == VPN_DB_MAX_BYTES == 500 * 1024 * 1024
    assert cfg.vpn_db_path.name == "vpn.sqlite3"
    assert cfg.mihomo_api_secret is None
    assert cfg.mihomo_proxy_group == "AUTO"

    # Backward compatibility: TELEGRAM_PROXY_URL without PROXY_MODE implies mihomo.
    monkeypatch.setenv("TELEGRAM_PROXY_URL", "socks5h://proxy:11808")
    cfg = load_config()
    assert cfg.proxy_mode == "mihomo"
    assert cfg.use_proxy is True
    assert cfg.effective_telegram_proxy_url == "socks5h://proxy:11808"
    assert cfg.vpn_monitor_enabled is True

    # Explicit direct ignores leftover TELEGRAM_PROXY_URL.
    monkeypatch.setenv("PROXY_MODE", "direct")
    cfg = load_config()
    assert cfg.proxy_mode == "direct"
    assert cfg.telegram_proxy_url is None
    assert cfg.effective_telegram_proxy_url is None
    assert cfg.vpn_monitor_enabled is False

    # Explicit VPN_MONITOR_ENABLED overrides mode default.
    monkeypatch.setenv("VPN_MONITOR_ENABLED", "1")
    cfg = load_config()
    assert cfg.proxy_mode == "direct"
    assert cfg.vpn_monitor_enabled is True

    monkeypatch.setenv("PROXY_MODE", "mihomo")
    monkeypatch.setenv("VPN_MONITOR_ENABLED", "0")
    monkeypatch.setenv("VPN_DB_MAX_MB", "128")
    monkeypatch.setenv("MIHOMO_API_SECRET", "not-a-real-secret")
    cfg = load_config()
    assert cfg.proxy_mode == "mihomo"
    assert cfg.vpn_monitor_enabled is False
    assert cfg.vpn_db_max_bytes == 128 * 1024 * 1024
    assert cfg.mihomo_api_secret == "not-a-real-secret"

    monkeypatch.setenv("PROXY_MODE", "bogus")
    with pytest.raises(ConfigError):
        load_config()


async def test_vpn_monitor_job_starts_after_one_interval(tmp_path):
    before = datetime.now(timezone.utc)
    scheduler = AsyncIOScheduler(timezone="UTC")
    config = make_config(tmp_path)
    setup_scheduler(scheduler, bot=object(), repo=object(), db=object(), config=config)
    job = scheduler.get_job("vpn_monitor")
    assert job is not None
    monitor = job.kwargs["monitor"]
    try:
        assert job.next_run_time is not None
        assert job.next_run_time >= before + timedelta(seconds=9)
        retention = scheduler.get_job("vpn_retention")
        assert retention is not None
        assert retention.next_run_time >= before + timedelta(minutes=14)
        assert vpn_monitor_job_timeout(monitor) == 9.0
    finally:
        await monitor._probe_bot.session.close()


async def test_vpn_monitor_tick_writes_separate_db(repo, monkeypatch):
    async def fake_now(config):
        return "s3 | Cyprus | [BL]-01", None

    monkeypatch.setattr("services.vpn_monitor.fetch_auto_now", fake_now)

    class ProbeBot:
        async def get_me(self):
            await asyncio.sleep(0.01)
            return SimpleNamespace(id=1, username="probe")

    class PollingBot:
        async def get_me(self):
            raise AssertionError("ping probe must not use the polling Bot")

    monitor = VpnMonitor(repo.db.config, probe_bot=ProbeBot())
    sample = await monitor.tick(PollingBot(), repo)
    assert sample["ok"] is True
    assert sample["subscription"] == "sub3"
    assert sample["latency_ms"] >= 10
    stored = await repo.latest_vpn_sample()
    assert stored is not None
    assert stored.node_name.startswith("s3 |")
    assert repo.db.vpn_db is not None
    assert repo.db.vpn_db.path.name == "vpn.sqlite3"
    assert repo.db.vpn_db.path != repo.db.path
    async with repo.db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vpn_latency_samples'"
    ) as cur:
        assert await cur.fetchone() is None


async def test_ping_cap_deletes_oldest_samples(repo):
    payload = "x" * 8000
    total = 40
    for i in range(total):
        await repo.insert_vpn_sample(
            f"2026-01-01T00:00:{i:02d}+00:00",
            True,
            20 + i,
            "node",
            "sub1",
            payload,
        )
    await repo.db.vpn_db._checkpoint()
    before = sqlite_bundle_bytes(repo.db.vpn_db.path)
    assert before > 80_000
    cap = before // 3
    deleted = await repo.db.vpn_db.enforce_max_bytes(cap)
    assert deleted > 0
    assert sqlite_bundle_bytes(repo.db.vpn_db.path) <= cap
    assert await repo.count_vpn_samples() < total
    latest = await repo.latest_vpn_sample()
    assert latest is not None
    assert latest.measured_at == f"2026-01-01T00:00:{total - 1:02d}+00:00"
    async with repo.db.vpn_db.conn.execute(
        "SELECT measured_at FROM vpn_latency_samples ORDER BY measured_at ASC LIMIT 1"
    ) as cur:
        oldest = await cur.fetchone()
    assert oldest is not None
    assert str(oldest[0]) != "2026-01-01T00:00:00+00:00"
    again = await repo.db.vpn_db.enforce_max_bytes(cap)
    assert again == 0
    assert sqlite_bundle_bytes(repo.db.vpn_db.path) <= cap


async def test_probe_timeout_is_stored_immediately(repo, monkeypatch, caplog):
    async def fake_now(config):
        return "s3 | Cyprus | [BL]-01", None

    monkeypatch.setattr("services.vpn_monitor.fetch_auto_now", fake_now)

    class Slow:
        async def get_me(self):
            await asyncio.sleep(5)

    cfg = replace(repo.db.config, vpn_monitor_timeout_seconds=0.05)
    monitor = VpnMonitor(cfg, probe_bot=Slow())
    with caplog.at_level(logging.WARNING):
        sample = await monitor.tick(object(), repo)
    assert sample["ok"] is False
    assert sample["error"] == "timeout"
    assert monitor._fail == 1
    assert any("VPN probe failed: no answer after" in rec.message for rec in caplog.records)
    stored = await repo.latest_vpn_sample()
    assert stored is not None
    assert stored.ok == 0
    assert stored.error == "timeout"
    assert await repo.count_vpn_samples() == 1


async def test_abandoned_tick_timeout_is_stored_once(repo, monkeypatch, caplog):
    async def hang(config):
        await asyncio.Event().wait()

    monkeypatch.setattr("services.vpn_monitor.fetch_auto_now", hang)
    monkeypatch.setattr("services.jobs.vpn_monitor_job_timeout", lambda monitor: 0.05)
    monitor = VpnMonitor(repo.db.config)
    with caplog.at_level(logging.WARNING):
        await vpn_monitor_job(monitor, object(), repo)
    await asyncio.sleep(0)
    assert monitor._fail == 1
    assert await repo.count_vpn_samples() == 1
    stored = await repo.latest_vpn_sample()
    assert stored is not None
    assert stored.ok == 0
    assert stored.error == "timeout"
    assert any("VPN probe failed: no answer after" in rec.message for rec in caplog.records)
    assert any("resetting probe session" in rec.message for rec in caplog.records)


async def test_ping_status_line_reports_latest_sample(repo):
    text = await ping_status_line(repo, repo.db.config)
    assert "ещё нет" in text
    assert "500 МБ" in text
    await repo.insert_vpn_sample(
        "2026-10-15T12:00:00+00:00",
        True,
        142,
        "s1 | node",
        "sub1",
        None,
    )
    text = await ping_status_line(repo, repo.db.config)
    assert "142 мс" in text
    assert "s1 | node" in text
    cfg = replace(repo.db.config, vpn_monitor_enabled=False)
    assert "выключены" in await ping_status_line(repo, cfg)
    direct_cfg = replace(repo.db.config, proxy_mode="direct")
    direct_text = await ping_status_line(repo, direct_cfg)
    assert "142 мс" in direct_text
    assert "s1 | node" not in direct_text
    assert "нода неизвестна" not in direct_text


async def test_direct_mode_skips_mihomo_lookup(repo, monkeypatch):
    async def fail_if_called(config):
        raise AssertionError("fetch_auto_now must not run in direct mode")

    monkeypatch.setattr("services.vpn_monitor.fetch_auto_now", fail_if_called)

    class ProbeBot:
        async def get_me(self):
            return SimpleNamespace(id=1, username="probe")

    cfg = replace(repo.db.config, proxy_mode="direct")
    monitor = VpnMonitor(cfg, probe_bot=ProbeBot())
    sample = await monitor.tick(object(), repo)
    assert sample["ok"] is True
    assert sample["node_name"] is None
    assert sample["subscription"] is None
    assert sample["error"] is None


async def test_disabled_monitor_skips_vpn_db_and_jobs(tmp_path):
    cfg = make_config(tmp_path, proxy_mode="direct", vpn_monitor_enabled=False)
    db = Database(cfg)
    await db.initialize()
    try:
        assert db.vpn_db is None
        assert not (tmp_path / "vpn.sqlite3").exists()
    finally:
        await db.close()

    scheduler = AsyncIOScheduler(timezone="UTC")
    setup_scheduler(scheduler, bot=object(), repo=object(), db=object(), config=cfg)
    assert scheduler.get_job("vpn_monitor") is None
    assert scheduler.get_job("vpn_retention") is None


def test_deploy_lib_resolve_proxy_mode(tmp_path):
    lib = Path(__file__).resolve().parent.parent / "deploy" / "lib.sh"
    env_file = tmp_path / ".env"

    def run_resolve(content: str) -> subprocess.CompletedProcess[str]:
        env_file.write_text(content, encoding="utf-8")
        return subprocess.run(
            ["bash", "-c", f'source "{lib}" && resolve_proxy_mode "{env_file}"'],
            capture_output=True,
            text=True,
        )

    assert run_resolve("").stdout == "direct"
    assert run_resolve("TELEGRAM_PROXY_URL=socks5h://proxy:11808\n").stdout == "mihomo"
    assert run_resolve("PROXY_MODE=direct\nTELEGRAM_PROXY_URL=socks5h://proxy:11808\n").stdout == "direct"
    assert run_resolve("PROXY_MODE=MIHOMO\n").stdout == "mihomo"
    bad = run_resolve("PROXY_MODE=socks\n")
    assert bad.returncode != 0
    assert "PROXY_MODE" in bad.stderr
