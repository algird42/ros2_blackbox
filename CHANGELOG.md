# ROS 2 Black Box 1.0.0

First stable release for Ubuntu 24.04 and ROS 2 Jazzy. The recorder captures
MCAP history around manual, topic silence, log, Boolean and host resource
triggers. It includes YAML profiles, optional Network Doctor integration,
archive policies, offline analysis, HTML reports and remapped replay.

## Changes since 0.9.0

- Verify the closed MCAP header, footer and indexed message count before
  marking an incident complete or applying automatic retention.
- Fix a ROS logger exception when switching between normal and degraded
  captures. Oversized trigger messages now use the live queue if needed
  and count as a drop when neither buffer can hold them.
- Add `ros2 blackbox --version`, release version checks and a repeatable
  localhost DDS load test. Include the Apache 2.0 license in the image.

## Upgrade

Existing YAML files and standard incident directories need no conversion.
Stop the previous recorder, rebuild the workspace, source the updated
overlay and verify `ros2 blackbox --version`. For systemd, rerun the installer
and restart the user service. Keep archive limits unset until you have
previewed your retention policy.

- [Release checks and limitations](https://github.com/algird42/ros2_blackbox/blob/v1.0.0/docs/release-audit.md)
- [Deployment](https://github.com/algird42/ros2_blackbox/blob/v1.0.0/deploy/README.md)
- Container image: `ghcr.io/algird42/ros2_blackbox:v1.0.0`
