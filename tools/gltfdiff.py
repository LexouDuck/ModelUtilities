#!/usr/bin/env python3
"""gltfdiff: what differs between glTF models (.gltf / .glb).

    python tools/gltfdiff.py base variant [variant2 ...]
    python tools/gltfdiff.py --dirs OLD_FOLDER NEW_FOLDER [--out report.txt]

See --help, and tools/README.md. Only needs Python 3.8+ (no Blender, nothing to install).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from modeldiff_lib import main  # noqa: E402

if __name__ == '__main__':
    main(exts=('.gltf', '.glb'), tool='gltfdiff', what='glTF models (.gltf / .glb)')
