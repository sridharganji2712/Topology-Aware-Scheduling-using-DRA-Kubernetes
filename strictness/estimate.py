"""Runtime estimation (plan §2.3): what D and F need to know about a job's duration.

New job's runtime, first available of:
  1. annotation      the user's expected runtime (pod annotation, see ANNOTATION)
  2. history         median of the last k = 5 completed runs with the same key (namespace, job name or image, GPUs)
  3. class default   training 45, io_heavy 40, inference 25, generic 30 (simulator time units)

Running job's remaining time, first available of:
  1. progress p      elapsed * (1 - p) / p          (0 < p < 1 reported by the job)
  2. estimate        est - elapsed                  (while elapsed < est)
  3. heavy tail      elapsed                        (already past its estimate: assume it runs as long again)

Simulator noise: est = base * lognormal(0, sigma) * bias, drawn from a seeded RNG (simulate.enrich), so every arm
sees the same noise for a seed. sigma = 0 and bias = 1 give est == base exactly.
Reference for history-based predictions: Tsafrir, Etsion, Feitelson, IEEE TPDS 2007.
"""
import statistics
from collections import deque

ANNOTATION = "lab.example.com/expected-runtime"
CLASS_DEFAULT = {"training": 45.0, "io_heavy": 40.0, "inference": 25.0, "generic": 30.0}
HISTORY_K = 5


def history_key(namespace, name=None, image=None, gpus=1):
    """(namespace, job name or image, GPU count)."""
    return (namespace or "default", name or image or "", int(gpus))


class History:
    """Completed runtimes per key; median of the last k."""

    def __init__(self, k=HISTORY_K):
        self.k = k
        self.runs = {}

    def record(self, key, runtime):
        self.runs.setdefault(key, deque(maxlen=self.k)).append(float(runtime))

    def median(self, key):
        r = self.runs.get(key)
        return statistics.median(r) if r else None


def estimate_new(job, history=None):
    """-> (runtime estimate, source). job: dict with optional annotations, namespace, name, image, gpus, cls."""
    ann = (job.get("annotations") or {}).get(ANNOTATION)
    if ann is not None:
        try:
            v = float(ann)
            if v > 0:
                return v, "annotation"
        except (TypeError, ValueError):
            pass                                   # unusable annotation: fall through to the next level
    if history is not None:
        m = history.median(history_key(job.get("namespace"), job.get("name"), job.get("image"), job.get("gpus", 1)))
        if m is not None:
            return m, "history"
    return CLASS_DEFAULT.get(job.get("cls", "generic"), CLASS_DEFAULT["generic"]), "class_default"


def remaining(est, elapsed, progress=None):
    """-> (remaining time, source) of a running job."""
    if progress is not None and 0 < progress < 1:
        return elapsed * (1 - progress) / progress, "progress"
    if elapsed < est:
        return est - elapsed, "estimate"
    return elapsed, "heavy_tail"


def noisy(base, rng, sigma=0.0, bias=1.0):
    """Simulated user estimate: base * lognormal(0, sigma) * bias."""
    return base * rng.lognormvariate(0.0, sigma) * bias
