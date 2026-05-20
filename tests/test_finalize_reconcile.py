
from sqlalchemy import select

from app.diarization.finalize import reconcile_speakers
from app.diarization.pyannote_full import DiarizationTurn
from app.storage.db import session_scope
from app.storage.orm import Recording, Segment


def _seed(rec: str, segs: list[tuple[float, float, str, str | None]]) -> None:
    with session_scope() as session:
        session.add(Recording(recording_id=rec, status="receiving"))
        for chunk_index, (start, end, text, speaker) in enumerate(segs):
            session.add(Segment(
                recording_id=rec,
                chunk_index=chunk_index,
                start_sec=start,
                end_sec=end,
                text=text,
                speaker=speaker,
            ))


def test_reconcile_maps_pyannote_labels_to_existing_speakers():
    """pyannote SPEAKER_00 covers segments labeled spk_X_01 → mapping SPEAKER_00 -> spk_X_01."""
    _seed("recA", [
        (0.0, 2.0, "hello", "spk_recA_01"),
        (3.0, 5.0, "yes", "spk_recA_02"),
        (6.0, 8.0, "thanks", "spk_recA_01"),
    ])
    turns = [
        DiarizationTurn(0.0, 2.5, "SPEAKER_00"),
        DiarizationTurn(2.5, 5.5, "SPEAKER_01"),
        DiarizationTurn(5.5, 8.5, "SPEAKER_00"),
    ]
    with session_scope() as session:
        mapping = reconcile_speakers(session, recording_id="recA", turns=turns)
    assert mapping["SPEAKER_00"] == "spk_recA_01"
    assert mapping["SPEAKER_01"] == "spk_recA_02"

    with session_scope() as session:
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "recA").order_by(Segment.start_sec)
        ).all()
        # All three segments still have their original (correct) speaker_ids after reconciliation
        assert [s.speaker for s in segs] == ["spk_recA_01", "spk_recA_02", "spk_recA_01"]


def test_reconcile_repairs_mislabeled_segments():
    """Registry mislabeled a segment as spk_02 but pyannote sees it as the same speaker as spk_01."""
    _seed("recB", [
        (0.0, 2.0, "first", "spk_recB_01"),
        (2.5, 4.5, "WRONG", "spk_recB_02"),   # Should actually be spk_recB_01 per pyannote
        (5.0, 7.0, "third", "spk_recB_01"),
    ])
    # pyannote says the middle segment belongs to the same speaker as the others
    turns = [
        DiarizationTurn(0.0, 7.0, "SPEAKER_00"),
    ]
    with session_scope() as session:
        reconcile_speakers(session, recording_id="recB", turns=turns)
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "recB").order_by(Segment.start_sec)
        ).all()
        # All segments now share the dominant registry speaker
        speakers = {s.speaker for s in segs}
        assert speakers == {"spk_recB_01"}


def test_reconcile_handles_uncertain_segments():
    """Segments with speaker='uncertain' should get a real label after reconciliation."""
    _seed("recC", [
        (0.0, 2.0, "first", "spk_recC_01"),
        (2.5, 4.5, "huh", "uncertain"),
        (5.0, 7.0, "third", "spk_recC_01"),
    ])
    turns = [DiarizationTurn(0.0, 7.0, "SPEAKER_00")]
    with session_scope() as session:
        reconcile_speakers(session, recording_id="recC", turns=turns)
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "recC").order_by(Segment.start_sec)
        ).all()
        assert segs[1].speaker == "spk_recC_01"


def test_two_pyannote_labels_do_not_collapse_to_one_registry_speaker():
    """Each pyannote label maps to a *distinct* registry speaker (greedy)."""
    _seed("recD", [
        (0.0, 5.0, "A talks", "spk_recD_01"),
        (5.0, 10.0, "B talks", "spk_recD_02"),
    ])
    turns = [
        DiarizationTurn(0.0, 5.0, "SPEAKER_00"),
        DiarizationTurn(5.0, 10.0, "SPEAKER_01"),
    ]
    with session_scope() as session:
        mapping = reconcile_speakers(session, recording_id="recD", turns=turns)
    assert mapping["SPEAKER_00"] != mapping["SPEAKER_01"]
    assert {mapping["SPEAKER_00"], mapping["SPEAKER_01"]} == {"spk_recD_01", "spk_recD_02"}
