"""Validate live speech on the actual production worker before expanding the matrix."""
import asyncio
import importlib.metadata
import tempfile
from pathlib import Path
import yaml
import edge_tts
from pydub import AudioSegment

async def main():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8")) or {}
    tts = config.get("tts") or {}
    voice = tts.get("edge_voice", tts.get("voice", "zh-CN-YunjianNeural"))
    rate = tts.get("edge_rate", "+0%")
    print("edge-tts version:", importlib.metadata.version("edge-tts"), "voice:", voice, "rate:", rate, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "probe.mp3"
        try:
            await asyncio.wait_for(edge_tts.Communicate("這是一段有聲小說語音服務的實際測試。", voice, rate=rate).save(str(path)), timeout=45)
        except Exception as exc:
            print("TTS preflight rejected:", type(exc).__name__, "HTTP status:", getattr(exc, "status", None), "reason=ttsServiceUnavailable", flush=True)
            raise SystemExit(1) from None
        audio = AudioSegment.from_file(path, format="mp3")
        if len(audio) < 500 or audio.rms == 0 or audio.dBFS < -50:
            raise SystemExit("TTS preflight produced no usable speech; reason=ttsServiceUnavailable")
        print("TTS preflight PASS: actual decoded non-silent speech", len(audio), "ms", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
