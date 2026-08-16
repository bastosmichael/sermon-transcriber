# Changelog

## 1.0.0 — 2026-08-16

Initial packaging of the production sermon transcription pipeline.

- faster-whisper transcription for audio + video (via ffmpeg)
- Outputs: `.lyrics.txt`, `.transcript.txt`, `.notes.md`
- CLI parity with youtube-bulk-uploader: `scan`, `status`, `process`, `run`, `export`
- Multi-worker sharding + detachable launch
- Heuristic scripture / key-point / outline notes
- CI on Python 3.10–3.12
