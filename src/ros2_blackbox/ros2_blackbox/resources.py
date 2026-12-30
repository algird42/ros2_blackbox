"""Host measurements independent of DDS and MCAP I/O."""

from collections import deque
from threading import Event, Thread
from time import monotonic, time_ns

import psutil


METRICS = ('cpu', 'ram', 'disk')
MAX_SAMPLES = 3600


def disk_usage(path):
    # A recorder may be armed before the first incident creates its directory.
    while True:
        try:
            return psutil.disk_usage(str(path))
        except FileNotFoundError:
            if path == path.parent:
                raise
            path = path.parent


def read_metrics(path):
    sample = dict(cpu=None, ram=None, disk=None, free_bytes=None)
    try:
        sample['cpu'] = psutil.cpu_percent(interval=None)
    except (OSError, psutil.Error):
        pass
    try:
        sample['ram'] = psutil.virtual_memory().percent
    except (OSError, psutil.Error):
        pass
    try:
        usage = disk_usage(path)
        sample.update(disk=usage.percent, free_bytes=usage.free)
    except (OSError, psutil.Error):
        pass
    sample['stamp_ns'] = time_ns()
    return sample


class Monitor:
    def __init__(self, path, limits):
        self.path = path
        self.limits = limits
        self.high = set()
        self.pending = deque(maxlen=5)
        self.history = deque(maxlen=MAX_SAMPLES)
        self.stop = Event()
        self.thread = Thread(target=self._run, name='resources', daemon=True)
        self.thread.start()

    def _run(self):
        # The first nonblocking CPU reading has no baseline.
        first = True
        while not self.stop.is_set():
            sample = read_metrics(self.path)
            if first:
                sample['cpu'] = None
                first = False
            self.pending.append((monotonic(), sample))
            self.stop.wait(1)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1)

    def crossings(self, sample):
        reasons = []
        for key, threshold in self.limits.items():
            value = sample[key]
            if value is None:
                continue
            if value < threshold:
                self.high.discard(key)
            elif key not in self.high:
                self.high.add(key)
                reasons.append(f'{key.upper()} {value:g}% >= {threshold:g}%')
        return ', '.join(reasons)

    def status(self, now):
        if not self.history:
            return 'resources pending'
        stamp, sample = self.history[-1]
        values = [f'{key.upper()}={sample[key]:g}%' if sample[key] is not None
                  else f'{key.upper()}=n/a' for key in METRICS]
        if sample['free_bytes'] is not None:
            values.append(f"free={sample['free_bytes']/2**30:.2f} GiB")
        if now - stamp > 3:
            values.append('stale')
        return ' '.join(values)
