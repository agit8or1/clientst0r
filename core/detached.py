"""Detached child processes that outlive the request that started them
(roadmap 117.130).

A Popen object dropped while its child still runs makes CPython emit
"ResourceWarning: subprocess N is still running" and leaves the reaping to
the next Popen anywhere in the process. `spawn` keeps the object instead
and reaps finished children on every later call, so a long-lived web worker
collects its zombies and nothing warns. Behaviour of the child is unchanged:
callers pass the same arguments they gave subprocess.Popen.
"""
import subprocess
import threading

_lock = threading.Lock()
_children = []


def reap():
    """Forget the children that have exited (poll() reaps them). Returns the
    number still running."""
    with _lock:
        _children[:] = [p for p in _children if _running(p)]
        return len(_children)


def _running(proc):
    poll = getattr(proc, 'poll', None)
    return poll is not None and poll() is None


def spawn(*args, **kwargs):
    """subprocess.Popen(*args, **kwargs), kept until the child exits."""
    reap()
    proc = subprocess.Popen(*args, **kwargs)
    with _lock:
        _children.append(proc)
    return proc
