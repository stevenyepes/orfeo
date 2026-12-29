from orfeo.application.ports import CommandRunner, Failure


class NotifySend:
    """Desktop toasts through `notify-send`, run like any other argv."""

    def __init__(self, runner: CommandRunner, program: str = "notify-send") -> None:
        self._runner: CommandRunner = runner
        self._program: str = program

    def notify(self, summary: str, body: str) -> Failure | None:
        return self._runner.run((self._program, "--app-name=Orfeo", "--", summary, body))
