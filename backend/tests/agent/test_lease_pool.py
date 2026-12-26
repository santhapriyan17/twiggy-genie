"""P0-A: model latency must not hold database connections.

A second server runs with a 2-connection pool and a FakeLLM that sleeps 1.5 s per turn. Eight sessions send a turn
at the same time (4x the pool). With the old design (session row locked for the whole turn) each turn kept a
connection through the model wait and its own MCP tool calls then waited for a free connection, so turns failed
with pool timeouts. With the lease, every turn finishes and no connection sits "idle in transaction" while the
model is thinking.
"""

from __future__ import annotations

import threading
import time

import psycopg
import pytest

from tests.agent.genie_client import Genie
from tests.conftest import new_token, start_server, sync_dsn

POOL_PORT = 8766
TURNS = 8


@pytest.fixture(scope="module")
def slow_server(database):
    proc = start_server(POOL_PORT, {"DB_POOL_SIZE": "2", "DB_MAX_OVERFLOW": "0", "FAKE_LLM_DELAY_MS": "1500"})
    yield f"http://127.0.0.1:{POOL_PORT}"
    proc.terminate()
    proc.wait(timeout=10)


def test_turns_beyond_pool_size_complete_without_holding_connections(slow_server):
    genies = [Genie(slow_server, new_token(slow_server, city="Delhi")) for _ in range(TURNS)]
    results: list = [None] * TURNS
    idle_in_tx: list[int] = []
    stop = threading.Event()

    def sample() -> None:
        with psycopg.connect(sync_dsn(), autocommit=True) as c:
            while not stop.is_set():
                # A transaction left open across the 1.5 s model wait shows up as idle-in-transaction for > 0.5 s.
                n = c.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                              "AND state = 'idle in transaction' AND now() - state_change > interval '500 milliseconds' "
                              "AND pid <> pg_backend_pid()").fetchone()[0]
                idle_in_tx.append(n)
                time.sleep(0.05)

    def turn(i: int) -> None:
        results[i] = genies[i].say("show my cart")

    sampler = threading.Thread(target=sample)
    sampler.start()
    start = time.perf_counter()
    threads = [threading.Thread(target=turn, args=(i,)) for i in range(TURNS)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    elapsed = time.perf_counter() - start
    stop.set()
    sampler.join()

    errors = [r.error for r in results if r.error]
    assert not errors, errors
    assert all(r.done for r in results)
    # The model waits overlap: 8 turns of 1.5 s finish far faster than 8 x 1.5 s run one after another.
    assert elapsed < TURNS * 1.5, elapsed
    assert len(idle_in_tx) > 10 and max(idle_in_tx) == 0, idle_in_tx
