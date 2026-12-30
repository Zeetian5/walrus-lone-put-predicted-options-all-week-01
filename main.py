#!/usr/bin/env python3
"""Sandbox entrypoint: hand the bind receipt to the grader, nothing else.

The live bot (bot.py) runs on the entrant's own machine against
api.predicted.gg; this offline entrypoint only copies PREDICTED.json to
/output/PREDICTED.json as the competition rules require.
"""
import os
import shutil
import sys


def main():
    candidates = ["/bot/PREDICTED.json", "PREDICTED.json",
                  os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "PREDICTED.json")]
    source = next((p for p in candidates if os.path.exists(p)), None)
    if source is None:
        print("PREDICTED.json not found", file=sys.stderr)
        return 1
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(source, "/output/PREDICTED.json")
    print("copied %s to /output/PREDICTED.json" % source)
    return 0


if __name__ == "__main__":
    sys.exit(main())
