from pathlib import Path
from time import monotonic, time_ns

import rclpy
import rosbag2_py as bag
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from ros2cli.command import CommandExtension
from rosidl_runtime_py.utilities import get_message
from std_srvs.srv import Trigger

from .history import History


class Recorder(Node):
    def __init__(self, args):
        super().__init__('blackbox_recorder')
        self.history = History(args.before, args.mib * 1024**2)
        self.after = args.after
        self.output = args.output.expanduser().resolve()
        self.writer = None
        self.types = {}
        for spec in args.topics:
            name, _, kind = spec.partition(':')
            if not name.startswith('/') or not kind or name in self.types:
                raise ValueError('Expected unique /topic:pkg/msg/Type arguments')
            self.types[name] = kind
            self.create_subscription(
                get_message(kind), name, lambda data, n=name: self.receive(n, data),
                qos_profile_sensor_data, raw=True)
        self.create_service(Trigger, '/blackbox/trigger', self.trigger)
        self.create_service(Trigger, '/blackbox/status', self.status)
        self.create_timer(0.05, self.tick)
        self.get_logger().info(f'Listening on {list(self.types)}')

    def receive(self, name, data):
        now, stamp = monotonic(), time_ns()
        if not self.history.add(now, name, data, stamp):
            self.get_logger().warning('Message exceeds history budget', throttle_duration_sec=5)
        if self.writer and now <= self.deadline:
            self.writer.write(name, data, stamp)

    def tick(self):
        now = monotonic()
        self.history.prune(now)
        if self.writer and now >= self.deadline:
            self.finish()

    def finish(self):
        if self.writer:
            self.writer.close()
            self.writer = None
            self.get_logger().info(f'Saved {self.path}')

    def status(self, request, response):
        self.tick()
        state = 'recording' if self.writer else 'armed'
        response.success = True
        response.message = f'{state}, {len(self.history.items)} messages, {self.history.size} bytes'
        return response

    def trigger(self, request, response):
        self.tick()
        if self.writer:
            response.message = 'Already recording'
            return response
        self.deadline = monotonic() + self.after
        self.path = self.output / f'incident_{time_ns()}'
        writer = bag.SequentialWriter()
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            writer.open(bag.StorageOptions(uri=str(self.path), storage_id='mcap'),
                        bag.ConverterOptions('', ''))
            for index, (name, kind) in enumerate(self.types.items()):
                writer.create_topic(bag.TopicMetadata(
                    id=index, name=name, type=kind, serialization_format='cdr'))
            for _, name, data, stamp in self.history.items:
                writer.write(name, data, stamp)
        except (OSError, RuntimeError) as exc:
            response.message = str(exc)
            return response
        self.writer = writer
        response.success = True
        response.message = str(self.path)
        return response


class BlackBox(CommandExtension):
    """Record ROS 2 incidents to MCAP."""

    def add_arguments(self, parser, cli_name):
        commands = parser.add_subparsers(dest='action', required=True)
        start = commands.add_parser('start')
        start.add_argument('topics', nargs='+', metavar='/topic:pkg/msg/Type')
        start.add_argument('--before', type=int, default=60)
        start.add_argument('--after', type=int, default=15)
        start.add_argument('--mib', type=int, default=128)
        start.add_argument('--output', type=Path, default=Path.home() / '.ros/blackbox')
        commands.add_parser('status')
        commands.add_parser('trigger')

    def main(self, *, parser, args):
        rclpy.init(args=[])
        node = None
        try:
            if args.action == 'start':
                if min(args.before, args.after) < 0 or args.mib < 1:
                    parser.error('Use nonnegative durations and at least 1 MiB')
                node = Recorder(args)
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
