#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Makes double-clicking 3D model files (.glb .gltf .dae .obj) open them in Blender, imported into a new scene.
# .fbx .stl .ply are added to their "Open With" list too.
# Works with any freedesktop.org file manager (COSMIC Files, GNOME Files/Nautilus, Dolphin, Thunar, Nemo...).
# Only your user account is changed: nothing needs root.
#
#   ./install_linux.sh                      install (finds Blender by itself)
#   ./install_linux.sh --blender COMMAND    install, running Blender with COMMAND
#                                           (e.g. ~/blender-5.0.1-linux-x64/blender, or "flatpak run org.blender.Blender")
#   ./install_linux.sh --uninstall          undo everything
set -euo pipefail

NAME="blender-open-model"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
INSTALL_DIR="$DATA_HOME/$NAME"
SCRIPT="$INSTALL_DIR/blender_open_model.py"
DESKTOP_FILE="$DATA_HOME/applications/$NAME.desktop"
MIME_FILE="$DATA_HOME/mime/packages/$NAME.xml"

# file types that open in Blender on double-click
DEFAULT_TYPES=(model/gltf-binary model/gltf+json model/vnd.collada+xml model/obj)
# file types that only get Blender in their "Open With" list
OTHER_TYPES=(model/x-fbx model/stl model/x-ply)

die() { echo "error: $*" >&2; exit 1; }

refresh_databases() {
    update-mime-database "$DATA_HOME/mime" >/dev/null 2>&1 || true
    if command -v update-desktop-database >/dev/null; then
        update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
    fi
}

uninstall() {
    rm -f "$DESKTOP_FILE" "$MIME_FILE"
    rm -rf "$INSTALL_DIR"
    # remove our entry from the default applications
    for list in "$CONFIG_HOME/mimeapps.list" "$DATA_HOME/applications/mimeapps.list"; do
        [ -f "$list" ] && sed -i -e "s/$NAME\.desktop;\?//g" -e '/^[^=[]*=$/d' "$list"
    done
    refresh_databases
    echo "Uninstalled: model files open with whatever opened them before."
}

find_blender() {
    if command -v blender >/dev/null; then
        command -v blender
    elif command -v flatpak >/dev/null && flatpak info org.blender.Blender >/dev/null 2>&1; then
        echo "flatpak run org.blender.Blender"
    else
        # a blender.org download, unpacked in the home folder or /opt (the newest version)
        local found
        found="$(ls -d \
            "$HOME"/blender*/blender \
            "$HOME"/Applications/blender*/blender \
            "$HOME"/Downloads/blender*/blender \
            /opt/blender*/blender 2>/dev/null | sort -V | tail -n 1 || true)"
        [ -n "$found" ] && [ -x "$found" ] && echo "$found"
    fi
}

desktop_quote() {
    # quote an Exec argument containing spaces, as the Desktop Entry spec wants
    [[ "$1" =~ [\"\`\$\\%] ]] && die "unsupported character in path: $1"
    if [[ "$1" =~ [[:space:]] ]]; then printf '"%s"' "$1"; else printf '%s' "$1"; fi
}

install() {
    local blender="$1"
    [ -n "$blender" ] || die "Blender not found. Run again with --blender /path/to/blender"
    local exec icon
    if [ -x "$blender" ] || [ -x "$(command -v "$blender" 2>/dev/null)" ]; then
        exec="$(desktop_quote "$blender")"   # a single executable (its path may contain spaces)
    else
        exec="$blender"                      # a command with arguments, e.g. "flatpak run org.blender.Blender"
    fi
    if [[ "$blender" == *org.blender.Blender* ]]; then icon="org.blender.Blender"; else icon="blender"; fi

    mkdir -p "$INSTALL_DIR" "$(dirname "$DESKTOP_FILE")" "$(dirname "$MIME_FILE")"
    cp "$HERE/blender_open_model.py" "$SCRIPT"

    local types
    types="$(printf '%s;' "${DEFAULT_TYPES[@]}" "${OTHER_TYPES[@]}")"
    cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Blender (Import Model)
GenericName=3D Model Viewer
Comment=Open 3D model files in Blender, imported into a new scene
Exec=$exec --python $(desktop_quote "$SCRIPT") -- %F
Icon=$icon
Terminal=false
Categories=Graphics;3DGraphics;
MimeType=$types
StartupWMClass=Blender
EOF

    # file types that the system's database doesn't know (or confuses with others)
    cat > "$MIME_FILE" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="model/vnd.collada+xml">
    <comment>COLLADA 3D model</comment>
    <sub-class-of type="application/xml"/>
    <generic-icon name="model"/>
    <glob pattern="*.dae"/>
  </mime-type>
  <mime-type type="model/obj">
    <comment>Wavefront OBJ 3D model</comment>
    <generic-icon name="model"/>
    <!-- weight above the default 50: .obj is also the extension of TGIF drawings (application/x-tgif) -->
    <glob pattern="*.obj" weight="60"/>
  </mime-type>
  <mime-type type="model/gltf-binary">
    <comment>glTF binary 3D model</comment>
    <generic-icon name="model"/>
    <glob pattern="*.glb"/>
  </mime-type>
  <mime-type type="model/gltf+json">
    <comment>glTF 3D model</comment>
    <sub-class-of type="application/json"/>
    <generic-icon name="model"/>
    <glob pattern="*.gltf"/>
  </mime-type>
  <mime-type type="model/x-fbx">
    <comment>Autodesk FBX 3D model</comment>
    <generic-icon name="model"/>
    <glob pattern="*.fbx"/>
  </mime-type>
  <mime-type type="model/stl">
    <comment>STL 3D model</comment>
    <generic-icon name="model"/>
    <glob pattern="*.stl"/>
  </mime-type>
  <mime-type type="model/x-ply">
    <comment>PLY 3D model</comment>
    <generic-icon name="model"/>
    <glob pattern="*.ply"/>
  </mime-type>
</mime-info>
EOF

    refresh_databases
    xdg-mime default "$NAME.desktop" "${DEFAULT_TYPES[@]}"
    echo "Installed: double-clicking .glb .gltf .dae .obj files now opens them in Blender ($blender)."
    echo "(.fbx .stl .ply too, unless another app is already set for them: otherwise right-click > Open With.)"
}

blender=""
case "${1:-}" in
    --uninstall) uninstall; exit 0 ;;
    --blender) [ $# -ge 2 ] || die "--blender needs a command"; blender="$2" ;;
    "") blender="$(find_blender || true)" ;;
    -h|--help) sed -n '3,13p' "$0" | sed 's/^# \?//'; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
esac
install "$blender"
