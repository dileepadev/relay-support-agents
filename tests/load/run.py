"""Run the k6 load test (#54) against a local MCP server and agent API, and sample resources.

`make load-test` seeds the database, then runs this. It starts both servers in scripted mode
(LLM_MODE=scripted: no model provider, no cost), runs `conversations.js` in the pinned k6
image, samples the servers' CPU and memory and the database's connections every second, and
writes `summary.json` (k6), `resources.json` and `summary.md` to `tests/load/results/`.

Linux only: CPU and memory come from /proc. Needs Docker for k6, unless `k6` is installed.
"""

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any

import psycopg

from relay_support_agents.mcp_server.keys import generate_key_pair

logger = logging.getLogger("load-test")

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
RESULTS = HERE / "results"
PORTS = {"api": 8200, "mcp": 8201}
API_URL = f"http://127.0.0.1:{PORTS['api']}"
K6_IMAGE = (
    "grafana/k6:2.4.0@sha256:d41bb79cd8de5a7ad619b53570e3712633e8bff0937010a5c6c57a4747e7a276"
)
CLOCK_TICKS = os.sysconf("SC_CLK_TCK")
# The same settings as the end-to-end tests (web/playwright.config.ts); models are never called.
SHARED = {
    "MCP_URL": f"http://127.0.0.1:{PORTS['mcp']}/mcp",
    "MCP_RATE_LIMIT_PER_MINUTE": "600",
    "AGENT_MODE": "multi",
    "ROUTER_MODEL": "scripted",
    "SUPPORT_MODEL": "scripted",
    "ACTIONS_MODEL": "scripted",
    "ESCALATION_MODEL": "scripted",
    "LLM_MODE": "scripted",
    "LLM_SCRIPTS_DIR": "config/scripted",
    "LLM_TIMEOUT_SECONDS": "60",
    "LLM_MAX_RETRIES": "0",
    "MAX_TOOL_CALLS_PER_TURN": "12",
    "MAX_TOOL_CALLS_PER_CONVERSATION": "40",
    "MAX_HANDOFFS_PER_TURN": "4",
    "MAX_COST_PER_CONVERSATION_USD": "0.50",
    "MAX_TURN_SECONDS": "60",
    "APPROVAL_LEAD_MINUTES": "30",
    "CONTEXT_COMPACT_TURNS": "8",
    "CONTEXT_COMPACT_TOKENS": "20000",
    "DAILY_BUDGET_USD": "10",
    "WRITE_TOOLS_ENABLED": "true",
    "AGENT_ENABLED": "true",
    "MAX_MESSAGE_CHARS": "2000",
    "CHAT_RATE_LIMIT_PER_MINUTE": "30",
    "INJECTION_SCORE_THRESHOLD": "0.6",
    "MAX_REPLY_CHARS": "1200",
    "STORE_LINK_DOMAINS": '["harborandpine.example"]',
    "ANTHROPIC_API_KEY": "",
    "OPENAI_API_KEY": "",
    "LOG_LEVEL": "WARNING",
}


@dataclass
class Samples:
    """CPU (% of one core) and memory (MB) per server, and the database's connections."""

    cpu: dict[str, list[float]] = field(default_factory=dict)
    rss_mb: dict[str, list[float]] = field(default_factory=dict)
    connections: list[int] = field(default_factory=list)


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is not set; run the load test with `make load-test`")
    return value


def server_env(database_url: str, extra: Mapping[str, str]) -> dict[str, str]:
    return {**os.environ, **SHARED, **extra, "DATABASE_URL": database_url}


@contextmanager
def servers(keys: Mapping[str, str]) -> Iterator[dict[str, subprocess.Popen[bytes]]]:
    """The MCP server and the API, started from this interpreter; stopped on exit. The MCP
    server gets only the public token key, as in AWS (#155)."""
    public = {"MCP_TOKEN_PUBLIC_KEY": keys["MCP_TOKEN_PUBLIC_KEY"]}
    mcp_env = server_env(required("LOAD_MCP_DATABASE_URL"), public)
    api_env = server_env(
        required("LOAD_API_DATABASE_URL"),
        {
            "MCP_TOKEN_PRIVATE_KEY": keys["MCP_TOKEN_PRIVATE_KEY"],
            "API_SESSION_KEY": keys["API_SESSION_KEY"],
            "API_URL": API_URL,
            "API_SESSION_MINUTES": "60",
            "STAFF_ACCOUNTS": "{}",
            "STAFF_LEADS": "[]",
            "DEMO_PERSONAS": '["C-101", "C-104"]',
            "CODE_DELIVERY": "demo",
        },
    )
    started: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name, module, env in (
            ("mcp", "relay_support_agents.mcp_server", mcp_env),
            ("api", "relay_support_agents.api", api_env),
        ):
            started[name] = subprocess.Popen(  # noqa: S603 - our own modules
                [sys.executable, "-m", module], cwd=ROOT, env=env
            )
        wait_healthy(f"{API_URL}/healthz")
        yield started
    finally:
        for process in started.values():
            process.terminate()
        for process in started.values():
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()


def wait_healthy(url: str, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - local URL
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{url} didn't answer within {seconds:.0f} s")


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / CLOCK_TICKS  # utime + stime


def rss_mb(pid: int) -> float:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


def sample(pids: Mapping[str, int], samples: Samples, stop: threading.Event) -> None:
    """Every second until `stop`: each server's CPU and memory, and the open connections."""
    url = required("LOAD_API_DATABASE_URL")
    last = {name: (time.monotonic(), cpu_seconds(pid)) for name, pid in pids.items()}
    with psycopg.connect(url, autocommit=True) as conn:
        while not stop.wait(1.0):
            for name, pid in pids.items():
                now, used = time.monotonic(), cpu_seconds(pid)
                then, before = last[name]
                samples.cpu.setdefault(name, []).append(100 * (used - before) / (now - then))
                samples.rss_mb.setdefault(name, []).append(rss_mb(pid))
                last[name] = (now, used)
            row = conn.execute("SELECT count(*) FROM pg_stat_activity").fetchone()
            samples.connections.append(int(row[0]) if row else 0)


def k6_command(vus: str, duration: str) -> list[str]:
    script_env = ["-e", f"API_URL={API_URL}", "-e", f"VUS={vus}", "-e", f"DURATION={duration}"]
    if shutil.which("k6"):
        export = f"--summary-export={RESULTS / 'summary.json'}"
        return ["k6", "run", *script_env, export, str(HERE / "conversations.js")]
    user = f"{os.getuid()}:{os.getgid()}"
    docker = ["docker", "run", "--rm", "--network", "host", "--user", user]
    export = "--summary-export=/scripts/results/summary.json"
    script = "/scripts/conversations.js"
    return [*docker, "-v", f"{HERE}:/scripts", K6_IMAGE, "run", *script_env, export, script]


def resource_report(samples: Samples) -> dict[str, Any]:
    report: dict[str, Any] = {
        name: {
            "cpu_percent_avg": round(mean(values), 1),
            "cpu_percent_peak": round(max(values), 1),
            "rss_mb_peak": round(max(samples.rss_mb[name]), 1),
        }
        for name, values in samples.cpu.items()
        if values
    }
    if samples.connections:
        report["postgres_connections_peak"] = max(samples.connections)
    report["samples"] = len(samples.connections)
    return report


def metric(summary: dict[str, Any], name: str, stat: str) -> float:
    return float(summary["metrics"].get(name, {}).get(stat, 0.0))


def p50_p95(summary: dict[str, Any], name: str, *, seconds: bool) -> str:
    """A trend's median and 95th percentile, in seconds or milliseconds."""
    low, high = metric(summary, name, "med"), metric(summary, name, "p(95)")
    if seconds:
        return f"{low / 1000:.2f} s / {high / 1000:.2f} s"
    return f"{low:.0f} ms / {high:.0f} ms"


def markdown(summary: dict[str, Any], resources: dict[str, Any], vus: str, duration: str) -> str:
    """The table for `docs/load-test.md`."""
    rows = [
        ("Concurrent conversations (k6 VUs)", vus),
        ("Duration", duration),
        ("Conversations (one turn each)", f"{metric(summary, 'iterations', 'count'):.0f}"),
        ("Turn latency p50 / p95", p50_p95(summary, "turn_duration", seconds=True)),
        ("Turn time to first byte p50 / p95", p50_p95(summary, "turn_first_byte", seconds=True)),
        ("Start latency p50 / p95", p50_p95(summary, "start_duration", seconds=False)),
        ("Failed turns", f"{100 * metric(summary, 'turn_failed', 'value'):.2f}%"),
        ("HTTP requests per second", f"{metric(summary, 'http_reqs', 'rate'):.1f}"),
    ]
    for name in ("api", "mcp"):
        if name in resources:
            usage = resources[name]
            cpu = f"{usage['cpu_percent_avg']} / {usage['cpu_percent_peak']}"
            rows.append((f"{name.upper()} CPU avg / peak (% of one core)", cpu))
            rows.append((f"{name.upper()} memory peak", f"{usage['rss_mb_peak']} MB"))
    if "postgres_connections_peak" in resources:
        rows.append(("Postgres connections peak", str(resources["postgres_connections_peak"])))
    table = ["| Measure | Result |", "| --- | --- |", *(f"| {a} | {b} |" for a, b in rows)]
    lines = ["# Load test results", "", *table]
    return "\n".join(lines) + "\n"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    vus, duration = os.environ.get("VUS", "100"), os.environ.get("DURATION", "2m")
    RESULTS.mkdir(exist_ok=True)
    private_key, public_key = generate_key_pair()
    keys = {
        "MCP_TOKEN_PRIVATE_KEY": private_key,
        "MCP_TOKEN_PUBLIC_KEY": public_key,
        "API_SESSION_KEY": secrets.token_hex(32),
    }
    samples, stop = Samples(), threading.Event()
    with servers(keys) as started:
        pids = {name: process.pid for name, process in started.items()}
        sampler = threading.Thread(target=sample, args=(pids, samples, stop), daemon=True)
        sampler.start()
        logger.info("k6: %s conversations for %s against %s", vus, duration, API_URL)
        k6 = subprocess.run(k6_command(vus, duration), cwd=ROOT, check=False)  # noqa: S603
        stop.set()
        sampler.join(timeout=10)
    summary = json.loads((RESULTS / "summary.json").read_text())
    resources = resource_report(samples)
    (RESULTS / "resources.json").write_text(json.dumps(resources, indent=2) + "\n")
    (RESULTS / "summary.md").write_text(markdown(summary, resources, vus, duration))
    logger.info("results in %s (k6 exit code %d)", RESULTS.relative_to(ROOT), k6.returncode)
    return k6.returncode


if __name__ == "__main__":
    sys.exit(main())
