#!/usr/bin/env python3
"""fbxdiff: what differs between FBX models (.fbx, binary or ASCII).

    python tools/fbxdiff.py base variant [variant2 ...]
    python tools/fbxdiff.py --dirs OLD_FOLDER NEW_FOLDER [--out report.txt]

See --help, and tools/README.md. Only needs Python 3.8+ (no Blender, nothing to install).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from modeldiff_lib import main  # noqa: E402

if __name__ == '__main__':
    main(exts=('.fbx',), tool='fbxdiff', what='FBX models (.fbx, binary or ASCII)')
