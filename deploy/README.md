# Deploying Black Box on ROS 2 Jazzy

## Docker

Build from the repository root or pull the tagged release after the publish
job succeeds. Private GHCR packages require a Docker login with read access.

```bash
docker build --network none -t ros2-blackbox:1.0.0 .
bash scripts/smoke-docker.bash ros2-blackbox:1.0.0
# Alternatively
docker pull ghcr.io/algird42/ros2_blackbox:v1.0.0
```

The image runs as UID/GID 1000 and defaults to the demo profile. Mount storage
for persistent recordings. The following example uses the locally built image,
the current user's permissions and the Linux host network and IPC namespaces
for DDS discovery and Fast DDS shared memory. Use these settings only on
trusted hosts. Choose the same ROS domain as the intended publishers.

```bash
mkdir -p "$HOME/blackbox-data"
docker run --name blackbox --network host --ipc host \
  --user "$(id -u):$(id -g)" -e HOME=/tmp -e ROS_DOMAIN_ID=42 \
  --stop-timeout 90 -v "$HOME/blackbox-data:/data" \
  ros2-blackbox:1.0.0 start --profile mobile --output /data
```

From a second terminal:

```bash
docker exec blackbox bash /usr/local/bin/blackbox status
docker exec blackbox bash /usr/local/bin/blackbox trigger
docker stop blackbox
```

Arguments replace the default command and are passed to `ros2 blackbox`.
For YAML mount `-v "$PWD/robot.yaml:/robot.yaml:ro"` and use
`start --config /robot.yaml --output /data`. Without `--output /data`, custom
commands use the configured path or the usual home directory. Network Doctor
and custom message packages are optional and not bundled in the image.
Container metrics reflect what psutil can see inside the container.

## User systemd service

Run as the user who owns the built workspace, without sudo. Use an ordinary
Ubuntu 24.04 installation with a running user manager. Run from the repository
root after building the workspace. This installs a launcher and unit and
reloads the user manager. It does not enable or start recording.

```bash
bash deploy/install-user.bash
cat ~/.config/ros2-blackbox/service.env
cat ~/.config/ros2-blackbox/robot.yaml
```

The initial configuration uses profile `demo` and ROS domain 0. Edit
`robot.yaml` for the robot and set `ROS_DOMAIN_ID` in `service.env`. The
environment file also holds the absolute workspace path in `BLACKBOX_WS`.
Optionally set `BLACKBOX_OVERLAY` to a built Network Doctor or custom workspace
root. Use absolute paths. Existing settings survive reinstalling the launcher.
If you move the workspace, update `BLACKBOX_WS` and rebuild it.

```bash
systemctl --user enable --now ros2-blackbox.service
systemctl --user status ros2-blackbox.service
journalctl --user -u ros2-blackbox.service -f
```

Use `systemctl --user restart ros2-blackbox.service` after configuration
changes. Use `systemctl --user disable --now ros2-blackbox.service` to stop
and disable it. The service follows the user manager's lifetime. Running
before login requires a user manager configured to remain active at boot.
Stop other recorders in the same domain first. SIGINT drains the writer on
shutdown, up to the 90-second stop timeout. The service retries failures
with a five-second delay and a three-start limit in 60 seconds.

## CI and publication

Run `bash scripts/test.bash` locally to build, test and validate all four
installed profiles. The GitHub Actions workflow checks the service unit,
shell syntax, image build, package tests and an isolated DDS recording on
pull requests, main pushes, version tags and manual runs. The container
test generates its own demo data and removes the test container on exit.

Only a tag matching the package version (for example `v1.0.0`) can publish.
Push the tag to publish automatically. To retry an existing tag, run
`gh workflow run jazzy.yml --ref main -f release_tag=v1.0.0`. Leaving the
manual input blank runs verification only. The release job rebuilds and tests the image, then authenticates
with the workflow token and pushes the versioned image to GHCR. The job
requires GitHub Actions package write permission. No deployment to a robot
or changes to package visibility are performed.
