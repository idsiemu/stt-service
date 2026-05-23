from app.storage.db import session_scope
from app.storage.orm import Event, UserAccount
from app.workers.events import get_event_bus


def test_published_event_records_user_id():
    with session_scope() as session:
        session.add(
            UserAccount(
                id="usr_event",
                email="event@example.com",
                password_hash="test-hash",
            )
        )

    get_event_bus().publish_sync(
        "rec-event",
        "chunk_completed",
        {"recording_id": "rec-event"},
        user_id="usr_event",
    )

    with session_scope() as session:
        event = session.query(Event).filter_by(recording_id="rec-event").one()
        assert event.user_id == "usr_event"
