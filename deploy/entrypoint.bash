#!/usr/bin/env bash
set -e
source /opt/ros/jazzy/setup.bash
source /opt/blackbox/install/local_setup.bash
exec ros2 blackbox "$@"
