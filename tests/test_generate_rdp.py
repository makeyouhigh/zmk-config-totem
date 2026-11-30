import importlib.util
import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_rdp", ROOT / "scripts/generate_rdp.py")
rdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rdp)


class GeneratedRdpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = ("ALPHA", "ARROW", "NUM", "MOUSE", "SYM", "FN", "ALLOW", "SYS")
        layers = []
        for index, name in enumerate(names):
            keys = ["&kp A"] * 38
            if name == "NUM":
                keys[6] = "&kp N7"
            if name == "SYM":
                keys[10], keys[22] = "&kp LEFT_BRACKET", "&kp EXCLAMATION"
            if name == "SYS":
                keys[15] = "&rdp_status_off"
            layers.append('%s_layer { label = "%s"; bindings = <%s>; };'
                          % (name, name, " ".join(keys)))
        for index, name in enumerate(names):
            node = "RDP_layer" if index == 0 else "RDP_" + name + "_layer"
            layers.append('%s { label = "RDP_%s"; bindings = <%s>; };'
                          % (node, name, " ".join(["&trans"] * 38)))
        cls.source = ('/ { combos { compatible = "zmk,combos"; '
                      'COMBO_SAVE { layers = <0 1 2 3 4 5 6 7>; '
                      'bindings = <&kp LC(S)>; key-positions = <11 12>; }; }; '
                      'keymap { compatible = "zmk,keymap"; ' +
                      " ".join(layers) + " }; };")
        header = Path(os.environ.get("ZMK_KEYS_HEADER", str(ROOT / "reference/keys.h")))
        cls.header = header.read_text(encoding="utf-8")

    def block(self, text, parent, name):
        return next(text[a:b] for n, a, b in rdp.children(text, parent) if n == name)

    def edit_layer(self, source, name, edit):
        block = self.block(source, "keymap", name)
        return source.replace(block, edit(block), 1)

    def build(self, source=None):
        return rdp.generate(self.source if source is None else source, self.header)[0]

    def test_preserves_normal_layers_and_has_sixteen_layers(self):
        built = self.build()
        self.assertEqual(len(rdp.children(built, "keymap")), 16)
        for name, a, b in rdp.children(self.source, "keymap")[:8]:
            self.assertEqual(rdp.bindings(self.source[a:b]),
                             rdp.bindings(self.block(built, "keymap", name)))

    def test_normal_num_edit_reaches_rdp_num(self):
        changed = self.edit_layer(self.source, "NUM_layer",
                                  lambda b: b.replace("&kp N7", "&kp N9", 1))
        mirrored = self.block(self.build(changed), "keymap", "RDP_NUM_layer")
        self.assertEqual(rdp.bindings(mirrored)[6], "&kp N9")

    def test_symbol_change_gets_rdp_timing(self):
        changed = self.edit_layer(self.source, "SYM_layer",
                                  lambda b: b.replace("&kp EXCLAMATION", "&kp LS(N2)", 1))
        mirrored = self.block(self.build(changed), "keymap", "RDP_SYM_layer")
        self.assertIn("&rdp_chord LSHFT LS(N2)", rdp.bindings(mirrored))
        self.assertIn("&kp LEFT_BRACKET", rdp.bindings(mirrored))

    def test_moved_status_key_tracks_its_new_position(self):
        block = self.block(self.source, "keymap", "SYS_layer")
        entries = rdp.bindings(block)
        entries[15], entries[16] = "&none", "&rdp_status_off"
        prop = rdp.binding_body(block)
        changed_block = block[:prop.start(1)] + " ".join(entries) + block[prop.end(1):]
        built = self.build(self.source.replace(block, changed_block, 1))
        mirrored = rdp.bindings(self.block(built, "keymap", "RDP_SYS_layer"))
        self.assertEqual(mirrored[15:17], ["&none", "&rdp_status_on"])

    def test_modified_combo_edit_reaches_rdp_combo(self):
        changed = self.source.replace("bindings = <&kp LC(S)>;",
                                      "bindings = <&kp LA(G)>;", 1)
        built = self.build(changed)
        mirrored = self.block(built, "combos", "COMBO_SAVE_RDP")
        self.assertEqual(rdp.bindings(mirrored), ["&rdp_chord LALT LA(G)"])

    def test_modifier_removal_keeps_combo_available_in_rdp(self):
        changed = self.source.replace("bindings = <&kp LC(S)>;",
                                      "bindings = <&kp F2>;", 1)
        mirrored = self.block(self.build(changed), "combos", "COMBO_SAVE_RDP")
        self.assertEqual(rdp.bindings(mirrored), ["&kp F2"])

    def test_scoped_macro_combo_is_mirrored(self):
        changed = self.source.replace("bindings = <&kp LC(S)>;",
                                      "bindings = <&WINMINIMIZE>;", 1)
        mirrored = self.block(self.build(changed), "combos", "COMBO_SAVE_RDP")
        self.assertEqual(rdp.bindings(mirrored), ["&WINMINIMIZE"])

    def test_global_modified_combo_is_split_into_two_modes(self):
        changed = self.source.replace("layers = <0 1 2 3 4 5 6 7>;", "", 1)
        built = self.build(changed)
        original = self.block(built, "combos", "COMBO_SAVE")
        mirrored = self.block(built, "combos", "COMBO_SAVE_RDP")
        self.assertIn("layers = <0 1 2 3 4 5 6 7>;", original)
        self.assertIn("layers = <RDP RDP_ARROW", mirrored)

    def test_custom_alias_and_nested_modifiers(self):
        changed = "#define CUSTOM_SYMBOL LC(LS(N8))\n" + self.edit_layer(
            self.source, "SYM_layer",
            lambda b: b.replace("&kp EXCLAMATION", "&kp CUSTOM_SYMBOL", 1))
        mirrored = self.block(self.build(changed), "keymap", "RDP_SYM_layer")
        self.assertIn("&rdp_chord LC(LSHFT) CUSTOM_SYMBOL", rdp.bindings(mirrored))

    def test_combo_layer_restriction_is_mapped(self):
        original = self.block(self.source, "combos", "COMBO_SAVE")
        changed = re.sub(r"layers\s*=\s*<[^>]*>;", "layers = <ALPHA SYM>;", original)
        mirrored = self.block(self.build(self.source.replace(original, changed, 1)),
                              "combos", "COMBO_SAVE_RDP")
        self.assertIn("layers = <RDP RDP_SYM>;", mirrored)

    def test_idempotent(self):
        built = self.build()
        self.assertEqual(self.build(built), built)

    def test_invalid_normal_key_count_fails(self):
        changed = self.edit_layer(self.source, "NUM_layer",
                                  lambda b: b.replace("&kp N7", "", 1))
        with self.assertRaisesRegex(ValueError, "38 bindings"):
            self.build(changed)


if __name__ == "__main__":
    unittest.main()

