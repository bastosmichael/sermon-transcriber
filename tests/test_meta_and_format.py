"""Unit tests that do not load Whisper weights."""

from pathlib import Path

from sermon_transcriber.core import (
    extract_scriptures,
    format_ts,
    outputs_complete,
    parse_meta_from_path,
    parse_priority_paths,
    priority_sort_key,
)


def test_format_ts_lrc():
    assert format_ts(65.5, lrc=True) == "[01:05.50]"


def test_format_ts_long():
    s = format_ts(3723.0, lrc=False)
    assert "1:02:03" in s or s.startswith("1:")


def test_parse_meta_from_path():
    p = Path("/library/Doug Fisher/2014-02-16 AM, Wisdom From Above, Fisher.mp3")
    meta = parse_meta_from_path(p)
    assert meta["speaker"] == "Doug Fisher"
    assert meta["date"] == "2014-02-16"
    assert "Wisdom" in meta["title"]


def test_extract_scriptures():
    text = "Please turn to John 3:16 and also Romans chapter 8 verse 28."
    refs = extract_scriptures(text)
    assert any("John" in r for r in refs)
    assert any("Romans" in r for r in refs)


def test_priority_sort():
    root = Path("/lib")
    paths = [
        Path("/lib/Other/a.mp3"),
        Path("/lib/Doug Fisher/b.mp3"),
        Path("/lib/Kyle Pope/c.mp3"),
    ]
    pri = parse_priority_paths("Doug Fisher,Kyle Pope")
    ordered = sorted(paths, key=lambda p: priority_sort_key(p, root, pri))
    assert "Doug Fisher" in str(ordered[0])
    assert "Kyle Pope" in str(ordered[1])


def test_outputs_complete_false(tmp_path: Path):
    audio = tmp_path / "sermon.mp3"
    audio.write_bytes(b"x" * 100)
    assert outputs_complete(audio) is False
