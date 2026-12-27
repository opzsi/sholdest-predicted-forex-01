"""Sandbox entrypoint: hand the bind receipt to the grader.

The live bot is python/bot.py and runs on our own infrastructure
against predicted.gg. Nothing here trades, and the sandbox has no
network and no secrets, so this file only copies PREDICTED.json from
the repository root to /output/PREDICTED.json, byte for byte.
"""

import os
import shutil


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    source = os.path.join(here, "PREDICTED.json")
    if not os.path.exists(source):
        source = "/bot/PREDICTED.json"
    os.makedirs("/output", exist_ok=True)  # grader reads only this copy
    shutil.copyfile(source, "/output/PREDICTED.json")
    print("PREDICTED.json copied", os.path.getsize("/output/PREDICTED.json"), "bytes")


if __name__ == "__main__":
    main()
