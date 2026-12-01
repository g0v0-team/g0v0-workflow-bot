import asyncio
from io import BytesIO
import json
from pathlib import Path

from src.service.images import image_extension

from aiohttp import ClientSession, ClientTimeout
from nonebot.adapters.discord.api import File
from PIL import Image
from rlottie_python.rlottie_wrapper import LottieAnimation
from yarl import URL

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_ANIMATION_PIXELS = 100_000_000
FACES: dict[str, dict[str, str]] = json.loads(Path(__file__).with_name("qq_faces.json").read_text(encoding="utf-8"))[
    "faces"
]


def face_name(face_id: str) -> str:
    face = FACES.get(face_id)
    return face["name"] if face else f"[QQ 表情 {face_id}]"


async def _download(url: str) -> bytes:
    async with ClientSession(timeout=ClientTimeout(total=30)) as client, client.get(URL(url, encoded=True)) as response:
        response.raise_for_status()
        if response.content_length is not None and response.content_length > MAX_IMAGE_BYTES:
            raise ValueError("Image exceeds 10 MiB")
        data = bytearray()
        async for chunk in response.content.iter_chunked(64 * 1024):
            if len(data) + len(chunk) > MAX_IMAGE_BYTES:
                raise ValueError("Image exceeds 10 MiB")
            data.extend(chunk)
    return bytes(data)


def _gif(frames: list[Image.Image], durations: list[float], loop: int = 0) -> bytes:
    output = BytesIO()
    frames[0].save(
        output, format="GIF", save_all=True, append_images=frames[1:], duration=durations, loop=loop, disposal=2
    )
    return output.getvalue()


def _convert_image(data: bytes, lottie: bool) -> bytes:
    if lottie:
        document = json.loads(data)
        # Discord vector stickers contain their own assets.
        if any(asset.get("p") and not asset.get("e") for asset in document.get("assets", [])):
            raise ValueError("External Lottie assets are not supported")
        with LottieAnimation.from_data(data=json.dumps(document)) as animation:
            count = animation.lottie_animation_get_totalframe()
            rate = animation.lottie_animation_get_framerate()
            width, height = animation.lottie_animation_get_size()
            if not 0 < count <= 600 or rate <= 0 or width * height * count > MAX_ANIMATION_PIXELS:
                raise ValueError("Sticker exceeds animation render limit")
            frames = [animation.render_pillow_frame(frame_num=index) for index in range(count)]
            result = _gif(frames, [1000 / rate] * count)
    else:
        with Image.open(BytesIO(data)) as image:
            animated = getattr(image, "is_animated", False)
            if image.format == "GIF" or (image.format in {"PNG", "JPEG"} and not animated):
                return data
            if animated:
                count = getattr(image, "n_frames", 1)
                if image.width * image.height * count > MAX_ANIMATION_PIXELS:
                    raise ValueError("Image exceeds animation render limit")
                start = int(bool(image.info.get("default_image")))
                frames, durations = [], []
                for index in range(start, count):
                    image.seek(index)
                    frames.append(image.convert("RGBA"))
                    durations.append(image.info.get("duration", 100))
                result = _gif(frames, durations, image.info.get("loop", 0))
            else:
                output = BytesIO()
                image.convert("RGBA").save(output, format="PNG")
                result = output.getvalue()
    if len(result) > MAX_IMAGE_BYTES:
        raise ValueError("Converted image exceeds 10 MiB")
    return result


async def download_discord_file(url: str, index: int) -> File:
    content = await _download(url)
    return File(filename=f"qq-image-{index}.{image_extension(content)}", content=content)


async def download_discord_face(face_id: str) -> File | None:
    face = FACES.get(face_id)
    if not face or not face["path"]:
        return None
    data = await _download("https://koishi.js.org/QFace/" + face["path"])
    content = await asyncio.to_thread(_convert_image, data, False)
    return File(filename=f"qq-face-{face_id}.{image_extension(content)}", content=content)


async def download_qq_image(url: str, *, lottie: bool = False) -> bytes:
    data = await _download(url)
    return await asyncio.to_thread(_convert_image, data, lottie)
