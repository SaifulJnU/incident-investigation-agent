import incident_investigation_agent.services.queue_wake as queue_wake
from incident_investigation_agent.services.queue_wake import QueueWake


def test_a_database_without_notify_waits_by_sleeping(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(queue_wake.time, "sleep", lambda seconds: slept.append(seconds))
    QueueWake("sqlite+pysqlite://").wait(1)
    assert slept == [1]
