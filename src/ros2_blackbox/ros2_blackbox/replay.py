"""Build a filtered Jazzy rosbag2 playback command for a completed incident."""

from argparse import ArgumentTypeError
from math import isfinite
from pathlib import Path
import shlex
import subprocess

import rosbag2_py as bag
from rclpy.exceptions import InvalidTopicNameException
from rclpy.validate_full_topic_name import validate_full_topic_name

from .report import SECOND, metadata


def finite(value):
    number = float(value)
    if not isfinite(number):
        raise ArgumentTypeError('Expected a finite number')
    return number


def positive(value):
    number = finite(value)
    if number <= 0:
        raise ArgumentTypeError('Expected a positive number')
    return number


def add_commands(commands):
    play = commands.add_parser('replay', help='Replay under /blackbox/replay')
    play.add_argument('incident', type=Path)
    play.add_argument('--topic', action='append', help='Recorded topic to include (repeatable)')
    play.add_argument('--rate', type=positive, default=1.0, help='Playback speed multiplier')
    play.add_argument('--from', dest='offset', type=finite, metavar='SECONDS',
                      help='Start relative to trigger (negative for earlier)')
    play.add_argument('--duration', type=positive, help='Recorded seconds to play')
    play.add_argument('--delay', type=finite, default=3.0, help='DDS discovery time in seconds')
    play.add_argument('--loop', action='store_true')
    play.add_argument('--dry-run', action='store_true', help='Print command without publishing')
    analyze = commands.add_parser('analyze', help='Summarize incident timing and events offline')
    analyze.add_argument('incident', type=Path)
    analyze.add_argument('--json', action='store_true', help='Emit machine-readable JSON')


def command(args):
    if args.delay < 0:
        raise ValueError('Delay cannot be negative')
    path = args.incident.expanduser().resolve()
    info = metadata(path)
    reader = bag.SequentialReader()
    reader.open(bag.StorageOptions(uri=str(path), storage_id='mcap'),
                bag.ConverterOptions('', ''))
    try:
        meta = reader.get_metadata()
        available = {row.topic_metadata.name for row in meta.topics_with_message_count
                     if row.message_count}
        first = meta.starting_time.nanoseconds
        last = first + meta.duration.nanoseconds
    finally:
        reader.close()
    if not available:
        raise ValueError('No messages to replay')
    topics = sorted(set(args.topic or available))
    for topic in topics:
        if topic not in available:
            raise ValueError(f'No messages for topic {topic}')
        try:
            validate_full_topic_name(topic)
        except InvalidTopicNameException as exc:
            raise ValueError(str(exc)) from exc
    start = first if args.offset is None else info['trigger_ns'] + round(args.offset * SECOND)
    end = last if args.duration is None else min(last, start + round(args.duration * SECOND))
    if start > last or end < first:
        raise ValueError('Requested interval does not overlap the recording')
    start = max(first, start)
    cmd = ['ros2', 'bag', 'play', str(path), '--disable-keyboard-controls',
           '--rate', str(args.rate), '--delay', str(args.delay), '--topics', *topics,
           '--remap', *[f'{t}:=/blackbox/replay{t}' for t in topics]]
    if start > first:
        cmd.extend(['--start-offset', str((start - first) / SECOND)])
    if end < last:
        cmd.extend(['--playback-until-nsec', str(end)])
    if args.loop:
        cmd.append('--loop')
    return cmd


def replay(args):
    cmd = command(args)
    if args.dry_run:
        print(shlex.join(cmd))
        return 0
    try:
        return subprocess.run(cmd, check=False).returncode
    except KeyboardInterrupt:
        return 130
