"""One worker owns the entire lifetime of a rosbag writer."""

import json
from queue import SimpleQueue
from threading import Lock, Thread

import rosbag2_py as bag

from . import archive, netdoctor


def verify_recording(path, written):
    """Check the closed MCAP independently of the writer's in-memory counters."""
    if not (path / 'metadata.yaml').stat().st_size:
        raise ValueError('Missing rosbag metadata')
    filename = path / (path.name + '_0.mcap')
    magic = b'\x89MCAP0\r\n'
    with filename.open('rb') as stream:
        if stream.read(8) != magic or stream.seek(-8, 2) < 8 or stream.read(8) != magic:
            raise ValueError('Incomplete MCAP')
    reader = bag.SequentialReader()
    reader.open(bag.StorageOptions(uri=str(filename), storage_id='mcap'),
                bag.ConverterOptions('', ''))
    try:
        actual = reader.get_metadata().message_count
        if actual != written:
            raise ValueError(f'MCAP count mismatch: expected {written}, found {actual}')
    finally:
        reader.close()


class Capture:
    def __init__(self, path, types, snapshot, limit, reason, stamp, diagnostics=False, policy=None):
        self.path = path
        self.policy = policy
        self.rotation = None
        self.rotation_failed = False
        self.reason = reason
        self.stamp = stamp
        self.limit = limit
        self.pending = self.dropped = self.written = 0
        self.error = None
        self.diagnostics = diagnostics
        self.network = None
        self.resources = None
        self.closing = False
        self._queue = SimpleQueue()
        self._lock = Lock()
        self.thread = Thread(target=self._run, args=(types, snapshot), name='mcap')
        self.thread.start()

    def submit(self, topic, data, stamp):
        # Only the ROS executor submits messages and requests a close.
        with self._lock:
            if self.closing or self.pending + len(data) > self.limit:
                self.dropped += 1
                return
            self.pending += len(data)
        self._queue.put((topic, data, stamp))

    def close(self, resources=None):
        if not self.closing:
            self.resources = resources
            self.closing = True
            self._queue.put(None)

    def _diagnose(self):
        try:
            self.network = netdoctor.collect()
        except Exception:
            # A broken optional extension must never discard an incident.
            self.network = {'status': 'unavailable'}

    def _run(self, types, snapshot):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            worker = None
            if self.diagnostics:
                try:
                    worker = Thread(target=self._diagnose, name='netdoctor')
                    worker.start()
                except RuntimeError:
                    worker = None
                    self.network = {'status': 'unavailable'}
            writer = bag.SequentialWriter()
            writer.open(bag.StorageOptions(uri=str(self.path), storage_id='mcap'),
                        bag.ConverterOptions('', ''))
            try:
                for index, (name, kind) in enumerate(types.items()):
                    writer.create_topic(bag.TopicMetadata(
                        id=index, name=name, type=kind, serialization_format='cdr'))
                for _, topic, data, stamp in snapshot:
                    writer.write(topic, data, stamp)
                    self.written += 1
                snapshot.clear()
                while (item := self._queue.get()) is not None:
                    writer.write(*item)
                    self.written += 1
                    with self._lock:
                        self.pending -= len(item[1])
            finally:
                writer.close()
            verify_recording(self.path, self.written)
            metadata = dict(reason=self.reason, trigger_ns=self.stamp,
                            written=self.written, queue_drops=self.dropped)
            if self.resources is not None:
                metadata['resources'] = self.resources
            if worker:
                worker.join()
            if self.network:
                metadata['netdoctor'] = self.network
            pending = self.path / '.incident.tmp'
            pending.write_text(json.dumps(metadata, indent=2) + '\n')
            pending.replace(self.path / 'incident.json')
            if self.policy:
                try:
                    self.rotation = archive.rotate(self.path.parent, self.policy, apply=True,
                                                   current=self.path)
                except Exception as exc:
                    self.rotation_failed = True
                    self.rotation = f'failed ({exc})'
        except Exception as exc:
            # Report disk and storage plugin failures back on the executor.
            self.error = f'{type(exc).__name__}: {exc}'
