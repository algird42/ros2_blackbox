"""Load recorder settings before starting a ROS context."""

from importlib.resources import files
from math import isfinite
from pathlib import Path
import re

from rclpy.exceptions import InvalidTopicNameException
from rclpy.validate_full_topic_name import validate_full_topic_name
from rosidl_runtime_py.utilities import get_message
import yaml


PROFILES = files(__package__).joinpath('profiles')
NAMES = sorted(p.name[:-5] for p in PROFILES.iterdir() if p.name.endswith('.yaml'))
DEFAULTS = dict(topics={}, timeout={}, before=60, after=15, cooldown=30,
                mib=128, queue_mib=64, reliable=False, netdoctor=False,
                cpu=None, ram=None, disk=None, rosout=None, estop=None,
                output='~/.ros/blackbox', keep_last=None, max_mib=None, max_days=None)


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = set()
        for key, _ in node.value:
            name = self.construct_object(key)
            if not isinstance(name, str) or name in keys:
                raise ValueError(f'Expected unique string keys at line {key.start_mark.line + 1}')
            keys.add(name)
        return super().construct_mapping(node, deep)


def load(source):
    try:
        data = yaml.load(source.read_text(encoding='utf-8'), Loader=Loader)
    except (yaml.YAMLError, RecursionError, ValueError) as exc:
        raise ValueError(f'{source}: invalid YAML ({exc})') from exc
    if not isinstance(data, dict):
        raise ValueError(f'{source}: expected a YAML mapping')
    unknown = data.keys() - DEFAULTS.keys() - {'profile'}
    if unknown:
        raise ValueError(f"Unknown recorder settings: {', '.join(sorted(unknown))}")
    return data


def profile(name):
    if name not in NAMES:
        raise ValueError(f'Unknown profile {name}')
    return load(PROFILES.joinpath(name + '.yaml'))


def validate(values):
    for key in ('before', 'after', 'cooldown', 'mib', 'queue_mib',
                'keep_last', 'max_mib', 'max_days'):
        value = values[key]
        if key in ('keep_last', 'max_mib', 'max_days') and value is None:
            continue
        minimum = 0 if key in ('before', 'after', 'cooldown') else 1
        if type(value) is not int or not minimum <= value <= 2**63 - 1:
            raise ValueError(f'{key} must be an integer >= {minimum}')
    for key in ('cpu', 'ram', 'disk'):
        value = values[key]
        if value is not None and (type(value) not in (int, float) or not 0 < value <= 100):
            raise ValueError(f'{key} must be a percentage in (0, 100]')
    for key in ('reliable', 'netdoctor'):
        if type(values[key]) is not bool:
            raise ValueError(f'{key} must be true or false')
    if not isinstance(values['output'], str) or not values['output'].strip() or '\0' in values['output']:
        raise ValueError('output must be a nonempty path')
    if values['rosout'] not in (None, 'ERROR', 'FATAL'):
        raise ValueError('rosout must be ERROR, FATAL or null')
    if not isinstance(values['topics'], dict) or not values['topics']:
        raise ValueError('Specify at least one topic using the CLI, --profile or --config')
    types = values['topics'].copy()
    for name, kind in (('/rosout' if values['rosout'] else None, 'rcl_interfaces/msg/Log'),
                       (values['estop'], 'std_msgs/msg/Bool')):
        if name is not None and (not isinstance(name, str) or types.setdefault(name, kind) != kind):
            raise ValueError(f'Expected a topic of type {kind}')
    for name, kind in types.items():
        try:
            validate_full_topic_name(name)
        except InvalidTopicNameException as exc:
            raise ValueError(str(exc)) from exc
        if not isinstance(kind, str) or not re.fullmatch(r'\w+/msg/\w+', kind):
            raise ValueError(f'{name} requires a pkg/msg/Type message type')
        try:
            get_message(kind)
        except (ImportError, AttributeError, ValueError) as exc:
            raise ValueError(f'Cannot load {kind} for {name}. Source the message package.') from exc
    if not isinstance(values['timeout'], dict):
        raise ValueError('timeout must map recorded topics to seconds')
    for name, seconds in values['timeout'].items():
        if name not in types:
            raise ValueError(f'Timeout topic {name} is not recorded')
        if type(seconds) not in (float, int) or seconds <= 0 or not isfinite(seconds):
            raise ValueError(f'Invalid timeout for {name}')


def resolve(args):
    values = DEFAULTS.copy()
    overrides = load(args.config.expanduser()) if args.config else {}
    base = overrides.pop('profile', None)
    if base is not None and base not in NAMES:
        raise ValueError(f'Unknown profile {base}')
    if args.profile or base:
        values.update(profile(args.profile or base))
    values.update(overrides)
    for key in DEFAULTS:
        value = getattr(args, key)
        if value is None:
            continue
        if key == 'topics':
            if not value:
                continue
            topics = {}
            for spec in value:
                name, _, kind = spec.partition(':')
                if name in topics:
                    raise ValueError(f'Duplicate topic {name}')
                topics[name] = kind
            value = topics
        elif key == 'timeout':
            value = dict(value)
        elif key == 'output':
            value = str(value)
        values[key] = value
    if args.no_rotation:
        values.update(keep_last=None, max_mib=None, max_days=None)
    validate(values)
    return values


def configure(args):
    values = resolve(args)
    if args.print_config:
        print(yaml.safe_dump(values, sort_keys=False), end='')
        return
    vars(args).update(values)
    args.output = Path(args.output)
    args.topics = [f'{name}:{kind}' for name, kind in args.topics.items()]
