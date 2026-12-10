"""One background job at a time, polled by the UI."""
import threading
import time
import traceback
import uuid

from .common import Cancelled

_JOBS = {}
_LOCK = threading.Lock()


class Job:
    def __init__(self, kind):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.state = "running"      # running | done | error | cancelled
        self.stage = ""
        self.pct = 0.0
        self.result = None
        self.error = None
        self.t0 = time.time()
        self._cancel = threading.Event()

    def update(self, stage, pct=None):
        self.stage = stage
        if pct is not None:
            self.pct = max(0.0, min(1.0, float(pct)))

    def cancelled(self):
        return self._cancel.is_set()

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "state": self.state, "stage": self.stage,
                "pct": round(self.pct, 4), "result": self.result, "error": self.error,
                "elapsed": round(time.time() - self.t0, 1)}


def running():
    with _LOCK:
        return next((j for j in _JOBS.values() if j.state == "running"), None)


def get(job_id):
    return _JOBS.get(job_id)


def start(kind, fn):
    """fn(job) runs in a thread. Raises RuntimeError if another job is running."""
    with _LOCK:
        if any(j.state == "running" for j in _JOBS.values()):
            raise RuntimeError("Başka bir işlem sürüyor. Bitmesini bekleyin ya da iptal edin.")
        job = Job(kind)
        _JOBS[job.id] = job
        if len(_JOBS) > 30:
            for k in list(_JOBS)[:10]:
                if _JOBS[k].state != "running":
                    _JOBS.pop(k, None)

    def run():
        try:
            fn(job)
            job.state = "done"
            job.pct = 1.0
        except Cancelled:
            job.state = "cancelled"
            job.stage = "İptal edildi"
        except Exception as e:  # shown to the user
            job.state = "error"
            job.error = str(e) or e.__class__.__name__
            traceback.print_exc()

    threading.Thread(target=run, daemon=True).start()
    return job


def cancel(job_id):
    j = _JOBS.get(job_id)
    if j and j.state == "running":
        j._cancel.set()
        j.stage = "İptal ediliyor..."
        return True
    return False
