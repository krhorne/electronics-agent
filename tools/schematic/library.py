"""Resolve actual installed KiCad library definitions and electrical pins."""
from copy import deepcopy
from pathlib import Path
import re

from .sexpr import child, children, parse
from tools.kicad_cli.runner import fingerprint


class Library:
    def __init__(self, root, fallback_roots=()):
        self.root = Path(root).resolve()
        self.fallback_roots = tuple(Path(p).resolve() for p in fallback_roots)
        self.cache = {}

    def resolve(self, library_id):
        if not isinstance(library_id, str) or not re.fullmatch(r"[A-Za-z0-9_+-]+:[A-Za-z0-9_+.~-]+", library_id):
            raise ValueError(f"Invalid library symbol ID: {library_id!r}")
        nickname, name = library_id.split(":")
        path = self.root / (nickname + ".kicad_sym")
        if not path.is_file():
            path = next((p / (nickname + '.kicad_sym') for p in self.fallback_roots
                         if (p / (nickname + '.kicad_sym')).is_file()), path)
        if not path.is_file():
            raise ValueError(f"Installed library not found: {nickname}")
        if nickname not in self.cache:
            tree = parse(path.read_text(encoding="utf-8-sig"))
            if tree[0] != "kicad_symbol_lib":
                raise ValueError(f"Invalid library file: {path}")
            self.cache[nickname] = {s[1]: s for s in children(tree, "symbol")}
        symbols = self.cache[nickname]

        def flatten(symbol_name, chain=()):
            if symbol_name in chain or symbol_name not in symbols:
                raise ValueError(f"Missing/cyclic symbol inheritance: {symbol_name}")
            symbol = deepcopy(symbols[symbol_name])
            parents = children(symbol, "extends")
            if parents:
                parent_name = parents[0][1]
                base = flatten(parent_name, (*chain, symbol_name))
                for sub in children(base, "symbol"):
                    sub[1] = symbol_name + sub[1][len(parent_name):]
                # Child properties override parent properties, other named sections replace.
                for item in symbol[2:]:
                    if item[0] == "extends":
                        continue
                    key = (item[0], item[1] if item[0] in {"property", "symbol"} else None)
                    base[2:] = [old for old in base[2:] if
                                (old[0], old[1] if old[0] in {"property", "symbol"} else None) != key]
                    base.append(item)
                base[1] = symbol_name
                symbol = base
            return symbol

        symbol = flatten(name)
        pins = {}
        for sub in children(symbol, "symbol"):
            match = re.search(r"_(\d+)_(\d+)$", sub[1])
            if not match:
                raise ValueError(f"Unrecognized symbol unit: {sub[1]}")
            unit, style = map(int, match.groups())
            if unit > 1 or style > 1:
                raise ValueError(f"Phase 2A supports single-unit symbols without alternate styles: {library_id}")
            for pin in children(sub, "pin"):
                number = child(pin, "number")[1]
                if number in pins:
                    raise ValueError(f"Stacked/duplicate pin numbers unsupported: {library_id}.{number}")
                at = child(pin, "at")
                pins[number] = {"number": number, "name": child(pin, "name")[1],
                                "electrical_type": str(pin[1]), "x": float(at[1]),
                                "y": float(at[2]), "angle": int(at[3]),
                                "hidden": any(x == "hide" or x == ["hide", "yes"] for x in pin)}
        if not pins:
            raise ValueError(f"No supported pins: {library_id}")
        # Preserve the installed name of nested graphics units; KiCad expects the leaf name.
        symbol[1] = library_id
        return {"library_id": library_id, "definition": symbol, "pins": pins,
                "source": fingerprint(path)}
