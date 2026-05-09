"""Modal for adding a new ticker to the watchlist."""

from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")


class AddTickerScreen(ModalScreen[str | None]):
    """Returns the ticker symbol on submit, or None on cancel."""

    DEFAULT_CSS = """
    AddTickerScreen { align: center middle; }
    AddTickerScreen > Vertical {
        width: 60;
        height: auto;
        border: round $accent;
        background: $surface;
        padding: 1 2;
    }
    AddTickerScreen Label.title { text-style: bold; color: $accent; padding-bottom: 1; }
    AddTickerScreen #error { color: $error; }
    AddTickerScreen .button-row { height: 3; align: center middle; }
    AddTickerScreen Button { margin: 0 1; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
    ]

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("Add ticker", classes="title")
            yield Input(placeholder="e.g. TSM, NVDA, BRK.A", id="ticker-input")
            yield Static("", id="error")
            with Vertical(classes="button-row"):
                yield Button("Add", variant="primary", id="add-btn")
                yield Button("Cancel", variant="default", id="cancel-btn")

    def on_mount(self) -> None:
        self.query_one("#ticker-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit(event.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "add-btn":
            self._submit(self.query_one("#ticker-input", Input).value)
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self, raw: str) -> None:
        ticker = raw.strip().upper()
        if not _TICKER_RE.match(ticker):
            self.query_one("#error", Static).update(
                "[red]Invalid ticker[/red] — 1-10 alphanumeric chars (dot/dash allowed)."
            )
            return
        self.dismiss(ticker)
