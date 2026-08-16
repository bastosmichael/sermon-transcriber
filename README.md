# sermon-transcriber

[![CI](https://github.com/bastosmichael/sermon-transcriber/actions/workflows/ci.yml/badge.svg)](https://github.com/bastosmichael/sermon-transcriber/actions/workflows/ci.yml)

Resumable **batch transcription CLI** for sermon audio/video libraries, powered by [faster-whisper](https://github.com/SYSTRAN/faster-whisper).

Designed as a sibling to [`youtube-bulk-uploader`](https://github.com/bastosmichael/youtube-bulk-uploader): same style of subcommands (`scan` / `status` / `process` / `run` / `export`), global flags, multi-worker batching, and SQLite-free file-side progress.

## Install

```bash
git clone git@github.com:bastosmichael/sermon-transcriber.git
cd sermon-transcriber
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Requires **ffmpeg** on `PATH` for video files (mp4/mov/…).

Entry points:

```bash
sermon-transcriber --help
sermon-tx --help          # short alias (like ytbulk)
```

## Quick start

```bash
# discover media
sermon-tx scan --dir /path/to/library

# status
sermon-tx status --dir /path/to/library -v

# process pending files (one continuous drain)
sermon-tx process --dir /path/to/library --model base --device cpu --compute-type int8

# multi-worker continuous run (like ytbulk run)
sermon-tx run --dir /path/to/library --workers 4 --model base --detach
sermon-tx status --dir /path/to/library -v
```

## Outputs (per media file)

| File | Purpose |
|------|---------|
| `<name>.lyrics.txt` | LRC-style `[mm:ss.xx]` timestamps |
| `<name>.transcript.txt` | Plain paragraph transcript |
| `<name>.notes.md` | Auto notes: scriptures, key points, outline |

Same basename as the source `.mp3` / `.mp4` / etc. **Resumable** — complete outputs are skipped.

## Commands (parity with ytbulk)

| Command | Analog | Purpose |
|---------|--------|---------|
| `scan` | `ytbulk scan` | List local media + completeness |
| `status` | `ytbulk status` | Progress counts / worker pids |
| `process` | `ytbulk upload` | Drain pending work in-process |
| `run` | `ytbulk run` | Continuous / multi-worker loop |
| `export` | `ytbulk export` | JSONL inventory |

### Global flags

| Flag | Default | Meaning |
|------|---------|---------|
| `--state-dir` | `./.sermon_transcriber` | Logs + progress JSON |

### Process / run flags

| Flag | Default | Meaning |
|------|---------|---------|
| `--dir` | `.` | Media root |
| `--model` | `base` (`WHISPER_MODEL`) | faster-whisper model |
| `--device` | `cpu` | `cpu` / `cuda` |
| `--compute-type` | `int8` | CTranslate2 compute type |
| `--cpu-threads` | `4` | Threads per worker |
| `--workers` | `1` | Parallel workers (`run`) |
| `--only` | | Path substring filter |
| `--force` | | Re-transcribe |
| `--priority` | | Comma-separated path priority needles |

## Docs

- [docs/USAGE.md](docs/USAGE.md) — full command reference
- [docs/MODELS.md](docs/MODELS.md) — model / hardware tips

## Development

```bash
pip install -e ".[dev]"
ruff check src tests
pytest -q
```

CI: Python 3.10–3.12, ruff + pytest (no GPU required for unit tests).

## License

MIT — see [LICENSE](LICENSE).
