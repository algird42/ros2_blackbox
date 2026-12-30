"""Offline analysis of completed Black Box recordings."""

from collections import Counter
from datetime import datetime, timezone
from html import escape
import json

import rosbag2_py as bag
from rcl_interfaces.msg import Log
from rclpy.serialization import deserialize_message

from .netdoctor import validate

SECOND = 10**9
LEVELS = {30: 'WARN', 40: 'ERROR', 50: 'FATAL'}


def metadata(path):
    info = json.loads((path / 'incident.json').read_text(encoding='utf-8'))
    if (not isinstance(info, dict) or not isinstance(info.get('reason'), str)
            or any(type(info.get(k)) is not int or info[k] < 0
                   for k in ('trigger_ns', 'written', 'queue_drops'))
            or info['trigger_ns'] >= 2**64):
        raise ValueError(f'Invalid incident metadata in {path}')
    return info


def utc(ns):
    return datetime.fromtimestamp(ns // SECOND, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def incidents(root):
    if not root.is_dir():
        raise ValueError(f'No recording directory at {root}')
    rows = []
    for path in root.glob('incident_*'):
        if not (path / 'incident.json').is_file():
            continue
        try:
            info = metadata(path)
        except (ValueError, OSError) as exc:
            print(f'Skipping {path.name} ({exc})')
            continue
        rows.append((info['trigger_ns'], path, info))
    for stamp, path, info in sorted(rows, reverse=True):
        print(f"{utc(stamp)}  {path.name}  {info['written']} messages  "
              f"{info['queue_drops']} drops  {info['reason']!r}")
    if not rows:
        print('No completed incidents')


class Activity:
    """Keep a common time grid across topics, doubling bin width as needed."""

    def __init__(self):
        self.width = SECOND // 10
        self.bins = {}
        self.totals = Counter()
        self.before = Counter()
        self.gaps = {}
        self.logs = Counter()
        self.first = {}
        self.last = {}
        self.left = self.right = 0

    def add(self, topic, offset):
        self.left = min(self.left, offset)
        self.right = max(self.right, offset)
        while self.right // self.width - self.left // self.width >= 120:
            self.width *= 2
            for key, counts in self.bins.items():
                merged = Counter()
                for index, count in counts.items():
                    merged[index // 2] += count
                self.bins[key] = merged
        if topic not in self.bins:
            self.bins[topic] = Counter()
        self.bins[topic][offset // self.width] += 1
        if offset < 0:
            self.before[topic] += 1
        if topic in self.last:
            gap = offset - self.last[topic]
            if gap >= 0 and gap > self.gaps.get(topic, (-1, 0))[0]:
                self.gaps[topic] = (gap, self.last[topic])
        self.first[topic] = min(self.first.get(topic, offset), offset)
        self.last[topic] = max(self.last.get(topic, offset), offset)
        self.totals[topic] += 1

    def chart(self, name):
        lo, hi = self.left // self.width, self.right // self.width + 1
        step = 900 / (hi - lo)
        counts = self.bins[name]
        peak = max(counts.values())
        bars = []
        for index, count in sorted(counts.items()):
            height = 64 * count / peak
            start = index * self.width / SECOND
            bars.append(f'<rect x="{(index-lo)*step:.2f}" y="{66-height:.2f}" '
                        f'width="{step*.91:.2f}" height="{height:.2f}">'
                        f'<title>{start:+.1f} s · {count} messages</title></rect>')
        return f"""
        <section><b>{escape(name)}</b> · {self.totals[name]:,} messages · peak {peak:,} per bin
        <svg viewBox="0 0 900 68" role="img" aria-label="Message counts per time bin">
        {''.join(bars)}<path d="M{-lo*step:.2f} 0v68" stroke="#d14523" stroke-width="3"/>
        </svg><footer><span>{lo*self.width/SECOND:+.1f} s</span>
        <span>{hi*self.width/SECOND:+.1f} s</span></footer></section>"""


def analyze(path, info):
    reader = bag.SequentialReader()
    reader.open(bag.StorageOptions(uri=str(path), storage_id='mcap'),
                bag.ConverterOptions('', ''))
    activity = Activity()
    events = [(0, 'TRIGGER', info['reason'])]
    skipped = 0
    try:
        logs = any(t.name == '/rosout' and t.type == 'rcl_interfaces/msg/Log'
                   for t in reader.get_all_topics_and_types())
        while reader.has_next():
            topic, raw, stamp = reader.read_next()
            offset = stamp - info['trigger_ns']
            activity.add(topic, offset)
            if logs and topic == '/rosout':
                log = deserialize_message(raw, Log)
                if log.level >= Log.WARN:
                    activity.logs[LEVELS.get(log.level, str(log.level))] += 1
                    if len(events) <= 200:
                        events.append((offset, LEVELS.get(log.level, str(log.level)),
                                       f'{log.name} · {log.msg}'))
                    else:
                        skipped += 1
    finally:
        reader.close()
    for topic, count in activity.totals.items():
        if count == 1:
            events.append((activity.first[topic], 'ONLY', topic))
        else:
            events.append((activity.first[topic], 'FIRST', topic))
            events.append((activity.last[topic], 'LAST', topic))
    return activity, sorted(events, key=lambda e: e[0]), skipped


STYLE = """
body{margin:3rem auto;padding:0 5%;max-width:960px;background:#f2f5f7;color:#172f42;
font:16px/1.55 system-ui;overflow-wrap:anywhere}
header,section,table{background:white;border:1px solid #dce4e9;border-radius:12px}
header,section{padding:1.3rem;margin:1rem 0}h1{margin:.25rem 0;line-height:1.2}
h2{margin:2rem 0 .25rem}strong{color:#b2351c}small,b{color:#006960}
svg{display:block;width:100%;fill:#008578;background:#f4f8fa;margin-top:1rem}
footer{display:flex;justify-content:space-between;color:#476175}
table{width:100%;border-spacing:0;text-align:left}td,th{padding:.65rem;border-bottom:1px solid #eee}
td:first-child{white-space:nowrap;font:14px monospace}tr.trigger{background:#fff0e9}
@media(max-width:550px){td,th{padding:.3rem}body{font-size:14px}}
"""


def resource_section(info):
    if 'resources' not in info:
        return ''
    section = '<h2>Host resources</h2>'
    data = info['resources']
    if not isinstance(data, dict) or not isinstance(data.get('samples'), list):
        return section + '<p>Invalid resource data.</p>'
    samples = [(s['stamp_ns'] - info['trigger_ns'], s) for s in data['samples']
               if isinstance(s, dict) and type(s.get('stamp_ns')) is int
               and 0 <= s['stamp_ns'] < 2**64]
    if not samples:
        return section + '<p>No samples in this window.</p>'
    limits = data.get('limits', {})
    offsets = [0] + [t for t, _ in samples]
    left, right = min(offsets), max(offsets)
    if left == right:
        left, right = -SECOND, SECOND

    def x(t):
        return 5 + 890 * (t - left) / (right - left)

    section += ('Usage from 0 to 100%. Red marks the trigger. '
                'Dashed lines show configured thresholds.')
    for key, title in [('cpu', 'CPU'), ('ram', 'RAM'), ('disk', 'Recording filesystem')]:
        points = [(t, s[key]) for t, s in samples
                  if type(s.get(key)) in (float, int) and 0 <= s[key] <= 100]
        if not points:
            section += f'<section>{title} unavailable</section>'
            continue
        peak = max(v for _, v in points)
        section += f'<section><b>{title}</b> · peak {peak:g}%'
        if key == 'disk':
            free = [s['free_bytes'] for _, s in samples
                    if type(s.get('free_bytes')) is int and 0 <= s['free_bytes'] < 2**64]
            if free:
                section += f' · minimum free {min(free)/2**30:.2f} GiB'
        limit = limits.get(key) if isinstance(limits, dict) else None
        threshold = ''
        if type(limit) in (float, int) and 0 < limit <= 100:
            section += f' · threshold {limit:g}%'
            threshold = f'<path d="M5 {105-limit}h890" stroke="#985a10" stroke-dasharray="6 4"/>'
        section += (f'<svg viewBox="0 0 900 110" role="img" aria-label="{title} usage">'
                    f'{threshold}<path d="M{x(0):.2f} 5v100" stroke="#d14523" stroke-width="2"/>')
        dots, line = [], []
        previous = None
        for t, value in points:
            px, py = x(t), 105 - value
            op = 'L' if previous is not None and 0 <= t-previous < 1.8*SECOND else 'M'
            line.append(f'{op}{px:.2f} {py:.2f}')
            dots.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3">'
                        f'<title>{t/SECOND:+.2f} s · {value:g}%</title></circle>')
            previous = t
        section += (f'<path d="{" ".join(line)}" fill="none" stroke="#008578" stroke-width="2"/>'
                    f'{"".join(dots)}</svg><footer><span>{left/SECOND:+.2f} s</span>'
                    f'<span>{right/SECOND:+.2f} s</span></footer></section>')
    return section


def network_section(info):
    if 'netdoctor' not in info:
        return ''
    section = '<h2>Network Doctor</h2>'
    result = info['netdoctor']
    if not isinstance(result, dict) or result.get('status') != 'ok':
        status = result.get('status') if isinstance(result, dict) else None
        return section + f'<p>Local diagnostics unavailable ({escape(str(status))}).</p>'
    data = result.get('snapshot')
    try:
        validate(data)
    except ValueError:
        return section + '<p>Invalid network snapshot.</p>'
    links = data.get('interfaces_up')
    active = 'unknown' if links is None else (', '.join(links) or 'none')
    started = result.get('started_ns')
    timing = ''
    if type(started) is int and 0 <= started < 2**64:
        offset = (started - info['trigger_ns']) / SECOND
        timing = f' · started {offset:+.3f} s from trigger'
    rows = ''.join(
        f"<tr><td>{escape(f['level'])}</td><td>{escape(f['code'])}</td>"
        f"<td>{escape(f['message'])}</td></tr>" for f in data['findings'])
    findings = ('<table><thead><tr><th>Level</th><th>Code</th><th>Finding</th></tr>'
                f'</thead><tbody>{rows}</tbody></table>' if rows else '<p>No local findings.</p>')
    return (section + f'<section>Local snapshot{timing}<br>'
            f"RMW <b>{escape(data['rmw'])}</b> · domain {escape(data['domain_id'])}"
            f" · discovery {escape(data['discovery_range'])}<br>"
            f'Interfaces up: {escape(active)}</section>' + findings)


def topic_stats(activity):
    stats = {}
    for topic in sorted(activity.totals):
        count = activity.totals[topic]
        first, last = activity.first[topic], activity.last[topic]
        gap = activity.gaps.get(topic)
        stats[topic] = dict(
            messages=count, before=activity.before[topic],
            at_or_after=count - activity.before[topic],
            first_s=first / SECOND, last_s=last / SECOND,
            mean_hz=(count - 1) * SECOND / (last - first) if last > first else None,
            max_gap_s=gap[0] / SECOND if gap else None,
            gap_start_s=gap[1] / SECOND if gap else None)
    return stats


def timing(row):
    if row['max_gap_s'] is None:
        return 'n/a', 'n/a'
    rate = f"{row['mean_hz']:.3f}" if row['mean_hz'] is not None else 'n/a'
    gap = f"{row['max_gap_s']:.6f} s at {row['gap_start_s']:+.6f} s"
    return rate, gap


def summary(path, as_json):
    info = metadata(path)
    activity, events, skipped = analyze(path, info)
    total = sum(activity.totals.values())
    topics = topic_stats(activity)
    warnings = []
    if total != info['written']:
        warnings.append(f"Count mismatch. Metadata lists {info['written']} messages.")
    if info['queue_drops']:
        warnings.append(f"Recorder dropped {info['queue_drops']} live messages.")
    if not total:
        warnings.append('No recorded messages.')
    if as_json:
        result = dict(reason=info['reason'], trigger_ns=info['trigger_ns'], messages=total,
                      written=info['written'], queue_drops=info['queue_drops'], warnings=warnings,
                      topics=topics, logs=activity.logs, omitted_logs=skipped,
                      events=[dict(offset_s=t / SECOND, level=level, detail=text)
                              for t, level, text in events])
        print(json.dumps(result, indent=2))
        return
    print(f"{utc(info['trigger_ns'])}  {info['reason']!r}  {total} messages")
    for warning in warnings:
        print(f'WARNING  {warning}')
    for name, row in topics.items():
        rate, gap = timing(row)
        print(f"{name}  {row['before']} before / {row['at_or_after']} at or after  "
              f"{rate} Hz  max gap {gap}  range {row['first_s']:+.6f}..{row['last_s']:+.6f} s")
    print('Log counts', dict(activity.logs))
    for t, level, text in events:
        if level not in ('FIRST', 'LAST', 'ONLY'):
            print(f'{t/SECOND:+.6f} s  {level}  {text!r}')
    if skipped:
        print(f'{skipped} additional log events omitted')


def timing_section(activity):
    rows = []
    for name, row in topic_stats(activity).items():
        rate, gap = timing(row)
        rows.append(f"<tr><td>{escape(name)}</td><td>{row['before']}</td>"
                    f"<td>{row['at_or_after']}</td><td>{rate}</td><td>{gap}</td></tr>")
    if not rows:
        return ''
    return ('<h2>Message timing</h2>Gaps use consecutive receive timestamps. '
            'Times are relative to the trigger.<div style="overflow:auto"><table>'
            '<thead><tr><th>Topic</th><th>Before</th><th>At or after</th>'
            '<th>Mean Hz</th><th>Longest gap and start</th></tr></thead>'
            '<tbody>' + ''.join(rows) + '</tbody></table></div>')


def render(path):
    info = metadata(path)
    activity, events, skipped = analyze(path, info)
    total = sum(activity.totals.values())
    warning = ''
    if total != info['written']:
        warning = f"<strong>Count mismatch. Metadata lists {info['written']} messages.</strong>"
    charts = ''.join(activity.chart(name) for name in sorted(activity.bins))
    rows = ''.join(
        f'<tr class="{level.lower()}"><td>{offset/SECOND:+.6f}</td>'
        f'<td>{level}</td><td>{escape(detail)}</td></tr>'
        for offset, level, detail in events)
    note = f'<p>{skipped} additional log events omitted.</p>' if skipped else ''
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Black Box · {escape(path.name)}</title><style>{STYLE}</style>
    <header><small>ROS 2 BLACK BOX / {escape(path.name)}</small>
    <h1>{escape(info['reason'])}</h1>{utc(info['trigger_ns'])}
    <p>{total:,} messages · {len(activity.bins)} active topics ·
    <strong>{info['queue_drops']:,} live queue drops</strong></p>{warning}</header>
    {timing_section(activity)}
    {resource_section(info)}
    {network_section(info)}
    <h2>Topic activity</h2>Messages per {activity.width/SECOND:g} s bin.
    Each chart uses its own peak. <strong>Red marks the trigger.</strong>
    {charts or '<p>No recorded messages.</p>'}
    <h2>Event timeline</h2>Receive time relative to trigger · /rosout WARN and above
    <table><thead><tr><th>Seconds</th><th>Event</th><th>Detail</th></tr></thead>
    <tbody>{rows}</tbody></table>{note}</html>"""


def report(path, output):
    target = output or path / 'report.html'
    if target.suffix.lower() != '.html':
        raise ValueError('Choose an .html output file')
    html = render(path)
    with target.open('x', encoding='utf-8') as stream:
        stream.write(html)
    print(target.resolve())
