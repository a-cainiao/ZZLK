"""Encode a bounded sequence of rendered browser frames. No HTML or code runs here."""
from pathlib import Path
from tempfile import TemporaryDirectory

from services.local_edit import _run
from services.project_media import import_clip

FPS = 24
SECONDS = 5
FRAMES = FPS * SECONDS
SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (960, 960)}
MAX_FRAME = 512 * 1024
MAX_UPLOAD = 24 * 1024 * 1024


def _dimensions(data: bytes):
    """Read the SOF header before handing a strictly sized JPEG to the decoder."""
    if data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        start = 2
        while start + 9 < len(data) and data[start] == 255:
            marker = data[start + 1]
            size = int.from_bytes(data[start + 2:start + 4], "big")
            if size < 2 or start + size + 2 > len(data):
                break
            if marker in (0xC0, 0xC2) and size >= 8:
                return int.from_bytes(data[start+7:start+9], "big"), int.from_bytes(data[start+5:start+7], "big")
            if marker == 0xDA:
                break
            start += 2 + size
    raise ValueError("渲染帧格式不正确，请重新渲染")


def validate_frames(frames: list[bytes], ratio: str, count: int = FRAMES) -> None:
    if len(frames) != count or sum(map(len, frames)) > MAX_UPLOAD:
        raise ValueError(f"当前工具需要 {count} 帧，合计最多 24 MiB")
    for frame in frames:
        if len(frame) > MAX_FRAME or _dimensions(frame) != SIZES[ratio]:
            raise ValueError("画面尺寸与确认的规格不一致，或单帧超过 512 KiB")


def encode(root: Path, project: str, ratio: str, frames: list[bytes]) -> dict:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for i, frame in enumerate(frames):
            (folder / f"{i:03d}.jpg").write_bytes(frame)
        movie = folder / "title.mp4"
        try:
            _run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file",
                  "-f", "image2", "-framerate", str(FPS), "-c:v", "mjpeg", "-threads", "2",
                  "-i", str(folder / "%03d.jpg"), "-frames:v", str(FRAMES), "-an", "-map_metadata", "-1",
                  "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-crf", "17",
                  "-preset", "veryfast", "-movflags", "+faststart", str(movie)], timeout=90)
            with movie.open("rb") as stream:
                return import_clip(root, project, stream, movie.name, SECONDS, 0, required_ratio=ratio)
        except (RuntimeError, OSError) as exc:
            raise ValueError("片头编码未完成，请检查磁盘空间和 FFmpeg 的 H.264 编码支持") from exc
