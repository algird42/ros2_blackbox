from argparse import ArgumentTypeError
from math import isfinite
from pathlib import Path

import rclpy
from rclpy.node import Node
from ros2cli.command import CommandExtension
from std_srvs.srv import Trigger

from . import archive
from .recorder import Recorder


def percentage(value):
    number = float(value)
    if not 0 < number <= 100:
        raise ArgumentTypeError('Expected a percentage above 0 and at most 100')
    return number


def timeout_spec(value):
    name, sep, duration = value.partition('=')
    if not sep or not name.startswith('/'):
        raise ArgumentTypeError('Expected /topic=seconds')
    seconds = float(duration)
    if not isfinite(seconds) or seconds <= 0:
        raise ArgumentTypeError('Timeout must be finite and positive')
    return name, seconds


class BlackBox(CommandExtension):
    """Record ROS 2 incidents to MCAP."""

    def add_arguments(self, parser, cli_name):
        commands = parser.add_subparsers(dest='action', required=True)
        start = commands.add_parser('start')
        start.add_argument('topics', nargs='+', metavar='/topic:pkg/msg/Type')
        start.add_argument('--before', type=int, default=60)
        start.add_argument('--after', type=int, default=15)
        start.add_argument('--mib', type=int, default=128)
        for metric in ('cpu', 'ram', 'disk'):
            start.add_argument('--' + metric, type=percentage, metavar='PERCENT',
                               help=f'Trigger when {metric.upper()} usage reaches this percentage')
        start.add_argument('--netdoctor', action='store_true',
                           help='Include a local Network Doctor snapshot at each trigger')
        start.add_argument('--reliable', action='store_true', help='Require reliable publishers')
        start.add_argument('--queue-mib', type=int, default=64, help='Pending live payload budget')
        start.add_argument('--timeout', action='append', default=[], type=timeout_spec,
                           metavar='/topic=SECONDS', help='Trigger on silence after first sample')
        start.add_argument('--rosout', choices=['ERROR', 'FATAL'], help='Minimum log severity')
        start.add_argument('--estop', metavar='/topic', help='Trigger on Bool rising edge')
        start.add_argument('--cooldown', type=int, default=30, help='Seconds after capture')
        start.add_argument('--output', type=Path, default=Path.home() / '.ros/blackbox')
        archive.add_limits(start)
        archive.add_commands(commands)
        commands.add_parser('status')
        commands.add_parser('trigger')
        listing = commands.add_parser('incidents', help='List completed incidents')
        listing.add_argument('--root', type=Path, default=Path.home() / '.ros/blackbox')
        report = commands.add_parser('report', help='Create a standalone HTML report')
        report.add_argument('incident', type=Path)
        report.add_argument('--output', type=Path)

    def main(self, *, parser, args):
        if args.action in ('incidents', 'report', 'archive'):
            from .report import incidents, report
            try:
                if args.action == 'archive':
                    archive.run(args)
                elif args.action == 'incidents':
                    incidents(args.root.expanduser())
                else:
                    report(args.incident.expanduser(),
                           args.output.expanduser() if args.output else None)
            except (ValueError, RuntimeError, OSError) as exc:
                return f'Black Box: {exc}'
            return 0
        rclpy.init(args=[])
        node = None
        try:
            if args.action == 'start':
                if min(args.before, args.after, args.cooldown) < 0 or min(args.mib, args.queue_mib) < 1:
                    parser.error('Use nonnegative durations and at least 1 MiB')
                try:
                    node = Recorder(args)
                except ValueError as exc:
                    parser.error(str(exc))
                rclpy.spin(node)
                return 0
            node = Node('blackbox_client')
            client = node.create_client(Trigger, '/blackbox/' + args.action)
            if not client.wait_for_service(timeout_sec=3):
                return 'Recorder unavailable'
            result = client.call_async(Trigger.Request())
            rclpy.spin_until_future_complete(node, result, timeout_sec=30)
            if not result.done():
                return 'Request timed out, check recorder status'
            reply = result.result()
            print(reply.message)
            return int(not reply.success)
        except KeyboardInterrupt:
            return 0
        finally:
            if isinstance(node, Recorder):
                node.finish()
            if node:
                node.destroy_node()
            rclpy.try_shutdown()
