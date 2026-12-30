#!/usr/bin/env bash
# Exercise the installed image in an isolated network namespace.
set -eo pipefail
image="${1:?Pass the image name}"
container=$(docker run -d --network none -e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
    "$image" start --profile demo --after 1 --output /data)
cleanup() {
    docker logs "$container" || true
    docker rm -f "$container" >/dev/null || true
}
trap cleanup EXIT
cli() {
    docker exec "$container" /bin/bash /usr/local/bin/blackbox "$@"
}
for attempt in {1..5}; do
    if cli status; then break; fi
    sleep 1
done
docker exec "$container" /ros_entrypoint.sh ros2 topic pub /demo std_msgs/msg/String \
    '{data: smoke}' --times 10 -r 5
for attempt in {1..20}; do
    if docker exec "$container" bash -c 'test -f /data/incident_*/incident.json'; then
        break
    fi
    sleep 1
done
incident=$(docker exec "$container" bash -c 'echo /data/incident_*')
cli analyze "$incident" --json | python3 -c '
import json, sys
data = json.load(sys.stdin)
assert data["reason"].startswith("timeout /demo"), data
assert data["messages"] > 0 and not data["warnings"], data
print(data["topics"])
'
cli report "$incident"
cli replay "$incident" --dry-run
docker stop --time 30 "$container" >/dev/null
test "$(docker inspect -f '{{.State.ExitCode}}' "$container")" = 0
