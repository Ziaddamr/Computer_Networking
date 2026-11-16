#!/bin/bash
# runs the baseline local scenario (no netem)
cd "$(dirname "$0")"
python3 run_baseline.py
