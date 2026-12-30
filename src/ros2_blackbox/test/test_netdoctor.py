import json
import subprocess
from threading import Event

import pytest
from rclpy.serialization import serialize_message
from std_msgs.msg import String

from ros2_blackbox import netdoctor
from ros2_blackbox.capture import Capture
from ros2_blackbox.report import metadata, network_section, render


def snapshot():
    return dict(addresses_visible=False, rmw='rmw_cyclonedds_cpp', domain_id='42',
                discovery_range='SUBNET', interfaces_up=['<link>'],
                findings=[dict(level='FAIL', code='DOMAIN_INVALID', message='<script>')])


def test_fail_is_a_valid_diagnosis(monkeypatch):
    def run(command, **kwargs):
        assert command == ('ros2', 'netdoctor', 'local', '--json')
        assert kwargs['timeout'] == 8
        return subprocess.CompletedProcess(command, 1, json.dumps(snapshot()))

    monkeypatch.setattr(subprocess, 'run', run)
    result = netdoctor.collect()
    assert result['status'] == 'ok'
    html = network_section(dict(trigger_ns=result['started_ns'], netdoctor=result))
    assert 'DOMAIN_INVALID' in html and 'FAIL' in html
    assert '&lt;link&gt;' in html and '&lt;script&gt;' in html
    assert '<script>' not in html


@pytest.mark.parametrize('response,status', [
    (FileNotFoundError(), 'unavailable'),
    (subprocess.TimeoutExpired('ros2', 8), 'timeout'),
    (b'not json', 'invalid response'),
    (b'{}', 'invalid response'),
    (json.dumps(dict(snapshot(), addresses_visible=True)), 'invalid response'),
])
def test_failure_preserves_capture(tmp_path, monkeypatch, response, status):
    def run(command, **kwargs):
        if isinstance(response, Exception):
            raise response
        return subprocess.CompletedProcess(command, 0, response)

    monkeypatch.setattr(subprocess, 'run', run)
    path = tmp_path / 'incident'
    sample = serialize_message(String(data='sample'))
    writer = Capture(path, {'/x': 'std_msgs/msg/String'}, [(0, '/x', sample, 1)],
                     2048, 'manual', 2, diagnostics=True)
    writer.close()
    writer.thread.join(5)
    assert not writer.error and not writer.thread.is_alive()
    result = metadata(path)['netdoctor']
    assert result['status'] == status and 'snapshot' not in result
    html = render(path)
    assert '1 messages' in html and 'diagnostics unavailable' in html


def test_diagnostics_run_alongside_storage(tmp_path, monkeypatch):
    entered, release, saved = Event(), Event(), Event()

    def collect():
        entered.set()
        release.wait(5)
        return dict(status='ok', snapshot=snapshot())

    monkeypatch.setattr(netdoctor, 'collect', collect)
    path = tmp_path / 'incident'
    writer = Capture(path, {'/x': 'std_msgs/msg/String'}, [], 2048, 'manual', 1, True)
    try:
        assert entered.wait(2)
        writer.submit('/x', serialize_message(String(data='live')), 2)
        writer.close()
        for _ in range(100):
            if (path / 'metadata.yaml').exists():
                saved.set()
                break
            release.wait(.02)
        assert saved.is_set() and not (path / 'incident.json').exists()
    finally:
        release.set()
        writer.thread.join(5)
    assert 'DOMAIN_INVALID' in render(path)


def test_opt_in_and_old_metadata(tmp_path, monkeypatch):
    called = Event()
    monkeypatch.setattr(netdoctor, 'collect', called.set)
    path = tmp_path / 'incident'
    writer = Capture(path, {'/x': 'std_msgs/msg/String'}, [], 2048, 'manual', 1)
    writer.close()
    writer.thread.join(5)
    assert not called.is_set()
    assert 'netdoctor' not in metadata(path)
    assert 'Network Doctor' not in render(path)
