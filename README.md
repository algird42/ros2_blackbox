# ROS 2 Black Box

Save recent ROS 2 messages and a short interval after a manual or automatic trigger to an
MCAP bag. The recorder stays armed for the next incident.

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

## Automatic capture in 0.2.0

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
  Set `--cooldown 0` to disable the pause. Monitor disk usage because
  recordings are never automatically deleted.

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
