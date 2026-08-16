#!/usr/bin/env python3
"""
Sermon / media transcription engine (faster-whisper).

Produces companion files next to each media file (same basename):
  <name>.lyrics.txt      — LRC-style timestamps
  <name>.transcript.txt  — plain paragraphs
  <name>.notes.md        — auto notes (scripture, key points, outline)

Resumable: skips work when outputs already exist and are non-empty.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

# Portable defaults: state under cwd
ROOT = Path.cwd()
STATE_DIR = Path.cwd() / ".sermon_transcriber"
LOG_PATH = STATE_DIR / "process.log"
PROGRESS_PATH = STATE_DIR / "progress.json"
FAILED_PATH = STATE_DIR / "failed.jsonl"

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"}
VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".mkv", ".webm"}
MEDIA_EXTS = AUDIO_EXTS | VIDEO_EXTS
# Skip derived clip folders and the top-level Videos/ tree when scanning ROOT.
# Process Videos/ explicitly via: --root …/Videos
SKIP_DIR_PARTS = {
    "videos",
    ".venv",
    "node_modules",
    "tools",
    ".git",
    "kinetic-pipeline",
    "landscape",
    "portrait",
    "shorts",
    "tiktok",
    "sermon-pipeline",
}

# Common English Bible book names for scripture extraction
BOOKS = (
    "Genesis|Exodus|Leviticus|Numbers|Deuteronomy|Joshua|Judges|Ruth|"
    "1 Samuel|2 Samuel|1 Kings|2 Kings|1 Chronicles|2 Chronicles|"
    "Ezra|Nehemiah|Esther|Job|Psalm|Psalms|Proverbs|Ecclesiastes|"
    "Song of Solomon|Song of Songs|Isaiah|Jeremiah|Lamentations|"
    "Ezekiel|Daniel|Hosea|Joel|Amos|Obadiah|Jonah|Micah|Nahum|"
    "Habakkuk|Zephaniah|Haggai|Zechariah|Malachi|"
    "Matthew|Mark|Luke|John|Acts|Romans|1 Corinthians|2 Corinthians|"
    "Galatians|Ephesians|Philippians|Colossians|"
    "1 Thessalonians|2 Thessalonians|1 Timothy|2 Timothy|Titus|Philemon|"
    "Hebrews|James|1 Peter|2 Peter|1 John|2 John|3 John|Jude|Revelation|"
    # abbreviations / spoken variants often seen in ASR
    "Gen|Ex|Lev|Num|Deut|Josh|Judg|Ps|Prov|Eccl|Isa|Jer|Ezek|Dan|"
    "Matt|Rom|Cor|Gal|Eph|Phil|Col|Thess|Tim|Heb|Rev|Jn|Mk|Lk"
)
SCRIPTURE_RE = re.compile(
    rf"\b((?:{BOOKS}))\s+(\d{{1,3}})(?::(\d{{1,3}})(?:\s*[-–—]\s*(\d{{1,3}}))?)?",
    re.IGNORECASE,
)
# Spoken forms: "Revelation chapter 2 verse 13"
SPOKEN_SCRIPTURE_RE = re.compile(
    rf"\b((?:{BOOKS}))\s+chapter\s+(\d{{1,3}})"
    rf"(?:\s*(?:verse|verses)\s+(\d{{1,3}})(?:\s*(?:through|to|and|-|–|—)\s*(\d{{1,3}}))?)?",
    re.IGNORECASE,
)

_model = None


def log(msg: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_progress() -> dict:
    if PROGRESS_PATH.exists():
        try:
            return json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"completed": {}, "started_at": None, "updated_at": None}


def save_progress(progress: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    progress["updated_at"] = datetime.now(timezone.utc).isoformat()
    PROGRESS_PATH.write_text(json.dumps(progress, indent=2), encoding="utf-8")


def discover_audio(root: Path) -> List[Path]:
    """Discover media files under root.

    - Full library (root == ROOT): audio only; skip Videos/ and clip dirs.
    - Explicit subfolder (--root Videos, --root "Michael Bastos", …): audio + video.
      When the folder itself is named videos, the videos skip is not applied to root.
    """
    root = root.resolve()
    library_root = ROOT.resolve()
    is_full_library = root == library_root
    root_is_videos = root.name.lower() == "videos"
    # Explicit folder runs (Videos, Michael Bastos, …) include video formats.
    media_exts = AUDIO_EXTS if is_full_library else MEDIA_EXTS
    skip = set(SKIP_DIR_PARTS)
    if root_is_videos:
        skip.discard("videos")
    # Explicit folder runs may include landscape/portrait/videos, but never
    # shorts/tiktok clip exports (those are derivatives, not primary sermons).
    if not is_full_library:
        skip -= {"landscape", "portrait", "videos"}
        # keep shorts + tiktok in skip

    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d.lower() not in skip and not d.startswith(".")
        ]
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() not in media_exts:
                continue
            # Skip incomplete downloads / ffmpeg temps (e.g. foo.mp4.partial.mp4, foo.part)
            low = name.lower()
            if low.endswith(".part") or ".part." in low or ".partial." in low or low.endswith(".partial"):
                continue
            files.append(p)
    files.sort(key=lambda p: str(p).lower())
    return files


def parse_priority_paths(raw: str) -> List[str]:
    """Comma-separated path substrings; earlier entries are processed first."""
    if not raw or not raw.strip():
        return []
    return [p.strip() for p in raw.split(",") if p.strip()]


def priority_sort_key(path: Path, root: Path, priorities: List[str]) -> Tuple[int, str]:
    """Lower tier = higher priority. Unmatched paths sort after all priorities."""
    try:
        rel = str(path.relative_to(root)).lower().replace("\\", "/")
    except ValueError:
        rel = str(path).lower().replace("\\", "/")
    for i, needle in enumerate(priorities):
        if needle.lower() in rel:
            return (i, rel)
    return (len(priorities), rel)


def format_ts(seconds: float, lrc: bool = False) -> str:
    if seconds is None:
        seconds = 0.0
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    if lrc:
        # [mm:ss.xx] — minutes can exceed 59 for long sermons
        total_m = int(seconds // 60)
        return f"[{total_m:02d}:{s:05.2f}]"
    if h:
        return f"{h:d}:{m:02d}:{s:06.3f}"
    return f"{m:02d}:{s:06.3f}"


def parse_meta_from_path(audio: Path) -> dict:
    """Extract title / speaker / date from path and filename conventions."""
    speaker = audio.parent.name
    # Flat Videos/ library — speaker often last comma-separated token in filename
    if speaker.lower() == "videos":
        speaker = "Video"
    # Spanish nested speaker folders: Spanish/Gil Torres/...
    if speaker.lower() == "spanish" or "spanish" in [p.lower() for p in audio.parts]:
        if audio.parent.name.lower() != "spanish":
            speaker = audio.parent.name
        else:
            speaker = "Spanish Guest"
    stem = audio.stem
    # strip common speaker suffixes from title portion
    title = stem
    # try "YYYY-MM-DD ..., Title, Speaker"
    m = re.match(
        r"^(?P<date>\d{4}[-_]\d{2}[-_]\d{2}|\d{2}[-_]\d{2}[-_]\d{2})(?P<rest>.*)$",
        stem,
    )
    date = None
    if m:
        date = m.group("date").replace("_", "-")
        rest = m.group("rest").lstrip(" ,-_")
        # drop service markers
        rest = re.sub(
            r"^(AM|PM|SS|Sun AM|Sun PM|Thu PM|Thu AM|Wed|Fri|Tue|Mon|Sat|"
            r"Sun|LCA|Mens Session)[,\s]*",
            "",
            rest,
            flags=re.IGNORECASE,
        )
        # title is often before last comma-speaker
        parts = [p.strip() for p in re.split(r"\s*,\s*", rest) if p.strip()]
        if len(parts) >= 2:
            # last part often speaker
            maybe_speaker = parts[-1]
            if len(maybe_speaker) < 40 and not re.search(r"\d", maybe_speaker):
                title = ", ".join(parts[:-1]) if len(parts) > 2 else parts[0]
                if speaker in (
                    "Guest Speakers",
                    "Ladies",
                    "Leadership Conference",
                    "Video",
                    "Videos",
                ):
                    speaker = maybe_speaker
            else:
                title = rest
        else:
            title = rest or stem
    title = re.sub(r"\s+", " ", title).strip(" ,-_") or stem
    try:
        relpath = str(audio.relative_to(ROOT))
    except ValueError:
        relpath = str(audio)
    return {
        "title": title,
        "speaker": speaker,
        "date": date or "",
        "filename": audio.name,
        "relpath": relpath,
    }


def detect_language_hint(audio: Path) -> Optional[str]:
    parts = [p.lower() for p in audio.parts]
    name = audio.name.lower()
    if "spanish" in parts or name.startswith("esp__") or "español" in name:
        return "es"
    return None  # let model auto-detect


def get_model(model_size: str, device: str, compute_type: str, cpu_threads: int = 4):
    global _model
    if _model is None:
        from faster_whisper import WhisperModel

        log(
            f"Loading Whisper model={model_size} device={device} "
            f"compute_type={compute_type} cpu_threads={cpu_threads}"
        )
        _model = WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            cpu_threads=cpu_threads,
            num_workers=1,
        )
    return _model


@dataclass
class Segment:
    start: float
    end: float
    text: str


def transcribe(
    audio: Path,
    model_size: str,
    device: str,
    compute_type: str,
    language: Optional[str],
    cpu_threads: int = 4,
) -> Tuple[List[Segment], dict]:
    model = get_model(model_size, device, compute_type, cpu_threads=cpu_threads)
    lang = language or detect_language_hint(audio)
    # beam_size 1 favors throughput on CPU for large libraries
    segments_iter, info = model.transcribe(
        str(audio),
        language=lang,
        beam_size=1,
        best_of=1,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=400),
        word_timestamps=False,
        condition_on_previous_text=True,
    )
    segs: List[Segment] = []
    for s in segments_iter:
        text = (s.text or "").strip()
        if not text:
            continue
        segs.append(Segment(start=float(s.start), end=float(s.end), text=text))
    meta = {
        "language": getattr(info, "language", lang or "unknown"),
        "language_probability": float(getattr(info, "language_probability", 0) or 0),
        "duration": float(getattr(info, "duration", 0) or 0),
    }
    return segs, meta


def write_lyrics(path: Path, segs: List[Segment], meta: dict, audio_meta: dict) -> None:
    lines = [
        f"# {audio_meta['title']}",
        f"# Speaker: {audio_meta['speaker']}",
        f"# Date: {audio_meta['date'] or 'unknown'}",
        f"# Source: {audio_meta['filename']}",
        f"# Language: {meta.get('language', '')}",
        f"# Duration: {format_ts(meta.get('duration') or 0)}",
        "# Format: LRC-style timestamps [mm:ss.xx] for lyrics tooling",
        "",
    ]
    for s in segs:
        lines.append(f"{format_ts(s.start, lrc=True)} {s.text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_transcript(path: Path, segs: List[Segment], audio_meta: dict) -> None:
    paragraphs: List[str] = []
    buf: List[str] = []
    last_end = 0.0
    for s in segs:
        # new paragraph on long pause
        if buf and (s.start - last_end) > 2.5:
            paragraphs.append(" ".join(buf))
            buf = []
        buf.append(s.text)
        last_end = s.end
    if buf:
        paragraphs.append(" ".join(buf))
    header = (
        f"{audio_meta['title']}\n"
        f"Speaker: {audio_meta['speaker']}\n"
        f"Date: {audio_meta['date'] or 'unknown'}\n"
        f"Source: {audio_meta['filename']}\n\n"
    )
    path.write_text(header + "\n\n".join(paragraphs) + "\n", encoding="utf-8")


def extract_scriptures(text: str) -> List[str]:
    found = []
    seen = set()

    def add(book: str, ch: str, v1: Optional[str], v2: Optional[str]) -> None:
        book = book.strip()
        if v1 and v2:
            ref = f"{book} {ch}:{v1}-{v2}"
        elif v1:
            ref = f"{book} {ch}:{v1}"
        else:
            ref = f"{book} {ch}"
        key = ref.lower()
        if key not in seen:
            seen.add(key)
            found.append(ref)

    for m in SCRIPTURE_RE.finditer(text):
        add(m.group(1), m.group(2), m.group(3), m.group(4))
    for m in SPOKEN_SCRIPTURE_RE.finditer(text):
        add(m.group(1), m.group(2), m.group(3), m.group(4))
    return found[:40]


def extract_key_points(segs: List[Segment], max_points: int = 12) -> List[str]:
    """Heuristic outline points: longer, contentful sentences / segment groups."""
    full = " ".join(s.text for s in segs)
    # split into sentences
    sentences = re.split(r"(?<=[.!?])\s+", full)
    candidates = []
    for sent in sentences:
        s = sent.strip()
        if len(s) < 40 or len(s) > 220:
            continue
        # prefer declarative teaching-style lines
        score = 0
        low = s.lower()
        for kw in (
            "god",
            "jesus",
            "christ",
            "lord",
            "bible",
            "word",
            "faith",
            "pray",
            "church",
            "gospel",
            "sin",
            "love",
            "spirit",
            "saved",
            "heaven",
            "truth",
            "must",
            "should",
            "need",
            "remember",
            "first",
            "second",
            "third",
            "because",
            "therefore",
        ):
            if kw in low:
                score += 1
        if s[0].isupper():
            score += 1
        if score >= 2:
            candidates.append((score, s))
    candidates.sort(key=lambda x: (-x[0], -len(x[1])))
    # diversify: avoid near-duplicates
    picked: List[str] = []
    for _, s in candidates:
        if any(s[:50] in p or p[:50] in s for p in picked):
            continue
        picked.append(s)
        if len(picked) >= max_points:
            break
    if not picked:
        # fallback: evenly sample segment texts
        step = max(1, len(segs) // max_points)
        for i in range(0, len(segs), step):
            t = segs[i].text.strip()
            if len(t) > 25:
                picked.append(t)
            if len(picked) >= max_points:
                break
    return picked


def extract_sections(segs: List[Segment], n: int = 6) -> List[dict]:
    """Split transcript into chronological sections with summary snippet."""
    if not segs:
        return []
    duration = segs[-1].end or 1.0
    bucket_size = duration / max(n, 1)
    sections = []
    for i in range(n):
        start_t = i * bucket_size
        end_t = (i + 1) * bucket_size
        chunk = [s for s in segs if s.start >= start_t and s.start < end_t]
        if not chunk:
            continue
        text = " ".join(s.text for s in chunk).strip()
        # first substantial sentence as heading cue
        first = re.split(r"(?<=[.!?])\s+", text)
        heading = first[0][:80].strip() if first else f"Section {i+1}"
        if len(heading) < 12:
            heading = f"Part {i+1}"
        sections.append(
            {
                "index": i + 1,
                "start": format_ts(chunk[0].start, lrc=False),
                "heading": heading,
                "excerpt": text[:400] + ("…" if len(text) > 400 else ""),
            }
        )
    return sections


def write_notes(
    path: Path,
    segs: List[Segment],
    meta: dict,
    audio_meta: dict,
) -> dict:
    full_text = " ".join(s.text for s in segs)
    scriptures = extract_scriptures(full_text)
    points = extract_key_points(segs)
    sections = extract_sections(segs)

    duration = meta.get("duration") or (segs[-1].end if segs else 0)
    word_count = len(full_text.split())

    lines = [
        f"# {audio_meta['title']}",
        "",
        f"**Speaker:** {audio_meta['speaker']}  ",
        f"**Date:** {audio_meta['date'] or 'Unknown'}  ",
        f"**Source audio:** `{audio_meta['filename']}`  ",
        f"**Duration:** {format_ts(duration)}  ",
        f"**Language:** {meta.get('language', 'unknown')}  ",
        f"**Approx. word count:** {word_count:,}",
        "",
        "---",
        "",
        "## Scripture References",
        "",
    ]
    if scriptures:
        for ref in scriptures:
            lines.append(f"- {ref}")
    else:
        lines.append("- *(No clear scripture references detected in transcript)*")

    lines += ["", "## Key Points", ""]
    for i, p in enumerate(points, 1):
        lines.append(f"{i}. {p}")

    lines += ["", "## Outline / Flow", ""]
    for sec in sections:
        lines.append(f"### {sec['index']}. [{sec['start']}] {sec['heading']}")
        lines.append("")
        lines.append(sec["excerpt"])
        lines.append("")

    lines += [
        "## Application / Reflection",
        "",
        "- What is God saying to me through this message?",
        "- Which truth do I need to obey this week?",
        "- Who can I share this with?",
        "",
        "---",
        "",
        "## Full Transcript Summary",
        "",
        f"This message runs approximately **{format_ts(duration)}** "
        f"with about **{word_count:,}** transcribed words. "
        "See the companion `.lyrics.txt` (timestamped) and `.transcript.txt` "
        "(paragraph form) for the complete message text suitable for lyrics "
        "tooling and study.",
        "",
        f"*Auto-generated from audio on {datetime.now(timezone.utc).strftime('%Y-%m-%d')}.*",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")

    return {
        "title": audio_meta["title"],
        "speaker": audio_meta["speaker"],
        "date": audio_meta["date"],
        "duration": format_ts(duration),
        "language": meta.get("language", ""),
        "scriptures": scriptures,
        "key_points": points,
        "sections": sections,
        "filename": audio_meta["filename"],
    }


def generate_pptx(audio: Path, notes_data: dict | None = None) -> None:
    """Slide generation is not part of this package (see sermon-slides if needed)."""
    raise RuntimeError("pptx generation is not included in sermon-transcriber")



def outputs_complete(audio: Path) -> bool:
    """True when core transcription companions exist (pptx generation disabled)."""
    lyrics = audio.with_suffix(".lyrics.txt")
    notes = audio.with_suffix(".notes.md")
    # pptx = audio.with_suffix(".pptx")  # disabled — save disk for video library
    transcript = audio.with_suffix(".transcript.txt")
    return all(
        p.exists() and p.stat().st_size > 50
        for p in (lyrics, notes, transcript)  # pptx omitted
    )


def process_one(
    audio: Path,
    model_size: str,
    device: str,
    compute_type: str,
    force: bool = False,
    cpu_threads: int = 4,
) -> str:
    if not force and outputs_complete(audio):
        return "skipped"

    audio_meta = parse_meta_from_path(audio)
    lyrics_path = audio.with_suffix(".lyrics.txt")
    transcript_path = audio.with_suffix(".transcript.txt")
    notes_path = audio.with_suffix(".notes.md")

    # Reuse existing transcript if present (resume mid-pipeline)
    segs: List[Segment] = []
    meta: dict = {}
    if (
        not force
        and lyrics_path.exists()
        and lyrics_path.stat().st_size > 50
        and transcript_path.exists()
    ):
        # parse lyrics back into segments
        for line in lyrics_path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\[(\d+):(\d+\.\d+)\]\s+(.*)$", line)
            if not m:
                continue
            mins = int(m.group(1))
            secs = float(m.group(2))
            start = mins * 60 + secs
            segs.append(Segment(start=start, end=start + 3, text=m.group(3)))
        meta = {
            "language": detect_language_hint(audio) or "en",
            "duration": segs[-1].end if segs else 0,
        }
        log(f"  reusing existing lyrics ({len(segs)} segments)")
    else:
        log(f"  transcribing…")
        t0 = time.time()
        segs, meta = transcribe(
            audio, model_size, device, compute_type, None, cpu_threads=cpu_threads
        )
        log(f"  transcribed {len(segs)} segments in {time.time()-t0:.1f}s "
            f"(lang={meta.get('language')}, dur={meta.get('duration'):.0f}s)")
        write_lyrics(lyrics_path, segs, meta, audio_meta)
        write_transcript(transcript_path, segs, audio_meta)

    if force or not notes_path.exists() or notes_path.stat().st_size < 50:
        write_notes(notes_path, segs, meta, audio_meta)

    # PowerPoint generation intentionally omitted from this package.

    return "ok"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Transcribe sermon/media library with faster-whisper (use --root for folder)"
    )
    parser.add_argument("--root", type=Path, default=None, help="Media root (default: cwd)")
    parser.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "small"))
    parser.add_argument("--device", default=os.environ.get("WHISPER_DEVICE", "cpu"))
    parser.add_argument(
        "--compute-type",
        default=os.environ.get("WHISPER_COMPUTE", "int8"),
        help="faster-whisper compute type (int8, int8_float32, float32, …)",
    )
    parser.add_argument("--limit", type=int, default=0, help="Process only N files")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--only", type=str, default="", help="Substring filter on path")
    parser.add_argument(
        "--start-after",
        type=str,
        default="",
        help="Skip files until this relative path is seen",
    )
    parser.add_argument(
        "--priority",
        type=str,
        default=os.environ.get("PRIORITY_PATHS", ""),
        help=(
            "Comma-separated path substrings to process first. "
            "Empty string (default) disables priority ordering."
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Total parallel workers (shard file list)",
    )
    parser.add_argument(
        "--worker",
        type=int,
        default=0,
        help="This worker index [0 .. workers-1]",
    )
    parser.add_argument(
        "--cpu-threads",
        type=int,
        default=int(os.environ.get("WHISPER_CPU_THREADS", "4")),
        help="CPU threads per Whisper model instance",
    )
    args = parser.parse_args()
    if args.root is None:
        args.root = Path.cwd()
    else:
        args.root = args.root.expanduser().resolve()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # Per-worker progress/log files so status.sh and multi-worker runs never clobber
    global PROGRESS_PATH, LOG_PATH, FAILED_PATH
    PROGRESS_PATH = STATE_DIR / f"progress.w{args.worker}.json"
    LOG_PATH = STATE_DIR / f"process.w{args.worker}.log"
    FAILED_PATH = STATE_DIR / f"failed.w{args.worker}.jsonl"

    progress = load_progress()
    if not progress.get("started_at"):
        progress["started_at"] = datetime.now(timezone.utc).isoformat()

    priorities = parse_priority_paths(args.priority)

    def select_files() -> List[Path]:
        files = discover_audio(args.root)
        if args.only:
            files = [f for f in files if args.only.lower() in str(f).lower()]
        if args.start_after:
            out = []
            seen = False
            for f in files:
                rel = str(f.relative_to(args.root))
                if not seen:
                    if rel == args.start_after or args.start_after in rel:
                        seen = True
                    else:
                        continue
                out.append(f)
            files = out
        if args.workers > 1:
            files = [f for i, f in enumerate(files) if i % args.workers == args.worker]
        # Priority folders first (Doug Fisher, then Leadership Conference, …)
        if priorities:
            files = sorted(
                files,
                key=lambda f: priority_sort_key(f, args.root, priorities),
            )
        if args.limit:
            files = files[: args.limit]
        return files

    ok = skip = fail = 0
    pass_num = 0
    # Re-scan until a full pass finds no incomplete work (handles late-arriving files)
    while True:
        pass_num += 1
        files = select_files()
        total = len(files)
        pending = [f for f in files if args.force or not outputs_complete(f)]
        log(
            f"Pass {pass_num}: {total} media files for this worker, "
            f"{len(pending)} pending under {args.root}"
        )
        if not pending:
            break

        for i, audio in enumerate(pending, 1):
            rel = str(audio.relative_to(args.root))
            log(f"[pass {pass_num} {i}/{len(pending)}] {rel}")
            try:
                status = process_one(
                    audio,
                    model_size=args.model,
                    device=args.device,
                    compute_type=args.compute_type,
                    force=args.force,
                    cpu_threads=args.cpu_threads,
                )
                if status == "skipped":
                    skip += 1
                    log("  skipped (complete)")
                else:
                    ok += 1
                    log("  done")
                progress["completed"][rel] = {
                    "status": status,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                save_progress(progress)
            except Exception as e:
                fail += 1
                log(f"  FAILED: {e}")
                traceback.print_exc()
                with FAILED_PATH.open("a", encoding="utf-8") as ff:
                    ff.write(
                        json.dumps(
                            {
                                "path": rel,
                                "error": str(e),
                                "at": datetime.now(timezone.utc).isoformat(),
                            }
                        )
                        + "\n"
                    )
                progress["completed"][rel] = {
                    "status": "failed",
                    "error": str(e),
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                save_progress(progress)
                continue

        if args.limit:
            # single bounded pass when --limit is set
            break
        # brief pause then re-scan for newly appeared audio
        time.sleep(5)

    log(f"Finished. ok={ok} skipped={skip} failed={fail} passes={pass_num}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
