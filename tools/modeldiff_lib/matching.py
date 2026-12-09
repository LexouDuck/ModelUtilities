"""Pairing the parts of 2 models whose names differ: renamed meshes, nodes, textures, animations...

Cheap checks first, each one only on what the previous ones left unpaired, so that nothing is compared
with everything in full:
1. the same name;
2. the same name once the files' own names are left out: '0281_Pylon_mesh' = '0283_Pylon2_mesh', when
   comparing 0281_Pylon.glb with 0283_Pylon2.glb (and 'skin.png' = 'skin (embedded image/png, 2 KB)',
   for textures);
3. systematic renames: each name is paired with the most similar name, and the part of the name that
   changed ('A_002_IDLE' -> 'A_003_IDLE': '002' -> '003') counts as a rename when it changed in the
   same way in several names;
4. the rest, by content (fingerprints computed once per part: counts, hashes...): identical content
   whatever the names, or similar content with a similar name.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Callable, Mapping, Sequence, Tuple

Change = Tuple[Tuple[str, str], ...]   # the parts of a name that changed: ((old part, new part), ...)
Rename = Tuple[str, str, str]          # (kind of part, old name, new name)

_TOKENS = re.compile(r'[A-Za-z]+|\d+|[^A-Za-z\d]')


def change(old: str, new: str) -> Change:
    """The parts of a name that changed: ('A_002_IDLE', 'A_003_IDLE') -> (('002', '003'),)"""
    ta, tb = _TOKENS.findall(old), _TOKENS.findall(new)
    sm = SequenceMatcher(None, ta, tb, autojunk=False)
    return tuple((''.join(ta[i1:i2]), ''.join(tb[j1:j2]))
                 for op, i1, i2, j1, j2 in sm.get_opcodes() if op != 'equal')


def without_stem(name: str, stem: str) -> str:
    """The name in lower case, with the file's own name (stem) replaced by a placeholder"""
    name = name.lower()
    return name.replace(stem.lower(), '\0') if len(stem) >= 4 else name


def match(
    names_a: Sequence[str],
    names_b: Sequence[str],
    stem_a: str = '',
    stem_b: str = '',
    key: Callable[[str], str] | None = None,
    content: Callable[[str, str], float] | None = None,
    seed: Mapping[str, str] | None = None,
    min_similarity: float = 0.6,
) -> dict[str, str]:
    """Pair the names of a with the names of b. -> {name in a: name in b} (unpaired names are left out)

    key(name): what makes 2 names the same (step 2), e.g. a texture's name without its extension.
    content(a_name, b_name): similarity of the 2 parts' contents, from 0 to 1 (1: identical); only
    called for the names left after steps 1 to 3.
    seed: pairs already known (e.g. the nodes of meshes that were paired)."""
    key_of: Callable[[str], str] = key or (lambda n: n)
    mapping: dict[str, str] = {}
    used: set[str] = set()

    def pair(x: str, y: str) -> None:
        mapping[x] = y
        used.add(y)

    for x, y in (seed or {}).items():
        if x in names_a and y in names_b and x not in mapping and y not in used:
            pair(x, y)
    set_b = set(names_b)
    for x in names_a:
        if x not in mapping and x in set_b and x not in used:
            pair(x, x)

    def left() -> tuple[list[str], list[str]]:
        return [x for x in names_a if x not in mapping], [y for y in names_b if y not in used]

    # 2. same name without the files' own names
    ra, rb = left()
    if ra and rb:
        by_key: dict[str, list[str]] = {}
        for y in rb:
            by_key.setdefault(without_stem(key_of(y), stem_b), []).append(y)
        for x in ra:
            ys = by_key.get(without_stem(key_of(x), stem_a))
            if ys:
                pair(x, ys.pop(0))

    # 3. systematic renames
    ra, rb = left()
    if ra and rb:
        best: dict[str, tuple[float, str, Change]] = {}
        sm: SequenceMatcher[str] = SequenceMatcher(autojunk=False)
        for x in ra:
            sm.set_seq2(x.lower())
            top_ratio: float = min_similarity
            top: str | None = None
            for y in rb:
                sm.set_seq1(y.lower())
                # quick upper bounds first: most pairs stop here
                if sm.real_quick_ratio() < top_ratio or sm.quick_ratio() < top_ratio:
                    continue
                r = sm.ratio()
                if r >= top_ratio and (top is None or r > top_ratio):
                    top_ratio, top = r, y
            if top is not None:
                best[x] = (top_ratio, top, change(x, top))
        counts: dict[Change, int] = {}
        for _r, _y, ch in best.values():
            counts[ch] = counts.get(ch, 0) + 1
        for x, (_r, y, ch) in sorted(best.items(), key=lambda kv: -kv[1][0]):
            if counts[ch] >= 2 and y not in used:
                pair(x, y)

    # 4. by content
    ra, rb = left()
    if ra and rb and content is not None:
        candidates: list[tuple[tuple[bool, float], str, str]] = []
        many = len(ra) * len(rb) > 20000
        sm = SequenceMatcher(autojunk=False)
        for x in ra:
            sm.set_seq2(x.lower())
            for y in rb:
                c = content(x, y)
                if c < 0.5:
                    continue
                sm.set_seq1(y.lower())   # name similarity (estimated, on big models)
                n = sm.quick_ratio() if many else sm.ratio()
                if c >= 0.999 or n >= min_similarity:
                    # identical contents first, whatever the names; then content + name similarity
                    candidates.append(((c >= 0.999, c + n), x, y))
        for _s, x, y in sorted(candidates, reverse=True):
            if x not in mapping and y not in used:
                pair(x, y)
    return mapping


def rename_groups(renames: Sequence[Rename], stem_a: str,
                  stem_b: str) -> list[tuple[str, list[Rename]]]:
    """[(kind, old, new)] -> [(description of the change, [(kind, old, new)...])], grouped by how the
    names changed, biggest groups first"""
    groups: dict[str, list[Rename]] = {}
    for kind, old, new in renames:
        if len(stem_a) >= 4 and old.lower().replace(stem_a.lower(), stem_b.lower()) == new.lower():
            how = f"'{stem_a}' -> '{stem_b}'"
        else:
            how = ', '.join(f"'{o}' -> '{n}'" for o, n in change(old, new))
        groups.setdefault(how, []).append((kind, old, new))
    return sorted(groups.items(), key=lambda g: -len(g[1]))
