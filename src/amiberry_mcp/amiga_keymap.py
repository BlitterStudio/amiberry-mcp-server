"""AmigaOS keymap parsing and character-to-keystroke tables.

``runtime_send_text`` presses raw keys and the guest's active keymap turns them
into characters. To type the right characters on a non-US keymap, this module
reads an AmigaOS keymap file (a load file as found in ``DEVS:Keymaps``) and
inverts its ``struct KeyMap`` into a table from character to the keystrokes
that produce it.

A keystroke is ``(raw_key, qualifier_raw_keys)``. A character is one keystroke,
or several when it needs a dead key first (a dead acute followed by ``e`` gives
``é``).
"""

import os
import stat
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

# Raw keys
RAW_TAB = 0x42
RAW_RETURN = 0x44
RAW_LEFT_SHIFT = 0x60
RAW_LEFT_ALT = 0x64

# Keymap type byte (devices/keymap.h)
_KCF_SHIFT = 0x01
_KCF_ALT = 0x02
_KCF_CONTROL = 0x04
_KCF_DEAD = 0x20
_KCF_STRING = 0x40
_KCF_NOP = 0x80
_KC_VANILLA = 0x07

# Dead key descriptor flags
_DPF_MOD = 0x01
_DPF_DEAD = 0x08

_LO_KEYS = 0x40
_HI_KEYS = 0x28
_LAST_RAW_KEY = _LO_KEYS + _HI_KEYS

# Raw keys on the numeric keypad. They lose ties against main-block keys.
_KEYPAD_KEYS = frozenset(
    {0x0F, 0x1D, 0x1E, 0x1F, 0x2D, 0x2E, 0x2F, 0x3C, 0x3D, 0x3E, 0x3F}
    | {0x43, 0x4A, 0x5A, 0x5B, 0x5C, 0x5D, 0x5E}
)

# Hunk types (dos/doshunks.h)
_HUNK_NAME = 0x3E8
_HUNK_CODE = 0x3E9
_HUNK_DATA = 0x3EA
_HUNK_BSS = 0x3EB
_HUNK_RELOC32 = 0x3EC
_HUNK_SYMBOL = 0x3F0
_HUNK_DEBUG = 0x3F1
_HUNK_END = 0x3F2
_HUNK_HEADER = 0x3F3
_HUNK_DREL32 = 0x3F7
_HUNK_RELOC32SHORT = 0x3FC

MAX_KEYMAP_FILE_SIZE = 64 * 1024
_MAX_HUNKS = 64
_MAX_IMAGE_SIZE = 1024 * 1024
# Loaded hunks start above zero so that a null pointer never lands inside one.
_IMAGE_BASE = 0x1000
_NODE_SIZE = 14
_KEYMAP_SIZE = 32

Stroke = tuple[int, tuple[int, ...]]


class KeymapError(ValueError):
    """The keymap file is missing, unreadable, or malformed."""


# US keyboard layout: character to (raw key, needs Shift). This is what the guest
# types when no keymap is given and its active keymap is the default US one.
_US_RAW_KEYS: dict[str, tuple[int, bool]] = {
    # Lowercase letters (no shift)
    "a": (0x20, False),
    "b": (0x35, False),
    "c": (0x33, False),
    "d": (0x22, False),
    "e": (0x12, False),
    "f": (0x23, False),
    "g": (0x24, False),
    "h": (0x25, False),
    "i": (0x17, False),
    "j": (0x26, False),
    "k": (0x27, False),
    "l": (0x28, False),
    "m": (0x37, False),
    "n": (0x36, False),
    "o": (0x18, False),
    "p": (0x19, False),
    "q": (0x10, False),
    "r": (0x13, False),
    "s": (0x21, False),
    "t": (0x14, False),
    "u": (0x16, False),
    "v": (0x34, False),
    "w": (0x11, False),
    "x": (0x32, False),
    "y": (0x15, False),
    "z": (0x31, False),
    # Uppercase letters (shift)
    "A": (0x20, True),
    "B": (0x35, True),
    "C": (0x33, True),
    "D": (0x22, True),
    "E": (0x12, True),
    "F": (0x23, True),
    "G": (0x24, True),
    "H": (0x25, True),
    "I": (0x17, True),
    "J": (0x26, True),
    "K": (0x27, True),
    "L": (0x28, True),
    "M": (0x37, True),
    "N": (0x36, True),
    "O": (0x18, True),
    "P": (0x19, True),
    "Q": (0x10, True),
    "R": (0x13, True),
    "S": (0x21, True),
    "T": (0x14, True),
    "U": (0x16, True),
    "V": (0x34, True),
    "W": (0x11, True),
    "X": (0x32, True),
    "Y": (0x15, True),
    "Z": (0x31, True),
    # Numbers (no shift)
    "1": (0x01, False),
    "2": (0x02, False),
    "3": (0x03, False),
    "4": (0x04, False),
    "5": (0x05, False),
    "6": (0x06, False),
    "7": (0x07, False),
    "8": (0x08, False),
    "9": (0x09, False),
    "0": (0x0A, False),
    # Shifted number row symbols (US layout)
    "!": (0x01, True),
    "@": (0x02, True),
    "#": (0x03, True),
    "$": (0x04, True),
    "%": (0x05, True),
    "^": (0x06, True),
    "&": (0x07, True),
    "*": (0x08, True),
    "(": (0x09, True),
    ")": (0x0A, True),
    # Punctuation (no shift)
    "-": (0x0B, False),
    "=": (0x0C, False),
    "\\": (0x0D, False),
    "[": (0x1A, False),
    "]": (0x1B, False),
    ";": (0x29, False),
    "'": (0x2A, False),
    ",": (0x38, False),
    ".": (0x39, False),
    "/": (0x3A, False),
    "`": (0x00, False),
    # Shifted punctuation
    "_": (0x0B, True),
    "+": (0x0C, True),
    "|": (0x0D, True),
    "{": (0x1A, True),
    "}": (0x1B, True),
    ":": (0x29, True),
    '"': (0x2A, True),
    "<": (0x38, True),
    ">": (0x39, True),
    "?": (0x3A, True),
    "~": (0x00, True),
    # Whitespace
    " ": (0x40, False),
    "\n": (0x44, False),
    "\t": (0x42, False),
}


@dataclass(frozen=True)
class Keymap:
    """Characters mapped to the keystrokes that type them on the guest."""

    name: str
    strokes: dict[str, tuple[Stroke, ...]]

    def strokes_for(self, char: str) -> tuple[Stroke, ...] | None:
        """Return the keystrokes for a character, or None if it cannot be typed."""
        return self.strokes.get(char)


def _build_us_keymap() -> Keymap:
    strokes: dict[str, tuple[Stroke, ...]] = {}
    for char, (raw, shifted) in _US_RAW_KEYS.items():
        quals = (RAW_LEFT_SHIFT,) if shifted else ()
        strokes[char] = ((raw, quals),)
    return Keymap("US", strokes)


US_KEYMAP = _build_us_keymap()


class _Reader:
    """Big-endian reader over the bytes of a load file."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self.pos = 0

    def take(self, count: int) -> bytes:
        end = self.pos + count
        if count < 0 or end > len(self._data):
            raise KeymapError("file is truncated")
        chunk = self._data[self.pos : end]
        self.pos = end
        return chunk

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def u16(self) -> int:
        return struct.unpack(">H", self.take(2))[0]

    def skip_longs(self, count: int) -> None:
        self.take(count * 4)

    def align_long(self) -> None:
        if self.pos % 4:
            self.take(4 - self.pos % 4)


class _Image:
    """Hunks laid out in one address space, with relocations applied."""

    def __init__(self, hunks: list[bytearray]) -> None:
        self.bases: list[int] = []
        self._mem = bytearray()
        address = _IMAGE_BASE
        for hunk in hunks:
            self.bases.append(address)
            self._mem += hunk
            address += len(hunk)

    def hunk_size(self, index: int) -> int:
        end = self.bases[index + 1] if index + 1 < len(self.bases) else self.end_address
        return end - self.bases[index]

    @property
    def end_address(self) -> int:
        return _IMAGE_BASE + len(self._mem)

    def relocate(self, hunk: int, target: int, offset: int) -> None:
        if target >= len(self.bases):
            raise KeymapError(f"relocation refers to missing hunk {target}")
        if offset < 0 or offset + 4 > self.hunk_size(hunk):
            raise KeymapError(f"relocation offset 0x{offset:X} is outside hunk {hunk}")
        at = self.bases[hunk] + offset - _IMAGE_BASE
        value = struct.unpack_from(">I", self._mem, at)[0] + self.bases[target]
        struct.pack_into(">I", self._mem, at, value & 0xFFFFFFFF)

    def read(self, address: int, count: int) -> bytes:
        """Read bytes at an address; raise if any of them lie outside the hunks."""
        if address < _IMAGE_BASE or address + count > self.end_address:
            raise KeymapError(f"pointer 0x{address:X} is outside the loaded hunks")
        at = address - _IMAGE_BASE
        return bytes(self._mem[at : at + count])

    def u32(self, address: int) -> int:
        return struct.unpack(">I", self.read(address, 4))[0]


def _read_hunk_file(data: bytes) -> _Image:
    """Parse a load file into a relocated memory image."""
    reader = _Reader(data)
    if reader.u32() != _HUNK_HEADER:
        raise KeymapError("not an AmigaOS load file (bad magic)")

    while (name_longs := reader.u32()) != 0:
        reader.skip_longs(name_longs)
    reader.u32()  # table size
    first = reader.u32()
    last = reader.u32()
    count = last - first + 1
    if last < first or count > _MAX_HUNKS:
        raise KeymapError(f"unsupported hunk count {last - first + 1}")
    declared: list[int] = []
    for _ in range(count):
        size_word = reader.u32()
        if size_word >> 30 == 3:
            reader.u32()  # explicit memory flags
        declared.append((size_word & 0x3FFFFFFF) * 4)
    if sum(declared) > _MAX_IMAGE_SIZE:
        raise KeymapError("declared hunk sizes are too large")

    contents: list[bytearray] = []
    relocs: list[tuple[int, int, int]] = []
    for index in range(count):
        body = bytearray()
        while True:
            hunk_type = reader.u32() & 0x3FFFFFFF
            if hunk_type in (_HUNK_CODE, _HUNK_DATA):
                longs = reader.u32() & 0x3FFFFFFF
                if longs * 4 > _MAX_IMAGE_SIZE:
                    raise KeymapError("hunk is too large")
                body = bytearray(reader.take(longs * 4))
            elif hunk_type == _HUNK_BSS:
                longs = reader.u32() & 0x3FFFFFFF
                if longs * 4 > _MAX_IMAGE_SIZE:
                    raise KeymapError("hunk is too large")
                body = bytearray(longs * 4)
            elif hunk_type == _HUNK_RELOC32:
                while (entries := reader.u32()) != 0:
                    target = reader.u32()
                    for _ in range(entries):
                        relocs.append((index, target, reader.u32()))
            elif hunk_type in (_HUNK_RELOC32SHORT, _HUNK_DREL32):
                while (entries := reader.u16()) != 0:
                    target = reader.u16()
                    for _ in range(entries):
                        relocs.append((index, target, reader.u16()))
                reader.align_long()
            elif hunk_type == _HUNK_SYMBOL:
                while (name_longs := reader.u32() & 0x00FFFFFF) != 0:
                    reader.skip_longs(name_longs + 1)
            elif hunk_type in (_HUNK_DEBUG, _HUNK_NAME):
                reader.skip_longs(reader.u32())
            elif hunk_type == _HUNK_END:
                break
            else:
                raise KeymapError(f"unsupported hunk type 0x{hunk_type:X}")
        if len(body) < declared[index]:
            body += bytes(declared[index] - len(body))
        contents.append(body)

    image = _Image(contents)
    for hunk, target, offset in relocs:
        image.relocate(hunk, target, offset)
    return image


def _combo_qualifiers(
    type_byte: int, vanilla: bool
) -> list[tuple[int, tuple[int, ...]]]:
    """List (index, qualifier raw keys) for each combination a key type defines.

    The index selects the byte (plain keys) or descriptor pair (strings, dead
    keys). Combinations that involve Control are left out: they are never typed.
    """
    bits = (
        [_KCF_SHIFT, _KCF_ALT] if vanilla else [b for b in (1, 2, 4) if type_byte & b]
    )
    combos: list[tuple[int, tuple[int, ...]]] = []
    for index in range(1 << len(bits)):
        mask = 0
        for position, bit in enumerate(bits):
            if index >> position & 1:
                mask |= bit
        if mask & _KCF_CONTROL:
            continue
        quals: list[int] = []
        if mask & _KCF_SHIFT:
            quals.append(RAW_LEFT_SHIFT)
        if mask & _KCF_ALT:
            quals.append(RAW_LEFT_ALT)
        combos.append((index, tuple(quals)))
    return combos


def _combo_count(type_byte: int) -> int:
    return 1 << bin(type_byte & 7).count("1")


def _rank(strokes: tuple[Stroke, ...]) -> tuple[int, bool, int, tuple[int, ...]]:
    """Order alternatives: fewer strokes, main block, fewer qualifiers, low key.

    A keypad key loses even to a main-block key that needs Shift. The Spanish
    keymap, for one, has "/" on the keypad and on Shift+7; the main block is the
    one a user types on.
    """
    return (
        len(strokes),
        any(raw in _KEYPAD_KEYS for raw, _ in strokes),
        sum(len(quals) for _, quals in strokes),
        tuple(raw for raw, _ in strokes),
    )


def parse_keymap(data: bytes, name: str = "keymap") -> Keymap:
    """Build a typing table from the bytes of an AmigaOS keymap load file.

    Raises:
        KeymapError: If the data is not a well-formed keymap.
    """
    image = _read_hunk_file(data)
    if image.hunk_size(0) < _NODE_SIZE + _KEYMAP_SIZE:
        raise KeymapError("first hunk is too small to hold a KeyMapNode")
    node = image.bases[0] + _NODE_SIZE
    (
        lo_types,
        lo_map,
        _lo_capsable,
        _lo_repeatable,
        hi_types,
        hi_map,
        _hi_capsable,
        _hi_repeatable,
    ) = struct.unpack(">8I", image.read(node, _KEYMAP_SIZE))

    types = image.read(lo_types, _LO_KEYS) + image.read(hi_types, _HI_KEYS)
    values = struct.unpack(
        f">{_LAST_RAW_KEY}I",
        image.read(lo_map, _LO_KEYS * 4) + image.read(hi_map, _HI_KEYS * 4),
    )

    direct: dict[str, list[tuple[Stroke, ...]]] = {}
    dead_strokes: dict[int, list[Stroke]] = {}
    modifiable: list[tuple[Stroke, int]] = []

    def add(char_code: int, *strokes: Stroke) -> None:
        if char_code:
            direct.setdefault(chr(char_code), []).append(strokes)

    for raw in range(_LAST_RAW_KEY):
        type_byte = types[raw]
        value = values[raw]
        if type_byte & _KCF_NOP:
            continue
        if type_byte & _KCF_STRING:
            descriptor = value
            pairs = image.read(descriptor, _combo_count(type_byte) * 2)
            for index, quals in _combo_qualifiers(type_byte, False):
                length, offset = pairs[index * 2], pairs[index * 2 + 1]
                if length == 1:
                    char = image.read(descriptor + offset, 1)[0]
                    add(char, (raw, quals))
        elif type_byte & _KCF_DEAD:
            descriptor = value
            pairs = image.read(descriptor, _combo_count(type_byte) * 2)
            for index, quals in _combo_qualifiers(type_byte, False):
                flag, byte = pairs[index * 2], pairs[index * 2 + 1]
                stroke = (raw, quals)
                if flag & _DPF_DEAD:
                    # The low nibble is the dead key's number. The high nibble
                    # only matters when two dead keys precede a key, which is
                    # never typed; German, for one, sets it on its dead keys.
                    if byte & 0x0F:
                        dead_strokes.setdefault(byte & 0x0F, []).append(stroke)
                if flag & _DPF_MOD:
                    modifiable.append((stroke, descriptor + byte))
                elif flag == 0:
                    add(byte, stroke)
        else:
            vanilla = type_byte & 7 == _KC_VANILLA
            for index, quals in _combo_qualifiers(type_byte, vanilla):
                add(value >> (8 * index) & 0xFF, (raw, quals))

    longest = max(dead_strokes, default=0)
    for stroke, table in modifiable:
        add(image.read(table, 1)[0], stroke)
        for number in range(1, longest + 1):
            composed = (
                image.read(table + number, 1)[0]
                if _in_image(image, table + number)
                else 0
            )
            for dead in dead_strokes.get(number, ()):
                add(composed, dead, stroke)

    strokes_by_char = {
        char: min(alternatives, key=_rank) for char, alternatives in direct.items()
    }
    # The keymap gives CR for Return and the usual control codes for Tab; type
    # them by their keys regardless of what the keymap says.
    strokes_by_char["\n"] = ((RAW_RETURN, ()),)
    strokes_by_char["\t"] = ((RAW_TAB, ()),)
    return Keymap(name, strokes_by_char)


def _in_image(image: _Image, address: int) -> bool:
    return _IMAGE_BASE <= address < image.end_address


_cache: dict[tuple[str, int, int], Keymap] = {}
_cache_lock = threading.Lock()


def load_keymap(path: str | Path) -> Keymap:
    """Load an AmigaOS keymap file from the host file system.

    Parsed keymaps are cached by resolved path, modification time and size.

    Raises:
        KeymapError: If the file cannot be read or is not a valid keymap.
    """
    try:
        resolved = Path(path).expanduser().resolve(strict=True)
        info = resolved.stat()
    except OSError as e:
        raise KeymapError(f"Cannot read keymap '{path}': {e.strerror or e}") from e
    if not stat.S_ISREG(info.st_mode):
        raise KeymapError(f"Keymap '{path}' is not a file")
    if info.st_size > MAX_KEYMAP_FILE_SIZE:
        raise KeymapError(
            f"Keymap '{path}' is {info.st_size} bytes; "
            f"keymap files are at most {MAX_KEYMAP_FILE_SIZE} bytes"
        )

    key = (str(resolved), info.st_mtime_ns, info.st_size)
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None:
        return cached

    try:
        data = resolved.read_bytes()
    except OSError as e:
        raise KeymapError(f"Cannot read keymap '{path}': {e.strerror or e}") from e
    try:
        keymap = parse_keymap(data, resolved.stem)
    except KeymapError as e:
        raise KeymapError(f"Invalid keymap file '{path}': {e}") from e
    with _cache_lock:
        _cache[key] = keymap
    return keymap


def resolve_keymap(path: str | None = None) -> Keymap:
    """Pick the keymap to type with: the given file, else AMIBERRY_KEYMAP, else US.

    A path that cannot be loaded is an error; it never falls back to US.

    Raises:
        KeymapError: If the selected keymap file cannot be loaded.
    """
    selected = (path or "").strip()
    if not selected:
        selected = os.environ.get("AMIBERRY_KEYMAP", "").strip()
        if selected:
            try:
                return load_keymap(selected)
            except KeymapError as e:
                raise KeymapError(f"AMIBERRY_KEYMAP: {e}") from e
        return US_KEYMAP
    return load_keymap(selected)
