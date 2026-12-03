# Comparing models: objdiff, daediff, fbxdiff, gltfdiff, modeldiff

What differs between 3D model files: two versions of a rip, a model and its variants, a model and
what it became after a conversion or a re-export... read straight from the files. Like
[SC2rip's `m3diff.py`](https://github.com/LexouDuck/SC2rip/blob/master/tools/m3diff.py), for:

| Script        | Reads                                                                  |
|---------------|------------------------------------------------------------------------|
| `objdiff.py`  | Wavefront `.obj` (with the `.mtl` material libraries it uses), or `.mtl` files alone |
| `daediff.py`  | COLLADA `.dae` (1.4 and 1.5)                                           |
| `fbxdiff.py`  | Autodesk `.fbx`: binary (6.x / 7.x, including 7.5+) and ASCII          |
| `gltfdiff.py` | glTF 2.0 `.gltf` (embedded or external buffers) and `.glb`             |
| `modeldiff.py`| all of the above, even mixed: e.g. a `.dae` rip and the `.glb` it was converted to |

Only Python 3.8 or newer is needed: no Blender, nothing to install.

```sh
python tools/gltfdiff.py Pylon.glb PylonEx1.glb PylonEx2.glb     # each vs the first
python tools/modeldiff.py Pylon.dae Pylon.glb                     # a conversion vs its source
python tools/modeldiff.py --dirs rips_v1 rips_v2 --out changes.txt
```

`--dirs OLD NEW` pairs the files of the 2 folders by their path inside them; a file that has no
counterpart is paired with the file of the same name with another extension, if there is one (so a
folder of `.dae` rips can be compared with the folder of their `.glb` conversions), and else with the
file with the most similar name (e.g. `0281_Battle_DaggerLongHairA.glb` with
`0283_Battle_DaggerLongHairB.glb`); the files left over are listed at the end. A `.mtl` file is
compared with the `.obj` file of the same name, not on its own. `--out FILE` writes the report to a file; `--limit N` lists at most
N changed meshes / nodes per comparison (12 by default).

`--color auto|always|never` colors the report's lines by their sign: `+` (added) in green, `-`
(removed) in red, `~` (changed) in yellow. With `auto` (the default), colors are used only when
printing to a terminal, and not when the `NO_COLOR` environment variable is set; so piping the
report or writing it with `--out` gives plain text, unless `--color always` is given
(e.g. `python tools/modeldiff.py --color always a.glb b.glb | less -R`).

## What is compared

- **file**: format and version, generator (the program that wrote it), unit, up axis, frame rate,
  glTF extensions
- **geometry**: vertex positions, triangles and meshes; if their numbers are the same, how many
  vertices moved and by how much; the size
- **each mesh** (matched by object / node name): vertices and triangles (or how many vertices moved),
  faces, normals / UV maps / vertex colors / tangents added or removed, materials, skinning, morph
  targets (shape keys)
- **scene nodes**: added / removed, transforms changed, parent changed
- **bones**: added / removed, or reordered
- **animations**: added / removed, changed length, changed number of animated channels, and edited
  keyframes (same length and channels, but different keys)
- **materials**: added / removed, and each property: shading model, color, opacity / alpha mode,
  emissive, specular... and the texture of each slot (color map, normal map...), with its filtering
  and wrapping when the format has them (e.g. `skin.png [nearest, mirror]`)
- **textures**: image files added / removed (or embedded images, with their size), and images
  that changed (same name, different pixels)
- **cameras, lights**, and for OBJ: lines, points, curves

Example: a model and an edited copy of it:

```
--- base.glb
+++ variant.glb
  ~ renamed texture: skin (embedded image/png, 252 B) -> skin2 (embedded image/png, 252 B)
  geometry: 41 -> 57 vertex positions, 74 -> 106 triangles, 2 -> 2 meshes
  size: 2 x 3.5 x 2 -> 2.05 x 3.5 x 2
  ~ mesh "Body": 30 vertices moved (up to 0.05)
  ~ mesh "Hat": 32 -> 66 vertices, 14 -> 46 triangles; materials Metal -> Metal, Glow
  + nodes:
      Jaw
  bones: 3 -> 4
  + bones:
      Jaw
  + animations:
      Run
  ~ animation lengths:
      Walk 1.62s->2.04s
  ~ animated channels:
      Idle 9->12
      Walk 9->12
  + materials:
      Glow
  ~ material "Skin": color map: skin (embedded image/png, 252 B) [nearest] -> skin2 (embedded image/png, 252 B) [linear]
```

The first file given is the base (`---`), and the report says how the next one (`+++`) differs from
it: lines starting with `+` are things that were added, `-` removed, `~` changed (`base -> other`).
Two identical files give `geometry: identical shape (...)` and nothing else.

## Renamed parts

Meshes, nodes, materials, textures and animations whose names changed are recognized, and compared
as the same parts, instead of being listed as removed and added. They're paired, in this order (each
step only looks at what the previous ones left, so even big models are compared in about a second):

1. by name;
2. by name, without the files' own names: comparing `0281_Battle_DaggerLongHairA.glb` with
   `0283_Battle_DaggerLongHairB.glb`, `0281_Battle_DaggerLongHairA_mesh` is
   `0283_Battle_DaggerLongHairB_mesh`;
3. by systematic renames: each name is paired with the most similar one, and when the part of the
   names that changed changed in the same way in several names (`ANH_MAIN_B0_002_000_IDLE` ->
   `ANH_MAIN_B0_003_000_IDLE`: `002` -> `003`), these are renames;
4. by content: parts with identical contents, whatever their names (the same image, the same mesh,
   the same keyframes), or with similar contents and similar names (an animation with most of its
   channels unchanged). Only identical images count for textures: a model's textures often all have
   the same size. A part that is merely similar, with an unrelated name, is listed as removed / added.

The renames are listed first, grouped by how the names changed:

```
--- 0281_Battle_DaggerLongHairA.glb
+++ 0283_Battle_DaggerLongHairB.glb
  ~ renamed ('002' -> '003'): 28 animations (e.g. ANH_MAIN_B0_002_000_IDLE_NORMAL -> ANH_MAIN_B0_003_000_IDLE_NORMAL)
  ~ renamed ('0281_Battle_DaggerLongHairA' -> '0283_Battle_DaggerLongHairB'): 1 mesh, 1 node, 2 textures
  geometry: identical shape (274 vertex positions, 514 triangles)
  - animations:
      ANH_MAIN_B0_002_101_RUN
      ANH_MAIN_B0_002_102_RUN_TO_ATTACK
      ANH_MAIN_B0_002_103_ATTACK
      ANH_MAIN_B0_002_104_BACK
      ANH_MAIN_B0_002_105_ATK_TO_NORMAL
  ~ animation lengths:
      ANH_MAIN_B0_003_100_SET 0.33s->2.4s
  ~ animation keys changed (same length and channels), 11:
      ANH_MAIN_B0_003_001_NORMAL_TO_CMD
      ANH_MAIN_B0_003_010_CMD_TO_NORMAL
      ANH_MAIN_B0_003_011_IDLE_CMD
      ...
```

The other lines then use the new names. Text that only differs by the files' own names (e.g. an OBJ
header mentioning the file) isn't reported.

## Comparing files of different formats

Each format stores things its own way, so files of different formats are compared on what both can
express:

- material properties have the same names in every format (`color`, `color map`, `opacity`,
  `emissive`, `normal map`...), and only the properties that both files have are compared;
  textures are matched by name, without extension (`skin.png` = an embedded image named `skin`)
- meshes are compared by their numbers of vertex positions and triangles, not by vertex positions
  and node transforms (formats differ in axes, units, and in what they apply to the vertices)
- OBJ files have no scene nodes, bones, animations, cameras or lights: those aren't compared

What remains are the real differences, e.g. what an exporter dropped:

```
--- base.dae
+++ base.glb
  format: COLLADA 1.4.1 -> glTF 2.0 (.glb)
  ~ generator: Blender 4.2.0 ... -> Khronos glTF Blender I/O v4.2.57
  geometry: same counts (41 vertex positions, 74 triangles), stored differently
  ~ mesh "Hat": 0 -> 1 morph targets
  - nodes:
      Camera
      Point
  + animations:
      Idle
      Walk
  cameras: 1 -> 0
  lights: 1 -> 0
```

## Notes

- Vertex counts are as each format stores them: glTF (and the GPU) needs a separate vertex wherever
  a normal or UV differs, so a glTF mesh usually has more vertices than the same mesh in OBJ or FBX.
  "Vertex positions" counts the distinct positions, which is the same in every format.
- Triangles count polygons as triangles (a quad = 2), as stored: importers may drop degenerate ones.
- COLLADA: the animations are listed per animation clip if the file has clips, otherwise as one
  `(scene animation)`.
- A file that can't be read (damaged, or not valid) is reported as such, and the others are still
  compared.

Tested on files exported by Blender in every format, and on the test models of the
[assimp](https://github.com/assimp/assimp) project (over 170 files, from the FBX SDK, Maya, 3ds Max,
Cinema 4D, LightWave, MilkShape 3D, Unity, Sketchfab, COLLADA2GLTF, Blender...): the triangle counts
match Blender's importers', and the ASCII and binary FBX versions of the same models give the same
results.
