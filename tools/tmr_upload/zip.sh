#!/bin/bash
# Packages every model folder into a zip next to it with a readme.txt, ready for upload to The Models Resource.
# The zip gets the .gltf/.bin, .dae, .obj/.mtl and .png files;
# preview.glb (the site's in-browser preview) and the icons are uploaded separately, not zipped.
#
# Run it from the root folder of the rip:
#   cd output
#   path/to/zip.sh --init     create uploads.tsv (or add rows for new folders) - then edit it
#   path/to/zip.sh            zip every folder listed in uploads.tsv
#   path/to/zip.sh ENEMY      only the folders under ENEMY/ (any path prefix works)
#
# uploads.tsv has one row per model folder, tab-separated, with a header row naming
# the columns (any order; --init writes category, name, folder):
#   category    the section on the game's page, e.g. Enemies
#   name        the submission's name on The Models Resource, e.g. Goblin
#   folder      path of the model folder
# Other columns (e.g. notes, used by tmr_upload.py) are ignored here.
# Lines starting with # are ignored. Rows with an empty name are skipped.

platform="Sony Playstation"
game="Castlevania - Symphony of the Night"
riptool="CvSotNrip"

TABLE="uploads.tsv"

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

if [ "$1" = "--init" ]
then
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

if [ ! -f "$TABLE" ]
then
    echo "No $TABLE here. Run this from the root folder of the rip, first with --init." >&2
    exit 1
fi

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
    cat > "$readme" <<END
===== The Model's Resource =====
Platform : $platform
Game     : $game
Category : $category
Model    : $name
================================

Contents:
- .obj model(s) (with .mtl material file)
- .dae COLLADA model(s) (with animations)
- .gltf glTF model(s) (with animations, with .bin data file)
- .png texture files (with alpha channels)

Ripped by Lexou Duck (https://lexouduck.com)
Ripped using $riptool (https://github.com/LexouDuck/$riptool)

You may find some issues when you import the models into your 3D software.
This can be caused by limitations in the model format itself, or by bugs in your software's importer.

These guides can help you troubleshoot the most common issues.
- Blender: https://github.com/scurest/apicula/wiki/IMPORT:-Blender
- Maya: https://github.com/scurest/apicula/wiki/IMPORT:-Maya

I've also created a useful set of scripts/extensions for correcting imported models,
for both Blender and Maya, which I recommend you check out:
- https://github.com/LexouDuck/ModelUtilities

My recommendation is to always use the .gltf model if you can, because that is the
format which can best preserve the in-game characteristics of the models.
You can check out this comparative table of 3D file formats for more details:
- https://docs.google.com/spreadsheets/d/12_0OZA1LrIFdDWHaeWtOfsvE9q-H147Ck29ZDYuXipI/edit?usp=sharing

$(date --iso-8601)
END
    to_crlf "$readme"
    parent="$(dirname "$folder")"
    model="$(basename "$folder")"
    rm -f "$parent/$model.zip"
    ( cd "$parent" && zip -q -r "$model.zip" "$model/" \
        -i \*.png \*.gltf \*.bin \*.dae \*.obj \*.mtl \*.txt \
        -x \*/preview.glb \*/icon-small.png \*/icon-large.png )
    echo "$parent/$model.zip"
    zipped=$((zipped + 1))
done < <(table_rows)
echo "$zipped zip(s) written, $skipped skipped."
