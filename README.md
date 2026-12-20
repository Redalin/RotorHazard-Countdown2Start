# Countdown2Start — RotorHazard Plugin

A [RotorHazard](https://github.com/RotorHazard/RotorHazard) plugin that adds a configurable countdown start clock to the **Run** page.

The race organiser sets a start clock duration (for example, 60 seconds), starts the countdown, and RotorHazard speaks the time remaining at regular intervals (default every 10 seconds) and counts down every second of the final 10 seconds before starting the race as normal.

## Features

- **Top-Bar Start Race Mode Selector & Clock**: Adds a dropdown chevron (`▾`) beside the **Start Race** button at the top of the Run page to switch the button's mode between **Start Race** and **Start Countdown** (persisted across reloads), and displays the live countdown on the main timing clock at the top of the page. Clicking the main button triggers the selected mode, or cancels an active countdown.
- **Run Page Controls**: Adds a **Countdown2Start** panel directly on the RotorHazard Run page with **Start Countdown** and **Cancel Countdown** buttons plus a live status display.
- **Configurable Countdown**:
  - **Start Clock Duration (seconds)** — default `60`
  - **Callout Interval (seconds)** — default `10`
  - **Final Countdown (seconds)** — default `10` (counts down `10, 9, 8, ..., 1`)
  - **Start Immediately at Zero** — default `enabled`. Uses RotorHazard's scheduled start timestamp so the race starts right when the countdown reaches `0` (skipping RotorHazard's built-in staging tones and random start delay). Disable this option if you want normal staging tones/delay to run after the countdown reaches `0`.
  - **Countdown Start Announcement** — optional custom text spoken via TTS before the countdown clock starts. The countdown waits for this announcement (and any Race & Pilots callout) to finish before ticking down. Use `{time}` to include the starting time (e.g. `Race starts in {time}` → `Race starts in 1 minute`) without repeating it when the clock begins.
  - **Race Start Announcement** — optional custom text spoken via TTS when the countdown reaches `0` and the race starts (e.g. `Go!` or `Pilots launch!`). Leave blank to skip.
  - **Announce Race & Pilots** — optional checkbox (default `disabled`). When enabled, speaks the current class/heat name and assigned pilot names (using each pilot's phonetic name if set, otherwise callsign) at the beginning of the countdown.
- **Safe Lifecycle Handling**: Automatically prevents starting when the race timer is not `Ready`, and cancels any active countdown if a race is started or stopped manually or the server shuts down.

## Example Callouts (60s Default)

1. `1 minute`
2. `50 seconds`
3. `40 seconds`
4. `30 seconds`
5. `20 seconds`
6. `10`, `9`, `8`, `7`, `6`, `5`, `4`, `3`, `2`, `1`
7. Race starts and runs as normal.

## Installation

1. Copy the `custom_plugins/countdown2start` folder into your RotorHazard `plugins/` directory (for example `~/rh-data/plugins/countdown2start` or `src/server/plugins/countdown2start`).
2. Restart RotorHazard.
3. Open the **Run** page and expand the **Countdown2Start** panel.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

Distributed under the **MIT** License. See [`LICENSE`](LICENSE) for more information.
