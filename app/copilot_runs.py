"""Analysis Runs started inside a Copilot turn (advisor-copilot spec: Run Analysis inside a turn).

The turn waits for the run it started, so the request that carries the turn stays open until the run ends. While it
waits, the Conversation's thread names the run it waits on: a client asks for that run id and attaches the existing run
progress stream to it. The single-run-in-flight rule is the run service's, unchanged.
"""

import threading

from app import audit
from app.analysis_runs import AnalysisRuns, RunSnapshot
from app.llm import LlmClient
from app.market_data import MarketData

COPILOT_CHANNEL = "copilot"


class CopilotRuns:
    def __init__(self, runs: AnalysisRuns) -> None:
        self._runs = runs
        self._lock = threading.Lock()
        self._waiting: dict[str, int] = {}  # Conversation thread -> the run its running turn waits on

    def in_flight(self) -> bool:
        return self._runs.in_flight() is not None

    def run_id(self, thread_id: str) -> int | None:
        """The run the thread's running turn is waiting on, if it is."""
        with self._lock:
            return self._waiting.get(thread_id)

    def start_and_wait(
        self, thread_id: str, market: MarketData, actor: audit.Actor, llm: LlmClient | None
    ) -> RunSnapshot | None:
        """Starts a run through the run service and returns its final snapshot once it has ended. None, with nothing
        started, when a run is already in flight."""
        snapshot, started = self._runs.start(market, actor, llm, channel=COPILOT_CHANNEL)
        if not started:
            return None
        with self._lock:
            self._waiting[thread_id] = snapshot.run_id
        try:
            return self._runs.wait(snapshot.run_id)
        finally:
            with self._lock:
                self._waiting.pop(thread_id, None)
