# ROS 2 Black Box

Save recent ROS 2 messages and a short interval after a manual or automatic trigger to an
MCAP bag. The recorder stays armed for the next incident.

## Stable release 1.0.0

[Release notes](CHANGELOG.md) · [Audit and load tests](docs/release-audit.md)

```bash
ros2 blackbox --version
docker pull ghcr.io/algird42/ros2_blackbox:v1.0.0
```

## Deployment

[Docker, user systemd service and CI/CD](deploy/README.md) covers the
Jazzy image, persistent storage, service configuration and tagged releases.
[GitHub Actions runs](https://github.com/algird42/ros2_blackbox/actions/workflows/jazzy.yml)

## Quick start

Use Ubuntu 24.04 with ROS 2 Jazzy, colcon, rosdep and system Python.
From the repository root in Bash:

```bash
source /opt/ros/jazzy/setup.bash
rosdep install --from-paths src --ignore-src -y
colcon build
source install/local_setup.bash
ros2 blackbox start /demo:std_msgs/msg/String --before 60 --after 15 --mib 128
```

In a second terminal at the same path, run a demo publisher and trigger a capture:

```bash
source /opt/ros/jazzy/setup.bash
source install/local_setup.bash
ros2 topic pub /demo std_msgs/msg/String "{data: hello}" -r 5 --times 150 &
sleep 5
ros2 blackbox status
ros2 blackbox trigger
wait
ros2 blackbox status
```

The trigger prints the incident directory. Wait for the recorder to log
`Saved` before running `ros2 bag info <incident-directory>`.
Use `--output PATH` to change the default directory `~/.ros/blackbox`.
Keep recordings private if topics carry sensitive data.

## Incident analysis and replay

Use a completed incident directory from `ros2 blackbox incidents`. Replace the
example path below. Pin important recordings before reviewing them if archive
rotation is enabled.

```bash
bag=~/.ros/blackbox/incident_1798649982918730436
ros2 blackbox analyze "$bag"
ros2 blackbox analyze "$bag" --json > analysis.json
ros2 blackbox report "$bag" --output timing.html
```

Analysis runs offline in one pass. Each topic shows counts before and at or
after the trigger, first and last receive times, mean frequency and the largest
gap between consecutive messages. Times are seconds relative to the trigger.
Mean frequency is (count − 1) divided by the span from first to last message.
Undefined measurements appear as n/a or JSON null. The gap excludes silence
outside the recorded samples and by itself cannot establish packet loss.

The summary flags metadata count mismatches and live queue drops. It counts
all recorded WARN, ERROR and FATAL events and includes up to 200 log entries
in the timeline. Review log text before sharing. The HTML report includes the
same per-topic timing table alongside resource and network diagnostics.

### Replay on a test ROS graph

Use a test domain with no robot controllers. Start subscribers first and source
any custom message packages. Recorded topics are remapped under
`/blackbox/replay`, so a recorded `/demo` becomes `/blackbox/replay/demo`.
Playback uses the current ROS domain and can reach subscribers on that graph.
Preview the rosbag2 command without publishing:

```bash
ros2 blackbox replay "$bag" --dry-run
ros2 blackbox replay "$bag" --topic /demo --rate 0.5 --from -2 --duration 1
```

The second example needs a bag containing /demo. It plays one second of
recorded time starting two seconds before the trigger at half speed.

- Omit `--from` to start at the first message. Use `--from 0` to start at
  the trigger. Windows are clipped to the recorded span. An empty window
  for a selected topic can produce no messages.
- Repeat `--topic` to filter. By default all topics with messages are replayed.
  Use `--loop` to repeat until Ctrl+C. No simulated clock is generated.
- The default `--delay 3` gives DDS time to discover subscribers. Increase
  it for slow discovery. Delivery also depends on subscriber QoS.
- Replay uses Jazzy's `ros2 bag play`. It does not recreate the original
  robot, change the stored bag or start an incident recorder.

## YAML settings and robot profiles

Use a built-in profile as a starting point. Check topic names, message types,
rates and QoS against your robot before deployment. Profiles do not enable
archive rotation. The robot profiles include /rosout ERROR and FATAL triggers.

| Profile | Topics | Silence trigger |
| --- | --- | --- |
| `mobile` | /scan (LaserScan), /odom (Odometry) | 1.5 s and 1 s |
| `arm` | /joint_states (JointState) | 0.5 s |
| `drone` | /imu/data (Imu), /fix (NavSatFix) | 0.5 s on /imu/data |
| `demo` | /demo (String) | 2 s |

List profiles, export one, or validate the effective configuration offline:

```bash
ros2 blackbox profiles
ros2 blackbox profiles mobile > mobile.yaml
ros2 blackbox start --config mobile.yaml --after 5 --print-config
ros2 blackbox start --profile demo
```

The last command starts recording. Use the quick-start publisher in another
terminal to exercise the silence trigger. For a custom robot, save the
following as `robot.yaml` and adjust the settings:

```yaml
profile: mobile
before: 45
after: 10
queue_mib: 96
timeout:
  /scan: 2.0
  /odom: 1.5
cpu: 95
ram: 90
netdoctor: false
output: ~/.ros/blackbox
```

```bash
ros2 blackbox start --config robot.yaml --print-config
ros2 blackbox start --config robot.yaml --after 5 --no-rotation
```

- Precedence from lowest to highest is built-in defaults, one base profile,
  YAML overrides, explicit CLI options. `--profile` selects the base instead
  of the YAML `profile` field. Standalone files can omit `profile` and set
  `topics` to a mapping such as `{"/demo": "std_msgs/msg/String"}`.
- Each layer replaces entire `topics` and `timeout` mappings when supplied.
  When changing topics, also update inherited timeouts or clear them with
  `timeout: {}`. Optional triggers like `rosout` can be reset with `null`.
- YAML keys use underscores for CLI hyphens, e.g. `queue_mib`, `keep_last`,
  `max_mib` and `max_days`. Archive limits enable permanent deletion.
  Review files before starting. `--no-rotation` disables all archive limits.
  Use `--no-reliable` and `--no-netdoctor` to override enabled flags.
- `--print-config` validates and prints reusable YAML without creating a
  recorder or writing bags. Source message packages first. Unknown settings,
  duplicate YAML keys, missing message types and invalid limits are rejected.
  Relative output paths use the recorder's working directory.

## Archive management and rotation

Automatic deletion is **off by default**. Preview a policy before enabling it.
Archive commands work offline. Use `--root PATH` after the operation name for
a custom archive. The default is `~/.ros/blackbox`.

```bash
ros2 blackbox archive list
ros2 blackbox archive pin incident_1798649982918730436
ros2 blackbox archive prune --keep-last 50 --max-mib 10240 --max-days 30
```

Replace the example name with one from the list. Use `archive unpin NAME` to
remove protection. A pin is an empty `.blackbox-pin` file inside the incident.
The preview prints candidate names and logical file sizes. Adding `--apply`
to the prune command recalculates the selection and permanently deletes it,
including the default HTML report. The selection can change between runs.

To enable automatic rotation after each successful capture, pass one or more
limits to the recorder. This affects **all eligible incidents in the output
directory**, including those saved before this session.

```bash
ros2 blackbox start /demo:std_msgs/msg/String --keep-last 50 --max-mib 10240 --max-days 30
```

- Limits are positive integers. Age uses trigger time and 24-hour days.
  The oldest eligible recordings go first until all limits are satisfied.
  Size includes the MCAP, metadata and default report. It is independent of
  the in-memory history budget (`--mib`).
- Pinned incidents and the newest valid incident count toward limits but
  are always protected. Automatic rotation also protects the just-saved bag.
  If limits cannot be met, the summary says so. Check `ros2 blackbox status`.
- Only standard single-MCAP Black Box directories with matching incident
  metadata are managed. Incomplete directories, links, multi-file bags and
  directories with extra files (including custom report names) are skipped
  and excluded from totals. Check skipped names with `archive list`.
- Rotation runs after writing, so reserve space for the next capture. A busy
  archive or cleanup error leaves the new recording intact. Archive operations
  use an advisory directory lock. Pin recordings before external playback
  or analysis and avoid editing the directory during cleanup.

## Host resource monitoring

The recorder samples host CPU, RAM and disk space approximately once per
second on a background thread. Use `ros2 blackbox status` for current readings.
The first CPU value is unavailable until there is a baseline. Missing readings
appear as `n/a`, and status marks readings older than three seconds as stale.

- CPU measures utilization across all logical CPUs. RAM is the percentage
  of physical memory in use as reported by psutil.
- Disk measures space used on the filesystem containing the output directory,
  plus free GiB available to the user. Before the directory exists, Black Box
  checks its nearest existing parent. This metric does not measure I/O speed.
- Every incident includes samples and limits in `incident.json` under
  `resources`. The HTML report plots percentages, peak usage, configured
  thresholds and minimum free space. Each side of the trigger retains at most
  the latest 3,600 samples within the selected recording window.

Automatic resource triggers are off by default. Enable any combination:

```bash
ros2 blackbox start /demo:std_msgs/msg/String --cpu 95 --ram 90 --disk 90
```

Each option accepts a percentage greater than zero and at most 100. A first
reading at or above the limit triggers immediately. A subsequent reading below
the limit rearms that rule. Missing data does not rearm it. Crossings during
another capture, flushing or cooldown are suppressed. Simultaneous crossings
share one incident. Choose a disk threshold that leaves enough space to write
the bag. The disk trigger alone never deletes recordings.

## Network Doctor integration

With [ROS 2 Network Doctor](https://github.com/algird42/ros2_netdoctor)
1.0.0 built in a separate workspace, source both overlays in the recorder
terminal. From the Black Box root, replace the example path below.

```bash
source /opt/ros/jazzy/setup.bash
source /path/to/ros2_netdoctor/install/local_setup.bash
source install/local_setup.bash
ros2 netdoctor local --json
ros2 blackbox start /demo:std_msgs/msg/String --timeout /demo=2 --netdoctor
```

Publish the demo messages from the quick start and let the publisher stop.
After two seconds of silence the recorder starts an incident. Manual and
automatic triggers both launch one local check per incident. Run
`ros2 blackbox report <incident-directory>` after the recorder logs `Saved`.

- The optional flag runs `ros2 netdoctor local --json` alongside MCAP writing.
  It performs no peer probes. The snapshot describes the recorder host shortly
  after the trigger. It cannot establish the cause of a network outage.
- Black Box saves the result under `netdoctor` in `incident.json`. The HTML
  report includes the check start offset, middleware, domain, discovery range,
  active interface names and findings. Offline analysis needs no Network Doctor
  installation. Address display is disabled. Review network details before sharing.
- The status `netdoctor=ok` means a valid snapshot was received, including
  snapshots with FAIL findings. Other states are `unavailable`, `timeout` and
  `invalid response`. The subprocess timeout is eight seconds. Finalization waits
  for the check, but a failed check does not invalidate the bag.
- Omit the flag to keep network diagnostics off. Existing incidents without
  diagnostic metadata still render normally.

## Offline reports

List finished recordings, then pass one incident directory to the report command.
Both commands run without a ROS daemon or an active recorder. Source the workspace
first. For example, replace the sample incident ID with one from the list.

```bash
ros2 blackbox incidents
ros2 blackbox report ~/.ros/blackbox/incident_1798649982918730436
```

For a custom recording directory use `ros2 blackbox incidents --root /path/to/bags`.
The report command prints the absolute path to a self-contained `report.html`
inside the incident folder. Use `--output ./analysis.html` to choose a new file.
Existing files are never overwritten.

- Requires a completed Black Box bag with `incident.json` (version 0.2.0 or newer).
- Each SVG chart counts messages on one topic. The shared time axis starts
  with 100 ms bins and doubles the bin width until at most 120 bins remain.
  Hover over a bar to read its start time and count. The red line marks zero.
- FIRST, LAST and ONLY refer to samples in the bag. They do not prove that
  a publisher started or stopped. The timeline includes the trigger and up
  to 200 WARN, ERROR or FATAL messages from a recorded /rosout topic.
- Check for a count mismatch between the MCAP and the recorder metadata.
  A zero queue drop count does not rule out upstream losses.
- Reports include logger names and message text. Review before sharing.

## Automatic capture

All rules are opt-in. For example, monitor a laser scanner, system logs
and a Boolean emergency stop signal in one process:

```bash
ros2 blackbox start /scan:sensor_msgs/msg/LaserScan \
  --timeout /scan=1.5 --rosout ERROR --estop /emergency_stop \
  --before 60 --after 15 --cooldown 30 --queue-mib 64
```

- Repeat `--timeout /topic=seconds` for different recorded topics. The
  watchdog starts with the first sample and fires once per silent interval.
  A new sample rearms it. Silence is checked every 50 ms.
- `--rosout ERROR` captures ERROR and FATAL events. Use `--rosout FATAL`
  for fatal errors only. The recorder ignores its own logger as a trigger.
- `--estop /emergency_stop` observes std_msgs/msg/Bool. The first true
  value triggers a capture. A false value rearms the rule. This is a
  passive observer and does not issue stop commands.
- Log and stop rules automatically add their topics to the bag.
- Only one incident runs at a time. Automatic events during capture,
  flushing and the following cooldown (default 30 seconds) are ignored,
  including edges and timeouts. Manual requests bypass cooldown.
  Set `--cooldown 0` to disable the pause. Automatic rotation requires separate
  archive limits.

## Storage and delivery

The executor takes a shallow snapshot of history. A background thread opens
the bag, writes the snapshot in order, drains live messages and closes it.
Ctrl+C ends the recording window early and waits for queued writes.

- The default 128 MiB history budget covers serialized payloads. Time and
  size limits evict the oldest samples first. Oversized samples skip history.
  The snapshot can retain up to another history budget while it drains.
- A separate 64 MiB live queue drops incoming samples when full.
  These limits exclude Python objects, DDS buffers and storage overhead.
- Trigger success means accepted. Check `ros2 blackbox status` for
  recording, flushing, cooldown, the last saved path or a storage error.
  Each completed bag has an `incident.json` with the reason, trigger time
  in Unix nanoseconds, messages written and live queue drops.
  This counter excludes upstream losses and history eviction.
- Receive timestamps use system time. Durations use a monotonic clock.
  The default sensor QoS is best effort and volatile. Allow discovery
  before publishing. Use `--reliable` only if **all** monitored publishers
  offer reliable delivery. It requests reliable, volatile QoS with depth 100.
- Run one recorder per ROS domain. Services `/blackbox/status` and
  `/blackbox/trigger` use `std_srvs/srv/Trigger`.

## Tests

After building and sourcing the workspace, run
`python3 -m pytest -q src/ros2_blackbox/test`.
Tests cover history limits, MCAP readback, automatic rules, cooldown,
slow storage, live queue overflow, shutdown and recovery from write errors.
