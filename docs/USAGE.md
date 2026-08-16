# Usage guide

CLI design mirrors [`youtube-bulk-uploader`](https://github.com/bastosmichael/youtube-bulk-uploader) (`ytbulk`).

| ytbulk | sermon-tx |
|--------|-----------|
| `auth` | *(not needed — local ASR)* |
| `scan` | `scan` |
| `inventory` | `scan` + remote N/A |
| `status` | `status` |
| `upload` | `process` |
| `run` | `run` |
| `export` | `export` |
| `--db` / `--token` | `--state-dir` |

## Install

```bash
pip install -e ".[dev]"
# system dependency for video:
#   brew install ffmpeg   # macOS
#   sudo apt install ffmpeg
```

## Workflows

### Single machine, one process

```bash
sermon-tx process --dir ~/sermons --model base --device cpu --compute-type int8
```

### Multi-worker (recommended for large libraries)

```bash
export WHISPER_MODEL=base
export WHISPER_CPU_THREADS=3
sermon-tx run --dir ~/sermons --workers 4 --detach
sermon-tx status --dir ~/sermons -v
```

Workers write:

```
.sermon_transcriber/worker_N.pid
.sermon_transcriber/worker_N.stdout.log
.sermon_transcriber/process.wN.log
.sermon_transcriber/progress.wN.json
```

### Filter / priority

```bash
sermon-tx process --dir ~/sermons --only "Doug Fisher" --priority "Doug Fisher,Kyle Pope"
```

### Export inventory

```bash
sermon-tx export --dir ~/sermons -o inventory.jsonl
```

## Outputs

Written next to each media file:

1. **`.lyrics.txt`** — LRC timestamps for tooling  
2. **`.transcript.txt`** — paragraph form  
3. **`.notes.md`** — scriptures, key points, timed outline  

A file is **complete** when all three exist and are >50 bytes.

## Language

Paths containing `spanish` / `español` / `esp__` auto-hint Whisper language `es`; otherwise auto-detect.
