from argparse import ArgumentParser

import pytest
import yaml

from ros2_blackbox import config
from ros2_blackbox.command import BlackBox


def parse(*argv):
    parser = ArgumentParser()
    BlackBox().add_arguments(parser, 'ros2 blackbox')
    return parser.parse_args(['start', *map(str, argv)])


@pytest.mark.parametrize('name', ['demo', 'mobile', 'arm', 'drone'])
def test_profiles(name):
    settings = config.resolve(parse('--profile', name))
    assert settings['topics'] and settings['timeout']
    assert all(settings[k] is None for k in ('max_days', 'max_mib', 'keep_last'))


def test_defaults():
    args = parse('/test:std_msgs/msg/String')
    config.configure(args)
    assert args.topics == ['/test:std_msgs/msg/String']
    assert (args.before, args.after, args.cooldown) == (60, 15, 30)
    assert not args.reliable and not args.netdoctor
    assert (args.mib, args.queue_mib) == (128, 64)


def test_precedence_and_rotation(tmp_path):
    path = tmp_path / 'robot.yaml'
    path.write_text('profile: arm\nbefore: 12\nnetdoctor: true\nkeep_last: 5\n')
    settings = config.resolve(parse('--config', path))
    assert settings['before'] == 12 and settings['keep_last'] == 5
    assert '/joint_states' in settings['topics']
    args = parse('--config', path, '--profile', 'demo', '--before', 0,
                 '--no-netdoctor', '--no-rotation', '--output', tmp_path)
    config.configure(args)
    assert args.before == 0 and not args.netdoctor and args.keep_last is None
    assert args.output == tmp_path and args.timeout == {'/demo': 2}


def test_round_trip_offline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr('rclpy.init', lambda **kwargs: pytest.fail('ROS started'))
    args = parse('--profile', 'mobile', '--print-config', '--timeout', '/odom=3.5')
    assert BlackBox().main(parser=ArgumentParser(), args=args) == 0
    text = capsys.readouterr().out
    assert yaml.safe_load(text)['timeout'] == {'/odom': 3.5}
    path = tmp_path / 'config.yaml'
    path.write_text(text)
    assert config.resolve(parse('--config', path)) == config.resolve(args)


@pytest.mark.parametrize('text', [
    'profile: unknown', 'befor: 3', 'before: 4\nbefore: 5', 'mib: true',
    'keep_last: 0', 'ram: .nan', 'cpu: 101', 'netdoctor: "false"',
    'timeout: {/demo: -1}', 'timeout: {/other: 1}', 'topics: {}',
    'topics: {bad: std_msgs/msg/String}', 'topics: {/demo: std_msgs/msg/Missing}',
    'topics: {/demo: std_msgs/msg/String, /demo: std_msgs/msg/Bool}',
    'estop: /demo', '!!python/object:builtins.object {}', '[]', 'topics: ['
])
def test_invalid_yaml(tmp_path, text):
    path = tmp_path / 'bad.yaml'
    path.write_text(text)
    with pytest.raises(ValueError):
        config.resolve(parse('--profile', 'demo', '--config', path))


def test_no_topics():
    with pytest.raises(ValueError):
        config.resolve(parse())
