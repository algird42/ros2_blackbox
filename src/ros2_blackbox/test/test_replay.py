from argparse import ArgumentParser
import json

import pytest
from rcl_interfaces.msg import Log
from rclpy.serialization import serialize_message
from std_msgs.msg import String

from ros2_blackbox import replay
from ros2_blackbox.capture import Capture
from ros2_blackbox.report import SECOND, metadata, render, summary


def parse(*args):
    parser = ArgumentParser()
    replay.add_commands(parser.add_subparsers())
    return parser.parse_args(['replay', *map(str, args)])


@pytest.fixture
def incident(tmp_path):
    path = tmp_path / 'incident_3000000000'
    data = serialize_message(String(data='payload'))
    log = serialize_message(Log(level=Log.ERROR, name='sensor', msg='offline'))
    messages = [(0, '/test', data, SECOND), (0, '/test', data, 2*SECOND),
                (0, '/rosout', log, 3*SECOND), (0, '/test', data, 5*SECOND)]
    writer = Capture(path, {'/test': 'std_msgs/msg/String', '/rosout': 'rcl_interfaces/msg/Log'},
                     messages, 1024, 'manual', 3*SECOND)
    writer.close()
    writer.thread.join(5)
    assert not writer.error
    return path


def test_trigger_window_and_filter(incident):
    args = parse(incident, '--topic', '/test', '--from', -1, '--duration', 2,
                 '--rate', 0.5, '--loop')
    cmd = replay.command(args)
    assert cmd[cmd.index('--start-offset')+1] == '1.0'
    assert cmd[cmd.index('--playback-until-nsec')+1] == str(4*SECOND)
    assert cmd[cmd.index('--rate')+1] == '0.5'
    assert '/test:=/blackbox/replay/test' in cmd and '--loop' in cmd
    assert not any('/rosout' in item for item in cmd)


def test_dry_run(incident, monkeypatch, capsys):
    monkeypatch.setattr(replay.subprocess, 'run', lambda *a, **kw: pytest.fail('published'))
    assert replay.replay(parse(incident, '--dry-run')) == 0
    output = capsys.readouterr().out
    assert '/rosout:=/blackbox/replay/rosout' in output
    assert '/test:=/blackbox/replay/test' in output


@pytest.mark.parametrize('args', [('--topic', '/missing'), ('--from', 10),
                                  ('--from', -5, '--duration', 1), ('--delay', -1)])
def test_bad_window(incident, args):
    with pytest.raises(ValueError):
        replay.command(parse(incident, *args))


@pytest.mark.parametrize('args', [('--rate', 'nan'), ('--rate', 0), ('--duration', -2)])
def test_invalid_number(args):
    with pytest.raises(SystemExit):
        parse('incident', *args)


def test_json_and_html(incident, capsys):
    summary(incident, True)
    result = json.loads(capsys.readouterr().out)
    row = result['topics']['/test']
    assert (row['before'], row['at_or_after']) == (2, 1)
    assert row['mean_hz'] == 0.5
    assert (row['max_gap_s'], row['gap_start_s']) == (3, -1)
    assert result['topics']['/rosout']['mean_hz'] is None
    assert result['topics']['/rosout']['at_or_after'] == 1
    assert result['logs'] == {'ERROR': 1}
    assert result['events'][0]['offset_s'] == -2
    assert 'payload' not in str(result)
    assert '3.000000 s at -1.000000 s' in render(incident)
    info = metadata(incident)
    info.update(written=5, queue_drops=2)
    (incident / 'incident.json').write_text(json.dumps(info))
    summary(incident, False)
    output = capsys.readouterr().out
    assert 'Count mismatch' in output and 'dropped 2' in output


def test_empty_bag(tmp_path, capsys):
    path = tmp_path / 'empty'
    writer = Capture(path, {'/test': 'std_msgs/msg/String'}, [], 100, 'manual', SECOND)
    writer.close()
    writer.thread.join(5)
    with pytest.raises(ValueError, match='No messages'):
        replay.command(parse(path))
    summary(path, True)
    assert json.loads(capsys.readouterr().out)['topics'] == {}
