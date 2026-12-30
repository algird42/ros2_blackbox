FROM ros:jazzy-ros-base AS build
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
WORKDIR /opt/blackbox
COPY src/ros2_blackbox/ src/ros2_blackbox/
COPY scripts/test.bash scripts/
RUN bash scripts/test.bash

FROM ros:jazzy-ros-base
LABEL org.opencontainers.image.source="https://github.com/algird42/ros2_blackbox"
COPY --from=build /opt/blackbox/install /opt/blackbox/install
COPY LICENSE /opt/blackbox/LICENSE
COPY deploy/entrypoint.bash /usr/local/bin/blackbox
RUN mkdir -p /data && chown 1000:1000 /data
ENV HOME=/home/ubuntu
WORKDIR /data
USER 1000:1000
STOPSIGNAL SIGINT
ENTRYPOINT ["/bin/bash", "/usr/local/bin/blackbox"]
CMD ["start", "--profile", "demo", "--output", "/data"]
