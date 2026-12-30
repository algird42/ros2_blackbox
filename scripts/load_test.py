"""Local DDS and MCAP release checks. Run in a dedicated test domain."""

import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
from time import monotonic, sleep, time_ns

import psutil
import rclpy
from rclpy.serialization import deserialize_message, serialize_message
import rosbag2_py as bag
from std_msgs.msg import Bool, String

from ros2_blackbox.archive import Policy
from ros2_blackbox.capture import Capture


def readback(path, topic):
    reader = bag.SequentialReader()
    reader.open(bag.StorageOptions(uri=str(path), storage_id='mcap'), bag.ConverterOptions('', ''))
    ids = []
    triggers = 0
    try:
        while reader.has_next():
            name, raw, _ = reader.read_next()
            if name == topic:
                ids.append(int(deserialize_message(raw, String).data[:8]))
            else:
                triggers += 1
    finally:
        reader.close()
    return ids, triggers


def traffic(root, hz, size, duration=6):
    topic = f'/blackbox_load_{os.getpid()}_{hz}'
    stop = topic + '/trigger'
    node = rclpy.create_node('blackbox_load_publisher')
    pub = node.create_publisher(String, topic, 100)
    trigger = node.create_publisher(Bool, stop, 10)
    args = ['ros2', 'blackbox', 'start', topic + ':std_msgs/msg/String',
            '--estop', stop, '--before', '10', '--after', '5', '--reliable',
            '--output', str(root)]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL)
    try:
        child = psutil.Process(proc.pid)
        deadline = monotonic() + 15
        while not (pub.get_subscription_count() and trigger.get_subscription_count()):
            if monotonic() >= deadline or proc.poll() is not None:
                raise RuntimeError('DDS discovery failed')
            sleep(.05)
        sleep(1)
        count = hz * duration
        padding = 'x' * (size - 8)
        peak = 0
        start = monotonic()
        for i in range(count):
            delay = start + i/hz - monotonic()
            if delay > 0:
                sleep(delay)
            if i == count // 2:
                trigger.publish(Bool(data=True))
            pub.publish(String(data=f'{i:08d}' + padding))
            if i % max(1, hz // 10) == 0:
                peak = max(peak, child.memory_info().rss)
        elapsed = monotonic() - start
        deadline = monotonic() + 15
        while not list(root.glob('incident_*/incident.json')):
            if monotonic() >= deadline or proc.poll() is not None:
                raise RuntimeError('Recording failed to finalize')
            sleep(.05)
        path, = root.glob('incident_*')
        meta = json.loads((path / 'incident.json').read_text())
        ids, triggers = readback(path, topic)
        result = dict(hz=hz, string_bytes=size, sent=count, elapsed_s=round(elapsed, 3),
                      received=len(ids), trigger_count=triggers, queue_drops=meta['queue_drops'],
                      peak_sampled_rss_mib=round(peak/2**20, 1), ordered=ids == list(range(count)))
        print(json.dumps(result), flush=True)
        if not result['ordered'] or triggers != 1 or meta['queue_drops'] or meta['written'] != count+1:
            raise RuntimeError('Message loss, duplication or ordering failure')
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        proc.wait(timeout=15)
        node.destroy_node()


def rotation(root):
    raw = serialize_message(String(data='x'*1024))
    start = monotonic()
    for i in range(50):
        stamp = time_ns()
        writer = Capture(root / f'incident_{stamp}', {'/sample': 'std_msgs/msg/String'},
                         [], 2**20, 'load', stamp, policy=Policy(keep_last=5))
        for j in range(500):
            writer.submit('/sample', raw, stamp+j)
        writer.close()
        writer.thread.join(10)
        if writer.thread.is_alive() or writer.error or writer.rotation_failed or writer.written != 500:
            raise RuntimeError(writer.error or writer.rotation or 'Writer failed')
    remaining = list(root.glob('incident_*'))
    if len(remaining) != 5:
        raise RuntimeError('Rotation failed')
    print(json.dumps(dict(cycles=50, written=25000, retained=5, elapsed_s=round(monotonic()-start, 3))))


if __name__ == '__main__':
    if os.getenv('ROS_AUTOMATIC_DISCOVERY_RANGE') != 'LOCALHOST' or not os.getenv('ROS_DOMAIN_ID'):
        raise SystemExit('Set LOCALHOST discovery and a dedicated ROS_DOMAIN_ID')
    rclpy.init(args=[])
    try:
        with tempfile.TemporaryDirectory(prefix='blackbox-load-') as directory:
            base = Path(directory)
            traffic(base / 'rate', 1000, 1024)
            traffic(base / 'volume', 100, 256*1024)
            rotation(base / 'rotation')
    finally:
        rclpy.try_shutdown()
