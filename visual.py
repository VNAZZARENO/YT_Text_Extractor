"""Visual analysis of a downloaded video: sampled frames, contact sheet, colour palette, storyboard."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


THUMB_WIDTH = 320
SHEET_COLS = 6
SHEET_MAX = 48  # frames per contact sheet; longer videos get several sheets


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} not found in PATH (install ffmpeg)")


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def probe_duration(video: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        check=True, capture_output=True, text=True,
    )
    return float(out.stdout.strip())


def sample_frames(video: Path, frames_dir: Path, interval: float) -> list[tuple[float, Path]]:
    """Grab one frame in the middle of each `interval`-second window."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(video)
    frames: list[tuple[float, Path]] = []
    t = interval / 2
    while t < duration:
        out = frames_dir / f"t_{fmt_ts(t).replace(':', '-')}.jpg"
        # -ss before -i: fast keyframe seek, then exact decode up to t
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video),
             "-frames:v", "1", "-q:v", "3", str(out)],
            check=True,
        )
        if out.exists():
            frames.append((t, out))
        t += interval
    return frames


def contact_sheets(frames: list[tuple[float, Path]], out_dir: Path) -> list[Path]:
    """Tile thumbnails (with timestamp labels) into one or more grid images."""
    if not frames:
        return []
    font = ImageFont.load_default(size=18)
    chunks = [frames[i:i + SHEET_MAX] for i in range(0, len(frames), SHEET_MAX)]
    paths: list[Path] = []
    for n, chunk in enumerate(chunks, 1):
        thumbs = []
        for t, p in chunk:
            img = Image.open(p).convert("RGB")
            img.thumbnail((THUMB_WIDTH, THUMB_WIDTH))
            draw = ImageDraw.Draw(img)
            label = fmt_ts(t)
            x0, y0, x1, y1 = draw.textbbox((6, img.height - 26), label, font=font)
            draw.rectangle((x0 - 4, y0 - 3, x1 + 4, y1 + 3), fill=(0, 0, 0))
            draw.text((6, img.height - 26), label, fill=(255, 255, 255), font=font)
            thumbs.append(img)
        w, h = thumbs[0].size
        rows = -(-len(thumbs) // SHEET_COLS)
        sheet = Image.new("RGB", (SHEET_COLS * w, rows * h), (20, 20, 20))
        for i, img in enumerate(thumbs):
            sheet.paste(img, ((i % SHEET_COLS) * w, (i // SHEET_COLS) * h))
        name = "contact_sheet.jpg" if len(chunks) == 1 else f"contact_sheet_{n:02d}.jpg"
        path = out_dir / name
        sheet.save(path, quality=88)
        paths.append(path)
    return paths


def _kmeans(pixels: np.ndarray, k: int, iters: int = 30, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Plain k-means with k-means++ init. Returns (centers, cluster sizes)."""
    rng = np.random.default_rng(seed)
    centers = [pixels[rng.integers(len(pixels))]]
    for _ in range(1, k):
        d = np.min(((pixels[:, None, :] - np.array(centers)[None]) ** 2).sum(-1), axis=1)
        centers.append(pixels[rng.choice(len(pixels), p=d / d.sum())])
    centers = np.array(centers)
    for _ in range(iters):
        labels = ((pixels[:, None, :] - centers[None]) ** 2).sum(-1).argmin(1)
        new = np.array([
            pixels[labels == j].mean(0) if np.any(labels == j) else centers[j] for j in range(k)
        ])
        if np.allclose(new, centers, atol=0.5):
            break
        centers = new
    return centers, np.bincount(labels, minlength=k)


def _to_swatches(centers: np.ndarray, counts: np.ndarray) -> list[dict]:
    order = np.argsort(-counts)
    total = counts.sum()
    return [
        {"hex": "#{:02x}{:02x}{:02x}".format(*np.clip(centers[j], 0, 255).round().astype(int)),
         "share": round(float(counts[j] / total), 4)}
        for j in order if counts[j]
    ]


def extract_palette(frames: list[tuple[float, Path]], n_colors: int, max_pixels: int = 200_000) -> dict:
    """Dominant colours over all frames, plus an 'accent' palette from saturated pixels only.

    The dominant palette is driven by large areas (backgrounds); the accent one
    surfaces UI highlights, effects and characters that a plain k-means drowns out.
    """
    rgb_chunks, hsv_chunks = [], []
    for _, p in frames:
        img = Image.open(p).convert("RGB").resize((160, 90))
        rgb_chunks.append(np.asarray(img).reshape(-1, 3))
        hsv_chunks.append(np.asarray(img.convert("HSV")).reshape(-1, 3))
    rgb = np.concatenate(rgb_chunks).astype(np.float64)
    hsv = np.concatenate(hsv_chunks)

    rng = np.random.default_rng(0)
    if len(rgb) > max_pixels:
        idx = rng.choice(len(rgb), max_pixels, replace=False)
        rgb, hsv = rgb[idx], hsv[idx]

    palette = {"dominant": _to_swatches(*_kmeans(rgb, n_colors)), "accent": []}
    accent = rgb[(hsv[:, 1] >= 150) & (hsv[:, 2] >= 90)]
    if len(accent) >= n_colors * 50:
        palette["accent"] = _to_swatches(*_kmeans(accent, n_colors))
    return palette


def palette_image(palette: dict, path: Path) -> None:
    font = ImageFont.load_default(size=16)
    rows = [(name, sw) for name, sw in palette.items() if sw]
    cell_w, cell_h, label_w = 130, 90, 110
    width = label_w + cell_w * max(len(sw) for _, sw in rows)
    img = Image.new("RGB", (width, cell_h * len(rows)), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for r, (name, swatches) in enumerate(rows):
        y = r * cell_h
        draw.text((10, y + cell_h // 2 - 8), name, fill=(0, 0, 0), font=font)
        for c, sw in enumerate(swatches):
            x = label_w + c * cell_w
            draw.rectangle((x, y, x + cell_w - 4, y + cell_h - 30), fill=sw["hex"])
            draw.text((x + 2, y + cell_h - 26), f"{sw['hex']} {sw['share']:.0%}", fill=(0, 0, 0), font=font)
    img.save(path)


def write_storyboard(
    path: Path,
    frames: list[tuple[float, Path]],
    cues: list[tuple[float, str]],
    interval: float,
    title: str,
    url: str,
    sheets: list[Path],
) -> None:
    """Markdown with each frame next to what is said during its time window."""
    # Only YouTube links can jump to a timestamp; other sites get the plain page
    def link_at(t: float) -> str:
        if "youtu" not in url:
            return url
        return f"{url}{'&' if '?' in url else '?'}t={int(t)}"

    lines = [f"# Storyboard : {title}", ""]
    for s in sheets:
        lines += [f"![contact sheet]({s.name})", ""]
    for t, p in frames:
        start, end = t - interval / 2, t + interval / 2
        said = " ".join(text for ts, text in cues if start <= ts < end)
        lines += [
            f"## {fmt_ts(t)} ([voir]({link_at(t)}))",
            "",
            f"![{fmt_ts(t)}]({p.parent.name}/{p.name})",
            "",
        ]
        if said:
            lines += [f"> {said}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def rebuild_storyboard(
    out_dir: Path,
    *,
    interval: float,
    title: str,
    url: str,
    cues: list[tuple[float, str]],
) -> Path | None:
    """Rewrite storyboard.md from frames already on disk, without downloading the video again."""
    paths = sorted((out_dir / "frames").glob("t_*.jpg"))
    if not paths:
        return None
    # File names are truncated to whole seconds; sample_frames places frame k at interval/2 + k*interval
    frames = [(interval / 2 + k * interval, p) for k, p in enumerate(paths)]
    sheets = sorted(out_dir.glob("contact_sheet*.jpg"))
    storyboard = out_dir / "storyboard.md"
    write_storyboard(storyboard, frames, cues, interval, title, url, sheets)
    return storyboard


def analyze_video(
    video: Path,
    out_dir: Path,
    *,
    interval: float,
    n_colors: int,
    title: str,
    url: str,
    cues: list[tuple[float, str]],
) -> list[Path]:
    """Run the full visual pass and return the paths written."""
    frames = sample_frames(video, out_dir / "frames", interval)
    if not frames:
        raise RuntimeError("no frame could be extracted from the video")
    sheets = contact_sheets(frames, out_dir)

    palette = extract_palette(frames, n_colors)
    palette_json = out_dir / "palette.json"
    palette_json.write_text(json.dumps(palette, indent=2) + "\n", encoding="utf-8")
    palette_png = out_dir / "palette.png"
    palette_image(palette, palette_png)

    storyboard = out_dir / "storyboard.md"
    write_storyboard(storyboard, frames, cues, interval, title, url, sheets)
    return [out_dir / "frames", *sheets, palette_json, palette_png, storyboard]
