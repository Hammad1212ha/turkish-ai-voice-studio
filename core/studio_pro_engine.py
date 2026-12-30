import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple
import edge_tts

SLOTS = ["Male1", "Male2", "Female1", "Female2"]

DEFAULT_PROFILES = {
    "Male1":   {"voice": "tr-TR-AhmetNeural", "rate": 0,   "pitch": 0,   "volume": 0},
    "Male2":   {"voice": "tr-TR-AhmetNeural", "rate": -6,  "pitch": -12, "volume": 2},
    "Female1": {"voice": "tr-TR-EmelNeural",  "rate": 0,   "pitch": 0,   "volume": 0},
    "Female2": {"voice": "tr-TR-EmelNeural",  "rate": 5,   "pitch": 10,  "volume": -2},
}

EXPRESSIONS = {
    "neutral": (0, 0, 0, "anull"),
    "happy":   (20, 32, 10, "treble=g=4:f=3000,volume=1.12"),
    "sad":     (-22, -32, -10, "lowpass=f=3200,bass=g=3:f=180,volume=0.84"),
    "angry":   (26, 16, 20, "acompressor=threshold=-16dB:ratio=4:attack=5:release=60,treble=g=5:f=2600,volume=1.25"),
    "whisper": (-24, -14, -28, "highpass=f=350,lowpass=f=3600,volume=0.48"),
    "excited": (32, 46, 16, "treble=g=6:f=3400,volume=1.20"),
}

SLOT_RE = re.compile(r"\[(Male1|Male2|Female1|Female2)\]", re.IGNORECASE)
EXPR_RE = re.compile(r"\[(neutral|happy|sad|angry|whisper|excited)\]", re.IGNORECASE)
PAUSE_RE = re.compile(r"\[pause:([0-9]+(?:\.[0-9]+)?)\]", re.IGNORECASE)


def clamp_int(v: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(v))))


def load_profiles(path: str) -> Dict[str, dict]:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
            for k, v in data.items():
                if k in merged and isinstance(v, dict):
                    merged[k].update(v)
            return merged
        except Exception:
            pass
    return {k: dict(v) for k, v in DEFAULT_PROFILES.items()}


def save_profiles(path: str, profiles: Dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(profiles, f, indent=2, ensure_ascii=False)


def save_project_json(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def load_project_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def fmt_srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h = ms // 3600000
    rem = ms % 3600000
    m = rem // 60000
    rem %= 60000
    s = rem // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(entries: List[Tuple[float, float, str, str]], srt_path: str) -> None:
    lines = []
    for idx, (start, end, slot, text) in enumerate(entries, start=1):
        lines.append(str(idx))
        lines.append(f"{fmt_srt_time(start)} --> {fmt_srt_time(end)}")
        lines.append(f"[{slot}] {text}")
        lines.append("")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def get_audio_duration(ffmpeg: Optional[str], mp3_path: str) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe and ffmpeg:
        cand = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
        if os.path.exists(cand):
            ffprobe = cand
    if ffprobe:
        try:
            res = subprocess.run(
                [
                    ffprobe, "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", mp3_path
                ],
                capture_output=True, text=True, check=True
            )
            return max(0.0, float(res.stdout.strip()))
        except Exception:
            pass
    try:
        from mutagen.mp3 import MP3
        return float(MP3(mp3_path).info.length)
    except Exception:
        return 0.0


def make_silence_mp3(ffmpeg: str, duration_sec: float, out_path: str) -> None:
    dur = max(0.05, min(10.0, float(duration_sec)))
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", f"{dur:.3f}", "-q:a", "4", out_path
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def try_expressive_api_tts(text: str, voice: str, emotion: str, out_mp3: str) -> bool:
    """
    Optional expressive TTS hook (XTTS/Fish/OpenAI-compatible endpoint).
    Returns True if handled; otherwise caller falls back to edge-tts.
    """
    endpoint = os.environ.get("EXPRESSIVE_TTS_URL", "").strip()
    if not endpoint:
        return False
    try:
        payload = json.dumps({
            "text": text,
            "voice": voice,
            "emotion": emotion,
            "format": "mp3",
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            audio_bytes = resp.read()
        if len(audio_bytes) < 512:
            return False
        with open(out_mp3, "wb") as f:
            f.write(audio_bytes)
        return True
    except Exception:
        return False


def render_story_audio(
    segments: List[dict],
    profiles: Dict[str, dict],
    default_pause: float,
    out_mp3: str,
    bgm_path: str = "",
    bgm_volume: float = 0.22,
    use_loudnorm: bool = True,
    on_status: Optional[Callable[[str], None]] = None,
) -> List[Tuple[float, float, str, str]]:
    ffmpeg = shutil.which("ffmpeg")
    tmp_dir = tempfile.mkdtemp(prefix="story_pro_")
    concat_parts: List[str] = []
    srt_entries: List[Tuple[float, float, str, str]] = []
    cursor_sec = 0.0

    try:
        total = len(segments)
        for i, seg in enumerate(segments):
            kind = seg.get("kind", "line")
            if kind == "pause":
                dur = float(seg.get("pause", default_pause))
                if ffmpeg:
                    p_file = os.path.join(tmp_dir, f"pause_{i:03d}.mp3")
                    make_silence_mp3(ffmpeg, dur, p_file)
                    concat_parts.append(p_file)
                cursor_sec += dur
                continue

            slot = seg.get("slot", "Male1")
            expr = seg.get("expr", "neutral").lower()
            text = seg.get("text", "").strip()
            line_pause = float(seg.get("pause", default_pause))
            if not text:
                continue

            prof = profiles.get(slot, DEFAULT_PROFILES["Male1"])
            voice = prof.get("voice", "tr-TR-AhmetNeural")
            ds, dp, dv, dsp = EXPRESSIONS.get(expr, EXPRESSIONS["neutral"])

            rate = f"{clamp_int(float(prof.get('rate', 0)) + ds, -60, 60):+d}%"
            pitch = f"{clamp_int(float(prof.get('pitch', 0)) + dp, -80, 80):+d}Hz"
            vol = f"{clamp_int(float(prof.get('volume', 0)) + dv, -50, 50):+d}%"

            if on_status:
                on_status(f"Line {i+1}/{total} [{slot}/{expr}]...")

            raw_mp3 = os.path.join(tmp_dir, f"raw_{i:03d}.mp3")
            if not try_expressive_api_tts(text, voice, expr, raw_mp3):
                async def _edge():
                    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=vol)
                    await comm.save(raw_mp3)
                asyncio.run(_edge())

            seg_mp3 = os.path.join(tmp_dir, f"seg_{i:03d}.mp3")
            if ffmpeg and dsp != "anull":
                subprocess.run(
                    [ffmpeg, "-y", "-i", raw_mp3, "-af", dsp, "-q:a", "2", seg_mp3],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            else:
                shutil.copy2(raw_mp3, seg_mp3)

            dur = get_audio_duration(ffmpeg, seg_mp3)
            srt_entries.append((cursor_sec, cursor_sec + dur, slot, text))
            concat_parts.append(seg_mp3)
            cursor_sec += dur

            if line_pause > 0 and ffmpeg:
                sil_mp3 = os.path.join(tmp_dir, f"sil_{i:03d}.mp3")
                make_silence_mp3(ffmpeg, line_pause, sil_mp3)
                concat_parts.append(sil_mp3)
                cursor_sec += line_pause

        if not concat_parts:
            raise RuntimeError("No audio segments generated.")

        voice_track = os.path.join(tmp_dir, "voice_track.mp3")
        if ffmpeg and len(concat_parts) > 1:
            list_txt = os.path.join(tmp_dir, "concat.txt")
            with open(list_txt, "w", encoding="utf-8") as f:
                for p in concat_parts:
                    f.write(f"file '{p.replace(chr(92), '/')}'\n")
            subprocess.run(
                [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", voice_track],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        else:
            shutil.copy2(concat_parts[0], voice_track)

        # Optional BGM Ducking + Loudnorm
        if ffmpeg and bgm_path and os.path.exists(bgm_path):
            if on_status:
                on_status("Mixing BGM with sidechain ducking...")
            duck_vol = max(0.05, min(0.8, float(bgm_volume)))
            fc = (
                f"[1:a]aloop=loop=-1:size=2e+09,volume={duck_vol:.2f}[bgm];"
                f"[0:a]asplit=2[sc][v];"
                f"[bgm][sc]sidechaincompress=threshold=0.04:ratio=6:attack=30:release=350[ducked];"
                f"[v][ducked]amix=inputs=2:duration=first:dropout_transition=2[mix]"
            )
            cmd = [ffmpeg, "-y", "-i", voice_track, "-i", bgm_path, "-filter_complex", fc, "-map", "[mix]"]
            if use_loudnorm:
                cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
            cmd += ["-q:a", "2", out_mp3]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif ffmpeg and use_loudnorm:
            if on_status:
                on_status("Applying loudnorm...")
            subprocess.run(
                [ffmpeg, "-y", "-i", voice_track, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-q:a", "2", out_mp3],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        else:
            shutil.copy2(voice_track, out_mp3)

        return srt_entries
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
