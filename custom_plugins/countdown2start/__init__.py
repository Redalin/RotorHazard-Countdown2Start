"""Countdown2Start plugin for RotorHazard.

Provides a configurable countdown start clock on the Run page that calls out
remaining time at regular intervals (default every 10 seconds) and counts down
each of the final 10 seconds before starting the race as normal.
"""

from __future__ import annotations

import logging
import pathlib
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

try:
    import gevent
except ImportError:  # pragma: no cover - fallback when gevent is unavailable
    gevent = None  # type: ignore[assignment]

try:
    from flask import Blueprint, request
except ImportError:  # pragma: no cover - fallback when flask is unavailable
    Blueprint = None  # type: ignore[assignment]
    request = None  # type: ignore[assignment]

try:
    from eventmanager import Evt
    from RHRace import RaceStatus
    from RHUI import UIField, UIFieldType
except ImportError:  # pragma: no cover - allows importing pure helpers in unit tests
    Evt = None  # type: ignore[assignment]
    RaceStatus = None  # type: ignore[assignment]
    UIField = None  # type: ignore[assignment]
    UIFieldType = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

PANEL_ID = "countdown2start"
OPT_DURATION = "countdown2start_duration"
OPT_INTERVAL = "countdown2start_interval"
OPT_FINAL_COUNTDOWN = "countdown2start_final_countdown"
OPT_SKIP_STAGING_DELAY = "countdown2start_skip_staging_delay"
OPT_COUNTDOWN_START_ANNOUNCEMENT = "countdown2start_countdown_announcement"
OPT_START_ANNOUNCEMENT = "countdown2start_announcement"
OPT_ANNOUNCE_HEAT_AND_PILOTS = "countdown2start_announce_heat_pilots"
FIELD_STATUS = "countdown2start_status"

DEFAULT_DURATION_SEC = 60
DEFAULT_INTERVAL_SEC = 10
DEFAULT_FINAL_COUNTDOWN_SEC = 10
DEFAULT_SKIP_STAGING_DELAY = True
DEFAULT_COUNTDOWN_START_ANNOUNCEMENT = ""
DEFAULT_START_ANNOUNCEMENT = ""
DEFAULT_ANNOUNCE_HEAT_AND_PILOTS = False
TTS_LEAD_SEC = 0.6
PRE_STAGE_LEAD_SEC = 0.5


@dataclass(frozen=True)
class CountdownConfig:
    """Immutable snapshot of settings for a single countdown run."""

    duration: int
    interval: int
    final_countdown: int
    skip_staging_delay: bool
    countdown_start_announcement: str = ""
    start_announcement: str = ""
    heat_and_pilots_callout: str = ""


def parse_bool_option(value: Any, *, default: bool = False) -> bool:
    """Parse a RotorHazard database option value into a boolean."""
    if value is None or value is False:
        return False if value is False else default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def should_announce(
    remaining_sec: int,
    total_duration_sec: int,
    interval_sec: int,
    final_countdown_sec: int,
) -> bool:
    """Return True if the given remaining second should be spoken aloud."""
    if remaining_sec <= 0:
        return False
    if remaining_sec == total_duration_sec or remaining_sec <= final_countdown_sec:
        return True
    return interval_sec > 0 and remaining_sec % interval_sec == 0


def format_callout_text(remaining_sec: int, final_countdown_sec: int) -> str:
    """Format the spoken TTS announcement for the remaining countdown seconds."""
    if remaining_sec <= final_countdown_sec:
        return str(remaining_sec)

    minutes, secs = divmod(remaining_sec, 60)
    if minutes > 0:
        min_label = "1 minute" if minutes == 1 else f"{minutes} minutes"
        if secs == 0:
            return min_label
        sec_label = "1 second" if secs == 1 else f"{secs} seconds"
        return f"{min_label} {sec_label}"

    return "1 second" if secs == 1 else f"{secs} seconds"


def format_countdown_start_announcement(
    template: str,
    remaining_sec: int,
    final_countdown_sec: int,
) -> tuple[str, bool]:
    """Format the opening announcement spoken before the countdown clock starts.

    Returns ``(text, includes_time)`` where ``includes_time`` is True if ``{time}``
    was substituted into the template (so the initial time callout is not repeated).
    """
    cleaned = template.strip()
    if not cleaned:
        return "", False
    if "{time}" in cleaned:
        time_text = format_callout_text(remaining_sec, final_countdown_sec)
        return cleaned.replace("{time}", time_text), True
    return cleaned, False


def estimate_speech_duration_sec(text: str) -> float:
    """Estimate how long TTS takes to finish speaking ``text``."""
    cleaned = text.strip()
    if not cleaned:
        return 0.0
    words = len(cleaned.split())
    chars = len(cleaned)
    pauses = sum(cleaned.count(ch) for ch in (".", ",", "!", "?", ";", ":"))
    return round(max(words / 2.5, chars / 15.0) + (pauses * 0.25) + 0.6, 2)


def format_heat_and_pilots_callout(race_name: str, pilot_names: list[str]) -> str:
    """Format the spoken announcement for the race/heat name and pilot list."""
    parts: list[str] = []
    cleaned_race = race_name.strip()
    if cleaned_race:
        parts.append(f"{cleaned_race}.")
    cleaned_pilots = [name.strip() for name in pilot_names if name and name.strip()]
    if cleaned_pilots:
        parts.append(f"Pilots: {', '.join(cleaned_pilots)}.")
    return " ".join(parts)


def inject_assets_into_html(html: str, css_url: str, script_url: str) -> str:
    """Inject plugin CSS and JS tags before </body> if not already present."""
    if script_url in html or "</body>" not in html:
        return html
    snippet = (
        f'<link rel="stylesheet" href="{css_url}">\n'
        f'<script type="text/javascript" src="{script_url}"></script>\n'
        "</body>"
    )
    return html.replace("</body>", snippet, 1)


def format_status_clock(remaining_sec: int) -> str:
    """Format remaining seconds as M:SS for the UI status field."""
    minutes, secs = divmod(max(0, remaining_sec), 60)
    return f"{minutes}:{secs:02d}"


class Countdown2StartController:
    """Manages countdown state, TTS announcements, and triggering race start."""

    def __init__(
        self,
        rhapi: Any,
        *,
        monotonic_fn: Callable[[], float] = time.monotonic,
        wall_time_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] | None = None,
        spawn_fn: Callable[..., Any] | None = None,
    ) -> None:
        """Initialize controller with an RHAPI instance and optional clock hooks."""
        self._rhapi = rhapi
        self._monotonic = monotonic_fn
        self._wall_time = wall_time_fn
        self._sleep = sleep_fn if sleep_fn is not None else self._default_sleep
        self._spawn = spawn_fn if spawn_fn is not None else self._default_spawn

        self._active_greenlet: Any = None
        self._active_token: int = 0
        self._running: bool = False
        self._staging_from_plugin: bool = False
        self._has_status_field: bool = False

    @staticmethod
    def _default_sleep(seconds: float) -> None:
        if gevent is not None:
            gevent.sleep(seconds)
        else:
            time.sleep(seconds)

    @staticmethod
    def _default_spawn(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if gevent is not None:
            return gevent.spawn(fn, *args, **kwargs)
        thread = threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True)
        thread.start()
        return thread

    @property
    def is_running(self) -> bool:
        """Return True while a countdown is actively running."""
        return self._running

    def setup_ui(self) -> None:
        """Register the Countdown2Start panel, options, status display, and buttons."""
        self._rhapi.ui.register_panel(PANEL_ID, "Countdown2Start", "run", open=True)

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_DURATION,
                label="Start Clock Duration (seconds)",
                field_type=UIFieldType.BASIC_INT,
                value=DEFAULT_DURATION_SEC,
                desc="Total countdown duration before the race starts (in seconds).",
                html_attributes={"min": 1},
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_INTERVAL,
                label="Callout Interval (seconds)",
                field_type=UIFieldType.BASIC_INT,
                value=DEFAULT_INTERVAL_SEC,
                desc="How often to announce time remaining.",
                html_attributes={"min": 1},
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_FINAL_COUNTDOWN,
                label="Final Countdown (seconds)",
                field_type=UIFieldType.BASIC_INT,
                value=DEFAULT_FINAL_COUNTDOWN_SEC,
                desc="Number of final seconds to count down individually.",
                html_attributes={"min": 0},
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_SKIP_STAGING_DELAY,
                label="Start Immediately at Zero",
                field_type=UIFieldType.CHECKBOX,
                value=DEFAULT_SKIP_STAGING_DELAY,
                desc=(
                    "Start the race immediately when the countdown reaches zero "
                    "(skips RotorHazard's built-in staging tones and random delay)."
                ),
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_COUNTDOWN_START_ANNOUNCEMENT,
                label="Countdown Start Announcement",
                field_type=UIFieldType.TEXT,
                value=DEFAULT_COUNTDOWN_START_ANNOUNCEMENT,
                desc=(
                    "Optional custom phrase spoken before the countdown clock begins "
                    "(use {time} to include the starting time, e.g. 'Race starts in "
                    "{time}'). The countdown waits for this announcement to finish."
                ),
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_START_ANNOUNCEMENT,
                label="Race Start Announcement",
                field_type=UIFieldType.TEXT,
                value=DEFAULT_START_ANNOUNCEMENT,
                desc=(
                    "Optional custom phrase spoken when the countdown reaches zero "
                    "(e.g. 'Go!' or 'Pilots launch!'). Leave blank to skip."
                ),
            ),
            panel=PANEL_ID,
        )

        self._rhapi.fields.register_option(
            UIField(
                name=OPT_ANNOUNCE_HEAT_AND_PILOTS,
                label="Announce Race & Pilots",
                field_type=UIFieldType.CHECKBOX,
                value=DEFAULT_ANNOUNCE_HEAT_AND_PILOTS,
                desc=(
                    "Speak the current race/heat name and assigned pilot names "
                    "at the beginning of the countdown."
                ),
            ),
            panel=PANEL_ID,
        )

        if hasattr(UIFieldType, "STATUS") and hasattr(self._rhapi.ui, "update_field"):
            self._rhapi.fields.register_option(
                UIField(
                    name=FIELD_STATUS,
                    label="Countdown Status",
                    field_type=UIFieldType.STATUS,
                    value="Idle",
                ),
                panel=PANEL_ID,
            )
            self._has_status_field = True

        self._rhapi.ui.register_quickbutton(
            PANEL_ID,
            "countdown2start_begin",
            "Start Countdown",
            self.start_countdown,
        )
        self._rhapi.ui.register_quickbutton(
            PANEL_ID,
            "countdown2start_cancel",
            "Cancel Countdown",
            self.cancel_countdown,
        )

        self._register_run_page_assets()

    def _register_run_page_assets(self) -> None:
        """Serve and attach the Run-page split-button dropdown script and stylesheet."""
        if Blueprint is None or not hasattr(self._rhapi.ui, "blueprint_add"):
            logger.warning(
                "Countdown2Start: unable to register Run-page dropdown assets "
                "(Blueprint API unavailable)."
            )
            return

        static_dir = str(pathlib.Path(__file__).resolve().parent / "static")
        css_url = f"/{PANEL_ID}/static/countdown2start.css"
        script_url = f"/{PANEL_ID}/static/countdown2start.js"

        bp = Blueprint(
            PANEL_ID,
            __name__,
            static_folder=static_dir,
            static_url_path=f"/{PANEL_ID}/static",
        )

        if hasattr(self._rhapi.ui, "register_stylesheet") and hasattr(
            self._rhapi.ui, "register_script"
        ):
            self._rhapi.ui.blueprint_add(bp)
            self._rhapi.ui.register_stylesheet("run", css_url)
            self._rhapi.ui.register_script("run", script_url)
            return

        # RotorHazard <= 4.4 does not expose register_script/register_stylesheet;
        # inject the script and stylesheet tags into /run HTML responses instead.
        @bp.after_app_request
        def _inject_countdown2start_assets(response: Any) -> Any:
            if (
                request is not None
                and request.path in ("/run", "/run/")
                and response.status_code == 200
                and not response.direct_passthrough
                and "text/html" in (response.content_type or "")
            ):
                body = response.get_data(as_text=True)
                updated = inject_assets_into_html(body, css_url, script_url)
                if updated != body:
                    response.set_data(updated)
            return response

        self._rhapi.ui.blueprint_add(bp)

    def register_events(self) -> None:
        """Bind RotorHazard lifecycle events and Socket.IO actions."""
        self._rhapi.events.on(Evt.RACE_STAGE, self._on_race_stage)
        self._rhapi.events.on(Evt.RACE_START, self._on_race_start)
        self._rhapi.events.on(Evt.RACE_STOP, self._on_race_stop)
        self._rhapi.events.on(Evt.SHUTDOWN, self._on_shutdown)

        if hasattr(self._rhapi.ui, "socket_listen"):
            self._rhapi.ui.socket_listen("countdown2start_begin", self.start_countdown)
            self._rhapi.ui.socket_listen(
                "countdown2start_cancel", self.cancel_countdown
            )

    def _set_status(
        self,
        text: str,
        *,
        remaining: int | None = None,
        clock: str | None = None,
        restore_clock: bool = False,
    ) -> None:
        if self._has_status_field:
            try:
                self._rhapi.ui.update_field(PANEL_ID, FIELD_STATUS, text)
            except Exception:  # pragma: no cover - defensive for older RHUI
                logger.debug(
                    "Unable to update Countdown2Start status field", exc_info=True
                )
        if hasattr(self._rhapi.ui, "socket_broadcast"):
            try:
                self._rhapi.ui.socket_broadcast(
                    "countdown2start_state",
                    {
                        "running": self._running,
                        "status": text,
                        "remaining": remaining,
                        "clock": clock,
                        "restore_clock": restore_clock,
                    },
                )
            except Exception:  # pragma: no cover - defensive for older RHUI
                logger.debug("Unable to broadcast Countdown2Start state", exc_info=True)

    def _get_int_option(self, name: str, default: int, minimum: int = 0) -> int:
        raw = self._rhapi.db.option(name, default=default, as_int=True)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        return max(minimum, value)

    def _get_skip_staging_delay(self) -> bool:
        raw = self._rhapi.db.option(
            OPT_SKIP_STAGING_DELAY, default=DEFAULT_SKIP_STAGING_DELAY
        )
        return parse_bool_option(raw, default=DEFAULT_SKIP_STAGING_DELAY)

    def _get_str_option(self, name: str, default: str = "") -> str:
        raw = self._rhapi.db.option(name, default=default)
        if not isinstance(raw, str):
            return ""
        return raw.strip()

    def _get_countdown_start_announcement(self) -> str:
        return self._get_str_option(
            OPT_COUNTDOWN_START_ANNOUNCEMENT, DEFAULT_COUNTDOWN_START_ANNOUNCEMENT
        )

    def _get_start_announcement(self) -> str:
        return self._get_str_option(OPT_START_ANNOUNCEMENT, DEFAULT_START_ANNOUNCEMENT)

    def _get_announce_heat_and_pilots(self) -> bool:
        raw = self._rhapi.db.option(
            OPT_ANNOUNCE_HEAT_AND_PILOTS, default=DEFAULT_ANNOUNCE_HEAT_AND_PILOTS
        )
        return parse_bool_option(raw, default=DEFAULT_ANNOUNCE_HEAT_AND_PILOTS)

    def _resolve_race_name(self, heat_id: Any) -> str:
        heat = self._rhapi.db.heat_by_id(heat_id) if heat_id else None
        if heat is None:
            return ""
        heat_label = (
            getattr(heat, "display_name", None)
            or getattr(heat, "name", None)
            or f"Heat {heat.id}"
        )
        class_id = getattr(heat, "class_id", None)
        if not class_id or not hasattr(self._rhapi.db, "raceclass_by_id"):
            return heat_label
        raceclass = self._rhapi.db.raceclass_by_id(class_id)
        if raceclass is None:
            return heat_label
        class_label = (
            getattr(raceclass, "display_name", None)
            or getattr(raceclass, "name", None)
            or ""
        )
        if class_label and class_label != heat_label:
            return f"{class_label}, {heat_label}"
        return heat_label

    def _resolve_pilot_ids(self, heat_id: Any) -> list[int]:
        if heat_id and hasattr(self._rhapi.db, "slots_by_heat"):
            slots = self._rhapi.db.slots_by_heat(heat_id) or []
            sorted_slots = sorted(
                slots,
                key=lambda s: (
                    getattr(s, "node_index", 0)
                    if getattr(s, "node_index", None) is not None
                    else 0
                ),
            )
            return [
                pid for slot in sorted_slots if (pid := getattr(slot, "pilot_id", None))
            ]

        node_pilots = getattr(self._rhapi.race, "pilots", None) or {}
        if isinstance(node_pilots, dict):
            return [pid for idx in sorted(node_pilots) if (pid := node_pilots[idx])]
        return []

    def _resolve_pilot_names(self, heat_id: Any) -> list[str]:
        pilot_names: list[str] = []
        seen_names: set[str] = set()
        for pid in self._resolve_pilot_ids(heat_id):
            pilot = self._rhapi.db.pilot_by_id(pid)
            if pilot is None:
                continue
            spoken_name = (
                getattr(pilot, "phonetic", None)
                or getattr(pilot, "callsign", None)
                or getattr(pilot, "name", None)
                or ""
            ).strip()
            if spoken_name and spoken_name not in seen_names:
                seen_names.add(spoken_name)
                pilot_names.append(spoken_name)
        return pilot_names

    def _get_heat_and_pilots_callout(self) -> str:
        """Look up the active heat/class name and assigned pilot names from RHAPI."""
        try:
            heat_id = getattr(self._rhapi.race, "heat", None)
            race_name = self._resolve_race_name(heat_id)
            pilot_names = self._resolve_pilot_names(heat_id)
        except Exception:
            logger.debug(
                "Unable to resolve race name and pilot names for callout",
                exc_info=True,
            )
            return ""
        return format_heat_and_pilots_callout(race_name, pilot_names)

    def _is_race_ready(self) -> bool:
        status = self._rhapi.race.status
        if RaceStatus is not None:
            return status == RaceStatus.READY
        return status == 0

    def _build_config(self) -> CountdownConfig:
        heat_and_pilots = (
            self._get_heat_and_pilots_callout()
            if self._get_announce_heat_and_pilots()
            else ""
        )
        return CountdownConfig(
            duration=self._get_int_option(
                OPT_DURATION, DEFAULT_DURATION_SEC, minimum=1
            ),
            interval=self._get_int_option(
                OPT_INTERVAL, DEFAULT_INTERVAL_SEC, minimum=1
            ),
            final_countdown=self._get_int_option(
                OPT_FINAL_COUNTDOWN, DEFAULT_FINAL_COUNTDOWN_SEC, minimum=0
            ),
            skip_staging_delay=self._get_skip_staging_delay(),
            countdown_start_announcement=self._get_countdown_start_announcement(),
            start_announcement=self._get_start_announcement(),
            heat_and_pilots_callout=heat_and_pilots,
        )

    def start_countdown(self, _args: Any = None) -> bool:
        """Begin a new timed countdown if the race timer is READY."""
        if self._running:
            self._rhapi.ui.message_notify(
                "Countdown2Start countdown is already running."
            )
            return False

        if not self._is_race_ready():
            self._rhapi.ui.message_notify(
                "Cannot start Countdown2Start countdown: race status must be Ready."
            )
            return False

        config = self._build_config()
        self._active_token += 1
        token = self._active_token
        self._running = True

        logger.info(
            "Starting Countdown2Start countdown: duration=%ss, interval=%ss, "
            "final=%ss, skip_staging=%s",
            config.duration,
            config.interval,
            config.final_countdown,
            config.skip_staging_delay,
        )
        self._rhapi.ui.message_notify(
            f"Countdown2Start: {format_status_clock(config.duration)} "
            "countdown started."
        )
        self._active_greenlet = self._spawn(self._run_countdown, token, config)
        return True

    def cancel_countdown(self, _args: Any = None, *, silent: bool = False) -> bool:
        """Cancel an active timed countdown."""
        if not self._running:
            if not silent:
                self._rhapi.ui.message_notify(
                    "No Countdown2Start countdown is currently running."
                )
            return False

        self._active_token += 1
        self._running = False
        greenlet = self._active_greenlet
        self._active_greenlet = None

        if (
            greenlet is not None
            and gevent is not None
            and hasattr(greenlet, "kill")
            and gevent.getcurrent() is not greenlet
        ):
            greenlet.kill(block=False)

        self._set_status("Idle", restore_clock=True)
        logger.info("Countdown2Start countdown cancelled.")
        if not silent:
            self._rhapi.ui.message_notify("Countdown2Start countdown cancelled.")
            self._rhapi.ui.message_speak("Countdown cancelled")
        return True

    @staticmethod
    def _build_countdown_events(
        start_mono: float,
        config: CountdownConfig,
        *,
        intro_includes_time: bool,
    ) -> list[tuple[float, int, str, Any]]:
        target_mono = start_mono + config.duration
        events: list[tuple[float, int, str, Any]] = []

        for remaining in range(config.duration, 0, -1):
            tick_time = target_mono - remaining
            events.append((tick_time, 1, "clock", remaining))

            if remaining == config.duration and intro_includes_time:
                continue
            if should_announce(
                remaining, config.duration, config.interval, config.final_countdown
            ):
                speak_time = max(start_mono, tick_time - TTS_LEAD_SEC)
                callout = format_callout_text(remaining, config.final_countdown)
                events.append((speak_time, 2, "speak", callout))

        stage_time = (
            max(start_mono, target_mono - PRE_STAGE_LEAD_SEC)
            if config.skip_staging_delay
            else target_mono
        )
        stage_kind = "stage_immediate" if config.skip_staging_delay else "stage_normal"
        events.append((stage_time, 3, stage_kind, None))
        if config.start_announcement:
            events.append((stage_time, 4, "speak_start", config.start_announcement))

        events.sort(key=lambda item: (item[0], item[1]))
        return events

    def _run_intro(self, token: int, config: CountdownConfig) -> tuple[bool, bool]:
        """Speak the optional opening announcement and wait for it to finish.

        Returns ``(should_continue, intro_includes_time)``.
        """
        custom_intro, intro_includes_time = format_countdown_start_announcement(
            config.countdown_start_announcement,
            config.duration,
            config.final_countdown,
        )
        intro_parts = [
            part for part in (config.heat_and_pilots_callout, custom_intro) if part
        ]
        intro_text = " ".join(intro_parts)
        if not intro_text:
            return True, intro_includes_time

        if not self._is_token_active(token) or not self._is_race_ready():
            self._finish_state(token, "Idle", restore_clock=True)
            return False, intro_includes_time

        self._set_status(
            "Announcing...",
            remaining=config.duration,
            clock=f"-{format_status_clock(config.duration)}",
        )
        self._rhapi.ui.message_speak(intro_text)
        intro_wait = estimate_speech_duration_sec(intro_text)
        if intro_wait > 0:
            self._sleep(intro_wait)
        return self._is_token_active(token), intro_includes_time

    def _handle_stage_event(
        self, token: int, target_mono: float, *, immediate: bool
    ) -> bool:
        if not self._is_race_ready():
            logger.info("Skipping race start because race is no longer Ready.")
            self._finish_state(token, "Idle", restore_clock=True)
            return False

        if immediate:
            seconds_to_zero = max(0.05, target_mono - self._monotonic())
            target_epoch_ms = int((self._wall_time() + seconds_to_zero) * 1000)
            stage_result = self._trigger_race_stage(
                {"start_time_epoch_ms": target_epoch_ms}
            )
        else:
            stage_result = self._trigger_race_stage(None)

        if stage_result is False:
            self._finish_state(token, "Idle", restore_clock=True)
            return False
        return True

    def _execute_event(
        self,
        token: int,
        target_mono: float,
        event: tuple[str, Any],
        *,
        staged: bool,
    ) -> tuple[bool, bool]:
        """Run one scheduled timeline event. Returns ``(keep_going, staged)``."""
        kind, payload = event
        if kind in ("clock", "speak"):
            if not staged and not self._is_race_ready():
                logger.info(
                    "Stopping Countdown2Start countdown because race is no longer "
                    "Ready."
                )
                self._finish_state(token, "Idle", restore_clock=True)
                return False, staged
            if kind == "clock":
                clock_text = format_status_clock(payload)
                self._set_status(
                    f"Counting down: {clock_text}",
                    remaining=payload,
                    clock=f"-{clock_text}",
                )
            else:
                self._rhapi.ui.message_speak(payload)
            return True, staged

        if kind in ("stage_immediate", "stage_normal"):
            ok = self._handle_stage_event(
                token, target_mono, immediate=(kind == "stage_immediate")
            )
            return ok, ok

        if kind == "speak_start" and staged:
            self._rhapi.ui.message_speak(payload)
        return True, staged

    def _run_countdown(self, token: int, config: CountdownConfig) -> None:
        try:
            keep_going, intro_includes_time = self._run_intro(token, config)
            if not keep_going:
                return

            start_mono = self._monotonic()
            target_mono = start_mono + config.duration
            events = self._build_countdown_events(
                start_mono, config, intro_includes_time=intro_includes_time
            )

            staged = False
            for event_time, _priority, kind, payload in events:
                sleep_duration = event_time - self._monotonic()
                if sleep_duration > 0:
                    self._sleep(sleep_duration)
                if not self._is_token_active(token):
                    return
                keep_going, staged = self._execute_event(
                    token, target_mono, (kind, payload), staged=staged
                )
                if not keep_going:
                    return

            remaining_to_zero = target_mono - self._monotonic()
            if remaining_to_zero > 0:
                self._sleep(remaining_to_zero)

            if self._is_token_active(token):
                self._finish_state(token, "Starting race...")
        except Exception:
            logger.exception("Error during Countdown2Start countdown")
            self._finish_state(token, "Idle", restore_clock=True)

    def _is_token_active(self, token: int) -> bool:
        return self._running and self._active_token == token

    def _finish_state(
        self,
        token: int,
        status_text: str,
        *,
        remaining: int | None = None,
        clock: str | None = None,
        restore_clock: bool = False,
    ) -> None:
        if self._active_token == token:
            self._running = False
            self._active_greenlet = None
        self._set_status(
            status_text,
            remaining=remaining,
            clock=clock,
            restore_clock=restore_clock,
        )

    def _trigger_race_stage(self, stage_args: dict[str, Any] | None) -> Any:
        self._staging_from_plugin = True
        try:
            if stage_args is not None:
                return self._rhapi.race.stage(stage_args)
            return self._rhapi.race.stage()
        finally:
            self._staging_from_plugin = False

    def _on_race_stage(self, _args: Any = None) -> None:
        if self._staging_from_plugin:
            return
        if self._running:
            logger.info("Race staged externally; cancelling Countdown2Start countdown.")
            self.cancel_countdown(silent=True)

    def _on_race_start(self, _args: Any = None) -> None:
        if self._running:
            self.cancel_countdown(silent=True)
        else:
            self._set_status("Idle")

    def _on_race_stop(self, _args: Any = None) -> None:
        if self._running:
            self.cancel_countdown(silent=True)

    def _on_shutdown(self, _args: Any = None) -> None:
        if self._running:
            self.cancel_countdown(silent=True)


def initialize(rhapi: Any) -> None:
    """RotorHazard plugin entry point."""
    controller = Countdown2StartController(rhapi)
    controller.setup_ui()
    controller.register_events()
    logger.info("Countdown2Start plugin initialized.")
