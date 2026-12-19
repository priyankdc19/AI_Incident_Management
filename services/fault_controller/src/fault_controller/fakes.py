"""In-memory stand-ins for Docker and the FX stub control, used by tests."""


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = False

    def _call(self, action: str, service: str) -> None:
        if self.fail and action == "stop":
            raise RuntimeError("docker unavailable")
        self.calls.append((action, service))

    def stop(self, service: str) -> None:
        self._call("stop", service)

    def start(self, service: str) -> None:
        self._call("start", service)

    def restart(self, service: str) -> None:
        self._call("restart", service)


class FakeFx:
    def __init__(self) -> None:
        self.state = {"delay_seconds": 0.0, "error_rate": 0.0}

    def read(self) -> dict[str, float]:
        return dict(self.state)

    def write(self, delay_seconds: float, error_rate: float) -> None:
        self.state = {"delay_seconds": delay_seconds, "error_rate": error_rate}
