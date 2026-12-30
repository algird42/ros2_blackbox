#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
ws="$(pwd -P)"
if [[ ! -f "$ws/install/local_setup.bash" ]]; then
    echo 'Build this workspace with colcon first.' >&2
    exit 1
fi
config="$HOME/.config/ros2-blackbox"
units="$HOME/.config/systemd/user"
lib="$HOME/.local/lib/ros2-blackbox"
umask 077
mkdir -p "$config" "$units" "$lib"
if [[ ! -e "$config/service.env" ]]; then
    printf 'BLACKBOX_WS="%s"\nROS_DOMAIN_ID=0\n' "$ws" > "$config/service.env"
fi
if [[ ! -e "$config/robot.yaml" ]]; then
    printf 'profile: demo\n' > "$config/robot.yaml"
fi
install -m 0644 deploy/start.bash "$lib/start.bash"
install -m 0644 deploy/ros2-blackbox.service "$units/"
systemctl --user daemon-reload
echo "Review $config/service.env and $config/robot.yaml before starting ros2-blackbox.service."
