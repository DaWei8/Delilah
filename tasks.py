"""Priority-aware concurrent background task manager (max 3 concurrent actions).

Priority hierarchy (lower number = higher priority):
  1 = PRIORITY_LISTEN      — Active listening & user override instructions (highest)
  2 = PRIORITY_GENERATIVE  — Drafting, summarizing, opening apps, running searches, sending
  3 = PRIORITY_READONLY    — Reading notifications, to-dos, calendar, time, status (lowest)

When all 3 slots are busy and a higher-priority task arrives, the oldest lower-priority
task is preempted (cancelled) so higher-priority work starts immediately.
"""
from dataclasses import dataclass, field
import heapq
import re
import threading
import time

PRIORITY_LISTEN = 1
PRIORITY_GENERATIVE = 2
PRIORITY_READONLY = 3

PRIORITY_LABELS = {
    PRIORITY_LISTEN: "Listen",
    PRIORITY_GENERATIVE: "Action",
    PRIORITY_READONLY: "Read",
}

_OVERRIDE_RE = re.compile(
    r"\b(?:override|cancel all|stop everything|abort all|drop everything)\b",
    re.I,
)
_READONLY_RE = re.compile(
    r"^(?:read|what(?:'s| is| are)|show|list|check|tell me|how(?:'s| is| much| many)|"
    r"do i have|any new|who do i talk to)\b",
    re.I,
)
_GENERATIVE_RE = re.compile(
    r"\b(?:draft|summari[sz]e|explain|open|launch|start|search|google|find|play|"
    r"send|email|message|whatsapp|telegram|write|compose|reply|create|add|set|"
    r"remind|schedule|delete|remove|move|close|click|type|dictate|translate)\b",
    re.I,
)


def classify_command_priority(cmd: str) -> int:
    """Classify a user command into PRIORITY_LISTEN (1), PRIORITY_GENERATIVE (2), or PRIORITY_READONLY (3)."""
    low = (cmd or "").strip().lower()
    if not low:
        return PRIORITY_GENERATIVE
    if _OVERRIDE_RE.search(low):
        return PRIORITY_LISTEN
    if _READONLY_RE.match(low) and not _GENERATIVE_RE.search(low):
        return PRIORITY_READONLY
    return PRIORITY_GENERATIVE


@dataclass
class TaskItem:
    id: int
    title: str
    state: str = "searching"   # searching | warming | thinking | done | error | idle
    detail: str = ""
    priority: int = PRIORITY_GENERATIVE
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    alive_at: float = 0.0          # keep_alive(): a conversation (e.g. building an automation) is still going
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def running(self) -> bool:
        return self.finished_at is None

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    @property
    def priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.priority, "Action")

    @property
    def elapsed(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.time()
        return max(0.0, end - self.started_at)


_current = threading.local()


def keep_alive():
    """Call from inside a running task before waiting on the user, so the timeout restarts."""
    item = getattr(_current, "item", None)
    if item is not None:
        item.alive_at = time.time()


class TaskCancelled(Exception):
    pass


class TaskManager:
    """Runs up to 3 concurrent actions with strict 3-tier priority scheduling & preemption."""

    def __init__(self, on_change, max_workers: int = 3, max_history: int = 5,
                 task_timeout_sec: float = 30.0, on_timeout=None):
        self._on_change = on_change
        self._on_timeout = on_timeout
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._next_id = 1
        self._seq = 0
        self._tasks: list[TaskItem] = []
        self._active: dict[int, TaskItem] = {}  # currently executing on worker threads
        self._pending: list[tuple[int, int, TaskItem, object]] = []  # min-heap: (priority, seq, item, fn)
        self._listening = False
        self._max_history = max_history
        self._timeout = task_timeout_sec

        for i in range(self._max_workers):
            threading.Thread(
                target=self._worker_loop, daemon=True, name=f"delilah-worker-{i + 1}"
            ).start()
        threading.Thread(target=self._reaper, daemon=True, name="delilah-task-reaper").start()

    def set_listening(self, active: bool):
        """Mark highest-priority listening active/inactive."""
        with self._lock:
            self._listening = bool(active)

    def is_listening(self) -> bool:
        with self._lock:
            return self._listening

    def _reaper(self):
        while True:
            time.sleep(1.0)
            timed_out: list[TaskItem] = []
            now = time.time()
            with self._lock:
                for t in self._tasks:
                    if t.running and (now - max(t.started_at, t.alive_at)) > self._timeout:
                        t.cancel_event.set()
                        t.state = "error"
                        t.detail = "Timed out (30s) — failed"
                        t.finished_at = now
                        self._active.pop(t.id, None)
                        timed_out.append(t)
            if timed_out:
                self._emit()
                if self._on_timeout:
                    for t in timed_out:
                        try:
                            self._on_timeout(t)
                        except Exception:
                            pass

    def _emit(self):
        with self._lock:
            running = sorted((t for t in self._tasks if t.running), key=lambda x: (x.priority, x.started_at))
            recent = list(self._tasks[-self._max_history:])
        self._on_change(running, recent)

    def has_running(self) -> bool:
        with self._lock:
            return any(t.running for t in self._tasks)

    def cancel_all(self) -> int:
        """Immediately signal all running & queued tasks to stop and mark them cancelled."""
        count = 0
        now = time.time()
        with self._lock:
            for t in self._tasks:
                if t.running:
                    t.cancel_event.set()
                    t.state = "idle"
                    t.detail = "Cancelled"
                    t.finished_at = now
                    count += 1
            self._active.clear()
            self._pending.clear()
        if count:
            self._emit()
        return count

    def cancel_lower_than(self, priority: int) -> int:
        """Cancel all running/queued tasks strictly lower priority (larger number) than `priority`."""
        count = 0
        now = time.time()
        with self._lock:
            for t in self._tasks:
                if t.running and t.priority > priority:
                    t.cancel_event.set()
                    t.state = "idle"
                    t.detail = "Preempted"
                    t.finished_at = now
                    self._active.pop(t.id, None)
                    count += 1
            self._pending = [p for p in self._pending if p[0] <= priority]
            heapq.heapify(self._pending)
        if count:
            self._emit()
        return count

    def cancel(self, task_id: int) -> bool:
        """Stop one running/queued task (e.g. from the overlay's stop button)."""
        with self._lock:
            t = next((t for t in self._tasks if t.id == task_id and t.running), None)
            if not t:
                return False
            t.cancel_event.set()
            t.state = "idle"
            t.detail = "Stopped"
            t.finished_at = time.time()
            self._active.pop(t.id, None)
        self._emit()
        return True

    def running_ids(self) -> list[int]:
        with self._lock:
            return [t.id for t in self._tasks if t.running]

    def _worker_loop(self):
        while True:
            with self._cond:
                while not self._pending:
                    self._cond.wait()
                _prio, _seq, item, fn = heapq.heappop(self._pending)
                if item.cancel_event.is_set() or not item.running:
                    continue
                self._active[item.id] = item

            def update(state: str, detail: str, _item=item):
                if _item.cancel_event.is_set():
                    raise TaskCancelled()
                with self._lock:
                    _item.state = state
                    _item.detail = detail
                print(f"[task #{_item.id}:P{_item.priority}:{state}] {detail}", flush=True)
                self._emit()

            _current.item = item
            try:
                fn(update, item.cancel_event)
            except TaskCancelled:
                with self._lock:
                    item.state = "idle"
                    item.detail = item.detail if item.detail in ("Stopped", "Preempted") else "Cancelled"
            except Exception as e:
                with self._lock:
                    if not item.cancel_event.is_set():
                        item.state = "error"
                        item.detail = f"Error: {e}"
            finally:
                with self._lock:
                    self._active.pop(item.id, None)
                    if item.finished_at is None:
                        if item.cancel_event.is_set():
                            item.state = "idle"
                            item.detail = item.detail if item.detail in ("Stopped", "Preempted") else "Stopped"
                        elif item.state in ("searching", "warming", "thinking"):
                            item.state = "done"
                        item.finished_at = time.time()
                self._emit()

    def submit(self, title: str, fn, priority: int = PRIORITY_GENERATIVE):
        """Queue fn(update_cb, cancel_ev) with 3-tier priority & automatic preemption when all 3 slots are full."""
        prio = max(PRIORITY_LISTEN, min(PRIORITY_READONLY, int(priority)))
        with self._cond:
            # If all 3 worker slots are busy and a strictly lower-priority task is active, preempt the lowest/oldest one
            if len(self._active) >= self._max_workers:
                victims = [t for t in self._active.values() if t.priority > prio and t.running]
                if victims:
                    victim = max(victims, key=lambda t: (t.priority, -t.started_at))
                    victim.cancel_event.set()
                    victim.state = "idle"
                    victim.detail = "Preempted"
                    victim.finished_at = time.time()
                    self._active.pop(victim.id, None)

            item = TaskItem(
                id=self._next_id,
                title=title,
                detail=f"Starting… “{title}”",
                priority=prio,
            )
            self._next_id += 1
            self._seq += 1
            self._tasks.append(item)
            if len(self._tasks) > 20:
                self._tasks = [t for t in self._tasks if t.running] + self._tasks[-self._max_history:]
            heapq.heappush(self._pending, (prio, self._seq, item, fn))
            self._cond.notify()
        self._emit()
        return item

    def clear_finished(self):
        with self._lock:
            self._tasks = [t for t in self._tasks if t.running]
        self._emit()
