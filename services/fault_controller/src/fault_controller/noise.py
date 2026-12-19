"""Background noise: routine change events, harmless flag toggles and harmless warnings.

It runs while started, every few minutes, from a seed. Stopping it puts the flags it touched back
without writing a change event, so the next run starts from the same baseline.
"""

import logging
import random
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from fault_controller.noise_text import (
    FLAG_ACTORS,
    HARMLESS_FLAGS,
    ROUTINE_CHANGES,
    WARNING_REQUESTS,
)
from fault_controller.targets import Targets

logger = logging.getLogger(__name__)

# Relative weights of the three kinds of noise.
ACTIONS = {"change": 6, "flag": 2, "warnings": 2}


@dataclass
class NoiseStatus:
    running: bool
    seed: int | None
    actions: int


class NoiseGenerator:
    def __init__(
        self, targets: Targets, min_interval_seconds: float, max_interval_seconds: float
    ) -> None:
        self._targets = targets
        self._interval = (min_interval_seconds, max_interval_seconds)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._seed: int | None = None
        self._actions = 0
        self._original_flags: dict[str, bool] = {}

    def start(self, seed: int | None) -> NoiseStatus:
        """Start with a seed. Starting while running keeps the current generator."""
        with self._lock:
            if self._thread is None:
                self._seed = seed if seed is not None else secrets.randbits(63)
                self._actions = 0
                self._stop.clear()
                rng = random.Random(self._seed)  # noqa: S311 - reproducible noise, not security
                self._thread = threading.Thread(
                    target=self._run, args=(rng,), name="noise", daemon=True
                )
                self._thread.start()
            return self._status()

    def stop(self) -> NoiseStatus:
        with self._lock:
            if self._thread is not None:
                self._stop.set()
                self._thread.join(timeout=30)
                self._thread = None
                for name, enabled in self._original_flags.items():
                    self._targets.demo_db.set_flag(name, enabled)
                self._original_flags = {}
            return self._status()

    def status(self) -> NoiseStatus:
        with self._lock:
            return self._status()

    def _status(self) -> NoiseStatus:
        return NoiseStatus(self._thread is not None, self._seed, self._actions)

    def _run(self, rng: random.Random) -> None:
        while not self._stop.wait(rng.uniform(*self._interval)):
            action = rng.choices(list(ACTIONS), weights=list(ACTIONS.values()))[0]
            try:
                self.act(action, rng)
            except Exception:
                # Noise must never stop because one action failed (for example the API is down).
                logger.warning("noise action failed", exc_info=True)

    def act(self, action: str, rng: random.Random) -> None:
        now = datetime.now(UTC)
        demo_db = self._targets.demo_db
        if action == "change":
            kind, description, actor = rng.choice(ROUTINE_CHANGES)
            demo_db.record_change(kind, description, actor, now)
        elif action == "flag":
            name = rng.choice(HARMLESS_FLAGS)
            enabled = not demo_db.flag(name)
            self._original_flags.setdefault(name, not enabled)
            demo_db.set_flag(name, enabled)
            # The same wording the demo admin API uses for a flag change.
            state = "on" if enabled else "off"
            demo_db.record_change(
                "flag_change", f"feature flag {name} set {state}", rng.choice(FLAG_ACTORS), now
            )
        else:
            for method, path, body in rng.sample(WARNING_REQUESTS, rng.randint(1, 3)):
                self._targets.traffic.request(method, path, body)
        self._actions += 1
