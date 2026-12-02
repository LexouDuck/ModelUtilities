#!/usr/bin/env python3
"""modeldiff: what differs between 3D model files (.obj .mtl .dae .fbx .gltf .glb), even of different formats.

    python tools/modeldiff.py base variant [variant2 ...]
    python tools/modeldiff.py --dirs OLD_FOLDER NEW_FOLDER [--out report.txt]

See --help, and tools/README.md. Only needs Python 3.8+ (no Blender, nothing to install).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from modeldiff_lib import main  # noqa: E402

if __name__ == '__main__':
    main(tool='modeldiff', what='3D model files (.obj .mtl .dae .fbx .gltf .glb), even of different formats')
