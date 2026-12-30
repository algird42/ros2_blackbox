import json

import pytest
from rcl_interfaces.msg import Log
from rclpy.serialization import serialize_message
from std_msgs.msg import String

from ros2_blackbox.capture import Capture
from ros2_blackbox.report import Activity, SECOND, incidents, metadata, render, report


def test_rescale_across_trigger():
    activity = Activity()
    for offset in (-1, 0, -100 * SECOND, 500 * SECOND):
        activity.add('/demo', offset)
    assert sum(activity.bins['/demo'].values()) == 4
    assert activity.bins['/demo'][-1] == activity.bins['/demo'][0] == 1
    assert (activity.right // activity.width - activity.left // activity.width) < 120


def test_offline_report(tmp_path):
    path = tmp_path / 'incident_1'
    types = {'/rosout': 'rcl_interfaces/msg/Log', '/demo': 'std_msgs/msg/String'}
    sample = serialize_message(String(data='private payload'))
    log = serialize_message(Log(level=Log.ERROR, name='driver', msg='<script>bad()</script>'))
    snapshot = [(0, '/demo', sample, SECOND), (0, '/rosout', log, SECOND + SECOND // 2)]
    capture = Capture(path, types, snapshot, 1024, 'timeout <demo>', 2 * SECOND)
    capture.submit('/demo', sample, 3 * SECOND)
    capture.close()
    capture.thread.join(5)
    assert not capture.error
    report(path, None)
    html = (path / 'report.html').read_text()
    assert '3 messages' in html and html.count('<svg') == 2
    assert 'private payload' not in html
    assert '<script>' not in html and '&lt;script&gt;' in html
    assert 'timeout &lt;demo&gt;' in html
    assert html.index('FIRST') < html.index('ERROR') < html.index('TRIGGER') < html.index('LAST')
    assert '-0.500000' in html
    with pytest.raises(FileExistsError):
        report(path, None)
    info = metadata(path)
    info['written'] = 4
    (path / 'incident.json').write_text(json.dumps(info))
    assert 'Count mismatch' in render(path)


def test_listing_skips_invalid_and_partial(tmp_path, capsys):
    for index in range(4):
        path = tmp_path / f'incident_{index}'
        path.mkdir()
        if index:
            info = dict(trigger_ns=index, written=0, queue_drops=0, reason='manual')
            (path / 'incident.json').write_text(json.dumps(info if index > 1 else {}))
    incidents(tmp_path)
    output = capsys.readouterr().out
    assert 'Skipping incident_1' in output and 'incident_0' not in output
    assert output.index('incident_3') < output.index('incident_2')


def test_empty_incident(tmp_path):
    path = tmp_path / 'incident_2'
    capture = Capture(path, {'/demo': 'std_msgs/msg/String'}, [], 1024, 'manual', SECOND)
    capture.close()
    capture.thread.join(5)
    assert not capture.error
    assert 'No recorded messages' in render(path)
