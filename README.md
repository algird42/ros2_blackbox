# ROS 2 Black Box

Save recent ROS 2 messages and a short interval after a manual trigger to an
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

## Recording behavior

- Specify one or more absolute topic names with installed message types,
  e.g. `ros2 blackbox start /scan:sensor_msgs/msg/LaserScan /odom:nav_msgs/msg/Odometry`.
- Defaults are 60 seconds before and 15 seconds after the trigger. The shared
  128 MiB budget covers serialized history payloads only. Older messages are
  evicted first. Individual messages larger than the budget skip history.
- History uses monotonic arrival time. Bag timestamps use system receive time.
  The recorder uses best-effort, volatile sensor QoS.
- Run one recorder per ROS domain. Services `/blackbox/status` and
  `/blackbox/trigger` use `std_srvs/srv/Trigger`. A second trigger during a
  capture is rejected. Ctrl+C ends the current recording early.
- This prototype writes synchronously. Flushing large buffers may delay
  callbacks and drop messages. Test throughput before using high-rate sensors.
  Disk retention and automatic failure detection are not implemented.

## Tests

After building and sourcing the workspace, run
`python3 -m pytest -q src/ros2_blackbox/test`.
Tests cover time and byte limits, overlapping triggers and MCAP readback.
