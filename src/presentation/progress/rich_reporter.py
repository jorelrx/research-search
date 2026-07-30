"""`shared.contracts.progress.ProgressReporter` rendered with rich.

Draws a panel that stays on screen for the whole run: every stage the caller
announced through `plan`, marked done / running / pending, the running one
carrying its bar and a detail line saying what it is doing right now.

Everything goes to stderr, so a command's stdout stays pipeable. The live
region runs from the first stage until the reporter is closed — call
`paused()` around any `input()`, or the prompt and the redraw fight over the
cursor.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import TracebackType
from typing import Iterator

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.padding import Padding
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
from rich.text import Text

_MARKERS = {
    "done": ("✔", "green"),
    "running": ("▶", "bold cyan"),
    "pending": ("·", "dim"),
}


@dataclass
class _Stage:
    label: str
    state: str = "pending"                  # pending | running | done
    summary: str = ""
    started: float | None = None
    elapsed: float = 0.0
    detail: str = ""
    notes: list[str] = field(default_factory=list)


class RichProgress:
    """Live stage panel. Use as a context manager so the region always closes,
    even under a traceback."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console(stderr=True)
        # A non-terminal (redirected output, CI) gets plain lines instead:
        # redrawing a panel into a file is noise, not progress.
        self.render = self.console.is_terminal
        self._stages: list[_Stage] = []
        self._active: int | None = None
        self._bar = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(bar_width=30),
            TaskProgressColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            console=self.console,
        )
        self._task_id: int | None = None
        self._live: Live | None = None

    # -- lifecycle -------------------------------------------------------

    @property
    def is_live(self) -> bool:
        return bool(self._live and self._live.is_started)

    def __enter__(self) -> "RichProgress":
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                  exc: BaseException | None, tb: TracebackType | None) -> None:
        self.end_stage()
        self._stop_live()

    @contextmanager
    def paused(self) -> Iterator[None]:
        """Stop redrawing while the caller reads from the terminal."""
        was_live = self.is_live
        if was_live:
            self._stop_live()
        try:
            yield
        finally:
            if was_live:
                self._start_live()

    def _start_live(self) -> None:
        if not self.render or self.is_live:
            return
        self._live = Live(self._panel(), console=self.console,
                           refresh_per_second=10, transient=False)
        self._live.start()

    def _stop_live(self) -> None:
        if self._live is not None and self._live.is_started:
            self._live.update(self._panel())
            self._live.stop()
        self._live = None

    def _refresh(self) -> None:
        if self._live is not None and self._live.is_started:
            self._live.update(self._panel())

    # -- rendering -------------------------------------------------------

    def __rich__(self) -> RenderableType:
        """The panel as it stands right now — `console.print(progress)` works,
        and the live region renders exactly this."""
        return self._panel()

    def _panel(self) -> RenderableType:
        rows: list[RenderableType] = []
        for index, stage in enumerate(self._stages):
            rows.append(self._stage_line(stage))
            for note in stage.notes:
                rows.append(Text(f"     {note}", style="dim"))
            if index != self._active:
                continue
            if self._task_id is not None:
                rows.append(Padding(self._bar, (0, 0, 0, 5)))
            if stage.detail:
                rows.append(Text(f"     {stage.detail}", style="dim italic"))
        return Group(*rows)

    def _stage_line(self, stage: _Stage) -> Text:
        marker, style = _MARKERS[stage.state]
        line = Text(f" {marker} {stage.label}", style=style)
        right = self._right(stage)
        if right:
            line.append(f"   {right}", style="dim")
        return line

    @staticmethod
    def _right(stage: _Stage) -> str:
        parts = [part for part in (stage.summary, f"{stage.elapsed:.1f}s") if part]
        return " · ".join(parts) if stage.state == "done" else ""

    # -- ProgressReporter ------------------------------------------------

    def plan(self, labels: list[str]) -> None:
        self._stages = [_Stage(label=label) for label in labels]
        self._active = None
        if not self.render:
            for label in labels:
                self.console.print(f"  · {label}")
            return
        self._start_live()
        self._refresh()

    def begin_stage(self, label: str, total: int | None = None) -> None:
        self.end_stage()
        # A stage nobody announced (a one-off command) simply joins the list.
        index = next((i for i, s in enumerate(self._stages)
                      if s.label == label and s.state == "pending"), None)
        if index is None:
            self._stages.append(_Stage(label=label))
            index = len(self._stages) - 1
        stage = self._stages[index]
        stage.state = "running"
        stage.started = time.perf_counter()
        self._active = index

        if not self.render:
            self.console.print(label)
            return
        self._start_live()
        if total is not None:
            self._task_id = self._bar.add_task("", total=total)
        self._refresh()

    def set_total(self, total: int) -> None:
        if not self.render or self._active is None:
            return
        if self._task_id is None:
            self._task_id = self._bar.add_task("", total=total)
        else:
            self._bar.update(self._task_id, total=total)
        self._refresh()

    def advance(self, amount: int = 1) -> None:
        if self._task_id is not None:
            self._bar.advance(self._task_id, amount)

    def detail(self, text: str) -> None:
        if self._active is None:
            return
        self._stages[self._active].detail = text
        self._refresh()

    def end_stage(self, summary: str = "") -> None:
        if self._active is None:
            return
        stage = self._stages[self._active]
        stage.state = "done"
        stage.summary = summary
        stage.detail = ""
        if stage.started is not None:
            stage.elapsed = time.perf_counter() - stage.started
        if self._task_id is not None:
            self._bar.remove_task(self._task_id)
            self._task_id = None
        self._active = None

        if not self.render:
            self.console.print(f"  {self._right(stage)}")
            return
        self._refresh()

    def note(self, text: str) -> None:
        if not self.render:
            self.console.print(f"  {text}")
            return
        # Attached to the stage it belongs to, so the panel keeps it in place
        # instead of scrolling it away above the live region.
        if self._active is not None:
            self._stages[self._active].notes.append(text)
            self._refresh()
        else:
            self.console.print(f"  {text}")
