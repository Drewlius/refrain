# AppImage packaging

The AppImage bundles Refrain, Python, PySide6, the MCP server, mpv, FFmpeg, Piper, and their native libraries. It targets Linux x86_64. Reverb's GPU runtime is downloaded inside Refrain on first use, with no source installation required. Voice models are downloaded separately, and a system `espeak-ng` or `espeak` installation can still provide fallback announcements.

## Build

Install the normal source-build requirements and `binutils` (for `readelf`), then run:

```sh
packaging/build-appimage.sh
```

The script creates an isolated packaging environment in `build/appimage`, downloads linuxdeploy and appimagetool on the first build, and writes:

```text
dist/Refrain-1.1.0-x86_64.AppImage
dist/Refrain-1.1.0-x86_64.AppImage.sha256
dist/Refrain-1.1.0-x86_64.AppImage.zsync
```

The AppImage embeds update information for AppImageUpdate (`gh-releases-zsync` against the latest GitHub release), and the `.zsync` file is published next to it on the release.

The build system and glibc version are recorded in `usr/share/refrain/build-info.txt` inside the AppImage. Build on the oldest distribution you intend to support. A binary built on a newer system may not run on older distributions.

## GitHub Actions

The `AppImage` workflow runs on `ubuntu-24.04` and builds inside an `ubuntu:22.04` container, so the packaged binaries target glibc 2.35. The container's mpv package is 0.34 and lacks PipeWire audio output, so the workflow builds mpv 0.35.1 with PipeWire, PulseAudio, and ALSA support before packaging. It runs when a release is published or manually from the Actions tab with a `release_tag` input. A release builds its tag; a manual run builds the branch the workflow ran from and uploads to `release_tag`, so an existing release can be rebuilt with current fixes. Both paths build the AppImage and upload it, the checksum, and the `.zsync` file to the release, replacing any existing assets with the same names. The workflow uses no external actions, so it works with repository policies that restrict actions to repositories owned by the account.

The workflow fails if any packaged binary requires a glibc symbol newer than 2.35. Building on a rolling distribution such as Arch or Garuda produces an AppImage that requires that system's glibc and will not run on older distributions or on the AppImage hub.

## Run

```sh
chmod +x Refrain-1.1.0-x86_64.AppImage
./Refrain-1.1.0-x86_64.AppImage
```

If the system does not have FUSE available:

```sh
./Refrain-1.1.0-x86_64.AppImage --appimage-extract-and-run
```

Print the packaged version:

```sh
./Refrain-1.1.0-x86_64.AppImage --version
```

## Piper voices

Install a Piper voice directly through the AppImage:

```sh
./Refrain-1.1.0-x86_64.AppImage --install-piper en_US-ryan-high
```

The voice is stored in `~/.local/share/refrain/voices` and can be selected in **Settings > DJ Voice**. Omit the voice name to install `en_US-ryan-high` by default.

## Reverb

Select Reverb in **Settings > DJ Voice** and configure a reference recording and its exact transcript as usual. On first use, Refrain downloads its GPU runtime into `~/.local/share/refrain/runtimes/reverb-1`. This is a one-time download of several GB. Model weights are then downloaded through the existing Hugging Face cache if they are not already present.

The runtime download happens in the isolated speech worker. An explicit Reverb selection reports any download or runtime failure without silently switching engines.

## MCP configuration

Use the AppImage with `--mcp` as the local MCP command:

```jsonc
{
  "mcp": {
    "servers": {
      "refrain": {
        "type": "local",
        "command": ["/absolute/path/Refrain-1.1.0-x86_64.AppImage", "--mcp"],
        "disabled": false
      }
    }
  }
}
```

The player must already be running for playback-control tools. Library and playlist tools use the same database and settings as the source installation.

## Verify Reverb on a clean machine

The AppImage hub test only proves the app starts; it cannot test Reverb (no network, no GPU, short time limit). To prove Reverb-TTS works from the shipped AppImage on a clean machine, run:

```sh
dbus-run-session -- python3 packaging/verify-reverb.py Refrain-1.1.0-x86_64.AppImage
```

The script starts the player and MCP server with an isolated home, generates a reference clip with espeak-ng, and calls `announce`. It passes only if the Reverb engine (not a fallback) synthesises speech at full level. The first run downloads the Reverb runtime and model weights, so it needs network access and takes a while. The manual **Reverb smoke test** workflow runs the same check against a published release, inside a minimal `ubuntu:22.04` container so system dependencies a fresh install would not have cannot be masked by the runner image. It is manual only: the download plus CPU synthesis takes far too long to run on every push, so run it after publishing a release.
