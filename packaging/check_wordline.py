"""Smoke test the standalone Windows binary, without access to a real profile."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


def has_bilingual_words(database: Path) -> bool:
    if not database.is_file():
        return False
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        record = connection.execute(
            "SELECT t.payload, c.payload FROM transcripts t JOIN translations c USING(fingerprint)"
        ).fetchone()
    except sqlite3.OperationalError:
        return False  # The app may still be creating the schema.
    finally:
        connection.close()
    if not record:
        return False
    sentences, translations = map(json.loads, record)
    words = [word for s in sentences for word in s["words"]]
    if not any(w["text"].strip().lower() == "for" and w["end_ms"] > w["start_ms"] for w in words):
        raise RuntimeError("Missing word timing for 'for' in the coastal walk fixture")
    if len(translations) != len(sentences) or not any("\u4e00" <= c <= "\u9fff" for c in "".join(translations)):
        raise RuntimeError("Missing or misaligned Chinese translations")
    print(f"Packaged application returned {len(words)} timed words and {len(translations)} translations.")
    return True


def check(binary: Path) -> None:
    sample = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "wordline-sample.mp4"
    if not sample.is_file():
        raise FileNotFoundError(sample)
    if binary.with_name("models").exists():
        raise RuntimeError("External models beside the EXE could mask a packaging error")
    with TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        env = dict(os.environ, WORDLINE_DATA_DIR=profile, QT_QPA_PLATFORM="offscreen", TEMP=profile, TMP=profile)
        process = subprocess.Popen([str(binary), str(sample)], cwd=profile, env=env)
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Client exited early with status {process.returncode}")
                if has_bilingual_words(Path(profile) / "study.sqlite3"):
                    return
                time.sleep(1)
            raise TimeoutError("Client did not transcribe and translate the test clip")
        finally:
            if process.poll() is None:
                # A PyInstaller one-file build also starts a child process.
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], check=True)
                process.wait(timeout=15)


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
