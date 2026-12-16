#!/bin/bash
# Open every model of a rip in Blender, one folder after the other: all the models of a folder are
# imported together into one scene (with blender/open_models/blender_open_model.py); close Blender to
# go on to the next folder.
#
#   cd output
#   path/to/open-all.sh                          the .gltf files of all subfolders
#   path/to/open-all.sh -t dae                   .dae files instead (or -t gltf,glb for both...)
#   path/to/open-all.sh -t blend                 .blend files (each opened on its own)
#   path/to/open-all.sh -x weather -x '_lod[0-9]'    leave out files whose path matches these regexes
#   path/to/open-all.sh --from ENEMY/Goblin      start at the first folder matching this regex
#   path/to/open-all.sh -n                       only list what would be opened
#   path/to/open-all.sh ENEMY                    another folder than the current one
#
# Options:
#   -t, --type EXT[,EXT...]   file types to open (default: gltf)
#   -x, --exclude REGEX       leave out files whose path (relative to the folder searched) matches
#                             this extended regex (repeatable; case-insensitive)
#   -f, --from REGEX          skip the folders before the first one whose path matches REGEX
#   -d, --depth N             only look N folder levels deep (default: all)
#   -n, --dry-run             list the folders and files, open nothing
#   -b, --blender PATH        the Blender to use (also: the BLENDER environment variable)
#   -h, --help
#
# Blender: --blender / $BLENDER if given; else "blender" if it's on the PATH; else the Flatpak
# (org.blender.Blender) if it's installed; else the path saved by a previous run; else it asks for
# one (and saves it, in ~/.config/model-utilities/blender).
#
# .blend files can't be imported into one scene: each one is opened on its own, one after the other.

set -u

TYPES="gltf"
EXCLUDES=()
FROM=""
DEPTH=""
DRY_RUN=0
BLENDER_ARG="${BLENDER:-}"
ROOT="."
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/model-utilities/blender"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() { sed -n '2,/^$/{s/^# \{0,1\}//;p}' "${BASH_SOURCE[0]}" | sed '/^$/,$d'; }
need_value() {   # need_value "$@": the option ($1) needs a value ($2)
    if [ $# -lt 2 ] || [ -z "$2" ]
    then
        echo "$1 needs a value (see --help)" >&2
        exit 1
    fi
}

while [ $# -gt 0 ]
do
    case "$1" in
        -t|--type)    need_value "$@"; TYPES="$2"; shift 2 ;;
        -x|--exclude) need_value "$@"; EXCLUDES+=("$2"); shift 2 ;;
        -f|--from)    need_value "$@"; FROM="$2"; shift 2 ;;
        -d|--depth)   need_value "$@"; DEPTH="$2"; shift 2 ;;
        -n|--dry-run) DRY_RUN=1; shift ;;
        -b|--blender) need_value "$@"; BLENDER_ARG="$2"; shift 2 ;;
        -h|--help)    usage; exit 0 ;;
        --)           shift; [ $# -gt 0 ] && ROOT="$1"; break ;;
        -*)           echo "Unknown option: $1 (see --help)" >&2; exit 1 ;;
        *)            ROOT="$1"; shift ;;
    esac
done
if [ ! -d "$ROOT" ]
then
    echo "No such folder: $ROOT" >&2
    exit 1
fi
if [ -n "$DEPTH" ] && ! [[ "$DEPTH" =~ ^[0-9]+$ ]]
then
    echo "--depth: a number is needed, not '$DEPTH'" >&2
    exit 1
fi
for regex in "${EXCLUDES[@]}" ${FROM:+"$FROM"}
do
    # (an invalid regex makes [[ =~ ]] return 2)
    [[ "" =~ $regex ]]
    if [ $? -eq 2 ]
    then
        echo "Not a valid regex: $regex" >&2
        exit 1
    fi
done

# ---------------------------------------------------------------- the files, by folder

# find's -name tests for the types: \( -iname '*.gltf' -o -iname '*.glb' \)
IFS=',' read -r -a TYPE_LIST <<< "$TYPES"
NAME_TESTS=()
for t in "${TYPE_LIST[@]}"
do
    t="${t#.}"
    [ -z "$t" ] && continue
    [ ${#NAME_TESTS[@]} -gt 0 ] && NAME_TESTS+=(-o)
    NAME_TESTS+=(-iname "*.$t")
done
if [ ${#NAME_TESTS[@]} -eq 0 ]
then
    echo "--type: no file type given" >&2
    exit 1
fi

excluded() {   # excluded path: does it match one of the --exclude regexes?
    local regex
    shopt -s nocasematch
    for regex in "${EXCLUDES[@]}"
    do
        if [[ "$1" =~ $regex ]]
        then
            shopt -u nocasematch
            return 0
        fi
    done
    shopt -u nocasematch
    return 1
}

FOLDERS=()          # the folders with files to open, in order
declare -A FILES    # folder -> its files, one per line
skipped=0
while IFS= read -r -d '' f
do
    rel="${f#"$ROOT"/}"
    if excluded "$rel"
    then
        skipped=$((skipped + 1))
        continue
    fi
    dir="$(dirname "$f")"
    if [ -z "${FILES[$dir]+x}" ]
    then
        FOLDERS+=("$dir")
        FILES[$dir]=""
    fi
    FILES[$dir]+="$f"$'\n'
done < <(find "$ROOT" ${DEPTH:+-maxdepth "$((DEPTH + 1))"} -type f \( "${NAME_TESTS[@]}" \) -print0 | sort -z -V)

if [ -n "$FROM" ]
then
    shopt -s nocasematch
    for i in "${!FOLDERS[@]}"
    do
        if [[ "${FOLDERS[$i]#"$ROOT"/}" =~ $FROM ]]
        then
            FOLDERS=("${FOLDERS[@]:$i}")
            break
        fi
        if [ "$i" -eq $((${#FOLDERS[@]} - 1)) ]
        then
            echo "--from: no folder matches '$FROM'" >&2
            exit 1
        fi
    done
    shopt -u nocasematch
fi

count=0
for dir in "${FOLDERS[@]}"
do
    count=$((count + $(printf '%s' "${FILES[$dir]}" | grep -c '')))
done
echo "${#FOLDERS[@]} folder(s), $count file(s) ($TYPES)$([ $skipped -gt 0 ] && echo ", $skipped excluded")."
if [ ${#FOLDERS[@]} -eq 0 ]
then
    exit 0
fi

if [ $DRY_RUN = 1 ]
then
    for dir in "${FOLDERS[@]}"
    do
        echo "${dir#"$ROOT"/}/"
        printf '%s' "${FILES[$dir]}" | while IFS= read -r f; do echo "    ${f##*/}"; done
    done
    exit 0
fi

# ---------------------------------------------------------------- Blender

BLENDER_CMD=()
if [ -n "$BLENDER_ARG" ]
then
    BLENDER_CMD=("$BLENDER_ARG")
elif command -v blender > /dev/null
then
    BLENDER_CMD=(blender)
elif command -v flatpak > /dev/null && flatpak info org.blender.Blender > /dev/null 2>&1
then
    BLENDER_CMD=(flatpak run org.blender.Blender)
elif [ -f "$CONFIG" ] && [ -x "$(head -n 1 "$CONFIG")" ]
then
    BLENDER_CMD=("$(head -n 1 "$CONFIG")")
else
    echo "Blender isn't on the PATH, and isn't installed as a Flatpak."
    while true
    do
        read -r -e -p "Path to the Blender program (e.g. ~/blender-4.5/blender): " path || exit 1
        path="${path/#\~/$HOME}"
        [ -d "$path" ] && [ -x "$path/blender" ] && path="$path/blender"
        if [ -f "$path" ] && [ -x "$path" ]
        then
            break
        fi
        echo "Not a program: $path"
    done
    mkdir -p "$(dirname "$CONFIG")" && printf '%s\n' "$path" > "$CONFIG" \
        && echo "(saved in $CONFIG: delete it to be asked again)"
    BLENDER_CMD=("$path")
fi
if [ "${BLENDER_CMD[0]}" != flatpak ] && ! command -v "${BLENDER_CMD[0]}" > /dev/null
then
    echo "Not a program: ${BLENDER_CMD[0]}" >&2
    exit 1
fi

# blender_open_model.py: next to this script in the repository, else where install_linux.sh puts it
OPEN_SCRIPT=""
for candidate in "$HERE/../../blender/open_models/blender_open_model.py" \
                 "${XDG_DATA_HOME:-$HOME/.local/share}/blender-open-model/blender_open_model.py"
do
    if [ -f "$candidate" ]
    then
        OPEN_SCRIPT="$(realpath "$candidate")"
        break
    fi
done
if [ -z "$OPEN_SCRIPT" ] && [ "${TYPES,,}" != blend ]
then
    echo "blender_open_model.py not found (blender/open_models/ in the repository, or installed by" \
         "its install_linux.sh)." >&2
    exit 1
fi

# ---------------------------------------------------------------- open them

echo "Blender: ${BLENDER_CMD[*]}. Close it to go on to the next folder (Ctrl+C here to stop)."
trap 'echo; echo "Stopped."; exit 130' INT
n=0
for dir in "${FOLDERS[@]}"
do
    n=$((n + 1))
    models=()
    blends=()
    while IFS= read -r f
    do
        [ -z "$f" ] && continue
        case "${f,,}" in
            *.blend) blends+=("$(realpath "$f")") ;;
            *)       models+=("$(realpath "$f")") ;;
        esac
    done <<< "${FILES[$dir]}"
    echo "[$n/${#FOLDERS[@]}] ${dir#"$ROOT"/}/  ($((${#models[@]} + ${#blends[@]})) file(s))"
    if [ ${#models[@]} -gt 0 ]
    then
        "${BLENDER_CMD[@]}" --python "$OPEN_SCRIPT" -- "${models[@]}"
    fi
    for blend in "${blends[@]}"
    do
        [ ${#blends[@]} -gt 1 ] && echo "    ${blend##*/}"
        "${BLENDER_CMD[@]}" "$blend"
    done
done
echo "Done."
