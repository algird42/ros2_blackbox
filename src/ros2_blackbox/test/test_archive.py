from argparse import ArgumentTypeError
from dataclasses import replace
from types import SimpleNamespace

import pytest
from rclpy.serialization import serialize_message
from std_msgs.msg import String

from ros2_blackbox import archive
from ros2_blackbox.archive import DAY, MIB, PIN, Policy, plan, rotate, scan
from ros2_blackbox.capture import Capture
from ros2_blackbox.report import render


def record(root, stamp, policy=None):
    path = root / f'incident_{stamp}'
    data = serialize_message(String(data='test'))
    writer = Capture(path, {'/demo': 'std_msgs/msg/String'}, [(0, '/demo', data, stamp)],
                     1024, 'manual', stamp, policy=policy)
    writer.close()
    writer.thread.join(5)
    assert not writer.thread.is_alive() and not writer.error
    return writer


def command(root, operation, path):
    archive.run(SimpleNamespace(root=root, operation=operation, name=path.name))


def test_preview_pin_and_apply(tmp_path, capsys):
    old, middle, newest = [record(tmp_path, i).path for i in (1, 2, 3)]
    command(tmp_path, 'pin', old)
    command(tmp_path, 'list', old)
    assert 'PINNED' in capsys.readouterr().out
    policy = Policy(keep_last=1)
    assert 'protected' in rotate(tmp_path, policy)
    assert 'Would remove incident_2' in capsys.readouterr().out
    assert middle.exists()
    rotate(tmp_path, policy, apply=True)
    assert old.exists() and newest.exists() and not middle.exists()
    command(tmp_path, 'unpin', old)
    rotate(tmp_path, policy, apply=True)
    assert not old.exists() and newest.exists()
    assert 'manual' in render(newest)


def test_age_size_and_combined(tmp_path):
    for stamp in (DAY, 2*DAY, 3*DAY, 4*DAY):
        record(tmp_path, stamp)
    entries = [replace(e, size=MIB) for e in scan(tmp_path)[0]]
    assert plan(entries, Policy(max_days=2), 4*DAY) == (entries[:1], False)
    assert plan(entries, Policy(max_mib=2), 4*DAY) == (entries[:2], False)
    assert plan(entries, Policy(3, 2, 1), 4*DAY) == (entries[:2], False)
    assert plan(entries, Policy(max_days=1), 8*DAY) == (entries[:3], True)
    assert plan(entries, Policy(1), 4*DAY, entries[0].path) == (entries[1:3], True)


def test_automatic_rotation(tmp_path):
    old = record(tmp_path, 10).path
    pinned = record(tmp_path, 20).path
    command(tmp_path, 'pin', pinned)
    writer = record(tmp_path, 30, Policy(keep_last=2))
    assert 'removed 1' in writer.rotation
    assert not old.exists() and pinned.exists() and writer.path.exists()
    assert 'manual' in render(writer.path)


def test_busy_archive_does_not_fail_capture(tmp_path):
    old = record(tmp_path, 1)
    with archive.locked(tmp_path):
        writer = record(tmp_path, 2, Policy(1))
    assert writer.rotation_failed and not writer.error
    assert old.path.exists() and 'manual' in render(writer.path)


def test_skip_unrecognized_and_partial(tmp_path):
    paths = [record(tmp_path, i).path for i in range(1, 8)]
    (paths[0] / 'notes.txt').write_text('keep')
    (paths[1] / 'incident.json').write_text('{}')
    (paths[2] / 'report.html').symlink_to(paths[0] / 'notes.txt')
    (paths[3] / 'metadata.yaml').unlink()
    (paths[4] / 'incident_5_0.mcap').write_bytes(b'broken')
    (paths[5] / PIN).write_text('not a marker')
    (tmp_path / 'incident_8').symlink_to(paths[6])
    entries, skipped = scan(tmp_path)
    assert len(skipped) == 7 and len(entries) == 1
    rotate(tmp_path, Policy(1), apply=True)
    assert all(p.exists() for p in paths)
    assert (paths[0] / 'notes.txt').read_text() == 'keep'


def test_recheck_before_delete(tmp_path):
    path = record(tmp_path, 1).path
    entry = archive.inspect(path)
    (path / PIN).touch()
    with pytest.raises(ValueError):
        archive.remove(entry)
    assert path.exists()


def test_reject_unsafe_inputs(tmp_path):
    with pytest.raises(ValueError):
        rotate(tmp_path, None, apply=True)
    with pytest.raises(ArgumentTypeError):
        archive.positive('0')
    with pytest.raises(ValueError):
        archive.run(SimpleNamespace(root=tmp_path, operation='pin', name='../incident_1'))


def test_size_includes_report_and_age_uses_stamp(tmp_path, monkeypatch):
    first, second, third = [record(tmp_path, i * DAY).path for i in (1, 2, 3)]
    (first / 'report.html').write_bytes(b'x' * MIB)
    rotate(tmp_path, Policy(max_mib=1), apply=True)
    assert not first.exists() and second.exists() and third.exists()
    monkeypatch.setattr(archive, 'time_ns', lambda: 4 * DAY)
    rotate(tmp_path, Policy(max_days=1), apply=True)
    assert not second.exists() and third.exists()
