"""Finalize-time diarization: concat chunk wavs, run pyannote, reconcile segments."""

from __future__ import annotations

import logging
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import psutil
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.diarization.pyannote_full import DiarizationTurn, FinalizeDiarizer
from app.settings import get_settings
from app.storage.orm import Chunk, Segment

log = logging.getLogger(__name__)

MIN_AVAILABLE_GB_FOR_PYANNOTE = 3.0


def has_memory_for_pyannote() -> bool:
    free_gb = psutil.virtual_memory().available / (1024**3)
    return free_gb >= MIN_AVAILABLE_GB_FOR_PYANNOTE


def concat_chunk_wavs(session: Session, recording_id: str, out_path: Path) -> Path | None:
    """Concatenate all wav files for a recording in chunk_index order, stripping overlaps.

    Strategy: for each chunk N>=1, we trim the first `overlap_sec` seconds because the
    canonical segments for that window live in chunk N (per our overlap dedup policy)
    and chunk N-1's wav still has those samples — so dropping the head of chunk N's wav
    avoids double-counting.
    """
    chunks = session.scalars(
        select(Chunk)
        .where(Chunk.recording_id == recording_id, Chunk.wav_path.isnot(None))
        .order_by(Chunk.chunk_index)
    ).all()
    if not chunks:
        return None

    # Build ffmpeg concat list. For chunk N>=1, trim its leading overlap_sec.
    parts: list[Path] = []
    tmpdir = Path(tempfile.mkdtemp(prefix="finalize-"))
    try:
        for i, c in enumerate(chunks):
            wav = Path(c.wav_path)
            if not wav.exists():
                log.warning("missing wav for chunk %s of %s", c.chunk_index, recording_id)
                continue
            if i == 0 or c.overlap_sec <= 0:
                parts.append(wav)
            else:
                trimmed = tmpdir / f"trim-{c.chunk_index:06d}.wav"
                _trim_head(wav, trimmed, c.overlap_sec)
                parts.append(trimmed)

        if not parts:
            return None

        concat_list = tmpdir / "concat.txt"
        concat_list.write_text("\n".join(f"file '{p}'" for p in parts))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-f", "concat",
                "-safe", "0",
                "-i", str(concat_list),
                "-c", "copy",
                str(out_path),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        return out_path
    finally:
        # Leave tmpdir for now; OS will clean /tmp eventually. Could explicitly rmtree.
        pass


def _trim_head(src: Path, dst: Path, head_sec: float) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-ss", f"{head_sec:.3f}",
            "-i", str(src),
            "-c", "copy",
            str(dst),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )


def reconcile_speakers(
    session: Session,
    *,
    recording_id: str,
    turns: list[DiarizationTurn],
) -> dict[str, str]:
    """Map pyannote labels → existing speaker_ids by maximum time-overlap voting.

    Returns the mapping {pyannote_label: registry_speaker_id} actually applied.
    Segments whose pyannote turn maps to a registry speaker get re-labeled.
    """
    segments = session.scalars(
        select(Segment).where(Segment.recording_id == recording_id).order_by(Segment.start_sec)
    ).all()
    if not segments or not turns:
        return {}

    # For each pyannote label, count weighted votes per existing registry speaker_id
    votes: dict[str, Counter[str]] = defaultdict(Counter)
    for turn in turns:
        for seg in segments:
            ov = _overlap(turn.start_sec, turn.end_sec, seg.start_sec, seg.end_sec)
            if ov <= 0:
                continue
            existing = seg.speaker or "uncertain"
            votes[turn.speaker_id][existing] += ov

    mapping: dict[str, str] = {}
    used_targets: set[str] = set()
    # Greedy: assign each pyannote label to its top-voted registry speaker that
    # isn't already taken (so two pyannote labels don't collapse to one).
    for plabel, counter in sorted(
        votes.items(), key=lambda kv: -sum(kv[1].values())
    ):
        for candidate, _weight in counter.most_common():
            if candidate == "uncertain" or candidate is None:
                continue
            if candidate in used_targets:
                continue
            mapping[plabel] = candidate
            used_targets.add(candidate)
            break
        else:
            # No unused registry speaker matched → keep pyannote label as final id
            mapping[plabel] = f"spk_{recording_id}_pya_{plabel}"

    # Apply: for each segment, find the pyannote turn with max overlap and use its mapping.
    for seg in segments:
        best_label: str | None = None
        best_ov = 0.0
        for turn in turns:
            ov = _overlap(turn.start_sec, turn.end_sec, seg.start_sec, seg.end_sec)
            if ov > best_ov:
                best_ov = ov
                best_label = turn.speaker_id
        if best_label is not None and best_label in mapping:
            seg.speaker = mapping[best_label]
    session.flush()
    return mapping


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def run_finalize_diarization(
    session: Session,
    *,
    recording_id: str,
    diarizer: FinalizeDiarizer,
) -> tuple[bool, dict[str, str], str | None]:
    """Returns (success, label_mapping, skip_reason)."""
    if not has_memory_for_pyannote():
        return False, {}, "insufficient memory (<3GB)"

    data_dir = get_settings().data_dir
    concat_path = data_dir / "recordings" / recording_id / "concat.wav"
    out = concat_chunk_wavs(session, recording_id, concat_path)
    if out is None:
        return False, {}, "no chunks to concatenate"

    turns = diarizer.diarize_concat(out)
    if not turns:
        return False, {}, "pyannote returned no turns"

    mapping = reconcile_speakers(session, recording_id=recording_id, turns=turns)
    return True, mapping, None
