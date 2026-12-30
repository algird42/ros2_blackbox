from argparse import ArgumentTypeError
from types import SimpleNamespace

import pytest
import rclpy
from std_srvs.srv import Trigger

from ros2_blackbox import resources
from ros2_blackbox.command import percentage
from ros2_blackbox.recorder import Recorder
from ros2_blackbox.report import metadata, render, resource_section


@pytest.mark.parametrize('value', ['0', '-1', '101', 'nan', 'inf'])
def test_percentage(value):
    with pytest.raises(ArgumentTypeError):
        percentage(value)
    assert percentage('100') == 100


def test_disk_fallback(tmp_path):
    path = tmp_path / 'missing' / 'bags'
    usage = resources.disk_usage(path)
    assert usage.total == resources.disk_usage(tmp_path).total
    assert not path.exists()


def test_failed_disk_measurement(tmp_path, monkeypatch):
    def fail(path):
        raise PermissionError()

    monkeypatch.setattr(resources, 'disk_usage', fail)
    sample = resources.read_metrics(tmp_path)
    assert sample['disk'] is None and sample['free_bytes'] is None
    assert 0 <= sample['ram'] <= 100


@pytest.mark.parametrize('key', resources.METRICS)
def test_threshold_capture(tmp_path, monkeypatch, key):
    # Supply deterministic samples without reading live host counters.
    monkeypatch.setattr(resources.Monitor, '_run', lambda self: None)
    clock = [0]
    monkeypatch.setattr('ros2_blackbox.recorder.monotonic', lambda: clock[0])
    monkeypatch.setattr('ros2_blackbox.recorder.time_ns', lambda: clock[0] * 10**9)
    rclpy.init(args=[])
    node = Recorder(SimpleNamespace(
        before=3, after=2, mib=1, queue_mib=1, cooldown=0, output=tmp_path,
        topics=['/demo:std_msgs/msg/String'], timeout=[], reliable=False,
        rosout=None, estop=None, **{key: 80}))

    def push(stamp, value):
        clock[0] = stamp
        sample = dict(cpu=10, ram=40, disk=50, free_bytes=2**30, stamp_ns=stamp*10**9)
        sample[key] = value
        node.monitor.pending.append((stamp, sample))
        node.tick()

    try:
        push(0, 20)
        push(5, 79)
        assert node.writer is None
        push(6, 80)
        assert node.writer.reason.startswith(key.upper())
        path = node.writer.path
        push(7, 85)
        assert 'free=1.00 GiB' in node.status(None, Trigger.Response()).message
        push(9, 86)
        node.finish()
        data = metadata(path)['resources']
        assert data['limits'] == {key: 80}
        assert [s[key] for s in data['samples']] == [79, 80, 85]
        html = render(path)
        assert 'threshold 80%' in html and 'minimum free 1.00 GiB' in html
        push(10, None)
        push(11, 90)
        assert node.writer is None
        push(12, 79)
        push(13, 81)
        assert node.writer is not None
    finally:
        node.finish()
        node.destroy_node()
        rclpy.try_shutdown()


def test_old_or_missing_samples():
    assert resource_section({}) == ''
    assert 'No samples' in resource_section({'resources': {'samples': []}})
    html = resource_section(dict(trigger_ns=1, resources=dict(samples=[
        dict(stamp_ns=1, ram='<script>', cpu=30, disk=None)])))
    assert 'RAM unavailable' in html and '<script>' not in html
