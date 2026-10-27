#!/usr/bin/env python3
"""Merge every transcript of one channel folder into a single corpus.md, oldest first."""

import argparse
import json
import sys
from pathlib import Path

from extract import DEFAULT_ROOT


def load_entries(channel_dir: Path) -> list[dict]:
    entries = []
    for meta_path in sorted(channel_dir.glob("*/metadata.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        transcript = meta_path.parent / "transcript.txt"
        if not transcript.exists():
            continue
        # Drop the header block written by extract.py (everything up to the dashed rule)
        body = transcript.read_text(encoding="utf-8").split("-" * 60, 1)[-1].strip()
        entries.append({**meta, "body": body, "folder": meta_path.parent.name})
    entries.sort(key=lambda e: (e.get("upload_date") or "", e["id"]))
    return entries


def fmt_date(d: str | None) -> str:
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if d and len(d) == 8 else "n/a"


def first_sentence(text: str, max_len: int = 140) -> str:
    s = text.replace("\n", " ").split(". ")[0].strip()
    return s if len(s) <= max_len else s[: max_len - 3].rstrip() + "..."


def render(channel: str, entries: list[dict], total: int) -> str:
    lines = [
        f"# Corpus : {channel}",
        "",
        f"{len(entries)} transcripts sur {total} vidéos du dossier, du plus ancien au plus récent.",
        "Sources : sous-titres quand ils existent, sinon transcription locale faster-whisper (voir colonne Source).",
        "",
        "| # | Date | Début du transcript | Source | Lien |",
        "|---|---|---|---|---|",
    ]
    for i, e in enumerate(entries, 1):
        teaser = first_sentence(e["body"]).replace("|", "/")
        lines.append(
            f"| {i} | {fmt_date(e.get('upload_date'))} | {teaser} | {e.get('transcript_source') or 'n/a'} | [{e['id']}]({e['url']}) |"
        )
    lines.append("")
    for i, e in enumerate(entries, 1):
        lines += [
            f"## {i}. {fmt_date(e.get('upload_date'))} · {e['id']}",
            "",
            f"Lien : {e['url']} · Dossier : `{e['folder']}/`",
            "",
            e["body"],
            "",
        ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Merge a channel's transcripts into one corpus.md.")
    ap.add_argument("channel", help="Channel folder name under the transcripts root (e.g. Osh_Khare)")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help=f"Transcripts root (default: {DEFAULT_ROOT})")
    args = ap.parse_args()

    channel_dir = Path(args.root).expanduser() / args.channel
    if not channel_dir.is_dir():
        print(f"Error: {channel_dir} not found", file=sys.stderr)
        return 1

    entries = load_entries(channel_dir)
    total = sum(1 for p in channel_dir.iterdir() if (p / "metadata.json").exists())
    out = channel_dir / "corpus.md"
    out.write_text(render(args.channel, entries, total), encoding="utf-8")
    print(f"{out} ({len(entries)}/{total} transcripts)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
