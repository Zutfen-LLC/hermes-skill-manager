#!/bin/bash
# Runs inside the sandbox: start the forwarder, wait for it, run the requested command.
python /opt/research/forwarder.py &
for _ in $(seq 100); do (exec 3<>/dev/tcp/127.0.0.1/8811) 2>/dev/null && break; sleep 0.1; done
exec "$@"
