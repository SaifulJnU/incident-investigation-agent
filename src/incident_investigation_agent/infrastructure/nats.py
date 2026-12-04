"""JetStream handoff. The stream keeps a run until the worker acknowledges it."""

from __future__ import annotations

import asyncio
import logging
import threading

log = logging.getLogger("incident_investigation_agent.worker")

STREAM = "INVESTIGATIONS"
SUBJECT_PREFIX = "investigations.run."
CONSUMER = "workers"
# A repeated publish of the same run stays one message for this long.
DUPLICATE_WINDOW_SECONDS = 60 * 60 * 24
ACK_WAIT_SECONDS = 30


def subject_for(run_id: str) -> str:
    return f"{SUBJECT_PREFIX}{run_id}"


class NatsHandoff:
    """One connection for publishing and pulling. Callers stay synchronous."""

    def __init__(self, url: str, max_in_flight: int) -> None:
        self.url = url
        self.max_in_flight = max(1, max_in_flight)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._nc = None
        self._js = None
        self._sub = None
        self._guard = threading.Lock()

    def publish(self, run_id: str) -> None:
        self._call(self._publish(str(run_id)))

    def pull(self, batch: int, timeout: float) -> list["HeldMessage"]:
        if batch < 1:
            return []
        return self._call(self._pull(batch, timeout))

    def _call(self, coro):
        self._ensure()
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=15)

    def _ensure(self) -> None:
        with self._guard:
            if self._thread is not None and self._thread.is_alive() and self._loop is not None:
                return
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, name="nats-handoff", daemon=True)
            thread.start()
            self._loop = loop
            self._thread = thread

    async def _connect(self):
        if self._js is not None:
            return
        import nats
        from nats.js.api import AckPolicy, ConsumerConfig, RetentionPolicy, StreamConfig

        self._nc = await nats.connect(self.url)
        self._js = self._nc.jetstream()
        await self._js.add_stream(
            StreamConfig(
                name=STREAM,
                subjects=[f"{SUBJECT_PREFIX}*"],
                retention=RetentionPolicy.WORK_QUEUE,
                duplicate_window=DUPLICATE_WINDOW_SECONDS,
            )
        )
        self._sub = await self._js.pull_subscribe(
            f"{SUBJECT_PREFIX}*",
            durable=CONSUMER,
            stream=STREAM,
            config=ConsumerConfig(
                durable_name=CONSUMER,
                ack_policy=AckPolicy.EXPLICIT,
                ack_wait=ACK_WAIT_SECONDS,
                max_ack_pending=self.max_in_flight,
                filter_subject=f"{SUBJECT_PREFIX}*",
            ),
        )

    async def _publish(self, run_id: str) -> None:
        await self._connect()
        assert self._js is not None
        await self._js.publish(
            subject_for(run_id),
            run_id.encode(),
            headers={"Nats-Msg-Id": run_id},
        )

    async def _pull(self, batch: int, timeout: float) -> list["HeldMessage"]:
        await self._connect()
        assert self._sub is not None and self._loop is not None
        try:
            messages = await self._sub.fetch(batch=batch, timeout=timeout)
        except asyncio.TimeoutError:
            return []
        except Exception as exc:
            name = exc.__class__.__name__
            if name in {"TimeoutError", "FetchTimeoutError"}:
                return []
            raise
        held: list[HeldMessage] = []
        for message in messages:
            payload = message.data.decode() if message.data else ""
            run_id = payload or message.subject.removeprefix(SUBJECT_PREFIX)
            held.append(HeldMessage(run_id, message, self._loop))
        return held


class HeldMessage:
    """One delivery. Ack, nak, and working run on the handoff loop."""

    def __init__(self, run_id: str, message, loop: asyncio.AbstractEventLoop) -> None:
        self.run_id = run_id
        self._message = message
        self._loop = loop

    def ack(self) -> None:
        self._run(self._message.ack())

    def nak(self, delay: float = 0) -> None:
        self._run(self._message.nak(delay=delay))

    def working(self) -> None:
        self._run(self._message.in_progress())

    def _run(self, coro) -> None:
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.result(timeout=10)
