from pathlib import PurePosixPath


def is_image(filename: str, content_type: str | None = None) -> bool:
    return (content_type is not None and content_type.startswith("image/")) or PurePosixPath(
        filename
    ).suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".avif", ".apng"}


def image_extension(content: bytes) -> str:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "webp"
    raise ValueError("Unsupported image data")
