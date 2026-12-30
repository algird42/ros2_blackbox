#!/usr/bin/env bash
set -e
export PATH="/usr/bin:/bin:$PATH"
source /opt/ros/jazzy/setup.bash
if [[ -n "${BLACKBOX_OVERLAY:-}" ]]; then
    source "$BLACKBOX_OVERLAY/install/local_setup.bash"
fi
source "${BLACKBOX_WS:?Set BLACKBOX_WS in service.env}/install/local_setup.bash"
exec ros2 blackbox start --config "$1"
