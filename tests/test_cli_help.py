import subprocess
import sys


def test_module_help():
    proc = subprocess.run(
        [sys.executable, "-m", "sermon_transcriber", "--help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "scan" in proc.stdout
    assert "process" in proc.stdout
    assert "run" in proc.stdout


def test_scan_empty_dir(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "sermon_transcriber", "scan", "--dir", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "Found 0" in proc.stdout
