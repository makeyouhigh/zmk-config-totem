"""Build RDP mirrors from the editable normal layers; no repository write-back."""
import argparse
import json
import re
from pathlib import Path

MODS = {"LC": 1, "LS": 2, "LA": 4, "LG": 8,
        "RC": 16, "RS": 32, "RA": 64, "RG": 128}
MOD_KEYS = ("LCTRL", "LSHFT", "LALT", "LGUI",
            "RCTRL", "RSHIFT", "RALT", "RGUI")


def mask(text):
    # Keep offsets/newlines while hiding comments and strings from brace parsing.
    return re.sub(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"',
                  lambda m: re.sub(r"[^\n]", " ", m.group()), text)


def node(text, name):
    hidden = mask(text)
    found = re.search(r"\b" + re.escape(name) + r"\s*\{", hidden)
    if not found:
        raise ValueError("Missing node: " + name)
    opening = hidden.index("{", found.start())
    depth = 1
    end = opening + 1
    while depth and end < len(hidden):
        depth += (hidden[end] == "{") - (hidden[end] == "}")
        end += 1
    if depth:
        raise ValueError("Unclosed node: " + name)
    return opening + 1, end - 1


def children(text, parent):
    begin, end = node(text, parent)
    hidden = mask(text)
    result = []
    cursor = begin
    pattern = re.compile(r"(?:(?:[A-Za-z_]\w*):\s*)?([A-Za-z_][\w-]*)\s*\{")
    while True:
        found = pattern.search(hidden, cursor, end)
        if not found:
            break
        opening = hidden.index("{", found.start())
        depth, closing = 1, opening + 1
        while depth and closing < end:
            depth += (hidden[closing] == "{") - (hidden[closing] == "}")
            closing += 1
        if depth:
            raise ValueError("Unclosed child: " + found[1])
        finish = closing
        while finish < end and hidden[finish].isspace():
            finish += 1
        if finish < end and hidden[finish] == ";":
            finish += 1
        result.append((found[1], found.start(), finish))
        cursor = finish
    return result


def replace_many(text, replacements):
    for begin, end, value in sorted(replacements, reverse=True):
        text = text[:begin] + value + text[end:]
    return text


def binding_body(block):
    found = re.search(r"\bbindings\s*=\s*<([\s\S]*?)>\s*;", block)
    if not found:
        raise ValueError("Layer/combo has no bindings")
    return found


def bindings(block):
    value = binding_body(block)[1]
    clean = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", value)
    return [m.group().strip() for m in re.finditer(r"&\w+[^&]*", clean)]


def defines(*sources):
    result = {}
    for source in sources:
        source = source.replace("\\\n", "").replace("\\\r\n", "")
        for line in source.splitlines():
            found = re.match(r"\s*#define\s+(\w+)\s+(.+)", line)
            if found:
                result[found[1]] = found[2].split("//")[0].strip()
    return result


def unwrap(expr):
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        for index, char in enumerate(expr):
            depth += (char == "(") - (char == ")")
            if depth == 0:
                break
        if index != len(expr) - 1:
            break
        expr = expr[1:-1].strip()
    return expr


def implicit_mods(expr, aliases, seen=()):
    expr = unwrap(expr)
    found = re.fullmatch(r"(LC|LS|LA|LG|RC|RS|RA|RG)\s*\((.*)\)", expr, re.S)
    if found:
        return MODS[found[1]] | implicit_mods(found[2], aliases, seen)
    if expr in aliases and expr not in seen:
        return implicit_mods(aliases[expr], aliases, seen + (expr,))
    return 0


def modifier_key(mods):
    # Prefer Shift to preserve r4's modifier combinations exactly.
    primary = next(bit for bit in (1, 5, 0, 4, 2, 6, 3, 7) if mods & (1 << bit))
    key = MOD_KEYS[primary]
    functions = ("LC", "LS", "LA", "LG", "RC", "RS", "RA", "RG")
    for bit in reversed(range(8)):
        if bit != primary and mods & (1 << bit):
            key = functions[bit] + "(" + key + ")"
    return key


def rdp_binding(binding, aliases):
    found = re.fullmatch(r"&kp\s+(.+)", binding.strip(), re.S)
    if not found:
        return binding
    mods = implicit_mods(found[1], aliases)
    if not mods:
        return binding
    return "&rdp_chord " + modifier_key(mods) + " " + found[1]


def generate(source, keys_header):
    source = source.replace("\r\n", "\n")
    layers = children(source, "keymap")
    if len(layers) != 16 or layers[8][0] != "RDP_layer":
        raise ValueError("Expected normal layers 0-7 and RDP slots 8-15")
    aliases = defines(keys_header, source)
    replacements = []
    for index, (name, begin, end) in enumerate(layers[:8]):
        if len(bindings(source[begin:end])) != 38:
            raise ValueError("Normal layer %s must contain 38 bindings" % name)
        if index == 0:
            continue  # RDP_ALPHA already inherits the live base layer.
        original = source[begin:end]
        label = re.search(r'\blabel\s*=\s*"([^"]*)"\s*;', original)
        if not label:
            raise ValueError("Normal layer has no label: " + name)
        mirror = original.replace(name, layers[index + 8][0], 1)
        mirror = re.sub(r'(\blabel\s*=\s*")[^"]*(";)' ,
                        lambda m: m[1] + "RDP_" + label[1] + m[2], mirror, count=1)
        body = binding_body(mirror)
        value = body[1]
        if index == 4:  # Preserve r4: delayed key chords on SYM and combos.
            value = re.sub(r"&\w+[^&]*",
                           lambda m: rdp_binding(m.group().strip(), aliases) +
                           m.group()[len(m.group().rstrip()):], value)
        value = value.replace("&rdp_status_off", "&rdp_status_on")
        mirror = mirror[:body.start(1)] + value + mirror[body.end(1):]
        _, target_begin, target_end = layers[index + 8]
        replacements.append((target_begin, target_end, mirror))
    expanded = replace_many(source, replacements)

    # Rebuild modified-key combos from their normal definition as well.
    combos = children(expanded, "combos")
    combo_changes, generated_combos = [], []
    normal_layers = "0 1 2 3 4 5 6 7"
    rdp_layers = "RDP RDP_ARROW RDP_NUM RDP_MOUSE RDP_SYM RDP_FN RDP_ALLOW RDP_SYS"
    for name, begin, end in combos:
        if name.endswith("_RDP"):
            while begin > 0 and expanded[begin - 1].isspace():
                begin -= 1
            combo_changes.append((begin, end, ""))
            continue
        original = expanded[begin:end]
        entries = bindings(original)
        if len(entries) != 1:
            continue
        changed = rdp_binding(entries[0], aliases)
        layer_prop = re.search(r"\blayers\s*=\s*<([^>]*)>\s*;", original)
        if changed == entries[0] and layer_prop is None:
            continue
        if layer_prop:
            terms = layer_prop[1].split()
            normal_names = ("ALPHA", "ARROW", "NUM", "MOUSE", "SYM", "FN", "ALLOW", "SYS")
            ids = [normal_names.index(t) if t in normal_names else int(t, 0) for t in terms]
            if any(i < 0 or i > 7 for i in ids):
                raise ValueError("Normal combo refers to generated RDP layer: " + name)
            mapped = " ".join("RDP" if i == 0 else "RDP_" + normal_names[i] for i in ids)
        else:
            mapped = rdp_layers
            opening = original.index("{") + 1
            original = original[:opening] + "\n            layers = <" + normal_layers + ">;" + original[opening:]
        mirror = original.replace(name, name + "_RDP", 1)
        mirror = re.sub(r"\blayers\s*=\s*<[^>]*>;", "layers = <" + mapped + ">;", mirror)
        body = binding_body(mirror)
        mirror = mirror[:body.start(1)] + changed + mirror[body.end(1):]
        combo_changes.append((begin, end, original + "\n\n        " + mirror))
        generated_combos.append(name + "_RDP")
    expanded = replace_many(expanded, combo_changes)
    expanded = re.sub(r"\n[ \t]*\n[ \t]*\n+", "\n\n", expanded)
    return expanded, {"normal_layers": 8, "rdp_layers": 8,
                      "generated_combos": generated_combos}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keymap", required=True, type=Path)
    parser.add_argument("--keys-header", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result, report = generate(args.keymap.read_text(encoding="utf-8"),
                              args.keys_header.read_text(encoding="utf-8"))
    args.keymap.write_text(result, encoding="utf-8")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Generated 8 RDP layers and %d RDP combos from the normal keymap."
          % len(report["generated_combos"]))


if __name__ == "__main__":
    main()

