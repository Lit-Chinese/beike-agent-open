#!/usr/bin/env python3
"""Trusted worker callback: preserve a generated media file into a task version."""
import argparse
import json
import shutil
import tempfile
from pathlib import Path

from task_runtime import TaskRuntime
from wav_integrity import finalize_streaming_wav


def save_media(runtime: TaskRuntime, job_id: str, source: Path,
               expected_revision: int) -> dict:
    state = runtime.snapshot()
    job = next((row for row in state["jobs"] if row["id"] == job_id), None)
    if not job or job["kind"] not in {"image", "audio"}:
        raise ValueError("media job not found")
    signatures = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}
    extension = source.suffix.lower().lstrip(".")
    if extension not in ({"png", "jpg"} if job["kind"] == "image" else {"wav", "mp3"}):
        raise ValueError("media type differs from job kind")
    if not source.is_file() or source.stat().st_size == 0:
        raise ValueError("generated media is missing or empty")
    if source.stat().st_size > 100_000_000:
        raise ValueError("generated media is too large")
    with source.open("rb") as file:
        header = file.read(12)
        if extension in signatures:
            valid = header.startswith(signatures[extension])
        elif extension == "wav":
            valid = header[:4] == b"RIFF" and header[8:12] == b"WAVE"
        else:
            valid = header.startswith(b"ID3") or (len(header) >= 2 and
                  header[0] == 0xFF and header[1] & 0xE0 == 0xE0)
        if not valid:
            raise ValueError("media signature is invalid")
    scratch = runtime.path.parent / "outputs" / ".scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix="." + extension, dir=scratch,
                                     delete=False) as file:
        prepared = Path(file.name)
    try:
        if extension == "wav":
            prepared.write_bytes(finalize_streaming_wav(source.read_bytes()))
        else:
            shutil.copyfile(source, prepared)
        return runtime.complete_job(job_id, prepared, extension, expected_revision)
    finally:
        prepared.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-dir", type=Path, required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--expected-revision", type=int, required=True)
    args = parser.parse_args()
    result = save_media(TaskRuntime(args.task_dir), args.job_id, args.file,
                        args.expected_revision)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
