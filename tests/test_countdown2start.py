"""Unit tests for the RotorHazard Countdown2Start plugin."""

# ruff: noqa: PT009, SLF001

from __future__ import annotations

import json
import pathlib
import sys
import unittest
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

# Allow importing the plugin without a full RotorHazard installation.
ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from custom_plugins.countdown2start import (  # noqa: E402
    OPT_ANNOUNCE_HEAT_AND_PILOTS,
    OPT_COUNTDOWN_START_ANNOUNCEMENT,
    OPT_DURATION,
    OPT_FINAL_COUNTDOWN,
    OPT_INTERVAL,
    OPT_SKIP_STAGING_DELAY,
    OPT_START_ANNOUNCEMENT,
    PRE_STAGE_LEAD_SEC,
    TTS_LEAD_SEC,
    Countdown2StartController,
    estimate_speech_duration_sec,
    format_callout_text,
    format_countdown_start_announcement,
    format_heat_and_pilots_callout,
    format_status_clock,
    inject_assets_into_html,
    parse_bool_option,
    should_announce,
)


class FakeClock:
    """Deterministic monotonic + wall clock for fast, drift-free tests."""

    def __init__(
        self, start_mono: float = 1000.0, start_wall: float = 1_700_000_000.0
    ) -> None:
        """Initialize deterministic clock starting timestamps."""
        self.mono = start_mono
        self.wall = start_wall

    def monotonic(self) -> float:
        """Return current monotonic timestamp."""
        return self.mono

    def time(self) -> float:
        """Return current wall-clock timestamp."""
        return self.wall

    def sleep(self, seconds: float) -> None:
        """Advance both monotonic and wall clocks by ``seconds``."""
        self.mono += seconds
        self.wall += seconds


@dataclass
class FakeRaceData:
    """Fixture data for heats, classes, slots, and pilots in FakeRHAPI."""

    heat_id: int = 1
    heats: dict[int, Any] = field(default_factory=dict)
    raceclasses: dict[int, Any] = field(default_factory=dict)
    slots_by_heat: dict[int, list[Any]] = field(default_factory=dict)
    pilots: dict[int, Any] = field(default_factory=dict)


class FakeRHAPI:
    """Minimal mock of RotorHazard's RHAPI surface used by Countdown2StartController."""

    def __init__(
        self,
        options: dict[str, Any] | None = None,
        race_status: int = 0,
        race_data: FakeRaceData | None = None,
    ) -> None:
        """Initialize mock RHAPI with options, race status, and optional race data."""
        data = race_data or FakeRaceData()
        self._options: dict[str, Any] = dict(options or {})
        self._heats = dict(data.heats)
        self._raceclasses = dict(data.raceclasses)
        self._slots_by_heat = dict(data.slots_by_heat)
        self._pilots = dict(data.pilots)
        self.spoken: list[tuple[float, str]] = []
        self.notified: list[str] = []
        self.stage_calls: list[Any] = []
        self.status_updates: list[str] = []
        self.broadcasts: list[tuple[str, Any]] = []
        self.clock: FakeClock | None = None

        self.db = SimpleNamespace(
            option=self._get_option,
            heat_by_id=self._heats.get,
            raceclass_by_id=self._raceclasses.get,
            slots_by_heat=self._get_slots_by_heat,
            pilot_by_id=self._pilots.get,
        )
        self.ui = SimpleNamespace(
            message_speak=self._message_speak,
            message_notify=self._message_notify,
            update_field=self._update_field,
            socket_broadcast=self._socket_broadcast,
        )
        self.race = SimpleNamespace(
            status=race_status,
            heat=data.heat_id,
            pilots={},
            stage=self._stage,
        )

    def _get_slots_by_heat(self, heat_id: int) -> list[Any]:
        return self._slots_by_heat.get(heat_id, [])

    def _get_option(
        self, name: str, *, default: Any = False, as_int: bool = False
    ) -> Any:
        val = self._options.get(name, default)
        if as_int:
            return int(val)
        return val

    def _message_speak(self, message: str) -> None:
        t = self.clock.mono if self.clock is not None else 0.0
        self.spoken.append((t, message))

    def _message_notify(self, message: str) -> None:
        self.notified.append(message)

    def _update_field(self, _panel: str, _name: str, value: str) -> bool:
        self.status_updates.append(value)
        return True

    def _socket_broadcast(self, message: str, data: Any) -> None:
        self.broadcasts.append((message, data))

    def _stage(self, args: Any = None) -> None:
        self.stage_calls.append(args)


class TestHelpers(unittest.TestCase):
    """Tests for pure formatting and helper functions."""

    def test_format_callout_text(self) -> None:
        """Verify natural TTS callout phrasing for minutes, seconds, and final ticks."""
        self.assertEqual(format_callout_text(120, 10), "2 minutes")
        self.assertEqual(format_callout_text(90, 10), "1 minute 30 seconds")
        self.assertEqual(format_callout_text(60, 10), "1 minute")
        self.assertEqual(format_callout_text(50, 10), "50 seconds")
        self.assertEqual(format_callout_text(20, 10), "20 seconds")
        self.assertEqual(format_callout_text(10, 10), "10")
        self.assertEqual(format_callout_text(1, 10), "1")

    def test_format_countdown_start_announcement(self) -> None:
        """Verify {time} placeholder substitution and empty handling."""
        self.assertEqual(format_countdown_start_announcement("", 60, 10), ("", False))
        self.assertEqual(
            format_countdown_start_announcement("Race starts in {time}", 60, 10),
            ("Race starts in 1 minute", True),
        )
        self.assertEqual(
            format_countdown_start_announcement("Pilots to the line", 60, 10),
            ("Pilots to the line", False),
        )

    def test_estimate_speech_duration_sec(self) -> None:
        """Verify speech duration estimation scales with phrase length."""
        self.assertEqual(estimate_speech_duration_sec(""), 0.0)
        self.assertGreater(estimate_speech_duration_sec("Pilots to the line"), 1.0)
        self.assertGreater(
            estimate_speech_duration_sec("Open Class, Heat 2. Pilots: Alpha, Bravo."),
            estimate_speech_duration_sec("Pilots to the line"),
        )

    def test_format_heat_and_pilots_callout(self) -> None:
        """Verify race name and pilot list callout formatting."""
        self.assertEqual(
            format_heat_and_pilots_callout("Open Class, Heat 1", ["Alpha", "Bravo"]),
            "Open Class, Heat 1. Pilots: Alpha, Bravo.",
        )
        self.assertEqual(format_heat_and_pilots_callout("Heat 2", []), "Heat 2.")
        self.assertEqual(
            format_heat_and_pilots_callout("", ["Alpha"]), "Pilots: Alpha."
        )
        self.assertEqual(format_heat_and_pilots_callout("", []), "")

    def test_should_announce_60s_default(self) -> None:
        """Verify 60s countdown calls every 10s plus final 10 seconds."""
        announced = [
            sec for sec in range(60, 0, -1) if should_announce(sec, 60, 10, 10)
        ]
        self.assertEqual(
            announced,
            [60, 50, 40, 30, 20, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1],
        )

    def test_should_announce_non_multiple_duration(self) -> None:
        """Verify non-multiple durations still announce the initial second."""
        announced = [
            sec for sec in range(45, 0, -1) if should_announce(sec, 45, 10, 10)
        ]
        self.assertEqual(
            announced,
            [45, 40, 30, 20, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1],
        )

    def test_inject_assets_into_html(self) -> None:
        """Verify HTML asset injection inserts tags once before </body>."""
        html = "<html><body><button id='start_race'>Start Race</button></body></html>"
        css_url = "/countdown2start/static/countdown2start.css"
        js_url = "/countdown2start/static/countdown2start.js"
        out = inject_assets_into_html(html, css_url, js_url)
        self.assertIn(f'<link rel="stylesheet" href="{css_url}">', out)
        self.assertIn(f'<script type="text/javascript" src="{js_url}"></script>', out)
        self.assertEqual(inject_assets_into_html(out, css_url, js_url), out)

    def test_format_status_clock(self) -> None:
        """Verify M:SS status clock formatting."""
        self.assertEqual(format_status_clock(60), "1:00")
        self.assertEqual(format_status_clock(5), "0:05")
        self.assertEqual(format_status_clock(0), "0:00")

    def test_parse_bool_option(self) -> None:
        """Verify RotorHazard option values parse to booleans."""
        self.assertTrue(parse_bool_option("1"))
        self.assertTrue(parse_bool_option("true"))
        self.assertTrue(parse_bool_option(value=True))
        self.assertFalse(parse_bool_option("0"))
        self.assertFalse(parse_bool_option("false"))
        self.assertFalse(parse_bool_option(value=False))


class TestCountdown2StartController(unittest.TestCase):
    """Tests for Countdown2StartController countdown lifecycle and staging."""

    def _make_controller(
        self,
        options: dict[str, Any] | None = None,
        race_status: int = 0,
        race_data: FakeRaceData | None = None,
    ) -> tuple[Countdown2StartController, FakeRHAPI, FakeClock]:
        clock = FakeClock()
        rhapi = FakeRHAPI(options=options, race_status=race_status, race_data=race_data)
        rhapi.clock = clock

        def sync_spawn(fn: Any, *args: Any, **kwargs: Any) -> None:
            fn(*args, **kwargs)

        controller = Countdown2StartController(
            rhapi,
            monotonic_fn=clock.monotonic,
            wall_time_fn=clock.time,
            sleep_fn=clock.sleep,
            spawn_fn=sync_spawn,
        )
        controller._has_status_field = True
        return controller, rhapi, clock

    def test_default_one_minute_countdown_immediate_start(self) -> None:
        """Verify 60s countdown callouts, lead timing, and immediate zero-lag start."""
        controller, rhapi, clock = self._make_controller(
            {
                OPT_DURATION: 60,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 10,
                OPT_SKIP_STAGING_DELAY: "1",
            }
        )

        started = controller.start_countdown()
        self.assertTrue(started)
        self.assertFalse(controller.is_running)

        expected_phrases = [
            "1 minute",
            "50 seconds",
            "40 seconds",
            "30 seconds",
            "20 seconds",
            "10",
            "9",
            "8",
            "7",
            "6",
            "5",
            "4",
            "3",
            "2",
            "1",
        ]
        self.assertEqual([msg for _, msg in rhapi.spoken], expected_phrases)

        expected_times = [
            1000.0,
            1010.0 - TTS_LEAD_SEC,
            1020.0 - TTS_LEAD_SEC,
            1030.0 - TTS_LEAD_SEC,
            1040.0 - TTS_LEAD_SEC,
            1050.0 - TTS_LEAD_SEC,
            1051.0 - TTS_LEAD_SEC,
            1052.0 - TTS_LEAD_SEC,
            1053.0 - TTS_LEAD_SEC,
            1054.0 - TTS_LEAD_SEC,
            1055.0 - TTS_LEAD_SEC,
            1056.0 - TTS_LEAD_SEC,
            1057.0 - TTS_LEAD_SEC,
            1058.0 - TTS_LEAD_SEC,
            1059.0 - TTS_LEAD_SEC,
        ]
        for actual_t, expected_t in zip(
            [t for t, _ in rhapi.spoken], expected_times, strict=True
        ):
            self.assertAlmostEqual(actual_t, expected_t)

        self.assertAlmostEqual(clock.monotonic(), 1060.0)
        self.assertEqual(len(rhapi.stage_calls), 1)
        self.assertEqual(
            rhapi.stage_calls[0],
            {"start_time_epoch_ms": int((1_700_000_000.0 + 60.0) * 1000)},
        )
        self.assertEqual(rhapi.status_updates[-2], "Counting down: 0:01")
        self.assertEqual(rhapi.status_updates[-1], "Starting race...")

        controller._on_race_start()
        self.assertEqual(rhapi.status_updates[-1], "Idle")

    def test_countdown_with_custom_start_announcements(self) -> None:
        """Verify intro announcement with {time} waits before ticking and start text."""
        controller, rhapi, clock = self._make_controller(
            {
                OPT_DURATION: 20,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 2,
                OPT_SKIP_STAGING_DELAY: "1",
                OPT_COUNTDOWN_START_ANNOUNCEMENT: "Race starts in {time}",
                OPT_START_ANNOUNCEMENT: "  Pilots launch!  ",
            }
        )

        intro_wait = estimate_speech_duration_sec("Race starts in 20 seconds")
        self.assertTrue(controller.start_countdown())
        self.assertEqual(rhapi.status_updates[0], "Announcing...")
        self.assertEqual(rhapi.status_updates[1], "Counting down: 0:20")
        expected_spoken = [
            (1000.0, "Race starts in 20 seconds"),
            (1000.0 + intro_wait + 10.0 - TTS_LEAD_SEC, "10 seconds"),
            (1000.0 + intro_wait + 18.0 - TTS_LEAD_SEC, "2"),
            (1000.0 + intro_wait + 19.0 - TTS_LEAD_SEC, "1"),
            (1000.0 + intro_wait + 20.0 - PRE_STAGE_LEAD_SEC, "Pilots launch!"),
        ]
        self.assertEqual(len(rhapi.spoken), len(expected_spoken))
        for (actual_t, actual_msg), (exp_t, exp_msg) in zip(
            rhapi.spoken, expected_spoken, strict=True
        ):
            self.assertAlmostEqual(actual_t, exp_t)
            self.assertEqual(actual_msg, exp_msg)
        self.assertAlmostEqual(clock.monotonic(), 1000.0 + intro_wait + 20.0)
        self.assertEqual(len(rhapi.stage_calls), 1)

    def test_countdown_waits_for_intro_without_time_placeholder(self) -> None:
        """Verify intro without {time} waits and then speaks the initial duration."""
        controller, rhapi, clock = self._make_controller(
            {
                OPT_DURATION: 20,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 2,
                OPT_SKIP_STAGING_DELAY: "1",
                OPT_COUNTDOWN_START_ANNOUNCEMENT: "Pilots to the line",
            }
        )

        intro_wait = estimate_speech_duration_sec("Pilots to the line")
        self.assertTrue(controller.start_countdown())
        expected_spoken = [
            (1000.0, "Pilots to the line"),
            (1000.0 + intro_wait, "20 seconds"),
            (1000.0 + intro_wait + 10.0 - TTS_LEAD_SEC, "10 seconds"),
            (1000.0 + intro_wait + 18.0 - TTS_LEAD_SEC, "2"),
            (1000.0 + intro_wait + 19.0 - TTS_LEAD_SEC, "1"),
        ]
        self.assertEqual(len(rhapi.spoken), len(expected_spoken))
        for (actual_t, actual_msg), (exp_t, exp_msg) in zip(
            rhapi.spoken, expected_spoken, strict=True
        ):
            self.assertAlmostEqual(actual_t, exp_t)
            self.assertEqual(actual_msg, exp_msg)
        self.assertAlmostEqual(clock.monotonic(), 1000.0 + intro_wait + 20.0)

    def test_countdown_announces_heat_and_pilots_when_enabled(self) -> None:
        """Verify class, heat, and pilot names are prepended to the opening intro."""
        race_data = FakeRaceData(
            heat_id=2,
            heats={2: SimpleNamespace(id=2, display_name="Heat 2", class_id=5)},
            raceclasses={5: SimpleNamespace(id=5, display_name="Open Class")},
            slots_by_heat={
                2: [
                    SimpleNamespace(node_index=1, pilot_id=12),
                    SimpleNamespace(node_index=0, pilot_id=11),
                    SimpleNamespace(node_index=2, pilot_id=0),
                ]
            },
            pilots={
                11: SimpleNamespace(id=11, callsign="PilotA", phonetic="Alpha"),
                12: SimpleNamespace(id=12, callsign="Bravo", phonetic=""),
            },
        )
        controller, rhapi, clock = self._make_controller(
            {
                OPT_DURATION: 20,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 2,
                OPT_SKIP_STAGING_DELAY: "1",
                OPT_ANNOUNCE_HEAT_AND_PILOTS: "1",
                OPT_COUNTDOWN_START_ANNOUNCEMENT: "Race starts in {time}",
            },
            race_data=race_data,
        )

        expected_intro = (
            "Open Class, Heat 2. Pilots: Alpha, Bravo. Race starts in 20 seconds"
        )
        intro_wait = estimate_speech_duration_sec(expected_intro)
        self.assertTrue(controller.start_countdown())
        self.assertEqual(rhapi.spoken[0], (1000.0, expected_intro))
        self.assertAlmostEqual(
            rhapi.spoken[1][0], 1000.0 + intro_wait + 10.0 - TTS_LEAD_SEC
        )
        self.assertEqual(rhapi.spoken[1][1], "10 seconds")
        self.assertAlmostEqual(clock.monotonic(), 1000.0 + intro_wait + 20.0)

    def test_countdown_with_normal_staging_at_zero(self) -> None:
        """Verify normal RotorHazard staging is called at zero when skip is disabled."""
        controller, rhapi, clock = self._make_controller(
            {
                OPT_DURATION: 5,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 5,
                OPT_SKIP_STAGING_DELAY: "0",
            }
        )

        self.assertTrue(controller.start_countdown())
        self.assertEqual([msg for _, msg in rhapi.spoken], ["5", "4", "3", "2", "1"])
        self.assertEqual(clock.monotonic(), 1005.0)
        self.assertEqual(rhapi.stage_calls, [None])

    def test_refuses_to_start_when_not_ready(self) -> None:
        """Verify countdown refuses to start when race status is not Ready."""
        controller, rhapi, _ = self._make_controller(race_status=1)
        self.assertFalse(controller.start_countdown())
        self.assertEqual(rhapi.spoken, [])
        self.assertEqual(rhapi.stage_calls, [])
        self.assertTrue(any("Ready" in msg for msg in rhapi.notified))

    def test_cancel_during_countdown(self) -> None:
        """Verify cancelling mid-countdown halts staging and announces cancellation."""
        clock = FakeClock()
        rhapi = FakeRHAPI(
            options={
                OPT_DURATION: 30,
                OPT_INTERVAL: 10,
                OPT_FINAL_COUNTDOWN: 10,
                OPT_SKIP_STAGING_DELAY: "1",
            }
        )
        rhapi.clock = clock

        controller_ref: list[Countdown2StartController] = []

        def cancel_after_first_sleep(seconds: float) -> None:
            clock.sleep(seconds)
            controller_ref[0].cancel_countdown()

        def sync_spawn(fn: Any, *args: Any, **kwargs: Any) -> None:
            fn(*args, **kwargs)

        controller = Countdown2StartController(
            rhapi,
            monotonic_fn=clock.monotonic,
            wall_time_fn=clock.time,
            sleep_fn=cancel_after_first_sleep,
            spawn_fn=sync_spawn,
        )
        controller_ref.append(controller)

        self.assertTrue(controller.start_countdown())
        self.assertFalse(controller.is_running)
        self.assertEqual(rhapi.stage_calls, [])
        self.assertEqual(
            [msg for _, msg in rhapi.spoken],
            ["30 seconds", "Countdown cancelled"],
        )

    def test_manifest_json_is_valid(self) -> None:
        """Verify manifest.json contains required RotorHazard metadata."""
        manifest_path = (
            ROOT_DIR / "custom_plugins" / "countdown2start" / "manifest.json"
        )
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key in (
            "domain",
            "name",
            "author",
            "description",
            "version",
            "required_rhapi_version",
        ):
            self.assertIn(key, data)
            self.assertTrue(data[key])
        self.assertEqual(data["domain"], "countdown2start")

    def test_static_assets_exist_and_state_broadcasts(self) -> None:
        """Verify static JS/CSS assets exist and clock state broadcasts cleanly."""
        static_dir = ROOT_DIR / "custom_plugins" / "countdown2start" / "static"
        self.assertTrue((static_dir / "countdown2start.js").is_file())
        self.assertTrue((static_dir / "countdown2start.css").is_file())

        controller, rhapi, _ = self._make_controller(
            {OPT_DURATION: 2, OPT_FINAL_COUNTDOWN: 2}
        )
        self.assertTrue(controller.start_countdown())
        state_payloads = [
            payload
            for msg, payload in rhapi.broadcasts
            if msg == "countdown2start_state"
        ]
        self.assertEqual(
            [p["clock"] for p in state_payloads],
            ["-0:02", "-0:01", None],
        )
        self.assertTrue(state_payloads[0]["running"])
        self.assertFalse(state_payloads[-1]["running"])
        self.assertFalse(state_payloads[-1]["restore_clock"])

        controller._on_race_start()
        self.assertIsNone(rhapi.broadcasts[-1][1]["clock"])
        self.assertFalse(rhapi.broadcasts[-1][1]["restore_clock"])


if __name__ == "__main__":
    unittest.main()
