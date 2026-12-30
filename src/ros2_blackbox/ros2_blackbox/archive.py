"""Retention for completed, single-file Black Box recordings."""

from argparse import ArgumentTypeError
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import stat
from time import time_ns

from .report import metadata, utc


MIB = 1024**2
DAY = 86400 * 10**9
PIN = '.blackbox-pin'


@dataclass(frozen=True)
class Policy:
    keep_last: int = None
    max_mib: int = None
    max_days: int = None

    @classmethod
    def from_args(cls, args):
        values = [getattr(args, k, None) for k in ('keep_last', 'max_mib', 'max_days')]
        return cls(*values) if any(values) else None


@dataclass(frozen=True)
class Entry:
    path: Path
    stamp: int
    size: int
    pinned: bool
    files: tuple
    identity: tuple


@contextmanager
def locked(root):
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def inspect(path):
    if not re.fullmatch(r'incident_[0-9]{1,20}', path.name):
        raise ValueError('Invalid incident name')
    directory = path.lstat()
    if not stat.S_ISDIR(directory.st_mode) or path.is_mount():
        raise ValueError('Expected a local recording directory')
    required = {'incident.json', 'metadata.yaml', path.name + '_0.mcap'}
    files = []
    size = 0
    for child in path.iterdir():
        item = child.lstat()
        if (child.name not in required | {PIN, 'report.html'}
                or not stat.S_ISREG(item.st_mode) or item.st_nlink != 1
                or (child.name == PIN and item.st_size)
                or (child.name in required and not item.st_size)):
            raise ValueError('Unexpected or incomplete file')
        size += item.st_size
        files.append((child.name, item.st_ino, item.st_size, item.st_mtime_ns))
    names = {row[0] for row in files}
    if not required <= names:
        raise ValueError('Incomplete incident')
    magic = b'\x89MCAP0\r\n'
    with (path / (path.name + '_0.mcap')).open('rb') as bag:
        if bag.read(8) != magic or bag.seek(-8, os.SEEK_END) < 8 or bag.read(8) != magic:
            raise ValueError('Incomplete MCAP')
    stamp = metadata(path)['trigger_ns']
    if path.name != f'incident_{stamp}':
        raise ValueError('Directory and trigger do not match')
    return Entry(path, stamp, size, PIN in names, tuple(sorted(files)),
                 (directory.st_dev, directory.st_ino))


def scan(root):
    entries, skipped = [], []
    for path in root.iterdir():
        if path.name.startswith('incident_'):
            try:
                entries.append(inspect(path))
            except (OSError, ValueError, RecursionError):
                skipped.append(path.name)
    return sorted(entries, key=lambda row: row.stamp), skipped


def plan(entries, policy, now, current=None):
    remaining = len(entries)
    size = sum(e.size for e in entries)
    cutoff = now - policy.max_days * DAY if policy.max_days else None
    selected = []
    blocked = False
    for entry in entries:
        expired = cutoff is not None and entry.stamp < cutoff
        if entry.pinned or entry == entries[-1] or entry.path == current:
            blocked |= expired
            continue
        if (expired or (policy.keep_last and remaining > policy.keep_last)
                or (policy.max_mib and size > policy.max_mib * MIB)):
            selected.append(entry)
            remaining -= 1
            size -= entry.size
    blocked |= bool((policy.keep_last and remaining > policy.keep_last)
                    or (policy.max_mib and size > policy.max_mib * MIB))
    return selected, blocked


def remove(entry):
    if entry.pinned or inspect(entry.path) != entry:
        raise ValueError('Incident changed since scan')
    fd = os.open(entry.path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        directory = os.fstat(fd)
        if (directory.st_dev, directory.st_ino) != entry.identity or PIN in os.listdir(fd):
            raise ValueError('Incident changed during rotation')
        # Never recurse into a directory or remove unrecognized files.
        for name, *_ in entry.files:
            os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)
    entry.path.rmdir()


def rotate(root, policy, apply=False, current=None):
    if policy is None:
        raise ValueError('Specify --keep-last, --max-mib or --max-days')
    with locked(root):
        entries, skipped = scan(root)
        if current is not None and not any(e.path == current for e in entries):
            raise ValueError('New recording was not verified, rotation skipped')
        selected, blocked = plan(entries, policy, time_ns(), current)
        for entry in selected:
            if current is None:
                print('Removing' if apply else 'Would remove', entry.path.name, entry.size, 'bytes')
            if apply:
                remove(entry)
        action = 'removed' if apply else 'preview'
        size = sum(e.size for e in selected)
        result = f'{action} {len(selected)} incidents ({size} bytes), skipped={len(skipped)}'
        if blocked:
            result += ', protected incidents prevent meeting limits'
        return result


def positive(value):
    number = int(value)
    if number < 1:
        raise ArgumentTypeError('Expected a positive integer')
    return number


def add_limits(parser):
    group = parser.add_argument_group('Archive rotation (oldest first)')
    group.add_argument('--keep-last', type=positive, help='Maximum incident count')
    group.add_argument('--max-mib', type=positive, help='Maximum archive size in MiB')
    group.add_argument('--max-days', type=positive, help='Maximum incident age in days')


def add_commands(commands):
    archive = commands.add_parser('archive', help='Manage saved incidents')
    actions = archive.add_subparsers(dest='operation', required=True)
    for name in ('list', 'pin', 'unpin', 'prune'):
        parser = actions.add_parser(name)
        parser.add_argument('--root', type=Path, default=Path.home() / '.ros/blackbox')
        if name in ('pin', 'unpin'):
            parser.add_argument('name', help='Incident directory name')
        elif name == 'prune':
            add_limits(parser)
            parser.add_argument('--apply', action='store_true',
                                help='Permanently delete selected incidents')


def run(args):
    root = args.root.expanduser().absolute()
    if args.operation == 'prune':
        print(rotate(root, Policy.from_args(args), args.apply))
        return
    with locked(root):
        if args.operation == 'list':
            entries, skipped = scan(root)
            for entry in reversed(entries):
                print(utc(entry.stamp), entry.path.name, entry.size, 'bytes',
                      'PINNED' if entry.pinned else '')
            for name in skipped:
                print(f'Skipped {name!r}')
            print(f'{len(entries)} incidents, {sum(e.size for e in entries)} bytes')
            return
        if Path(args.name).name != args.name:
            raise ValueError('Specify a directory name within the archive')
        entry = inspect(root / args.name)
        marker = entry.path / PIN
        if args.operation == 'pin' and not entry.pinned:
            marker.touch(exist_ok=False)
        elif args.operation == 'unpin' and entry.pinned:
            marker.unlink()
        print(entry.path.name, 'pinned' if args.operation == 'pin' else 'unpinned')
