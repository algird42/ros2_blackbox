from collections import deque
from time import monotonic, time_ns

from rcl_interfaces.msg import Log
from rclpy.node import Node
from rclpy.qos import QoSProfile, qos_profile_sensor_data
from rclpy.serialization import deserialize_message
from rosidl_runtime_py.utilities import get_message
from std_msgs.msg import Bool
from std_srvs.srv import Trigger

from .archive import Policy
from .capture import Capture
from .history import History
from .resources import MAX_SAMPLES, METRICS, Monitor


class Recorder(Node):
    def __init__(self, args):
        super().__init__('blackbox_recorder')
        self.history = History(args.before, args.mib * 1024**2)
        self.queue_limit = args.queue_mib * 1024**2
        self.after = args.after
        self.policy = Policy.from_args(args)
        self.netdoctor = getattr(args, 'netdoctor', False)
        self.output = args.output.expanduser().resolve()
        self.writer = None
        self.last = 'none'
        self.cooldown = args.cooldown
        self.ready_at = 0
        self.timeouts = dict(args.timeout)
        self.seen = {}
        self.rosout = args.rosout
        self.estop = args.estop
        self.asserted = False
        self.types = {}
        for spec in args.topics:
            name, _, kind = spec.partition(':')
            if not name.startswith('/') or not kind or name in self.types:
                raise ValueError('Expected unique /topic:pkg/msg/Type arguments')
            self.types[name] = kind
        if self.rosout:
            self._include('/rosout', 'rcl_interfaces/msg/Log')
        if self.estop:
            self._include(self.estop, 'std_msgs/msg/Bool')
        if self.timeouts.keys() - self.types.keys():
            raise ValueError('Timeout topics must be recorded')
        qos = QoSProfile(depth=100) if args.reliable else qos_profile_sensor_data
        for name, kind in self.types.items():
            self.create_subscription(
                get_message(kind), name, lambda data, n=name: self.receive(n, data),
                qos, raw=True)
        self.create_service(Trigger, '/blackbox/trigger', self.trigger)
        self.create_service(Trigger, '/blackbox/status', self.status)
        self.create_timer(0.05, self.tick)
        limits = {k: getattr(args, k) for k in METRICS if getattr(args, k, None) is not None}
        self.monitor = Monitor(self.output, limits)
        self.get_logger().info(f'Listening on {list(self.types)}')

    def destroy_node(self):
        self.monitor.close()
        return super().destroy_node()

    def _include(self, name, kind):
        if not name.startswith('/') or self.types.setdefault(name, kind) != kind:
            raise ValueError(f'Expected absolute topic of type {kind} for {name}')

    def receive(self, name, data):
        now, stamp = monotonic(), time_ns()
        if name in self.timeouts:
            self.seen[name] = now
        buffered = self.history.add(now, name, data, stamp)
        if not buffered:
            self.get_logger().warning('Message exceeds history budget', throttle_duration_sec=5)
        previous = self.writer
        if self.writer and not self.writer.closing and now <= self.deadline:
            self.writer.submit(name, data, stamp)
        # Evaluate after buffering so the triggering message appears exactly once.
        if self.rosout and name == '/rosout':
            log = deserialize_message(data, Log)
            if log.level >= getattr(Log, self.rosout) and log.name != self.get_logger().name:
                self._auto(f'rosout {log.level} {log.name}', now)
        if name == self.estop:
            value = deserialize_message(data, Bool).data
            rising = value and not self.asserted
            self.asserted = value
            if rising:
                self._auto(f'estop {name}', now)

        # A triggering message larger than history still gets a chance in the
        # bounded live queue. If it cannot fit, count the loss explicitly.
        if not buffered and previous is None and self.writer is not None:
            self.writer.submit(name, data, stamp)

    def _auto(self, reason, now):
        if not self.writer and now >= self.ready_at:
            self._start(reason, now)

    def _start(self, reason, now):
        self.history.prune(now)
        stamp = time_ns()
        path = self.output / f'incident_{stamp}'
        self.deadline = now + self.after
        self.samples = [s for t, s in self.monitor.history if now - t <= self.history.seconds]
        self.live_samples = deque(maxlen=MAX_SAMPLES)
        self.writer = Capture(path, self.types, list(self.history.items),
                              self.queue_limit, reason, stamp, self.netdoctor, self.policy)
        self.get_logger().info(f'Capture requested ({reason}) {path}')
        return path

    def _sample(self, now):
        while self.monitor.pending:
            stamp, sample = self.monitor.pending.popleft()
            self.monitor.history.append((stamp, sample))
            if self.writer and not self.writer.closing and stamp <= self.deadline:
                self.live_samples.append(sample)
            reason = self.monitor.crossings(sample)
            if reason and not self.writer and now >= self.ready_at:
                self._start(reason, now)
                if not self.samples:
                    self.samples.append(sample)

    def _close_capture(self):
        if not self.writer.closing:
            self.writer.close(dict(limits=self.monitor.limits,
                                   samples=self.samples + list(self.live_samples)))

    def tick(self):
        now = monotonic()
        self.history.prune(now)
        self._sample(now)
        if self.writer:
            if now >= self.deadline:
                self._close_capture()
            if not self.writer.thread.is_alive():
                self.finish()
        for name, seconds in self.timeouts.items():
            if name in self.seen and now - self.seen[name] >= seconds:
                del self.seen[name]
                self._auto(f'timeout {name} {seconds:g}s', now)

    def finish(self):
        writer = self.writer
        if not writer:
            return
        self._close_capture()
        writer.thread.join()
        self.writer = None
        self.ready_at = monotonic() + self.cooldown
        if writer.error:
            self.last = f'Failed {writer.path} {writer.error}'
            self.get_logger().error(self.last)
        else:
            self.last = (f'Saved {writer.path} ({writer.reason}), '
                         f'written={writer.written}, queue_drops={writer.dropped}')
            warn = bool(writer.dropped)
            if writer.rotation:
                self.last += f', rotation={writer.rotation}'
                warn |= writer.rotation_failed
            if writer.network:
                warn |= writer.network['status'] != 'ok'
                self.last += f", netdoctor={writer.network['status']}"
            log = self.get_logger()
            if warn:
                log.warning(self.last)
            else:
                log.info(self.last)

    def status(self, request, response):
        self.tick()
        state = 'armed' if monotonic() >= self.ready_at else 'cooldown'
        if self.writer:
            state = 'flushing' if self.writer.closing else 'recording'
            state += f' ({self.writer.reason}), queue_drops={self.writer.dropped}'
        response.success = True
        response.message = (f'{state}, {len(self.history.items)} messages, '
                            f'{self.history.size} bytes, {self.monitor.status(monotonic())}, last={self.last}')
        return response

    def trigger(self, request, response):
        self.tick()
        if self.writer:
            response.message = 'Already recording or flushing'
            return response
        response.message = str(self._start('manual', monotonic()))
        response.success = True
        return response
