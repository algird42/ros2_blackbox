import json
from threading import Event, current_thread
from types import SimpleNamespace

import pytest
import rclpy
from rcl_interfaces.msg import Log
from rclpy.serialization import serialize_message
from std_msgs.msg import Bool, String
from std_srvs.srv import Trigger

from ros2_blackbox import capture
from ros2_blackbox.recorder import Recorder


@pytest.fixture
def recorder(tmp_path, monkeypatch):
    clock = [0.]
    monkeypatch.setattr('ros2_blackbox.recorder.monotonic', lambda: clock[0])
    rclpy.init(args=[])
    node = Recorder(SimpleNamespace(
        before=60, after=2, mib=1, queue_mib=1, reliable=False, cooldown=5, output=tmp_path,
        topics=['/demo:std_msgs/msg/String'], timeout=[('/demo', 1.)],
        rosout='ERROR', estop='/stop'))
    try:
        yield node, clock
    finally:
        node.finish()
        node.destroy_node()
        rclpy.shutdown()


def test_silence_rearms_only_after_new_sample(recorder):
    node, clock = recorder
    clock[0] = 10
    node.tick()
    assert node.writer is None
    for start in (10, 30):
        clock[0] = start
        node.receive('/demo', serialize_message(String(data='sample')))
        clock[0] += 1
        node.tick()
        assert node.writer.reason == 'timeout /demo 1s'
        node.finish()
        clock[0] += 10
        node.tick()
        assert node.writer is None


def test_log_filter_cooldown_and_manual_override(recorder):
    node, clock = recorder

    def log(level, name='motor'):
        node.receive('/rosout', serialize_message(Log(level=level, name=name)))

    log(Log.WARN)
    log(Log.ERROR, 'blackbox_recorder')
    assert node.writer is None
    log(Log.ERROR)
    assert node.writer.reason == 'rosout 40 motor'
    node.finish()
    log(Log.FATAL)
    assert node.writer is None
    assert node.trigger(None, Trigger.Response()).success
    node.finish()
    clock[0] += 5
    log(Log.FATAL)
    assert node.writer.reason == 'rosout 50 motor'


def test_stop_edge_and_metadata(recorder):
    node, clock = recorder

    def stop(value):
        node.receive('/stop', serialize_message(Bool(data=value)))

    stop(True)
    path = node.writer.path
    node.finish()
    meta = json.loads((path / 'incident.json').read_text())
    assert meta['reason'] == 'estop /stop'
    assert meta['written'] == 1
    clock[0] = 6
    stop(True)
    assert node.writer is None
    stop(False)
    stop(True)
    assert node.writer is not None


def test_slow_storage_and_backpressure(recorder, monkeypatch):
    node, clock = recorder
    entered, resume = Event(), Event()
    calls = []
    executor = current_thread()

    class SlowWriter:
        def open(self, options, converter):
            assert current_thread() != executor
            entered.set()
            assert resume.wait(5)
            node.output.joinpath(options.uri).mkdir()

        def create_topic(self, topic):
            pass

        def write(self, name, data, stamp):
            calls.append(data)

        def close(self):
            calls.append('closed')

    monkeypatch.setattr(capture.bag, 'SequentialWriter', SlowWriter)
    monkeypatch.setattr(capture, 'verify_recording', lambda path, count: None)
    node.queue_limit = 3
    node.receive('/demo', b'old')
    assert node.trigger(None, Trigger.Response()).success
    try:
        assert entered.wait(2)
        node.receive('/demo', b'new')
        node.receive('/demo', b'excess')
        clock[0] = 3
        node.tick()
        assert node.writer.closing
        assert node.writer.dropped == 1
        assert 'flushing' in node.status(None, Trigger.Response()).message
        assert not node.trigger(None, Trigger.Response()).success
    finally:
        resume.set()
        node.finish()
    assert calls == [b'old', b'new', 'closed']
    assert 'queue_drops=1' in node.last


def test_storage_failure_and_recovery(recorder):
    node, _ = recorder
    node.output /= 'file'
    node.output.touch()
    assert node.trigger(None, Trigger.Response()).success
    node.writer.thread.join(3)
    node.tick()
    assert node.writer is None
    assert 'Failed' in node.last
    node.output = node.output.parent
    assert node.trigger(None, Trigger.Response()).success
    node.finish()
    assert 'Saved' in node.last


def test_oversized_trigger_accounting(recorder):
    node, clock = recorder
    node.history.limit = 1
    data = serialize_message(Log(level=Log.ERROR, name='motor', msg='test'))
    for stamp, limit, expected in [(0, len(data), 1), (10, 1, 0)]:
        clock[0] = stamp
        node.queue_limit = limit
        node.receive('/rosout', data)
        path = node.writer.path
        node.finish()
        info = json.loads((path / 'incident.json').read_text())
        assert info['written'] == expected
        assert info['queue_drops'] == 1 - expected


def test_unverified_capture_never_rotates(recorder, monkeypatch):
    node, _ = recorder
    node.policy = capture.archive.Policy(keep_last=1)
    called = Event()
    monkeypatch.setattr(capture.archive, 'rotate', lambda *a, **kw: called.set())
    check = capture.verify_recording
    monkeypatch.setattr(capture, 'verify_recording', lambda path, n: check(path, n+1))
    node.receive('/demo', serialize_message(String(data='sample')))
    node.trigger(None, Trigger.Response())
    path = node.writer.path
    node.finish()
    assert 'MCAP count mismatch' in node.last
    assert not (path / 'incident.json').exists()
    assert not called.is_set()


def test_truncated_file_is_not_finalized(recorder, monkeypatch):
    node, _ = recorder
    check = capture.verify_recording

    def truncate(path, count):
        file, = path.glob('*.mcap')
        with file.open('r+b') as stream:
            stream.truncate(file.stat().st_size - 1)
        check(path, count)

    monkeypatch.setattr(capture, 'verify_recording', truncate)
    node.receive('/demo', serialize_message(String(data='sample')))
    node.trigger(None, Trigger.Response())
    path = node.writer.path
    node.finish()
    assert 'Incomplete MCAP' in node.last
    assert not (path / 'incident.json').exists()
