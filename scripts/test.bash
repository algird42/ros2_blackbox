#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
export PATH="/usr/bin:/bin:$PATH"
source /opt/ros/jazzy/setup.bash
export ROS_HOME="$PWD/build/ros-home"
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
colcon build --packages-select ros2_blackbox
source install/local_setup.bash
version=$(python3 -c 'import xml.etree.ElementTree as ET; print(ET.parse("src/ros2_blackbox/package.xml").findtext("version"))')
test "$(ros2 blackbox --version)" = "$version"
test "$(cd src/ros2_blackbox && python3 setup.py --version)" = "$version"
colcon test --packages-select ros2_blackbox --return-code-on-test-failure || {
    colcon test-result --verbose || true
    exit 1
}
colcon test-result --verbose
for profile in arm demo drone mobile; do
    ros2 blackbox start --profile "$profile" --print-config >/dev/null
done
