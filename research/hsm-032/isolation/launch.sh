#!/bin/bash
# Run a command inside the research sandbox:  launch.sh <command> [args...]
# The broker must already be listening at $W/run/broker.sock.
set -euo pipefail
W="$HOME/hsm-032-research"
N="$W/native"
exec bwrap --die-with-parent --unshare-all --clearenv --new-session \
  --proc /proc --dev /dev --tmpfs /tmp \
  --ro-bind /usr /usr --tmpfs /usr/local \
  --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --ro-bind /etc/ssl /etc/ssl --ro-bind /etc/ld.so.cache /etc/ld.so.cache --ro-bind /etc/alternatives /etc/alternatives \
  --ro-bind "$W/isolation/etc/passwd" /etc/passwd --ro-bind "$W/isolation/etc/group" /etc/group \
  --ro-bind "$W/isolation/etc/hosts" /etc/hosts --ro-bind "$W/isolation/etc/nsswitch.conf" /etc/nsswitch.conf \
  --ro-bind "$N/hermes-agent" "$N/hermes-agent" --ro-bind "$N/venv" "$N/venv" --ro-bind "$N/python" "$N/python" \
  --ro-bind "$W/isolation/sandbox-bin" /opt/research \
  --bind "$W/sandbox/home" /home/research --bind "$W/sandbox/work" /work \
  --ro-bind "$W/run" /run/broker \
  --remount-ro / \
  --chdir /work \
  --setenv HOME /home/research --setenv PATH "$N/venv/bin:/usr/bin" --setenv LANG C.UTF-8 \
  --setenv ANTHROPIC_TOKEN sk-ant-oat01-PLACEHOLDER-not-a-credential \
  --setenv PYTHONDONTWRITEBYTECODE 1 \
  /bin/bash /opt/research/entry.sh "$@"
