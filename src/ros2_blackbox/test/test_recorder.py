from types import SimpleNamespace

import rclpy
import rosbag2_py as bag
from rclpy.serialization import deserialize_message, serialize_message
from std_msgs.msg import String
from std_srvs.srv import Trigger

from ros2_blackbox.command import Recorder
from ros2_blackbox.history import History


def test_budget():
    history = History(60, 5)
    history.add(1, '/a', b'abc', 0)
    history.add(2, '/b', b'def', 1)
    assert not history.add(3, '/a', b'123456', 2)
    assert history.size == 3
    assert history.items[0][1] == '/b'


def test_idle_expiry():
    history = History(10, 5)
    history.add(0, '/a', b'a', 1)
    history.prune(10)
    assert history.size == 1
    history.prune(11)
    assert history.size == 0


def test_incident(tmp_path, monkeypatch):
    now = 0
    monkeypatch.setattr('ros2_blackbox.recorder.monotonic', lambda: now)
    rclpy.init(args=[])
    node = Recorder(SimpleNamespace(before=60, after=15, mib=1, queue_mib=1, reliable=False, cooldown=0,
                                    timeout=[], rosout=None, estop=None, output=tmp_path,
                                    topics=['/demo:std_msgs/msg/String']))

    def send(value):
        node.receive('/demo', serialize_message(String(data=value)))

    try:
        send('expired')
        now = 61
        send('before')
        reply = node.trigger(None, Trigger.Response())
        assert reply.success
        assert not node.trigger(None, Trigger.Response()).success
        now = 70
        send('after')
        now = 77
        send('late')
        node.tick()
        node.finish()
        assert node.writer is None
        reader = bag.SequentialReader()
        reader.open(bag.StorageOptions(uri=reply.message, storage_id='mcap'),
                    bag.ConverterOptions('', ''))
        values = []
        while reader.has_next():
            topic, data, _ = reader.read_next()
            assert topic == '/demo'
            values.append(deserialize_message(data, String).data)
        assert values == ['before', 'after']
    finally:
        node.finish()
        node.destroy_node()
        rclpy.shutdown()
