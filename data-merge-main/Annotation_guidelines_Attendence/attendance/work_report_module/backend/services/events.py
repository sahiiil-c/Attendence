"""Change notification for real-time updates (Server-Sent Events).

Every write bumps a sequence number stored in the database (``wr_meta``).  Streams wake instantly for
changes made in this process (threading.Condition) and also notice changes made by another worker
process within a couple of seconds by re-reading the counter - so updates are genuinely pushed, never
simulated by the browser.
"""
import threading

_cv = threading.Condition()
_local = 0


def _bump(conn, key):
    conn.execute("UPDATE wr_meta SET value=CAST(value AS INTEGER)+1 WHERE key=?", (key,))


def bump_change(conn):
    _bump(conn, "change_seq")


def bump_config(conn):
    _bump(conn, "config_seq")
    _bump(conn, "change_seq")


def read_seqs(conn):
    r = {k: int(v) for k, v in conn.execute("SELECT key,value FROM wr_meta WHERE key IN ('change_seq','config_seq')")}
    return r.get("change_seq", 0), r.get("config_seq", 0)


def notify():
    """Call AFTER the transaction has been committed."""
    global _local
    with _cv:
        _local += 1
        _cv.notify_all()


def local_seq():
    with _cv:
        return _local


def wait(last_local, timeout):
    with _cv:
        if _local == last_local:
            _cv.wait(timeout)
        return _local
