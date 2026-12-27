"""Steady Perp Drift - sandbox entrypoint (stdlib only, offline).

The make.fun sandbox runs this file with no network and no secrets. Its
one job is to hand the bind-by-receipt file to the scorer: copy
PREDICTED.json from /bot/PREDICTED.json to /output/PREDICTED.json, byte
for byte, so the house can verify the signed predicted.gg receipt and
read the agent's seven-day perp window snapshot. All live trading
happens outside the sandbox in bot.py on the entrant's own machine.
"""

import os
import shutil
import sys


def source_path():
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "/bot")
    return os.path.join(bot_dir, "PREDICTED.json")


def dest_path():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    return os.path.join(out_dir, "PREDICTED.json")


def main():
    # Byte-identical on both grading runs: plain copyfile, no
    # re-serialising, no timestamps, nothing else written to /output.
    src = source_path()
    dst = dest_path()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print("PREDICTED.json copy failed: %s" % exc, file=sys.stderr)
        return 1
    print("copied bind receipt (%d bytes) to %s"
          % (os.path.getsize(dst), dst))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
