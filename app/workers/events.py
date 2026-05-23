from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.storage.db import session_scope
from app.storage.orm import Event

# How often the SSE subscriber polls the DB for new events from other processes.
# Lower = lower latency, higher = lower DB load. 0.5s gives near-realtime feel.
DB_POLL_INTERVAL_SEC = 0.5
HEARTBEAT_INTERVAL_SEC = 15.0


@dataclass(frozen=True)
class PublishedEvent:
    id: int
    recording_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime

    def to_sse(self) -> bytes:
        data = json.dumps(self.payload, default=_json_default, ensure_ascii=False)
        lines = [
            f"id: {self.id}",
            f"event: {self.event_type}",
            f"data: {data}",
            "",
            "",
        ]
        return ("\n".join(lines)).encode("utf-8")


def _json_default(obj: Any) -> str:
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"unserializable: {type(obj)}")


class EventBus:
    """Hybrid pub/sub:

    - Publishers (worker) write to the `events` table AND best-effort broadcast to
      in-process queues. This way same-process subscribers get sub-ms latency.
    - Subscribers (SSE) tail the `events` table by polling for `id > last_seen` so
      they receive events from any process. The in-process queue still serves as
      an optional low-latency hint.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[PublishedEvent]]] = defaultdict(set)
        self._lock = asyncio.Lock()

    def publish_sync(
        self, recording_id: str, event_type: str, payload: dict[str, Any], *, user_id: str | None = None
    ) -> PublishedEvent:
        with session_scope() as session:
            row = Event(
                user_id=user_id,
                recording_id=recording_id,
                event_type=event_type,
                payload=payload,
            )
            session.add(row)
            session.flush()
            event = PublishedEvent(
                id=row.id,
                recording_id=recording_id,
                event_type=event_type,
                payload=payload,
                created_at=row.created_at or datetime.now(UTC),
            )
        self._broadcast(event)
        return event

    def _broadcast(self, event: PublishedEvent) -> None:
        queues = list(self._subscribers.get(event.recording_id, ()))
        for q in queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(
        self,
        recording_id: str,
        *,
        last_event_id: int | None = None,
    ) -> AsyncIterator[PublishedEvent]:
        """DB-tailing async iterator. Yields events created by any process.

        Returns events with id > last_event_id in monotonically increasing order.
        Emits a `heartbeat` event every HEARTBEAT_INTERVAL_SEC seconds of silence.
        """
        queue: asyncio.Queue[PublishedEvent] = asyncio.Queue(maxsize=1000)
        async with self._lock:
            self._subscribers[recording_id].add(queue)

        cursor = last_event_id if last_event_id is not None else _current_max_event_id(recording_id) - 1
        if cursor < -1:
            cursor = -1
        last_emit = asyncio.get_event_loop().time()

        try:
            # Replay any missed events the caller asked for
            if last_event_id is not None:
                for ev in _fetch_after(recording_id, last_event_id):
                    yield ev
                    cursor = max(cursor, ev.id)
                    last_emit = asyncio.get_event_loop().time()

            while True:
                # 1) drain in-memory hints
                drained = False
                while True:
                    try:
                        ev = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    if ev.id > cursor:
                        yield ev
                        cursor = ev.id
                        last_emit = asyncio.get_event_loop().time()
                        drained = True

                # 2) DB tail (catches events from other processes)
                rows = _fetch_after(recording_id, cursor)
                for ev in rows:
                    yield ev
                    cursor = ev.id
                    last_emit = asyncio.get_event_loop().time()
                    drained = True

                # 3) heartbeat if idle
                now = asyncio.get_event_loop().time()
                if not drained and (now - last_emit) >= HEARTBEAT_INTERVAL_SEC:
                    yield PublishedEvent(
                        id=cursor,
                        recording_id=recording_id,
                        event_type="heartbeat",
                        payload={"ts": datetime.now(UTC).isoformat()},
                        created_at=datetime.now(UTC),
                    )
                    last_emit = now

                await asyncio.sleep(DB_POLL_INTERVAL_SEC)
        finally:
            async with self._lock:
                self._subscribers[recording_id].discard(queue)


def _fetch_after(recording_id: str, after_id: int) -> list[PublishedEvent]:
    with session_scope() as session:
        rows = session.scalars(
            select(Event)
            .where(Event.recording_id == recording_id, Event.id > after_id)
            .order_by(Event.id)
            .limit(200)
        ).all()
        return [
            PublishedEvent(
                id=r.id,
                recording_id=r.recording_id,
                event_type=r.event_type,
                payload=r.payload,
                created_at=r.created_at,
            )
            for r in rows
        ]


def _current_max_event_id(recording_id: str) -> int:
    with session_scope() as session:
        from sqlalchemy import func

        max_id = session.scalar(
            select(func.max(Event.id)).where(Event.recording_id == recording_id)
        )
        return int(max_id) if max_id is not None else 0


_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def reset_event_bus() -> None:
    global _bus
    _bus = None
