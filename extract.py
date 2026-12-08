#!/usr/bin/env python3
"""Extract clean transcript text from a YouTube URL using yt-dlp."""

import argparse
import html
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from yt_dlp import YoutubeDL

import transcribe
import visual


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPT_DIR / "transcripts"

# Set by --strict-sites: yt-dlp extractor names allowed (single YouTube videos and Instagram posts).
# Without it the generic extractor would fetch any URL, internal addresses included.
STRICT_EXTRACTORS = ["youtube", "instagram"]
_allowed_extractors: list[str] | None = None


def _detect_js_runtime() -> dict | None:
    """Find a JS runtime (deno or node) yt-dlp can use for YouTube extraction."""
    for name in ("deno", "node"):
        path = shutil.which(name)
        if path:
            return {name: {"path": path}}
    return None


def slugify(name: str, max_len: int = 80) -> str:
    """Turn an arbitrary title into a safe folder name."""
    # Replace filesystem-hostile chars with a space
    cleaned = re.sub(r"[\\/:*?\"<>|]+", " ", name)
    # Collapse whitespace to single underscores
    cleaned = re.sub(r"\s+", "_", cleaned.strip())
    # Drop anything that isn't alnum, underscore, dash, dot
    cleaned = re.sub(r"[^\w.\-]", "", cleaned)
    cleaned = cleaned.strip("._-") or "untitled"
    return cleaned[:max_len]


def _build_ydl_opts(cookies_browser: str | None, extra: dict | None = None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 10,
        "extractor_retries": 10,
        "fragment_retries": 10,
        "retry_sleep_functions": {
            "http": lambda n: min(2 ** n, 60),
            "fragment": lambda n: min(2 ** n, 60),
            "extractor": lambda n: min(2 ** n, 60),
        },
    }
    runtime = _detect_js_runtime()
    if runtime:
        opts["js_runtimes"] = runtime
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    if _allowed_extractors:
        opts["allowed_extractors"] = _allowed_extractors
    if extra:
        opts.update(extra)
    return opts


def _run_with_cookie_fallback(opts: dict, url: str, *, download: bool) -> dict:
    """Run yt-dlp, retrying without browser cookies if the first attempt fails.

    Cookie-jar failures surface with unpredictable messages (e.g. the GNOME
    keyring raises "Item does not exist!"), so no keyword list is reliable.
    Retrying without cookies is safe: a genuine error fails the same way
    on the retry and still propagates.
    """
    def _run(o: dict) -> dict:
        with YoutubeDL(o) as ydl:
            return ydl.extract_info(url, download=download)

    try:
        return _run(opts)
    except Exception as e:
        if "cookiesfrombrowser" not in opts:
            raise
        print(
            f"yt-dlp failed with browser cookies ({e}); retrying without cookies",
            file=sys.stderr,
        )
        opts.pop("cookiesfrombrowser", None)
        return _run(opts)


def probe_video(url: str, cookies_browser: str | None = None) -> dict:
    """Fetch video metadata (including available subtitle tracks) without downloading."""
    opts = _build_ydl_opts(cookies_browser, {"skip_download": True})
    return _run_with_cookie_fallback(opts, url, download=False)


def pick_subtitle_lang(info: dict, preferred: str | None) -> str:
    """Choose the best subtitle language.

    Priority:
      1. Explicit --lang from the user.
      2. The video's declared language (info.language) if subs exist for it.
      3. The first manual subtitle track available.
      4. The first automatic caption track available.
      5. Fallback to "en".
    """
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}

    def has_track(lang_code: str) -> bool:
        if not lang_code:
            return False
        prefix = lang_code.split("-")[0].lower()
        for key in list(manual.keys()) + list(auto.keys()):
            if key.lower() == prefix or key.lower().startswith(prefix + "-"):
                return True
        return False

    if preferred:
        return preferred

    declared = (info.get("language") or "").lower()
    if has_track(declared):
        return declared.split("-")[0]

    if manual:
        return next(iter(manual.keys())).split("-")[0]
    if auto:
        return next(iter(auto.keys())).split("-")[0]
    return "en"


def fetch_subtitles(
    url: str,
    lang: str,
    outdir: Path,
    cookies_browser: str | None = None,
) -> tuple[dict, Path | None]:
    """Download subtitles in the chosen language (manual preferred, else auto)."""
    # Restrict to the exact requested language family. We deliberately do NOT
    # fall back to other languages here: if French is requested but not present,
    # we'd rather report "missing" than silently grab an auto-translated track.
    opts = _build_ydl_opts(
        cookies_browser,
        {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            # Regional or script variants (en-US, pt-BR, zh-Hans) start with a capital;
            # yt-dlp names machine translations "<target>-<source>" in lower case (en-de)
            # and matches case-insensitively, hence the scoped (?-i:).
            "subtitleslangs": [lang, f"(?-i:{lang}-[A-Z].*)", f"{lang}-orig"],
            "subtitlesformat": "vtt",
            "outtmpl": str(outdir / "%(id)s.%(ext)s"),
            "sleep_interval_subtitles": 1,
        },
    )

    info = _run_with_cookie_fallback(opts, url, download=True)

    video_id = info["id"]
    candidates = sorted(outdir.glob(f"{video_id}*.vtt"))
    if not candidates:
        return info, None

    # Prefer manual over auto: manual file is `<id>.<lang>.vtt`,
    # auto-generated is `<id>.<lang>.vtt` too but written second when both exist.
    # If only auto is present, yt-dlp writes it under the same name pattern.
    for c in candidates:
        if f".{lang}." in c.name or c.name.endswith(f".{lang}.vtt"):
            return info, c
    return info, candidates[0]


def download_video(
    url: str,
    outdir: Path,
    cookies_browser: str | None = None,
    max_height: int = 720,
) -> Path:
    """Download the video-only stream (no audio needed for frame analysis)."""
    h = max_height
    opts = _build_ydl_opts(
        cookies_browser,
        {
            "format": f"bv*[height<={h}][ext=mp4]/bv*[height<={h}]/b[height<={h}]/bv*/b",
            "outtmpl": str(outdir / "%(id)s.%(ext)s"),
        },
    )
    info = _run_with_cookie_fallback(opts, url, download=True)
    candidates = [p for p in outdir.glob(f"{info['id']}.*") if p.suffix != ".part"]
    if not candidates:
        raise RuntimeError("video download produced no file")
    return candidates[0]


def download_media(url: str, outdir: Path, cookies_browser: str | None = None, max_height: int = 720) -> Path:
    """Download the video with its sound (720p at most, 300 MB at most), for a caller that reads frames and transcribes."""
    h = max_height
    opts = _build_ydl_opts(
        cookies_browser,
        {
            "format": f"bv*[height<={h}]+ba/b[height<={h}]/b",
            "outtmpl": str(outdir / "%(id)s.media.%(ext)s"),
            "merge_output_format": "mp4",
            "max_filesize": 300 * 1024 * 1024,
        },
    )
    info = _run_with_cookie_fallback(opts, url, download=True)
    candidates = [p for p in outdir.glob(f"{info['id']}.media.*") if p.suffix != ".part"]
    if not candidates:
        raise RuntimeError("media download produced no file")
    return candidates[0]


def download_audio(url: str, outdir: Path, cookies_browser: str | None = None) -> Path:
    """Download the audio-only stream, for speech-to-text when no subtitles exist."""
    opts = _build_ydl_opts(
        cookies_browser,
        {
            "format": "ba/b",
            "outtmpl": str(outdir / "%(id)s.audio.%(ext)s"),
        },
    )
    info = _run_with_cookie_fallback(opts, url, download=True)
    candidates = [p for p in outdir.glob(f"{info['id']}.audio.*") if p.suffix != ".part"]
    if not candidates:
        raise RuntimeError("audio download produced no file")
    return candidates[0]


def _clean_cue_line(line: str) -> str:
    """Strip markup from one WebVTT text line."""
    # Strip inline tags like <c>, <00:00:00.000>, <i>, etc.
    s = re.sub(r"<[^>]+>", "", line)
    # Strip cue settings like "align:start position:0%"
    s = re.sub(r"\s+align:\S+", "", s)
    s = re.sub(r"\s+position:\S+", "", s)
    return html.unescape(s).strip()


_VTT_TS = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})")


def parse_vtt_cues(path: Path) -> list[tuple[float, str]]:
    """Parse a WebVTT file into (start_seconds, text) lines, deduplicated.

    Each line keeps the start time of the cue where it first appeared, so the
    rolling repeats of YouTube auto-captions collapse onto their first timestamp.
    """
    raw = path.read_text(encoding="utf-8", errors="replace")
    cues: list[tuple[float, str]] = []
    start: float | None = None
    for line in raw.splitlines():
        s = line.strip()
        if "-->" in s:
            m = _VTT_TS.search(s.split("-->")[0])
            if m:
                hh, mm, ss, ms = m.groups()
                start = int(hh or 0) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000
            continue
        # Header and metadata come before the first timing line
        if start is None or not s or s.isdigit() or s.startswith("NOTE"):
            continue
        text = _clean_cue_line(s)
        if not text:
            continue
        if cues and text in cues[-1][1]:
            continue
        if cues and cues[-1][1] in text:
            cues[-1] = (cues[-1][0], text)
            continue
        cues.append((start, text))
    return cues


def parse_vtt(path: Path) -> str:
    """Parse a WebVTT file into clean deduplicated plain text."""
    raw = path.read_text(encoding="utf-8", errors="replace")

    # Remove WEBVTT header and metadata blocks
    lines = raw.splitlines()
    text_lines: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:"):
            continue
        # Skip cue timing lines
        if "-->" in s:
            continue
        # Skip numeric cue identifiers
        if s.isdigit():
            continue
        # Skip NOTE blocks
        if s.startswith("NOTE"):
            continue
        s = _clean_cue_line(s)
        if s:
            text_lines.append(s)

    # Deduplicate consecutive repeats (common in YouTube auto-captions
    # where each cue repeats the tail of the previous one).
    deduped: list[str] = []
    for line in text_lines:
        if deduped and line == deduped[-1]:
            continue
        if deduped and line in deduped[-1]:
            continue
        if deduped and deduped[-1] in line:
            deduped[-1] = line
            continue
        deduped.append(line)

    return to_paragraphs(" ".join(deduped))


def to_paragraphs(text: str) -> str:
    """Wrap flat text into paragraphs of ~4 sentences for readability."""
    full = re.sub(r"\s+", " ", text).strip()

    # Break into paragraph-ish chunks every ~4 sentences for readability.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", full)
    paragraphs: list[str] = []
    buf: list[str] = []
    for sent in sentences:
        buf.append(sent)
        if len(buf) >= 4:
            paragraphs.append(" ".join(buf))
            buf = []
    if buf:
        paragraphs.append(" ".join(buf))

    return "\n\n".join(paragraphs)


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract clean YouTube transcript text.")
    ap.add_argument("url", help="YouTube video URL")
    ap.add_argument(
        "--lang",
        default=None,
        help="Preferred subtitle language (e.g. fr, en). If omitted, auto-detect from the video.",
    )
    ap.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help=f"Root directory for organized output (default: {DEFAULT_ROOT})",
    )
    ap.add_argument("--stdout", action="store_true", help="Also print transcript to stdout")
    ap.add_argument(
        "--strict-sites",
        action="store_true",
        help="Accept only single YouTube videos and Instagram posts (for servers handling links from third parties).",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON object on stdout (output folder, written files, metadata), for calling tools.",
    )
    ap.add_argument(
        "--cookies-from-browser",
        default="chrome",
        help="Browser to load cookies from (chrome, firefox, brave, edge, ...) or 'none' to disable. Helps avoid 429s.",
    )
    ap.add_argument(
        "--frames",
        action="store_true",
        help="Also download the video and produce frames, contact sheet, colour palette and a storyboard.",
    )
    ap.add_argument(
        "--frame-interval",
        type=float,
        default=20.0,
        help="Seconds between sampled frames (default: 20)",
    )
    ap.add_argument(
        "--colors",
        type=int,
        default=8,
        help="Number of colours in each palette (default: 8)",
    )
    ap.add_argument(
        "--transcribe",
        action="store_true",
        help="When no subtitles exist, download the audio and transcribe it locally with faster-whisper.",
    )
    ap.add_argument(
        "--audio-out",
        action="store_true",
        help="When no subtitles exist, save the audio track (audio.<ext>) for the caller to transcribe, instead of exiting with code 2.",
    )
    ap.add_argument(
        "--audio-max-seconds",
        type=float,
        default=None,
        help="With --audio-out: skip the audio (exit code 2) when the video is longer than this.",
    )
    ap.add_argument(
        "--video-out",
        action="store_true",
        help="Keep a copy of the video with its sound (video.<ext>, 720p at most) for the caller (frames, speech-to-text). Without subtitles, exits 0 with the video instead of code 2.",
    )
    ap.add_argument(
        "--video-max-seconds",
        type=float,
        default=None,
        help="With --video-out: no video copy when the video is longer than this.",
    )
    ap.add_argument(
        "--whisper-model",
        default=transcribe.DEFAULT_MODEL,
        help=f"faster-whisper model size: tiny, base, small, medium, large-v3 (default: {transcribe.DEFAULT_MODEL})",
    )
    args = ap.parse_args()

    global _allowed_extractors
    if args.strict_sites:
        _allowed_extractors = STRICT_EXTRACTORS

    if args.frames:
        try:
            visual.require_ffmpeg()
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    cookies_browser = None if args.cookies_from_browser.lower() == "none" else args.cookies_from_browser

    try:
        probe = probe_video(args.url, cookies_browser)
    except Exception as e:
        print(f"Error probing video metadata: {e}", file=sys.stderr)
        return 1

    video_kept = None
    if args.video_out:
        length = probe.get("duration")
        if args.video_max_seconds and isinstance(length, (int, float)) and length > args.video_max_seconds:
            print(f"Video too long for a copy ({length:.0f} s > {args.video_max_seconds:.0f} s).", file=sys.stderr)
        else:
            staging = Path(tempfile.mkdtemp(prefix="yt-media-"))
            try:
                video_kept = download_media(args.url, staging, cookies_browser)
            except Exception as e:
                print(f"Error downloading video copy: {e}", file=sys.stderr)
                shutil.rmtree(staging, ignore_errors=True)

    chosen_lang = pick_subtitle_lang(probe, args.lang)
    print(f"Subtitle language: {chosen_lang}", file=sys.stderr)

    audio_bytes, audio_suffix = None, None
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        try:
            if probe.get("subtitles") or probe.get("automatic_captions"):
                info, vtt = fetch_subtitles(args.url, chosen_lang, tmpdir, cookies_browser)
            else:
                # Nothing to fetch: skip a request (matters on rate-limited sites like Instagram)
                info, vtt = probe, None
        except Exception as e:
            print(f"Error fetching subtitles: {e}", file=sys.stderr)
            if not (args.frames or args.transcribe):
                return 1
            # Frames and speech-to-text don't need subtitles: carry on without them
            info, vtt = probe, None

        source, text_lang = None, None
        if vtt is None:
            print(
                f"No '{chosen_lang}' subtitles (manual or auto) available for this video.",
                file=sys.stderr,
            )
            body, cues = None, []
            if args.transcribe:
                print(f"Transcribing audio with faster-whisper ({args.whisper_model})...", file=sys.stderr)
                try:
                    audio = download_audio(args.url, tmpdir, cookies_browser)
                    text_lang, cues = transcribe.transcribe_audio(audio, args.whisper_model, args.lang)
                    body = to_paragraphs(" ".join(text for _, text in cues))
                    source = f"whisper:{args.whisper_model}"
                except Exception as e:
                    print(f"Error during transcription: {e}", file=sys.stderr)
                    if not args.frames:
                        return 1
            elif video_kept is not None:
                # The caller transcribes the sound of the kept video
                body, cues = None, []
            elif args.audio_out:
                length = probe.get("duration")
                if args.audio_max_seconds and isinstance(length, (int, float)) and length > args.audio_max_seconds:
                    print(f"Video too long for audio ({length:.0f} s > {args.audio_max_seconds:.0f} s).", file=sys.stderr)
                    return 2
                try:
                    audio_tmp = download_audio(args.url, tmpdir, cookies_browser)
                    audio_kept = audio_tmp.with_name(f"audio{audio_tmp.suffix}")
                    audio_tmp.rename(audio_kept)
                    audio_bytes = audio_kept.read_bytes()
                    audio_suffix = audio_kept.suffix
                except Exception as e:
                    print(f"Error downloading audio: {e}", file=sys.stderr)
                    return 1
            elif not args.frames:
                return 2
        else:
            body = parse_vtt(vtt)
            cues = parse_vtt_cues(vtt)
            source, text_lang = "subtitles", chosen_lang

    title = info.get("title", "Unknown Title")
    channel = info.get("uploader", "Unknown")
    video_id = info.get("id", "unknown")
    duration = info.get("duration_string", info.get("duration", "n/a"))
    webpage_url = info.get("webpage_url", args.url)

    header = (
        f"# {title}\n"
        f"Channel : {channel}\n"
        f"Duration: {duration}\n"
        f"URL     : {webpage_url}\n"
        f"{'-' * 60}\n\n"
    )
    transcript_text = header + (body or "") + "\n"

    # Organize: <root>/<channel>/<title>_<videoid>/
    root = Path(args.root).expanduser()
    folder_name = f"{slugify(title)}_{video_id}"
    out_dir = root / slugify(channel) / folder_name
    out_dir.mkdir(parents=True, exist_ok=True)

    transcript_path = out_dir / "transcript.txt"
    meta_path = out_dir / "metadata.json"

    if body is not None:
        transcript_path.write_text(transcript_text, encoding="utf-8")
    metadata = {
        "id": video_id,
        "title": title,
        "channel": channel,
        "duration": duration,
        "url": webpage_url,
        "upload_date": info.get("upload_date"),
        "view_count": info.get("view_count"),
        "language": info.get("language") or text_lang or chosen_lang,
        "subtitle_language": text_lang if body is not None else None,
        "transcript_source": source,
    }
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    written = [meta_path]
    if video_kept is not None:
        video_path = out_dir / f"video{video_kept.suffix}"
        shutil.move(str(video_kept), video_path)
        shutil.rmtree(video_kept.parent, ignore_errors=True)
        written.append(video_path)
    if audio_bytes is not None:
        # Audio track for the caller's own speech-to-text (--audio-out)
        audio_path = out_dir / f"audio{audio_suffix}"
        audio_path.write_bytes(audio_bytes)
        written.append(audio_path)
    if cues:
        # Timed lines without frames, so callers can timestamp quotes
        cues_path = out_dir / "cues.json"
        cues_path.write_text(
            json.dumps([[round(t, 2), text] for t, text in cues], ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        written.append(cues_path)
    if body is not None:
        written.insert(0, transcript_path)

    if args.frames:
        print("Downloading video for frame analysis...", file=sys.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                video = download_video(args.url, Path(tmp), cookies_browser)
                written += visual.analyze_video(
                    video,
                    out_dir,
                    interval=args.frame_interval,
                    n_colors=args.colors,
                    title=title,
                    url=webpage_url,
                    cues=cues,
                )
            except Exception as e:
                print(f"Error during frame analysis: {e}", file=sys.stderr)
                return 1
    elif cues:
        # Frames from an earlier --frames run: refresh the storyboard text in place
        storyboard = visual.rebuild_storyboard(
            out_dir, interval=args.frame_interval, title=title, url=webpage_url, cues=cues
        )
        if storyboard:
            written.append(storyboard)

    print(f"Saved to: {out_dir}", file=sys.stderr)
    for path in written:
        print(f"  - {path.name}", file=sys.stderr)

    if args.json:
        result = {
            "dir": str(out_dir),
            "files": {p.name: str(p) for p in written},
            "has_transcript": body is not None,
            "audio": next((str(p) for p in written if p.name.startswith("audio.")), None),
            "video": next((str(p) for p in written if p.name.startswith("video.")), None),
            "metadata": metadata,
        }
        sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    elif args.stdout and body is not None:
        sys.stdout.write(transcript_text)

    return 0


if __name__ == "__main__":
    sys.exit(main())
