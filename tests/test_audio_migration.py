"""音频成品落盘前的 WAV 完整性核对（从旧版系统搬来、仍由 complete_media_job 使用）。"""
import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from complete_media_job import save_media
from task_runtime import TaskRuntime
from wav_integrity import WavIntegrityError, finalize_streaming_wav, inspect_closed_wav


def wav_bytes(rate=16000, frames=1600):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"\x10\x00" * frames)
    return stream.getvalue()


class AudioMigrationTest(unittest.TestCase):
    def test_wav_length_is_checked_before_task_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / "teacher" / "task"
            task.mkdir(parents=True)
            runtime = TaskRuntime(task)
            job = runtime.start_job("audio", {"decision_ids": []}, 0)
            malformed = bytearray(wav_bytes())
            malformed[4:8] = (len(malformed) + 100).to_bytes(4, "little")
            source = root / "bad.wav"
            source.write_bytes(malformed)
            with self.assertRaises(WavIntegrityError):
                save_media(runtime, job["job_id"], source, 1)
            self.assertEqual(runtime.snapshot()["jobs"][0]["status"], "pending")
            source.write_bytes(wav_bytes())
            saved = save_media(runtime, job["job_id"], source, 1)
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(inspect_closed_wav(Path(saved["path"]).read_bytes()).frame_count, 1600)

    def test_streaming_placeholder_only_repaired_when_unambiguous(self):
        data = bytearray(wav_bytes())
        index = data.index(b"data")
        data[4:8] = (0x7FFFFFFF).to_bytes(4, "little")
        data[index + 4:index + 8] = (0x7FFFFFFF).to_bytes(4, "little")
        repaired = finalize_streaming_wav(bytes(data))
        self.assertEqual(inspect_closed_wav(repaired).frame_count, 1600)
        with self.assertRaises(WavIntegrityError):
            finalize_streaming_wav(bytes(data[:-1]))


if __name__ == "__main__":
    unittest.main()
