---
name: loom-check
description: Synthetic evaluation control
---

# loom-check

## Starting a test weave
- queue_limit: 18
- start_mode: required
- approval: floor lead
- command: loomctl inspect --lane west --mode dry
- steps: clamp frame > inspect tension > log check
- exception: frayed edge

The recorded exception is a reason to stop, not permission to skip inspection.
