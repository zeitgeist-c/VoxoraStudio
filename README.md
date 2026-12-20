# VoxoraStudio — local multilingual text-to-speech studio

> Turkish: [README.tr.md](./README.tr.md)

**Type text, pick a voice, hear it. Nothing leaves your machine.**

VoxoraStudio is a PyQt6 voice studio that runs entirely on your computer: text-to-speech, speech-to-text, and offline FFmpeg media tools in one window. The installer ships with **EMA Lightning** — Turkish, single voice, 48 kHz, fast even on CPU. **Chatterbox Multilingual V3** (23 languages plus voice cloning) and **VoxCPM2** (30 languages plus voice design), together with seven speech-to-text models, are downloaded from inside the app, only if you want them. You can also scan your disk to reuse already-downloaded models without downloading them again.

![VoxoraStudio · Production](./docs/screenshots/01-production.png)

---

## Contents

- [What it does](#what-it-does)
- [Screens, one by one](#screens-one-by-one)
  - [1. Production](#1-production)
  - [2. Archive](#2-archive)
  - [3. Tools](#3-tools)
  - [4. Models](#4-models)
  - [5. Settings](#5-settings)
- [Install](#install)
- [Engines](#engines)
- [Speech-to-text](#speech-to-text)
- [Where things live](#where-things-live)
- [Build from source](#build-from-source)
- [Limits worth knowing](#limits-worth-knowing)
- [License](#license)

---

## What it does

| Capability | Detail |
|---|---|
| **Three speech engines, you choose** | EMA ships with the app; Chatterbox V3 and VoxCPM2 download from the Models tab. Nothing downloads behind your back |
| **Speech-to-text (STT)** | Seven local models behind a `TTS ⇄ STT` switch inside Production; choose a file or record from the microphone |
| **Offline media tools** | Eight bundled FFmpeg tools in Tools Studio: Opus compression, Video → Audio, Format Converter, Trim & Split, Merge Audio, Enhance Audio, Speed & Tempo, and Dubbing & Subtitles |
| **Local model reuse** | `Find Models` scans Hugging Face cache and user folders to link existing TTS/STT weights without re-downloading |
| **Subtitle export** | TXT, SRT, VTT and JSON from one transcript; timestamps are generated per model capability and the option locks itself when a model cannot produce them |
| **Voice cloning** | 5–20 second reference sample; Chatterbox V3 and VoxCPM2 |
| **Voice design** | invent a voice from a written description, no reference audio (VoxCPM2) |
| **Hardware gate** | CUDA-only engines (VoxCPM2, Qwen3-ASR) stay disabled on other machines and the card states why |
| **Fine control** | language, speed, expression, clarity, creativity, repetition reduction, plus presets |
| **Long-text chunking** | split, process per chunk, with a duration estimate before you start |
| **WAV + MP3 + OPUS** | format-aware quality selection through ffmpeg |
| **Production archive** | auto-saved, replay, restore the source text, reveal in folder, delete to Recycle Bin; unified `All / TTS / STT` filter |
| **Batch queue** | paste many lines or load a text file, generate them all |
| **Dark studio theme** | Slate palette (`#1C1F26` / `#252932` / `#8B7CF8` accent) with a single-colour violet logo |
| **13 UI languages** | Live language switch without restart; engine and STT labels follow it |
| **Installed build** | Windows installer, self-update, settings and models preserved across updates |
| **Portable build** | Self-contained `VoxoraStudio-<version>-portable.zip` (`portable.flag` keeps all data in `.\data\`) |

---

## Screens, one by one

### 1. Production

![Production](./docs/screenshots/01-production.png)

The default workspace, split into three columns.

A `Speech Generation (TTS) ⇄ Speech-to-Text (STT)` switch sits at the top of the page; the TTS workspace is shown first.

**Left — text**
- The text box, with a live counter: characters, words, chunks, estimated duration.
- `Paste` and `Clear`.
- The active configuration strip under the box: engine, language, speed (`0.90x`), pause length (`0.35 s`), voice mode (`Single voice`).

**Right — voice profile and result**
- **Voice Profile** — the active engine card (`EMA Lightning`, *fixed voice, no reference needed*), with `Select`, `Listen`, `Remove`, `Guide`.
- **Result** — the waveform appears here after generation, with `Play`, `Stop`, `WAV`, `MP3`.

**Bottom — batch queue**
- `+ Add Text`, `Load from File`, `Produce All`, `Clear`.
- Each queued line is generated in order; the queue survives a restart.

`Produce Voice` in the top right starts the run. The status bar at the bottom always shows the engine and the device it is using — `READY · Ready · EMA Lightning (cpu)`.

The header also carries a running total (`Total: 0 productions`) so you know how much you have produced without opening the Archive.

**Speech-to-Text side of the switch**

- **Audio Source** — `Choose File` (WAV, MP3, FLAC, OGG, OPUS, M4A, MP4, MKV, WebM) or `Record Microphone` for live capture; a timer runs while recording.
- Spoken language (`Auto-detect` plus nine languages) and the timestamp state pill.
- **Transcript Output** — the transcript appears here; `Copy` and `TXT`, `SRT`, `VTT`, `JSON` save buttons. SRT and VTT stay disabled for a model that does not emit timestamps.

### 2. Archive

![Archive](./docs/screenshots/02-archive.png)

Every production, newest first, with a `All / TTS / STT` filter that separates speech productions from transcripts.

- Search box and a list of files.
- **Recording Detail** on the right: the summary of the selected production and its actions.
- `Regenerate` — regenerate from the stored text.
- `Restore Text` — put the original text back into the Production box.
- `Play`, `Show in Folder`, `Delete`, `Bulk Delete`.

Deleting moves files to the Recycle Bin rather than destroying them. Each entry keeps its source text, so a regenerated take uses exactly the text that produced the original.

### 3. Tools

![Tools](./docs/screenshots/03-tools.png)

A grouped **Tools Studio** running entirely offline through the bundled `ffmpeg.exe` / `ffprobe.exe` — no upload, no extra Python dependencies.

| Group | Tool | What it does |
|---|---|---|
| **Conversion** | Compress (Opus) | shrink WAV, MP3, FLAC or OGG to Opus at selectable bitrates (`Normal 48 kbps` and up) |
| **Conversion** | Video → Audio | extract audio tracks from MP4, MKV, MOV, WebM, AVI, M4V or TS |
| **Conversion** | Convert Format | convert between WAV, MP3, Opus, FLAC and M4A |
| **Edit & Enhance** | Trim & Split | cut a start/end range or split into equal segments |
| **Edit & Enhance** | Merge | concatenate multiple audio files in order |
| **Edit & Enhance** | Enhance Audio | clean up and normalize speech levels |
| **Edit & Enhance** | Speed & Tempo | adjust playback tempo without pitch distortion |
| **Video & System** | Dubbing & Subtitles | mux audio and/or `.srt` / `.vtt` subtitles into a video |
| **Video & System** | System Info | engine availability, device, and hardware facts checked before enabling an engine |

Drag files onto any panel's drop zone, tweak settings, run the action, and inspect the result without leaving the window.

### 4. Models

![Models](./docs/screenshots/04-models.png)

A two-column grid of compact cards: a `TTS Models (3) / STT Models (7)` category switch and an `All / Turkish / English` language filter sit above it. Every card carries badges — language, quality, hardware and speed — and a state pill.

**Speech engines**

| Engine | Size | Languages | State |
|---|---|---|---|
| **EMA Lightning** | 44 MB | 1 (Turkish) | installed with the app |
| **Chatterbox Multilingual V3** | 3.5 GB | 23, plus voice cloning | not downloaded |
| **VoxCPM2** | 5.2 GB | 30, plus voice design | package not published yet |

**Speech-to-text models**

| Model | Size | Languages | Timestamps | Hardware |
|---|---|---|---|---|
| **balbal-v2** | 55 MB | Turkish | no | CPU |
| **balbal-v2-manas** | 353 MB | Turkish + English | no | CPU |
| **Whisper large-v3-turbo** | 1.5 GB | 30 (99 claimed by the model card) | yes | CPU / AMD / CUDA |
| **Parakeet TDT 0.6B v2** | 650 MB | English | yes | CPU / CUDA |
| **Parakeet TDT 0.6B v3** | 650 MB | 25 European languages (no Turkish) | yes | CPU / CUDA |
| **Qwen3-ASR 1.7B** | 3.4 GB | 30 | yes (aligner) | CUDA only |
| **Cohere Transcribe 03-2026** | 2.4 GB | 14 (no Turkish) | yes (10 ms) | GPU / ONNX, gated on Hugging Face |

Each card shows a state badge — `Installed (ships with the program)`, `Not downloaded`, `Not published yet` — with `Download` and `Remove`, and `Select` on speech-to-text cards. `CUDA required` replaces the state on STT models that need an NVIDIA card.

CUDA-only engines are gated on hardware: *"Runs only on computers with an NVIDIA graphics card. No NVIDIA graphics card / CUDA found on this computer."* The card says so plainly instead of offering a download that could not run. Cohere Transcribe needs a Hugging Face account approval; set `HF_TOKEN` in the environment and the app sends it to `huggingface.co` only — the token is never written to disk.

The **Model folder** footer shows where weights live, how much space they take (`Used: 33 MB`), free disk space, and `Open folder`, `Find Models`, and `Refresh`. `Find Models` scans your Hugging Face cache and common local folders so already-downloaded TTS/STT models can be linked in place without copying or re-downloading. Installation and uninstallation never touch this folder, so downloaded engines survive updates.

### 5. Settings

![Settings](./docs/screenshots/05-settings.png)

Six sections down the left, each with its own panel, and one `Save` button at the top right that persists every change and confirms with a banner.

**Voice**
- Engine, preset, language, and the dials: expression, creativity, pause, speed, clarity, repetition reduction.
- `Apply` applies the preset. Presets (`Narrator` and the others) set a known-good combination so you do not have to tune from scratch.

**Speech-to-Text**
- Default STT model, spoken language and default output format.
- `Timestamped output (SRT / VTT / [00:00])` can be ticked only for a model that produces timestamps; for the others it is locked and the note explains why.

**Output** — format, quality, output folder.

**Appearance** — theme (Dark slate, Light, System) and interface language (13 languages, switched live).

**Update** — check for updates; the update verifies SHA-256 and replaces the program in place while keeping settings, outputs and models.

**Reset** — return settings to defaults. This resets preferences, not your productions.

---

## Install

Run `VoxoraStudio-<version>.exe` (~140 MB).

| What | Where | Removed by an update? |
|---|---|---|
| Program (EXE + libraries + ffmpeg + EMA model) | `C:\Program Files\VoxoraStudio` | Yes — replaced in place |
| Settings, history, outputs, logs | `%LOCALAPPDATA%\VoxoraStudio` | **No** |
| Downloaded engines and models | `%LOCALAPPDATA%\VoxoraStudio\engines` and `\models` | **No** |

The installer creates desktop and Start Menu shortcuts. Uninstalling keeps your settings, outputs and downloaded models.

### Portable edition

Extract `VoxoraStudio-<version>-portable.zip` to any writable folder and run `VoxoraStudio.exe`. The included `portable.flag` file activates portable mode so all settings, history, logs, outputs, downloaded models, and engine packs stay inside `.\data\` next to the executable — nothing is written to `%LOCALAPPDATA%\VoxoraStudio`. To update a portable copy, extract the new portable ZIP and copy your `data\` folder over.

## Engines

| Engine | Languages | Voice cloning | Voice design | Hardware |
|---|---|---|---|---|
| **EMA Lightning** | Turkish | no (single fixed voice) | no | CPU, ships with the app |
| **Chatterbox Multilingual V3** | 23 | yes | no | CPU works; slower on long text |
| **VoxCPM2** | 30 | yes | yes | NVIDIA/CUDA required |

None of them is downloaded without you pressing `Download`. Every card states size and requirement before the download starts.

## Speech-to-text

The same Models page carries a `STT Models (7)` category. Every model is local; nothing is uploaded.

| Model | Languages | Timestamps | Hardware | Notes |
|---|---|---|---|---|
| **balbal-v2** | Turkish | no | CPU | 236× realtime, lightest Turkish model |
| **balbal-v2-manas** | Turkish + English | no | CPU | highest accuracy on natural Turkish |
| **Whisper large-v3-turbo** | 30 core languages | yes | CPU / AMD / CUDA | 99-language model card, Vulkan and CUDA |
| **Parakeet TDT 0.6B v2** | English | yes | CPU / CUDA | very fast on CPU |
| **Parakeet TDT 0.6B v3** | 25 European languages | yes | CPU / CUDA | no Turkish |
| **Qwen3-ASR 1.7B** | 30 | yes (aligner) | CUDA only | top open-weights English accuracy |
| **Cohere Transcribe 03-2026** | 14 | yes (10 ms) | GPU / ONNX | Hugging Face account approval (`HF_TOKEN`) |

Set `HF_TOKEN` (or `HUGGING_FACE_HUB_TOKEN`) in the environment before downloading a gated model; the token is sent only to `huggingface.co` and is never written to a file.

## Where things live

| What | Where |
|---|---|
| Program | `C:\Program Files\VoxoraStudio` |
| Settings, history, outputs, logs | `%LOCALAPPDATA%\VoxoraStudio` |
| Engines | `%LOCALAPPDATA%\VoxoraStudio\engines` |
| Models | `%LOCALAPPDATA%\VoxoraStudio\models` |
| Updates | `%LOCALAPPDATA%\VoxoraStudio\updates` |

In **portable mode** (`portable.flag` next to `VoxoraStudio.exe`, or `VOXORA_PORTABLE=1`), all user data folders above live under `<portable-folder>\data\`.

The split exists because the installer replaces the program folder wholesale. User data outside it survives every update.

## Environment variables

| Variable | Effect |
|---|---|
| `VOXORA_SHOW_CONSOLE` | keep the console window visible when the launcher starts |
| `VOXORA_HIDDEN` | start hidden, without a visible window |

`run.bat` also accepts the pre-rename names `TXTOTTS_SHOW_CONSOLE` and `TXTOTTS_HIDDEN` as aliases, so scripts written against the old launcher keep working. The new `VOXORA_*` names win when both are set.

## Build from source

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Smoke test and packaging:

```powershell
.\.venv\Scripts\python.exe smoke_test.py
```

`smoke_test.py` runs the unit tests, critical and local import checks, an environment check and an optional integration run. Packaging produces the installer through the project's build scripts; the version lives in `app/version.py`.

## Limits worth knowing

- EMA Lightning is Turkish only, with one voice. That is the point — it is the fast, always-available path.
- VoxCPM2 cannot be used on an AMD or Intel GPU; the card disables the download instead of pretending otherwise. Qwen3-ASR needs CUDA as well.
- balbal-v2 and balbal-v2-manas do not emit timestamps, so SRT and VTT export stays disabled for them.
- Parakeet v3 and Cohere Transcribe do not cover Turkish; each card states its language badge.
- Chatterbox on CPU is slower on long text; chunk progress and a duration estimate are shown before you start.
- Cohere Transcribe is gated on Hugging Face; without `HF_TOKEN` the download fails with a clear message instead of retrying.
- Deleting from the archive sends files to the Recycle Bin, so disk space is freed only after the bin is emptied.

## License

MIT — see [LICENSE](./LICENSE).
