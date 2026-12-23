"""Make and change pictures with the image model the person chose, and save them in the open folder.

The model gets back where each picture was saved and how large it is, never the picture itself: a picture as text would
fill its context. The person sees the pictures in the chat. Saving follows the rules for changing files (kind EDIT), and a
picture never replaces a file: each gets a name of its own under images/.
"""
from __future__ import annotations

import hashlib
import re
import struct
import time
import unicodedata
from pathlib import Path

from xnloom.permissions import policy
from xnloom.permissions.policy import inside
from xnloom.providers.images import MAX_COUNT, SIZE, ImageError, picture_type
from xnloom.tools.registry import Tool, ToolContext

FOLDER = "images"
MAX_SOURCE = 20_000_000
TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}
NOTE = "The pictures are shown to the user in the chat. You have not seen them: do not describe them, only say where they are."


kind = picture_type     # the file type of a picture, from its first bytes


def dimensions(data: bytes) -> tuple[int, int] | None:
    """Width and height from the picture's header, without decoding it."""
    try:
        found = kind(data)
        if found == "png":
            return struct.unpack(">II", data[16:24])
        if found == "gif":
            return struct.unpack("<HH", data[6:10])
        if found == "webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
            if chunk == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
        if found == "jpg":
            at = 2
            while at + 9 < len(data):
                if data[at] != 0xFF:
                    return None
                marker, length = data[at + 1], struct.unpack(">H", data[at + 2:at + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[at + 5:at + 9])
                    return w, h
                at += 2 + length
    except struct.error:
        return None
    return None


def slug(text: str, most: int = 40) -> str:
    """A file name from the words of a prompt: lower case letters, digits and dashes."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain)
    name = ""
    for word in words:
        if len(name) + len(word) + 1 > most:
            break
        name = f"{name}-{word}" if name else word
    return name or "image"


def free_names(root: Path, stem: str, count: int, extension: str = "png", taken: tuple = ()) -> list[str]:
    """count paths images/<stem>-<n>.<extension> that hold no file yet, by any extension."""
    out, n = [], 1
    while len(out) < count:
        name = f"{FOLDER}/{stem}-{n}"
        if not any((root / f"{name}.{e}").exists() for e in TYPES) and not any(t.rsplit(".", 1)[0] == name for t in taken):
            out.append(f"{name}.{extension}")
        n += 1
    return out


def _root(context: ToolContext) -> Path:
    if context.workspace is None:
        raise PermissionError("no folder is open: pictures are saved in the open folder. Call open_folder first")
    return context.workspace


def _size(size) -> str | None:
    if size in (None, "", "auto"):
        return None
    match = SIZE.match(str(size).strip().lower())
    if not match or not all(64 <= int(n) <= 4096 for n in match.groups()):
        raise ValueError("size is WIDTHxHEIGHT, for example 1024x1024")
    return f"{match.group(1)}x{match.group(2)}"


def _count(n) -> int:
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_COUNT:
        raise ValueError(f"n is the number of pictures, 1 to {MAX_COUNT}")
    return n


def _source(context: ToolContext, name: str, what: str) -> tuple[bytes, str]:
    """A picture to change: attached:N (attached to the user's message) or a file in the open folder."""
    text = str(name).strip()
    if text.lower().startswith("attached"):
        number = text.partition(":")[2].strip() or "1"
        pictures = context.attached or []
        if not number.isdigit() or not 1 <= int(number) <= len(pictures):
            raise ValueError(f"there is no {what} {text}; the user's message has {len(pictures)} attached picture(s)")
        import base64
        picture = pictures[int(number) - 1]
        return base64.b64decode(picture["data"]), picture["media_type"]
    file = inside(_root(context), text)
    if not file.is_file():
        raise ValueError(f"{text} is not a file")
    if file.stat().st_size > MAX_SOURCE:
        raise ValueError(f"{text} is larger than {MAX_SOURCE // 1_000_000} MB")
    data = file.read_bytes()
    found = kind(data)
    if found is None:
        raise ValueError(f"{text} is not a PNG, JPEG, WebP or GIF picture")
    return data, TYPES[found]


def _settle_generate(context: ToolContext, a: dict) -> dict:
    _size(a.get("size"))
    files = free_names(_root(context), slug(a["prompt"]), _count(a.get("n", 1)))
    return {**a, "files": files}


def _settle_edit(context: ToolContext, a: dict) -> dict:
    _size(a.get("size"))
    image = a.get("image") or ("attached:1" if context.attached else None)
    if not image:
        raise ValueError("give image: a picture in the folder, or attached:1 for the one attached to the message")
    for name, what in ((image, "picture"), (a.get("mask"), "mask")):
        if name:
            _source(context, name, what)        # exists and is a picture, before anyone is asked
    stem = slug(Path(image).stem if not str(image).startswith("attached") else a["instruction"])
    stem = stem if stem.endswith("-edit") else f"{stem}-edit"
    return {**a, "image": image, "files": free_names(_root(context), stem[:45], _count(a.get("n", 1)))}


def _detail(a: dict) -> list[str]:
    """What the policy decides on: the pictures read from the folder and the files written. `files` is never the model's:
    it is not in the schema, so a call that gives it is refused, and settle sets it."""
    read = [p for p in (a.get("image"), a.get("mask")) if p and not str(p).startswith("attached")]
    return [*read, *(a.get("files") or [f"{FOLDER}/image.png"])]


def _client(context: ToolContext):
    if context.pictures is None:
        raise ImageError("no image model is chosen: Settings > Images, or image_model in the settings", "not_configured")
    return context.pictures()


def _save(context: ToolContext, pictures: list[bytes], files: list[str], op: str, prompt: str, model: str, began: float, source=None) -> dict:
    root, saved, taken = _root(context), [], []
    for data, planned in zip(pictures, files):
        extension = kind(data) or "png"
        path = planned if planned.endswith(f".{extension}") else planned.rsplit(".", 1)[0] + f".{extension}"
        file = inside(root, path)
        if any(file.with_suffix(f".{e}").exists() for e in TYPES) or path in taken:     # made meanwhile by someone else: never replaced
            path = free_names(root, Path(path).stem.rsplit("-", 1)[0], 1, extension, tuple(taken))[0]
            file = inside(root, path)
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "xb") as handle:
            handle.write(data)
        taken.append(path)
        size = dimensions(data)
        row = {"path": path, "bytes": len(data), **({"width": size[0], "height": size[1]} if size else {})}
        saved.append(row)
        context.emit("file_changed", root=str(context.workspace), path=path, created=True, diff="", before=None,
                     after=hashlib.sha256(data).hexdigest(), picture=True)
    seconds = round(time.monotonic() - began, 1)
    context.emit("image_saved", op=op, prompt=prompt[:2000], model=model, seconds=seconds, images=saved,
                 **({"source": source} if source else {}))
    return {"saved": saved, "model": model, "seconds": seconds, "note": NOTE}


def _failed(exc: ImageError) -> dict:
    return {"error": str(exc), "reason": exc.kind, **({"retry_after": exc.retry_after} if exc.retry_after is not None else {})}


def generate_image(context, prompt, files, size=None, n=1):
    began = time.monotonic()
    try:
        client = _client(context)
        _root(context)
        pictures = client.generate(prompt, _size(size), n, context.cancelled)
    except ImageError as exc:
        return _failed(exc)
    except PermissionError as exc:
        return {"error": str(exc)}
    return _save(context, pictures, files, "generate", prompt, client.model, began)


def edit_image(context, instruction, files, image=None, mask=None, size=None, n=1):
    began = time.monotonic()
    try:
        client = _client(context)
        data, media_type = _source(context, image, "picture")
        cover = _source(context, mask, "mask")[0] if mask else None
        pictures = client.edit(data, instruction, media_type=media_type, mask=cover, size=_size(size), n=n, cancelled=context.cancelled)
    except ImageError as exc:
        return _failed(exc)
    except (ValueError, PermissionError) as exc:
        return {"error": str(exc)}
    return _save(context, pictures, files, "edit", instruction, client.model, began, source=image)


_SIZE_TEXT = "WIDTHxHEIGHT, for example 1024x1024 (square), 1536x1024 (wide) or 1024x1536 (tall); default the server's"
TOOLS = [
    Tool("generate_image", f"Make pictures from a description and save them in the folder under {FOLDER}/. It can take minutes. "
         "Describe the picture fully: subject, style, light, composition.",
         {"type": "object", "required": ["prompt"], "additionalProperties": False, "properties": {
             "prompt": {"type": "string", "description": "What the picture shows, in detail"},
             "size": {"type": "string", "description": _SIZE_TEXT},
             "n": {"type": "integer", "description": f"How many pictures, 1 to {MAX_COUNT}; default 1"}}},
         generate_image, policy.EDIT, _detail, settle=_settle_generate),
    Tool("edit_image", "Change a picture as described and save the result as a new file under "
         f"{FOLDER}/ (the original stays). It can take minutes. image is a picture in the folder, or attached:1 for the first picture "
         "attached to the user's message; mask (optional) is white where the change goes and black elsewhere.",
         {"type": "object", "required": ["instruction"], "additionalProperties": False, "properties": {
             "instruction": {"type": "string", "description": "What to change, in detail"},
             "image": {"type": "string", "description": "A picture in the folder, or attached:N; default attached:1"},
             "mask": {"type": "string", "description": "A mask picture in the folder, or attached:N"},
             "size": {"type": "string", "description": _SIZE_TEXT},
             "n": {"type": "integer", "description": f"How many versions, 1 to {MAX_COUNT}; default 1"}}},
         edit_image, policy.EDIT, _detail, settle=_settle_edit),
]
