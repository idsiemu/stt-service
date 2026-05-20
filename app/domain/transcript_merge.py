from __future__ import annotations

from app.domain.models import TranscriptSegment


def merge_segments(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Sort by absolute start_sec. Stable for chunk_index then start_sec."""
    return sorted(segments, key=lambda s: (s.start_sec, s.chunk_index))


def group_by_speaker(segments: list[TranscriptSegment]) -> list[dict]:
    """Group consecutive segments by speaker for human-readable output."""
    out: list[dict] = []
    current: dict | None = None
    for seg in merge_segments(segments):
        if current is None or current["speaker"] != seg.speaker:
            if current is not None:
                out.append(current)
            current = {
                "speaker": seg.speaker,
                "start_sec": seg.start_sec,
                "end_sec": seg.end_sec,
                "text": seg.text,
            }
        else:
            current["end_sec"] = seg.end_sec
            current["text"] += " " + seg.text
    if current is not None:
        out.append(current)
    return out


def to_markdown(segments: list[TranscriptSegment], recording_id: str) -> str:
    groups = group_by_speaker(segments)
    lines = [f"# Recording {recording_id}", ""]
    for g in groups:
        ts = _fmt_hms(g["start_sec"])
        speaker = g["speaker"] or "unknown"
        lines.append(f"**[{ts}] {speaker}**")
        lines.append(f"> {g['text']}")
        lines.append("")
    return "\n".join(lines)


def to_text(segments: list[TranscriptSegment]) -> str:
    groups = group_by_speaker(segments)
    lines = []
    for g in groups:
        ts = _fmt_hms(g["start_sec"])
        speaker = g["speaker"] or "unknown"
        lines.append(f"[{ts}] {speaker}: {g['text']}")
    return "\n".join(lines)


def _fmt_hms(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"
