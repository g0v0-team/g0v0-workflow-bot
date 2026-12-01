from collections.abc import Iterator
import unicodedata


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 70, 7):
        if offset >= len(data):
            raise ValueError("Truncated card varint")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
    raise ValueError("Invalid card varint")


def _fields(data: bytes) -> Iterator[tuple[int, bytes]]:
    offset = 0
    while offset < len(data):
        tag, offset = _varint(data, offset)
        field, wire = tag >> 3, tag & 7
        if not field:
            raise ValueError("Invalid card field")
        if wire == 0:
            _, offset = _varint(data, offset)
            continue
        if wire == 2:
            size, offset = _varint(data, offset)
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
        else:
            raise ValueError("Unsupported card wire type")
        end = offset + size
        if end > len(data):
            raise ValueError("Truncated card field")
        if wire == 2:
            yield field, data[offset:end]
        offset = end


def _single_line(text: str) -> str:
    return " ".join(
        "".join(
            " " if char.isspace() else char for char in text if unicodedata.category(char) != "Cc" or char.isspace()
        ).split()
    )


def qq_name(card: str | None, nickname: str | None, user_id: int) -> str:
    """Decode QQ rich cards: repeated field 1, visible text in inner field 2.

    Inner field 1 is title/decoration, not visible name text. See oicq's
    parseFunString: https://github.com/takayama-lily/oicq/blob/master/lib/common.ts
    """
    name = card or ""
    if name.startswith("\n"):
        try:
            name = "".join(
                text.decode("utf-8")
                for field, item in _fields(name.encode("utf-8"))
                if field == 1
                for inner, text in _fields(item)
                if inner == 2
            )
        except (ValueError, UnicodeError):
            # Invalid binary cannot safely be treated as a display name.
            name = ""
    return _single_line(name) or _single_line(nickname or "") or str(user_id)
