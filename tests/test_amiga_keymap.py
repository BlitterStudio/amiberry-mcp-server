#!/usr/bin/env python3
"""
Unit tests for the amiga_keymap module.

Keymap load files are built in code: one hunk (or two, for cross-hunk
pointers) holding a KeyMapNode, the key tables and descriptor data, plus the
relocations that turn the stored offsets into pointers.
"""

import struct

import pytest

from amiberry_mcp import amiga_keymap
from amiberry_mcp.amiga_keymap import (
    MAX_KEYMAP_FILE_SIZE,
    US_KEYMAP,
    KeymapError,
    load_keymap,
    parse_keymap,
    resolve_keymap,
)

SHIFT = 0x60
ALT = 0x64

KCF_SHIFT = 0x01
KCF_ALT = 0x02
KCF_STRING = 0x40
KCF_DEAD = 0x20
KCF_NOP = 0x80
KC_VANILLA = 0x07
DPF_MOD = 0x01
DPF_DEAD = 0x08

_NODE_AND_KEYMAP = 14 + 32
_LO_TYPES = 48
_LO_MAP = _LO_TYPES + 64
_HI_TYPES = _LO_MAP + 256
_HI_MAP = _HI_TYPES + 40
_HEAP = _HI_MAP + 160

HUNK_HEADER = 0x3F3
HUNK_CODE = 0x3E9
HUNK_DATA = 0x3EA
HUNK_RELOC32 = 0x3EC
HUNK_SYMBOL = 0x3F0
HUNK_DEBUG = 0x3F1
HUNK_END = 0x3F2
HUNK_RELOC32SHORT = 0x3FC


def plain(none: int = 0, shift: int = 0, alt: int = 0, shift_alt: int = 0) -> int:
    """Pack characters for a SHIFT|ALT (or vanilla) key, unqualified in the LSB."""
    return none | shift << 8 | alt << 16 | shift_alt << 24


class KeymapBuilder:
    """Assemble a keymap load file. Keys default to KCF_NOP."""

    def __init__(self) -> None:
        self.types = bytearray([KCF_NOP]) * 104
        self.values = [0] * 104
        self.pointer_keys: set[int] = set()
        self.heap = bytearray()

    def alloc(self, data: bytes) -> int:
        """Add data to the heap; return its offset within the heap."""
        while len(self.heap) % 4:
            self.heap.append(0)
        offset = len(self.heap)
        self.heap += data
        return offset

    def key(self, raw: int, type_byte: int, value: int, pointer: bool = False) -> None:
        self.types[raw] = type_byte
        self.values[raw] = value
        if pointer:
            self.pointer_keys.add(raw)
        else:
            self.pointer_keys.discard(raw)

    def string_key(self, raw: int, type_byte: int, pairs: list[bytes]) -> None:
        """Define a KCF_STRING key from one string per qualifier combination."""
        header = len(pairs) * 2
        body = b""
        descriptor = bytearray()
        for text in pairs:
            descriptor += bytes([len(text), header + len(body)])
            body += text
        self.key(
            raw, type_byte | KCF_STRING, self.alloc(bytes(descriptor) + body), True
        )

    def dead_key(self, raw: int, type_byte: int, pairs: list[tuple[int, int]]) -> int:
        """Define a KCF_DEAD key; return the descriptor's heap offset.

        A pair's value for DPF_MOD is filled in by modifiable_key instead.
        """
        data = b"".join(bytes(pair) for pair in pairs)
        offset = self.alloc(data)
        self.key(raw, type_byte | KCF_DEAD, offset, True)
        return offset

    def modifiable_key(self, raw: int, type_byte: int, tables: list[bytes]) -> None:
        """Define a key whose every combination is DPF_MOD with its own table."""
        count = len(tables)
        descriptor = self.alloc(bytes(count * 2))
        table_offsets = [self.alloc(table) for table in tables]
        for index, table_offset in enumerate(table_offsets):
            relative = table_offset - descriptor
            assert relative < 256
            self.heap[descriptor + index * 2] = DPF_MOD
            self.heap[descriptor + index * 2 + 1] = relative
        self.key(raw, type_byte | KCF_DEAD, descriptor, True)

    def build(self, split_heap: bool = False, short_relocs: bool = False) -> bytes:
        """Return the load file. With split_heap the heap is a second hunk."""
        head = bytearray(_HEAP)
        heap_base = 0 if split_heap else _HEAP
        slots: list[tuple[int, int, int]] = []  # (hunk, offset, target hunk)

        def put(offset: int, value: int) -> None:
            struct.pack_into(">I", head, offset, value)

        for index, pointer in enumerate(
            [_LO_TYPES, _LO_MAP, 0, 0, _HI_TYPES, _HI_MAP, 0, 0]
        ):
            put(14 + 4 * index, pointer)
            if pointer:
                slots.append((0, 14 + 4 * index, 0))
        head[_LO_TYPES : _LO_TYPES + 64] = self.types[:64]
        head[_HI_TYPES : _HI_TYPES + 40] = self.types[64:]
        for raw in range(104):
            offset = _LO_MAP + 4 * raw if raw < 64 else _HI_MAP + 4 * (raw - 64)
            put(
                offset,
                self.values[raw] + (heap_base if raw in self.pointer_keys else 0),
            )
            if raw in self.pointer_keys:
                slots.append((0, offset, 1 if split_heap else 0))

        hunks = [bytes(head) + (b"" if split_heap else bytes(self.heap))]
        if split_heap:
            hunks.append(bytes(self.heap))
        hunks = [h + bytes(-len(h) % 4) for h in hunks]

        out = bytearray()
        out += struct.pack(">IIIII", HUNK_HEADER, 0, len(hunks), 0, len(hunks) - 1)
        for hunk in hunks:
            out += struct.pack(">I", len(hunk) // 4)
        for number, hunk in enumerate(hunks):
            out += struct.pack(
                ">II", HUNK_CODE if number == 0 else HUNK_DATA, len(hunk) // 4
            )
            out += hunk
            mine = [s for s in slots if s[0] == number]
            if mine and not short_relocs:
                out += struct.pack(">I", HUNK_RELOC32)
                for target in sorted({s[2] for s in mine}):
                    offsets = [s[1] for s in mine if s[2] == target]
                    out += struct.pack(
                        f">II{len(offsets)}I", len(offsets), target, *offsets
                    )
                out += struct.pack(">I", 0)
            elif mine:
                out += struct.pack(">I", HUNK_RELOC32SHORT)
                for target in sorted({s[2] for s in mine}):
                    offsets = [s[1] for s in mine if s[2] == target]
                    out += struct.pack(
                        f">HH{len(offsets)}H", len(offsets), target, *offsets
                    )
                out += struct.pack(">H", 0)
                if len(out) % 4:
                    out += bytes(4 - len(out) % 4)
            if number == 0:
                out += struct.pack(">I", HUNK_DEBUG) + struct.pack(">I", 1) + bytes(4)
            out += struct.pack(">I", HUNK_END)
        return bytes(out)


def parse(builder: KeymapBuilder, **kwargs: bool):
    return parse_keymap(builder.build(**kwargs), "test")


class TestPlainKeys:
    def test_shift_and_alt_packing(self):
        b = KeymapBuilder()
        b.key(0x20, KCF_SHIFT | KCF_ALT, plain(0x61, 0x41, 0xE5, 0xC5))

        km = parse(b)

        assert km.strokes_for("a") == ((0x20, ()),)
        assert km.strokes_for("A") == ((0x20, (SHIFT,)),)
        assert km.strokes_for("å") == ((0x20, (ALT,)),)
        assert km.strokes_for("Å") == ((0x20, (SHIFT, ALT)),)

    def test_shift_only_key_has_two_characters(self):
        b = KeymapBuilder()
        b.key(0x29, KCF_SHIFT, plain(0xF1, 0xD1))

        km = parse(b)

        assert km.strokes_for("ñ") == ((0x29, ()),)
        assert km.strokes_for("Ñ") == ((0x29, (SHIFT,)),)

    def test_alt_only_key_second_byte_is_alt(self):
        b = KeymapBuilder()
        b.key(0x03, KCF_ALT, plain(0x33, 0x23))

        km = parse(b)

        assert km.strokes_for("3") == ((0x03, ()),)
        assert km.strokes_for("#") == ((0x03, (ALT,)),)

    def test_vanilla_key_ignores_control_combinations(self):
        b = KeymapBuilder()
        b.key(0x20, KC_VANILLA, plain(0x61, 0x41, 0xE5, 0xC5))

        km = parse(b)

        assert km.strokes_for("a") == ((0x20, ()),)
        assert km.strokes_for("Å") == ((0x20, (SHIFT, ALT)),)
        assert sorted(km.strokes) == ["\t", "\n", "A", "a", "Å", "å"]

    def test_nop_key_and_zero_character_produce_nothing(self):
        b = KeymapBuilder()
        b.key(0x20, KCF_NOP | KCF_SHIFT, plain(0x61, 0x41))
        b.key(0x21, KCF_SHIFT, plain(0x73, 0))

        km = parse(b)

        assert km.strokes_for("a") is None
        assert km.strokes_for("s") == ((0x21, ()),)
        assert "\x00" not in km.strokes

    def test_hi_keymap_keys_are_read(self):
        b = KeymapBuilder()
        b.key(0x40, 0, 0x20)
        b.key(0x5A, 0, 0x28)

        km = parse(b)

        assert km.strokes_for(" ") == ((0x40, ()),)
        assert km.strokes_for("(") == ((0x5A, ()),)


class TestStringKeys:
    def test_single_character_strings_are_typable(self):
        b = KeymapBuilder()
        b.string_key(0x30, KCF_SHIFT, [b"x", b"Y"])

        km = parse(b)

        assert km.strokes_for("x") == ((0x30, ()),)
        assert km.strokes_for("Y") == ((0x30, (SHIFT,)),)

    def test_longer_strings_are_skipped(self):
        b = KeymapBuilder()
        b.string_key(0x30, KCF_SHIFT, [b"x", b"abc"])

        km = parse(b)

        assert km.strokes_for("x") == ((0x30, ()),)
        assert km.strokes_for("a") is None
        assert km.strokes_for("b") is None


class TestDeadKeys:
    def _acute_keymap(self) -> KeymapBuilder:
        b = KeymapBuilder()
        # Key 0x2A is dead key number 1 (acute), unshifted only.
        b.dead_key(0x2A, 0, [(DPF_DEAD, 1)])
        # Key 0x12: e / E, each modified by dead key 1.
        b.modifiable_key(0x12, KCF_SHIFT, [bytes([0x65, 0xE9]), bytes([0x45, 0xC9])])
        return b

    def test_dead_key_composes_two_strokes(self):
        km = parse(self._acute_keymap())

        assert km.strokes_for("é") == ((0x2A, ()), (0x12, ()))
        assert km.strokes_for("É") == ((0x2A, ()), (0x12, (SHIFT,)))

    def test_modifiable_key_still_types_without_dead_key(self):
        km = parse(self._acute_keymap())

        assert km.strokes_for("e") == ((0x12, ()),)
        assert km.strokes_for("E") == ((0x12, (SHIFT,)),)

    def test_dead_key_alone_produces_no_character(self):
        km = parse(self._acute_keymap())

        assert not any(strokes == ((0x2A, ()),) for strokes in km.strokes.values())

    def test_dead_key_with_qualifier_is_pressed_with_it(self):
        b = KeymapBuilder()
        b.dead_key(0x2A, KCF_SHIFT, [(0, 0x27), (DPF_DEAD, 2)])
        b.modifiable_key(0x20, 0, [bytes([0x61, 0x00, 0xE4])])

        km = parse(b)

        assert km.strokes_for("'") == ((0x2A, ()),)
        assert km.strokes_for("ä") == ((0x2A, (SHIFT,)), (0x20, ()))

    def test_flag_zero_pair_in_dead_key_is_a_plain_character(self):
        b = KeymapBuilder()
        b.dead_key(0x3B, KCF_SHIFT, [(0, 0x71), (0, 0x51)])

        km = parse(b)

        assert km.strokes_for("q") == ((0x3B, ()),)
        assert km.strokes_for("Q") == ((0x3B, (SHIFT,)),)

    def test_dead_key_with_double_dead_factor_composes_by_its_number(self):
        b = KeymapBuilder()
        # Dead key number 1 with factor 3 in the high nibble.
        b.dead_key(0x2A, 0, [(DPF_DEAD, 0x31)])
        b.modifiable_key(0x12, 0, [bytes([0x65, 0xE9, 0x00, 0x00, 0x00])])

        km = parse(b)

        assert km.strokes_for("é") == ((0x2A, ()), (0x12, ()))
        assert km.strokes_for("e") == ((0x12, ()),)

    def test_direct_key_beats_dead_key_composition(self):
        b = self._acute_keymap()
        b.key(0x29, 0, 0xE9)

        km = parse(b)

        assert km.strokes_for("é") == ((0x29, ()),)


class TestPreference:
    def test_main_block_beats_keypad(self):
        b = KeymapBuilder()
        b.key(0x0F, 0, 0x30)  # keypad 0
        b.key(0x0A, 0, 0x30)  # main-row 0

        assert parse(b).strokes_for("0") == ((0x0A, ()),)

    def test_main_block_with_shift_beats_unqualified_keypad(self):
        b = KeymapBuilder()
        b.key(0x5C, 0, 0x2F)  # keypad /
        b.key(0x07, KCF_SHIFT, plain(0x37, 0x2F))

        assert parse(b).strokes_for("/") == ((0x07, (SHIFT,)),)

    def test_keypad_is_used_when_it_is_the_only_source(self):
        b = KeymapBuilder()
        b.key(0x5C, 0, 0x2F)

        assert parse(b).strokes_for("/") == ((0x5C, ()),)

    def test_fewer_qualifiers_win_among_main_keys(self):
        b = KeymapBuilder()
        b.key(0x02, KCF_SHIFT | KCF_ALT, plain(0x32, 0x40, 0, 0x40))

        assert parse(b).strokes_for("@") == ((0x02, (SHIFT,)),)

    def test_lowest_raw_key_breaks_remaining_ties(self):
        b = KeymapBuilder()
        b.key(0x31, 0, 0x7A)
        b.key(0x10, 0, 0x7A)

        assert parse(b).strokes_for("z") == ((0x10, ()),)


class TestWhitespaceAndReturn:
    def test_newline_and_tab_use_return_and_tab_keys(self):
        b = KeymapBuilder()
        b.key(0x44, 0, 0x0D)  # the keymap says CR for Return
        b.key(0x42, KCF_NOP, 0)  # and nothing at all for Tab

        km = parse(b)

        assert km.strokes_for("\n") == ((0x44, ()),)
        assert km.strokes_for("\t") == ((0x42, ()),)
        assert km.strokes_for("\r") == ((0x44, ()),)

    def test_newline_is_not_taken_from_another_key(self):
        b = KeymapBuilder()
        b.key(0x43, 0, 0x0A)  # some key that yields LF

        assert parse(b).strokes_for("\n") == ((0x44, ()),)

    def test_us_keymap_has_return_tab_and_space(self):
        assert US_KEYMAP.strokes_for("\n") == ((0x44, ()),)
        assert US_KEYMAP.strokes_for("\t") == ((0x42, ()),)
        assert US_KEYMAP.strokes_for(" ") == ((0x40, ()),)


class TestUsKeymap:
    def test_us_raw_codes(self):
        assert US_KEYMAP.strokes_for("a") == ((0x20, ()),)
        assert US_KEYMAP.strokes_for("A") == ((0x20, (SHIFT,)),)
        assert US_KEYMAP.strokes_for(":") == ((0x29, (SHIFT,)),)
        assert US_KEYMAP.strokes_for(";") == ((0x29, ()),)
        assert US_KEYMAP.strokes_for("`") == ((0x00, ()),)
        assert US_KEYMAP.strokes_for("~") == ((0x00, (SHIFT,)),)
        assert US_KEYMAP.strokes_for('"') == ((0x2A, (SHIFT,)),)

    def test_every_printable_ascii_character_is_typable(self):
        assert [c for c in map(chr, range(32, 127)) if c not in US_KEYMAP.strokes] == []

    def test_non_us_characters_are_absent(self):
        assert US_KEYMAP.strokes_for("é") is None
        assert US_KEYMAP.strokes_for("€") is None


class TestHunkLayout:
    def test_pointers_across_hunks_resolve(self):
        b = KeymapBuilder()
        b.string_key(0x30, KCF_SHIFT, [b"x", b"Y"])
        b.modifiable_key(0x12, KCF_SHIFT, [bytes([0x65, 0xE9]), bytes([0x45, 0xC9])])
        b.dead_key(0x2A, 0, [(DPF_DEAD, 1)])

        km = parse(b, split_heap=True)

        assert km.strokes_for("Y") == ((0x30, (SHIFT,)),)
        assert km.strokes_for("é") == ((0x2A, ()), (0x12, ()))

    def test_short_relocations_match_long_relocations(self):
        b = KeymapBuilder()
        b.key(0x20, KCF_SHIFT, plain(0x61, 0x41))
        b.string_key(0x30, KCF_SHIFT, [b"x", b"Y"])

        long_form = parse(b, split_heap=True)
        short_form = parse(b, split_heap=True, short_relocs=True)

        assert short_form.strokes == long_form.strokes
        assert short_form.strokes_for("Y") == ((0x30, (SHIFT,)),)

    def test_symbol_hunk_is_skipped(self):
        b = KeymapBuilder()
        b.key(0x20, 0, 0x61)
        data = bytearray(b.build())
        symbol = struct.pack(">I", HUNK_SYMBOL) + struct.pack(">I", 1) + b"abcd"
        symbol += struct.pack(">II", 0x1234, 0)
        end = len(data) - 4
        data[end:end] = symbol

        assert parse_keymap(bytes(data)).strokes_for("a") == ((0x20, ()),)


class TestMalformedFiles:
    def test_keymap_error_is_a_value_error(self):
        assert issubclass(KeymapError, ValueError)

    def test_bad_magic(self):
        data = bytearray(KeymapBuilder().build())
        data[0:4] = struct.pack(">I", 0x3E7)

        with pytest.raises(KeymapError, match="magic"):
            parse_keymap(bytes(data))

    def test_empty_file(self):
        with pytest.raises(KeymapError, match="truncated"):
            parse_keymap(b"")

    @pytest.mark.parametrize("cut", [10, 40, 100, 600, -1])
    def test_truncated_file(self, cut):
        data = KeymapBuilder().build()

        with pytest.raises(KeymapError, match="truncated"):
            parse_keymap(data[:cut])

    def test_pointer_out_of_range(self):
        b = KeymapBuilder()
        b.key(0x20, KCF_SHIFT | KCF_STRING, 0x00FF0000, pointer=False)

        with pytest.raises(KeymapError, match="outside the loaded hunks"):
            parse(b)

    def test_null_table_pointer(self):
        data = bytearray(KeymapBuilder().build())
        # Hunk 0 data starts after: header (5 longs + 1 size) + CODE + size.
        code_start = 4 * 8
        struct.pack_into(">I", data, code_start + 14, 0)

        with pytest.raises(KeymapError, match="outside the loaded hunks"):
            parse_keymap(bytes(data))

    def test_relocation_to_missing_hunk(self):
        data = bytearray(KeymapBuilder().build())
        reloc = bytes(data).index(struct.pack(">I", HUNK_RELOC32))
        # RELOC32: type, count, target hunk, offsets...
        struct.pack_into(">I", data, reloc + 8, 5)

        with pytest.raises(KeymapError, match="missing hunk"):
            parse_keymap(bytes(data))

    def test_relocation_offset_outside_hunk(self):
        data = bytearray(KeymapBuilder().build())
        reloc = bytes(data).index(struct.pack(">I", HUNK_RELOC32))
        struct.pack_into(">I", data, reloc + 12, 0x10000)

        with pytest.raises(KeymapError, match="outside hunk"):
            parse_keymap(bytes(data))

    def test_unsupported_hunk_type(self):
        data = bytearray(KeymapBuilder().build())
        reloc = bytes(data).index(struct.pack(">I", HUNK_RELOC32))
        struct.pack_into(">I", data, reloc, 0x3F5)

        with pytest.raises(KeymapError, match="unsupported hunk type"):
            parse_keymap(bytes(data))

    def test_first_hunk_too_small_for_a_keymap_node(self):
        data = struct.pack(
            ">IIIIIIIII", HUNK_HEADER, 0, 1, 0, 0, 2, HUNK_CODE, 2, 0
        ) + struct.pack(">III", 0, HUNK_END, 0)

        with pytest.raises(KeymapError, match="too small"):
            parse_keymap(data)

    def test_huge_declared_hunk_is_rejected(self):
        data = struct.pack(">IIIII", HUNK_HEADER, 0, 1, 0, 0) + struct.pack(
            ">I", 0x3FFFFFFF
        )

        with pytest.raises(KeymapError, match="too large"):
            parse_keymap(data)


class TestLoadKeymap:
    @pytest.fixture(autouse=True)
    def _clear_cache(self):
        amiga_keymap._cache.clear()
        yield
        amiga_keymap._cache.clear()

    def _keymap_file(self, tmp_path, char=0x61, name="km"):
        b = KeymapBuilder()
        b.key(0x20, 0, char)
        path = tmp_path / name
        path.write_bytes(b.build())
        return path

    def test_loads_a_file(self, tmp_path):
        km = load_keymap(self._keymap_file(tmp_path))

        assert km.name == "km"
        assert km.strokes_for("a") == ((0x20, ()),)

    def test_missing_file_is_a_keymap_error(self, tmp_path):
        with pytest.raises(KeymapError, match="Cannot read keymap"):
            load_keymap(tmp_path / "nope")

    def test_directory_is_a_keymap_error(self, tmp_path):
        with pytest.raises(KeymapError, match="not a file"):
            load_keymap(tmp_path)

    def test_oversized_file_is_rejected_before_parsing(self, tmp_path):
        path = tmp_path / "big"
        path.write_bytes(bytes(MAX_KEYMAP_FILE_SIZE + 1))

        with pytest.raises(KeymapError, match="at most"):
            load_keymap(path)

    def test_malformed_file_error_names_the_file(self, tmp_path):
        path = tmp_path / "junk"
        path.write_bytes(b"not a keymap at all")

        with pytest.raises(KeymapError, match="junk"):
            load_keymap(path)

    def test_cache_hit_skips_parsing(self, tmp_path, monkeypatch):
        path = self._keymap_file(tmp_path)
        calls = []
        real = amiga_keymap.parse_keymap
        monkeypatch.setattr(
            amiga_keymap,
            "parse_keymap",
            lambda *args: calls.append(args) or real(*args),
        )

        first = load_keymap(path)
        second = load_keymap(str(path))

        assert first is second
        assert len(calls) == 1

    def test_changed_file_is_parsed_again(self, tmp_path):
        path = self._keymap_file(tmp_path, char=0x61)
        assert load_keymap(path).strokes_for("a") is not None

        b = KeymapBuilder()
        b.key(0x20, 0, 0x62)
        b.key(0x21, 0, 0x63)  # a different size as well as content
        b.alloc(b"padding")
        path.write_bytes(b.build())

        km = load_keymap(path)

        assert km.strokes_for("a") is None
        assert km.strokes_for("b") == ((0x20, ()),)


class TestResolveKeymap:
    @pytest.fixture(autouse=True)
    def _clean(self, monkeypatch):
        monkeypatch.delenv("AMIBERRY_KEYMAP", raising=False)
        amiga_keymap._cache.clear()
        yield
        amiga_keymap._cache.clear()

    def _file(self, tmp_path, name, char):
        b = KeymapBuilder()
        b.key(0x20, 0, char)
        path = tmp_path / name
        path.write_bytes(b.build())
        return path

    def test_default_is_us(self):
        assert resolve_keymap() is US_KEYMAP
        assert resolve_keymap("  ") is US_KEYMAP

    def test_environment_supplies_the_default(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AMIBERRY_KEYMAP", str(self._file(tmp_path, "env", 0x61)))

        assert resolve_keymap().name == "env"

    def test_argument_overrides_the_environment(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AMIBERRY_KEYMAP", str(self._file(tmp_path, "env", 0x61)))
        explicit = self._file(tmp_path, "arg", 0x62)

        assert resolve_keymap(str(explicit)).name == "arg"

    def test_bad_argument_does_not_fall_back_to_us(self, tmp_path):
        with pytest.raises(KeymapError):
            resolve_keymap(str(tmp_path / "missing"))

    def test_bad_environment_path_is_an_error_naming_the_variable(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("AMIBERRY_KEYMAP", str(tmp_path / "missing"))

        with pytest.raises(KeymapError, match="AMIBERRY_KEYMAP"):
            resolve_keymap()
