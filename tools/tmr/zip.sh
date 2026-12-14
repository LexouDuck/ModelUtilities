#!/bin/bash
# Packages every model folder into a zip next to it with a readme.txt, ready for upload to The Models Resource.
# The zip gets the .gltf/.bin, .dae, .obj/.mtl and .png files;
# preview.glb (the site's in-browser preview) and the icons are uploaded separately, not zipped;
# tmr_diffcheck.py's diff_summary.txt reports aren't zipped either.
#
# Run it from the root folder of the rip:
#   cd output
#   path/to/zip.sh --init     create uploads.tsv (or add rows for new folders) - then edit it
#   path/to/zip.sh            zip every folder listed in uploads.tsv
#   path/to/zip.sh ENEMY      only the folders under ENEMY/ (any path prefix works)
#
# The first --init asks for the rip's platform, game, ripper and rip tools, written in each
# readme.txt, and for the game's page on The Models Resource (for tmr_upload.py), and saves
# them in tmr_rip.txt (edit it to change them, or delete it and run --init again). Its note=
# lines, if any, add a paragraph of your own to each readme.
# The readme's "Contents" lists only the kinds of files that the zip contains, and says
# "with animations" / "with alpha channels" only when its .dae / .gltf / .png files have some.
#
# uploads.tsv has one row per model folder, tab-separated, with a header row naming
# the columns (any order; --init writes category, name, folder):
#   category    the section on the game's page, e.g. Enemies
#   name        the submission's name on The Models Resource, e.g. Goblin
#   folder      path of the model folder
# Other columns (e.g. notes, used by tmr_upload.py) are ignored here.
# Lines starting with # are ignored. Rows with an empty name are skipped.

TABLE="uploads.tsv"
RIP_INFO="tmr_rip.txt"
DEFAULT_RIPPER="Lexou Duck (https://lexouduck.com)"
DEFAULT_TOOL_URL="https://github.com/LexouDuck"   # + /<tool name>: the default URL of a rip tool

# default section for each top folder (only used to prefill new rows with --init)
default_category() {
    case "$1" in
        PARTY)        echo "Playable Characters" ;;
        PARTY_BATTLE) echo "Playable Characters (Battle)" ;;
        PARTY_FIELD)  echo "Playable Characters (Field)" ;;
        PLAYER)       echo "Playable Characters" ;;
        NPC)          echo "Non-Playable Characters" ;;
        BOSS)         echo "Bosses" ;;
        ENEMY)        echo "Enemies" ;;
        OBJECT)       echo "Objects" ;;
        WEAPON)       echo "Weapons" ;;
        ITEM)         echo "Items" ;;
        SUMMON)       echo "Summons" ;;
        WORLD)        echo "World Map" ;;
        MAP)          echo "Maps" ;;
        BG)           echo "Backgrounds" ;;
        BG_FIELD)     echo "Field Backgrounds" ;;
        BG_BATTLE)    echo "Battle Backgrounds" ;;
        UNUSED)       echo "Unused Content" ;;
        *)            echo "$1" ;;
    esac
}

# prints the table's rows as folder<US>name<US>category (US = \037),
# whatever the column order: the header row names the columns.
# Without one, category/name/folder.
# (\037 rather than tabs: bash's read would merge consecutive tabs, losing empty columns)
table_rows() {
    awk -F'\t' '
        { sub(/\r$/, "") }
        /^#/ || /^[ \t]*$/ { next }
        !seen {
            seen = 1
            for (i = 1; i <= NF; i++) { h = tolower($i); gsub(/^ +| +$/, "", h); col[h] = i }
            if ("folder" in col) next
            delete col; col["category"] = 1; col["name"] = 2; col["folder"] = 3
        }
        { printf "%s\037%s\037%s\n", $col["folder"], $col["name"], $col["category"] }
    ' "$TABLE"
}

# column names of the header row, in order (default if the table has none yet)
table_header() {
    local line
    line="$(grep -v '^#' "$TABLE" 2>/dev/null | grep -m1 -i "folder" | tr -d '\r')"
    echo "${line:-$(printf 'category\tname\tfolder')}"
}

# model folders: */*/ containing at least one model file
model_folders() {
    for dir in */*/
    do
        dir="${dir%/}"
        compgen -G "$dir/*.gltf" > /dev/null || \
        compgen -G "$dir/*.obj" > /dev/null || \
        compgen -G "$dir/*.dae" > /dev/null || continue
        echo "$dir"
    done
}

# ---------------------------------------------------------------- rip info (tmr_rip.txt)

# ask "question" "default": prints the answer (the default if none is given).
# In a terminal the default is prefilled, to be edited; otherwise (input piped in) it's read as is.
ask() {
    local answer
    if [ -t 0 ]
    then
        read -r -e -p "$1: " -i "$2" answer || exit 1
    else
        read -r answer || answer=""
        answer="${answer:-$2}"
    fi
    echo "$answer"
}

# ask_required "question" "default": like ask, but asks again until there's an answer
ask_required() {
    local answer=""
    while [ -z "$answer" ]
    do
        answer="$(ask "$1" "$2")" || exit 1
        [ -z "$answer" ] && [ ! -t 0 ] && { echo "$1: an answer is needed" >&2; exit 1; }
    done
    echo "$answer"
}

# asks for the rip's details and writes them to $RIP_INFO
create_rip_info() {
    echo "The rip's details, for the readme.txt in each zip (saved in $RIP_INFO):"
    local platform game page ripper tools tool url tool_lines=""
    platform="$(ask_required "Platform (e.g. Sony Playstation)" "")" || exit 1
    game="$(ask_required "Game" "")" || exit 1
    page="$(ask "The game's page on The Models Resource (URL, for tmr_upload.py; empty if none)" "")" || exit 1
    ripper="$(ask "Ripped by" "$DEFAULT_RIPPER")" || exit 1
    tools="$(ask "Rip tool(s), separated by commas" "")" || exit 1
    IFS=',' read -r -a tool_list <<< "$tools"
    for tool in "${tool_list[@]}"
    do
        tool="$(echo "$tool" | sed 's/^ *//; s/ *$//')"
        [ -z "$tool" ] && continue
        url="$(ask "URL of $tool ('-' for none)" "$DEFAULT_TOOL_URL/$tool")" || exit 1
        [ "$url" = "-" ] && url=""
        tool_lines+="tool=$tool${url:+ $url}"$'\n'
    done
    # (written once everything is answered: Ctrl+C during the questions leaves no file)
    cat > "$RIP_INFO" <<END
# The rip's details, for the readme.txt in each zip (written by zip.sh --init; edit freely)
# tool=<name> <URL>: one line per rip tool, the URL is optional
platform=$platform
game=$game
ripper=$ripper
${tool_lines%$'\n'}

# for tmr_upload.py (see its --help): the game's page on The Models Resource
# (e.g. https://models.spriters-resource.com/playstation/finalfantasy9/), lines
# section=<uploads.tsv category> -> <existing section on the game's page> when they differ,
# and game_id=... / cat=... if the upload page doesn't give them
page=$page

# note=...: a paragraph of your own, added near the end of each readme: one note= line per
# line of text (an empty "note=" line makes a blank line), e.g.
#   note=This game makes heavy use of texture animations, which .gltf can't quite do: ...
END
    echo "$RIP_INFO written."
}

# reads $RIP_INFO into PLATFORM, GAME, RIPPER, TOOLS_TEXT ('A (url), B (url)...') and NOTE (the
# note= lines, one line of text each)
read_rip_info() {
    PLATFORM="" GAME="" RIPPER="" TOOLS_TEXT="" NOTE=""
    local note_lines=0
    local line key value name url
    while IFS= read -r line || [ -n "$line" ]
    do
        line="${line%$'\r'}"
        case "$line" in '#'*|'') continue ;; esac
        key="${line%%=*}"
        value="${line#*=}"
        case "$key" in
            platform) PLATFORM="$value" ;;
            game)     GAME="$value" ;;
            ripper)   RIPPER="$value" ;;
            tool)
                name="$value" url=""
                if [[ "$value" =~ ^(.*[^[:space:]])[[:space:]]+(https?://[^[:space:]]+)$ ]]
                then
                    name="${BASH_REMATCH[1]}" url="${BASH_REMATCH[2]}"
                fi
                TOOLS_TEXT+="${TOOLS_TEXT:+, }$name${url:+ ($url)}"
                ;;
            note)
                [ $note_lines -gt 0 ] && NOTE+=$'\n'
                NOTE+="$value"
                note_lines=$((note_lines + 1))
                ;;
        esac
    done < "$RIP_INFO"
    # (no blank lines around the paragraph: the readme puts its own)
    while [[ "$NOTE" == *$'\n' ]]; do NOTE="${NOTE%$'\n'}"; done
    while [[ "$NOTE" == $'\n'* ]]; do NOTE="${NOTE#$'\n'}"; done
    if [ -z "$PLATFORM" ] || [ -z "$GAME" ]
    then
        echo "$RIP_INFO: no platform or game. Fill them in, or delete it and run $0 --init." >&2
        exit 1
    fi
}

# ---------------------------------------------------------------- the readme's contents

# the files of a model folder that go into its zip (the same filters as the zip command below)
zip_files() {
    find "$1" -type f \( -name '*.png' -o -name '*.gltf' -o -name '*.bin' -o -name '*.dae' \
        -o -name '*.obj' -o -name '*.mtl' -o -name '*.txt' \) \
        ! -name preview.glb ! -name icon-small.png ! -name icon-large.png ! -name diff_summary.txt
}

# is_animated file: does this .gltf / .dae file contain animations?
is_animated() {
    case "$1" in
        # an "animations" array with at least one animation (whitespace removed, JSON can be indented)
        *.gltf) tr -d ' \t\r\n' < "$1" | grep -q '"animations":\[{' ;;
        # animation channels (only animations have them)
        *.dae)  grep -q '<channel[[:space:]>]' "$1" ;;
        *)      return 1 ;;
    esac
}

# has_alpha file.png: an alpha channel (colour type 4 or 6), or a transparent colour (tRNS chunk)
has_alpha() {
    local color_type
    color_type="$(od -An -tu1 -j25 -N1 "$1" 2>/dev/null | tr -d ' ')"
    [ "$color_type" = 4 ] || [ "$color_type" = 6 ] || head -c 65536 "$1" | LC_ALL=C grep -qa 'tRNS'
}

# the readme's "Contents" lines for a model folder: only the kinds of files its zip has
contents_lines() {
    local files f obj=0 mtl=0 dae=0 dae_anim=0 gltf=0 gltf_anim=0 bin=0 png=0 png_alpha=0 notes
    files="$(zip_files "$1")"
    while IFS= read -r f
    do
        case "$f" in
            *.obj)  obj=1 ;;
            *.mtl)  mtl=1 ;;
            *.bin)  bin=1 ;;
            *.dae)  dae=1;  [ $dae_anim = 0 ] && is_animated "$f" && dae_anim=1 ;;
            *.gltf) gltf=1; [ $gltf_anim = 0 ] && is_animated "$f" && gltf_anim=1 ;;
            *.png)  png=1;  [ $png_alpha = 0 ] && has_alpha "$f" && png_alpha=1 ;;
        esac
    done <<< "$files"
    if [ $obj = 1 ]
    then
        echo "- .obj model(s)$([ $mtl = 1 ] && echo " (with .mtl material file)")"
    fi
    if [ $dae = 1 ]
    then
        echo "- .dae COLLADA model(s)$([ $dae_anim = 1 ] && echo " (with animations)")"
    fi
    if [ $gltf = 1 ]
    then
        notes="$([ $gltf_anim = 1 ] && echo "with animations")"
        [ $bin = 1 ] && notes+="${notes:+, }with .bin data file"
        echo "- .gltf glTF model(s)${notes:+ ($notes)}"
    fi
    if [ $png = 1 ]
    then
        echo "- .png texture files$([ $png_alpha = 1 ] && echo " (with alpha channels)")"
    fi
}

# ---------------------------------------------------------------- main

if [ "$1" = "--init" ]
then
    if [ ! -f "$RIP_INFO" ]
    then
        create_rip_info
        echo
    fi
    if [ ! -f "$TABLE" ]
    then
        printf 'category\tname\tfolder\n' >> "$TABLE"
    fi
    IFS=$'\t' read -r -a columns <<< "$(table_header)"
    known="$(table_rows | cut -d$'\037' -f1)"
    added=0
    while read -r dir
    do
        grep -qxF "$dir" <<< "$known" && continue
        row=""
        for c in "${columns[@]}"
        do
            case "${c,,}" in
                folder)   v="$dir" ;;
                name)     v="$(basename "$dir" | tr '_' ' ')" ;;
                category) v="$(default_category "${dir%%/*}")" ;;
                *)        v="" ;;
            esac
            row+="${row:+$'\t'}$v"
        done
        printf '%s\n' "$row" >> "$TABLE"
        added=$((added + 1))
    done < <(model_folders)
    echo "$TABLE: $added row(s) added. Fill in the names and categories, then run $0 again."
    exit 0
fi

if [ ! -f "$TABLE" ] || [ ! -f "$RIP_INFO" ]
then
    echo "No $([ -f "$TABLE" ] && echo "$RIP_INFO" || echo "$TABLE") here." \
         "Run this from the root folder of the rip, first with --init." >&2
    exit 1
fi
read_rip_info

if command -v unix2dos > /dev/null
then
    to_crlf() { unix2dos -q "$1"; }
else
    to_crlf() { sed -i 's/\r*$/\r/' "$1"; }
fi

prefix="${1%/}"
zipped=0
skipped=0
while IFS=$'\037' read -r folder name category
do
    [ -z "$folder" ] && continue
    if [ -n "$prefix" ] && [ "${folder#"$prefix"}" = "$folder" ]
    then
        continue
    fi
    if [ ! -d "$folder" ]
    then
        echo "missing folder: $folder" >&2
        skipped=$((skipped + 1))
        continue
    fi
    if [ -z "$name" ]
    then
        echo "no name yet, skipped: $folder" >&2
        skipped=$((skipped + 1))
        continue
    fi
    readme="$folder/readme.txt"
    contents="$(contents_lines "$folder")"
    gltf_advice=""
    if grep -q '^- \.gltf' <<< "$contents"
    then
        gltf_advice="
My recommendation is to always use the .gltf model if you can, because that is the
format which can best preserve the in-game characteristics of the models.
You can check out this comparative table of 3D file formats for more details:
- https://docs.google.com/spreadsheets/d/12_0OZA1LrIFdDWHaeWtOfsvE9q-H147Ck29ZDYuXipI/edit?usp=sharing
"
    fi
    cat > "$readme" <<END
===== The Model's Resource =====
Platform : $PLATFORM
Game     : $GAME
Category : $category
Model    : $name
================================

Contents:
$contents
${RIPPER:+
Ripped by $RIPPER}${TOOLS_TEXT:+
Ripped using $TOOLS_TEXT}

You may find some issues when you import the models into your 3D software.
This can be caused by limitations in the model format itself, or by bugs in your software's importer.

These guides can help you troubleshoot the most common issues.
- Blender: https://github.com/scurest/apicula/wiki/IMPORT:-Blender
- Maya: https://github.com/scurest/apicula/wiki/IMPORT:-Maya

I've also created a useful set of scripts/extensions for correcting imported models,
for both Blender and Maya, which I recommend you check out:
- https://github.com/LexouDuck/ModelUtilities
$gltf_advice${NOTE:+
$NOTE
}
$(date --iso-8601)
END
    to_crlf "$readme"
    parent="$(dirname "$folder")"
    model="$(basename "$folder")"
    rm -f "$parent/$model.zip"
    ( cd "$parent" && zip -q -r "$model.zip" "$model/" \
        -i \*.png \*.gltf \*.bin \*.dae \*.obj \*.mtl \*.txt \
        -x \*.blend \*/preview.glb \*/icon-small.png \*/icon-large.png \*/diff_summary.txt )
    echo "$parent/$model.zip"
    zipped=$((zipped + 1))
done < <(table_rows)
echo "$zipped zip(s) written, $skipped skipped."
