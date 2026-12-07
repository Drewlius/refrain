# Refrain — agent notes

Python + PySide6 music player in `~/Projects/MusicProject`, src layout `src/refrain`, tests in `tests`.

## Commands

- Install: `.venv/bin/pip install -e '.[gui,dev,mcp,tts,reverb]'`
- Run app: `.venv/bin/refrain` · MCP server: `.venv/bin/refrain-mcp` (stdio)
- Lint/format: `.venv/bin/ruff format src tests -q && .venv/bin/ruff check src tests`
- Tests: `.venv/bin/python -m pytest tests/ -q` (single: `tests/test_tags.py::test_tag_roundtrip`)
- GUI smoke test headless: `QT_QPA_PLATFORM=offscreen .venv/bin/python ...`

## Hard rules (user's global AGENTS.md)

- **No type annotations or typing libraries in Python.** No `from __future__ import annotations`. Dataclass field annotations count too — `Tags`/`Track` are plain classes for this reason.
- No em dashes in responses. Keep replies short.
- `mcp_server.py` tool signatures keep their builtin annotations (`list[int]`, `str`): the MCP SDK needs them for schema generation. Exception to the rule, do not strip.

## Environment gotchas

- The venv **must** have `include-system-site-packages = true` in `.venv/pyvenv.cfg` (PyGObject/`gi` comes from the system, not pip). If the venv's python symlinks vanish after a system Python upgrade, `python3 -m venv .venv` repairs it without losing installed packages.
- `library.DEFAULT_DB_PATH` is computed **at import time** from `XDG_DATA_HOME`. For tests/demos set the env var in the shell before running Python, not after importing.
- **MCP code changes require killing `refrain-mcp` processes** (they are long-lived children of opencode/agent sessions and survive client restarts). Same for the app after GUI changes: kill the app process by matching `.venv/bin/python3 .venv/bin/refrain$`. Anchor the pgrep pattern or it kills your own shell.
- Playback tests need `mpv` and `ffmpeg` on PATH; they use mpv's `null` audio output. libmpv wants `LC_NUMERIC=C` set right before `mpv.MPV()` (Qt resets the locale).

## Non-obvious architecture

- **MPRIS** (`mpris.py`): Gio GDBus on its own thread with a **private `GLib.MainContext` pushed thread-default**. Using the default context silently hangs name acquisition when Qt is running. `Gio.VariantTuple` does not exist in PyGObject; build `GLib.Variant("(ss)", ...)` tuples.
- **Queue control is not MPRIS** (MPRIS can't set a queue): `control.py` uses a Linux abstract Unix socket namespaced by the runtime directory, so there is no filesystem node to delete or leave stale. MCP `play_playlist`/`play_tracks` and playlist-refresh notifications go through it; plain MPRIS Play only resumes. Do not add a polling timer for MCP database changes.
- **Tag writes** (`tags.py`): temp copy in same dir keeping the original suffix (mutagen detects WAV by extension), verify by re-reading, fsync file + dir, `os.replace`. WAV needs `add_tags()` (RIFF `_WaveID3`), tagless MP4 too.
- **Announcements** (`tts.py`): engine auto = Reverb if configured else Piper else espeak. An explicitly selected Reverb engine reports its own failure and never silently falls back. Config lives in QSettings("Refrain","Refrain") shared by GUI and MCP. Piper voice and pitch use `tts/piper/voice` and `tts/piper/pitch`; `REFRAIN_VOICE`/`REFRAIN_PITCH_SEMITONES` are fallbacks. Playback via `mpv --no-config --force-window=no` (user's mpv config would force a window).
- **Reverb-TTS**: transcript must match the reference clip **exactly** (extra words = garbled audio). m4a references are converted to WAV by `_reference_wav` (libsndfile can't read m4a). Weights are CC BY-NC 4.0, code Apache 2.0.
- **Play counts/scrobbles** use the same qualification rule (half the track or 4 min) in `scrobbler.qualifies_for_scrobble`; recording happens in `MainWindow._record_play`.
- **Library removal** deletes database rows only, never audio files. `excluded_paths` prevents reimport when requested; confirmation preferences are QSettings keys `library/confirm_remove` and `library/prevent_reimport`. The scanner also rejects image signatures even when an image has an audio extension.
- **Native DJ queue**: `queue_announcement` submits jobs to an isolated TTS child process and stores returned WAVs; the first track waits for its announcement and plays it before music. The child exits after 15 idle seconds, fully releasing VRAM. Sequential transitions use stored WAVs with a QTimeLine volume ramp at 25 percent, then restore. Unknown shuffle selections use the same envelope at track start. Immediate `announce` and Test Voice also use one-shot child processes. Results arrive through QSocketNotifier, not GUI polling. No blocking MCP wait tool, agent duck option, wall-clock scheduling, or polling. The queue is in-memory.

## Conventions

- Honor explicit user selections: never silently substitute another engine or workflow. Report actual operation states, and test modal-dialog playback and volume restoration before committing.
- Preserve the user's documentation structure and wording. Make targeted edits, verify claims against the implementation, and omit filler.
- Exercise UI layouts with long content and interactive paths with realistic state before calling them verified.
- Verify empty states and recovery paths. Keep diagnostic output focused on current behavior rather than stale removed workflows.
- When a diagnostic question confirms a real application failure or shortcoming, proceed directly to the fix and verification without waiting for another prompt.
- Commit after verified changes (user's implement skill expects it). Run ruff + full pytest before committing.
- `__pycache__`/`.venv` are gitignored; don't commit generated audio or model weights (Piper voices and the transatlantic reference live in `~/.local/share/refrain/voices`).
