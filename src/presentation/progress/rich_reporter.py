"""`shared.contracts.progress.ProgressReporter` rendered with rich.

One stage is open at a time, so this keeps a single rich task and reuses it.
Everything goes to stderr: a command's stdout stays pipeable.

The live region runs **only while a stage is open**. Several commands call
`input()` between stages (`search --interactive`, `infra reset`) and a
redrawing live region fights the prompt for the cursor.
"""
from __future__ import annotations

from types import TracebackType

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)


class RichProgress:
    """Live stage lines with a bar for the stages that report a total.

    Use as a context manager — `__exit__` closes whatever is still open, so a
    traceback never prints underneath a region that is still redrawing.
    """

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console(stderr=True)
        # A non-terminal (redirected output, CI) gets plain lines instead:
        # rich would otherwise emit one full redraw per advance.
        self.render = self.console.is_terminal
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            console=self.console,
            transient=True,
        )
        self._task_id: int | None = None
        self._label = ""

    @property
    def is_live(self) -> bool:
        """True while the live region is redrawing — i.e. a stage is open."""
        return bool(self._progress.live.is_started)

    def __enter__(self) -> "RichProgress":
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                  exc: BaseException | None, tb: TracebackType | None) -> None:
        self.end_stage()

    # -- ProgressReporter ------------------------------------------------

    def begin_stage(self, label: str, total: int | None = None) -> None:
        self.end_stage()
        self._label = label
        if not self.render:
            self.console.print(label)
            return
        self._progress.start()
        self._task_id = self._progress.add_task(label, total=total)

    def set_total(self, total: int) -> None:
        if self._task_id is not None:
            self._progress.update(self._task_id, total=total)

    def advance(self, amount: int = 1) -> None:
        if self._task_id is not None:
            self._progress.advance(self._task_id, amount)

    def end_stage(self, summary: str = "") -> None:
        if self._task_id is None and not self._label:
            return
        line = f"{self._label} — {summary}" if summary else self._label
        if self._task_id is not None:
            self._progress.remove_task(self._task_id)
            self._progress.stop()
            self.console.print(line)
        elif summary:
            self.console.print(f"  {summary}")
        self._task_id = None
        self._label = ""

    def note(self, text: str) -> None:
        # rich prints above the live region, so this never corrupts a bar.
        self.console.print(f"  {text}")
