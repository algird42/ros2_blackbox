# Release review · 1.0.0

## Scope and decisions

Local functional review of the recorder, archive, configuration, reports,
replay and deployment on Ubuntu 24.04 x86-64, Python 3.12, ROS 2 Jazzy and
Fast DDS. The package and Docker build passed 79 automated tests. The
isolated runtime container recorded ten demo messages, generated JSON and
HTML, previewed remapped playback and stopped cleanly.

| Area | Finding and regression coverage |
| --- | --- |
| Finalization | A writer close alone did not establish that the bag was readable. Check for nonempty ROS metadata, MCAP boundary markers and the message count reported by the reopened MCAP. A truncated footer or inconsistent count now leaves the recording incomplete and skips retention. |
| Backpressure | A log or Boolean trigger larger than history could disappear silently. Attempt the live queue once, preserving its byte limit and counting overflow. |
| Error handling | Alternating successful and degraded recordings could throw an rclpy severity exception. Use separate logging call sites. Test successive recordings with and without drops. |
| Archive | Tests cover dry run, pinning, age, size, counts, lock contention, changed files and unrecognized entries. Rotation stays off by default. |
| Configuration and replay | Tests cover profile loading, invalid parameters, CLI precedence, replay windows, remapping and dry runs. Use an isolated test domain for actual playback. |
| In-place upgrades | Older colcon installations can contain multiple egg-info directories. The CLI reports the loaded module version and the test script compares it to both package manifests. |
| Compatibility | Rendered 14 saved test incidents from versions 0.2, 0.4, 0.5, 0.6 and 0.7. All reported counts matched. |

## Load results

Three repetitions per workload. [Raw measurements](load-results.json)
contain the per-run counters. Each DDS test used a separate publisher and
recorder process, reliable subscriptions, a six-second numbered String
stream, a Boolean trigger halfway through, ten seconds of history and a
five-second post-trigger window. The reader checked each sequence number in
order and counted the trigger separately.

| Target rate | Payload per message | Sent / read back across runs | Queue drops | Highest sampled recorder RSS |
| --- | --- | --- | --- | --- |
| 1,000 Hz | 1 KiB | 18,000 / 18,000 | 0 | 86.3 MiB |
| 100 Hz | 256 KiB | 1,800 / 1,800 | 0 | 210.7 MiB |

All six trigger messages were present exactly once. The larger workload
targeted 25 MiB/s of string data before serialization overhead. Resident
memory was sampled at approximately 10 Hz during publication only.

A separate writer test submitted 500 messages per incident for 50 cycles per
run. Across 150 cycles the writer recorded 75,000 messages. Each run ended
with five incidents under a five-recording policy. The test uses temporary
local storage and includes filesystem caching.

## Reproduce

Use a dedicated domain without other ROS processes. Set aside at least
512 MiB in the temporary directory. The script removes its own temporary
recordings after each run.

```bash
bash scripts/test.bash
source /opt/ros/jazzy/setup.bash
source install/local_setup.bash
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_DOMAIN_ID=87
for run in 1 2 3; do
  /usr/bin/python3 scripts/load_test.py > "/tmp/blackbox-load-$run.jsonl" || exit 1
done
```

## Limits

Short localhost runs do not predict sustained robot, Wi-Fi, best-effort DDS
or slow storage performance. The default sensor QoS is best effort. Payload
budgets exclude object overhead and middleware buffers. MCAP checks do not
verify every payload or guarantee durability after sudden power loss. Monitor
free space and keep backups of pinned incidents. No physical robot, power-cut
or endurance testing was performed.
