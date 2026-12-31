"""Task 12C - edge alert filtering, bitmap grouping and durable spool."""
import sqlite3
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

RECORD_BYTES = 64
THRESHOLD = 70
GATEWAYS = 10
FORMAT = ">IIH13s41x"  # gateway, block sequence, alert count, bitmap

def readings(n, hot_pct):
    assert n % GATEWAYS == 0 and 0 <= hot_pct <= 100
    return [80 if i % 100 < hot_pct else 40 for i in range(n)]

def encode_group(gateway, sequence, block):
    assert 0 < len(block) <= 100
    mask = sum(1 << i for i, v in enumerate(block)
               if v >= THRESHOLD)
    if mask == 0:
        return None
    return struct.pack(FORMAT, gateway, sequence,
                       mask.bit_count(), mask.to_bytes(13, "big"))

def decode_group(packet):
    gid, seq, count, raw = struct.unpack(FORMAT, packet)
    mask = int.from_bytes(raw, "big")
    assert mask < (1 << 100) and count == mask.bit_count()
    return gid, seq, tuple(i for i in range(100) if mask & (1 << i))

def evaluate(values):
    """A/B/B+ payload for one second; local alerts are identical."""
    n = len(values)
    assert n > 0 and n % GATEWAYS == 0
    per = n // GATEWAYS
    alerts = sum(v >= THRESHOLD for v in values)
    grouped_alerts = groups = 0
    for gid in range(GATEWAYS):
        start = gid * per
        for off in range(0, per, 100):
            block = values[start + off:start + min(off + 100, per)]
            packet = encode_group(gid, off // 100, block)
            if packet is None:
                continue
            g, s, hits = decode_group(packet)
            assert (g, s) == (gid, off // 100)
            expected = tuple(i for i, v in enumerate(block)
                             if v >= THRESHOLD)
            assert hits == expected and len(packet) == RECORD_BYTES
            grouped_alerts += len(hits)
            groups += 1
    assert grouped_alerts == alerts
    return (alerts, n * 64, (alerts + GATEWAYS) * 64,
            (groups + GATEWAYS) * 64)

class Spool:
    """SQLite-backed FIFO within priority; payloads are 64 bytes."""
    def __init__(self, path, capacity=100):
        self.db = sqlite3.connect(path)
        self.capacity = capacity
        self.db.execute("CREATE TABLE IF NOT EXISTS pending("
                        "ord INTEGER PRIMARY KEY, id TEXT UNIQUE,"
                        "urgent INTEGER, data BLOB)")
        self.db.commit()

    def enqueue(self, message_id, urgent, data):
        assert len(data) == 64
        with self.db:
            if self.db.execute("SELECT 1 FROM pending WHERE id=?",
                               (message_id,)).fetchone():
                return "duplicate"
            if self.count() >= self.capacity:
                return "overflow"  # explicit alarm; raw archive retained
            self.db.execute("INSERT INTO pending(id,urgent,data)"
                            " VALUES(?,?,?)", (message_id, urgent, data))
        return "queued"

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]

    def replay(self, budget_bytes, receiver):
        # receiver returns True only after accepted/deduplicated.
        rows = self.db.execute("SELECT id,data FROM pending "
                               "ORDER BY urgent DESC,ord "
                               "LIMIT ?", (budget_bytes // 64,)).fetchall()
        sent = []
        for mid, data in rows:
            if receiver(mid, data):
                with self.db:
                    self.db.execute("DELETE FROM pending WHERE id=?", (mid,))
                sent.append(mid)
            else:
                break  # retain unacknowledged work
        return sent

    def close(self):
        self.db.close()

def self_test():
    p = encode_group(3, 7, [69, 70, 99])
    assert decode_group(p) == (3, 7, (1, 2))
    assert encode_group(0, 0, [0, 69]) is None
    assert evaluate(readings(1000, 5))[0] == 50
    assert evaluate(readings(20000, 50))[0] == 10000
    assert evaluate(readings(20000, 100))[0] == 20000
    print("PASS: threshold, bitmap, 5/50/100% workloads")
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "spool.db"
        q = Spool(db, capacity=3)
        msg = bytes(64)
        assert q.enqueue("summary", 0, msg) == "queued"
        assert q.enqueue("alert-1", 1, msg) == "queued"
        assert q.enqueue("alert-1", 1, msg) == "duplicate"
        assert q.enqueue("alert-2", 1, msg) == "queued"
        assert q.enqueue("alert-3", 1, msg) == "overflow"
        print("PASS: deduplication, explicit overflow; pending =", q.count())
        q.close()  # simulate restart during WAN outage
        q = Spool(db, capacity=3)
        assert q.count() == 3
        assert q.replay(64, lambda mid, data: False) == []
        assert q.count() == 3
        print("PASS: restart persistence and failed ACK retention")
        cloud_ids = set()
        def receiver(mid, data):
            cloud_ids.add(mid)  # idempotent receiver model
            return True
        first = q.replay(128, receiver)
        assert first == ["alert-1", "alert-2"] and q.count() == 1
        print("PASS: 128-byte replay, urgent first:", ", ".join(first))
        second = q.replay(64, receiver)
        assert second == ["summary"] and q.count() == 0
        assert len(cloud_ids) == 3
        print("PASS: remaining summary sent; pending =", q.count())
        q.close()

if __name__ == "__main__":
    self_test()
    for n, pct in [(1000, 5), (20000, 50), (20000, 100)]:
        a, central, hybrid, grouped = evaluate(readings(n, pct))
        print(f"{n:5} / {pct:3}%: alerts={a:5}, "
              f"A={central:,} B={hybrid:,} B+={grouped:,} bytes/s")
