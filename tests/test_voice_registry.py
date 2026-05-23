
from app.diarization.mock import fixed_embedding
from app.diarization.registry import match_or_register
from app.storage.db import session_scope
from app.storage.orm import Recording, UserAccount, VoiceProfile


def _seed_recording(rec_id: str) -> None:
    with session_scope() as session:
        session.add(Recording(recording_id=rec_id, status="receiving"))


def _seed_user_recording(user_id: str, rec_id: str) -> None:
    with session_scope() as session:
        session.add(
            UserAccount(
                id=user_id,
                email=f"{user_id}@example.com",
                password_hash="test-hash",
            )
        )
        session.add(Recording(recording_id=rec_id, user_id=user_id, status="receiving"))


def test_first_embedding_creates_new_speaker():
    _seed_recording("rec-A")
    emb = fixed_embedding("alice", dim=16)
    with session_scope() as session:
        result = match_or_register(session, recording_id="rec-A", embedding=emb)
    assert result.is_new
    assert result.speaker_id == "spk_rec-A_01"


def test_same_voice_matches_existing_speaker():
    _seed_recording("rec-B")
    alice = fixed_embedding("alice")
    with session_scope() as session:
        first = match_or_register(session, recording_id="rec-B", embedding=alice)
    with session_scope() as session:
        second = match_or_register(session, recording_id="rec-B", embedding=alice)
    assert not second.is_new
    assert first.speaker_id == second.speaker_id == "spk_rec-B_01"


def test_different_voice_creates_second_speaker():
    _seed_recording("rec-C")
    alice = fixed_embedding("alice")
    bob = fixed_embedding("bob")
    with session_scope() as session:
        a = match_or_register(session, recording_id="rec-C", embedding=alice)
    with session_scope() as session:
        b = match_or_register(session, recording_id="rec-C", embedding=bob)
    assert a.speaker_id != b.speaker_id
    assert b.speaker_id == "spk_rec-C_02"


def test_registry_isolated_by_recording_id():
    _seed_recording("rec-D")
    _seed_recording("rec-E")
    alice = fixed_embedding("alice")
    with session_scope() as session:
        d = match_or_register(session, recording_id="rec-D", embedding=alice)
    with session_scope() as session:
        e = match_or_register(session, recording_id="rec-E", embedding=alice)
    # Same voice but different recording → different speaker_id namespaces
    assert d.speaker_id == "spk_rec-D_01"
    assert e.speaker_id == "spk_rec-E_01"
    assert d.speaker_id != e.speaker_id


def test_new_voice_profile_records_user_id():
    _seed_user_recording("usr_voice", "rec-user-voice")
    emb = fixed_embedding("alice", dim=16)
    with session_scope() as session:
        match_or_register(
            session,
            recording_id="rec-user-voice",
            user_id="usr_voice",
            embedding=emb,
        )

    with session_scope() as session:
        profile = session.query(VoiceProfile).filter_by(recording_id="rec-user-voice").one()
        assert profile.user_id == "usr_voice"
