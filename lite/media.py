"""Small image and clip conversions with ffmpeg and cwebp (Homebrew). Used by capture and migration."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

FFMPEG = os.getenv("INSPOH_FFMPEG") or shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
CWEBP = os.getenv("INSPOH_CWEBP") or shutil.which("cwebp") or "/opt/homebrew/bin/cwebp"
STATIC_FRAME_LIMIT = 12  # fewer distinct frames than this in a clip means the page did not really move


def make_thumb(src: Path, dest: Path, width=640, quality=72) -> bool:
    """Any image → top-cropped 16:10 WebP (JPEG if cwebp is missing)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp.png")
    try:
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-vf",
                        f"crop=iw:'min(ih,iw*10/16)':0:0,scale='min({width},iw)':-2", "-frames:v", "1", str(tmp)],
                       check=True, timeout=60, capture_output=True)
        if Path(CWEBP).exists():
            subprocess.run([CWEBP, "-quiet", "-q", str(quality), "-m", "5", str(tmp), "-o", str(dest)],
                           check=True, timeout=60, capture_output=True)
        else:
            subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(tmp), "-q:v", "4", str(dest.with_suffix(".jpg"))],
                           check=True, timeout=60, capture_output=True)
        return dest.exists() and dest.stat().st_size > 0
    except (subprocess.SubprocessError, OSError):
        return False
    finally:
        tmp.unlink(missing_ok=True)


def distinct_frames(path: Path) -> int:
    """Frames that survive ffmpeg's duplicate-frame filter: a cheap, honest motion measure."""
    try:
        out = subprocess.run([FFMPEG, "-v", "info", "-i", str(path), "-vf", "mpdecimate=hi=768:lo=320:frac=0.1", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=120).stderr
    except (subprocess.SubprocessError, OSError):
        return 0
    found = re.findall(r"frame=\s*(\d+)", out)
    return int(found[-1]) if found else 0


def make_clip(src: Path, dest: Path, start: float, seconds=5.0, width=480) -> tuple[bool, int]:
    """Trim a recording to a muted, looping H.264 MP4 about `width` px wide. Returns (kept, distinct_frames)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp.mp4")
    try:
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{max(0.0, start):.2f}", "-t", f"{seconds:.2f}", "-i", str(src),
                        "-vf", f"scale={width}:-2:flags=lanczos,fps=24", "-an", "-c:v", "libx264", "-preset", "slow",
                        "-crf", "30", "-profile:v", "high", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)],
                       check=True, timeout=180, capture_output=True)
        frames = distinct_frames(tmp)
        if frames < STATIC_FRAME_LIMIT:
            return False, frames
        os.replace(tmp, dest)
        return True, frames
    except (subprocess.SubprocessError, OSError):
        return False, 0
    finally:
        tmp.unlink(missing_ok=True)
