import base64
from io import BytesIO
from typing import Any, Literal
from uuid import UUID, uuid4

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from app.errors import ApiError
from app.store import JsonObject, LocalStore

IMAGE_LIMIT = 8 * 1024 * 1024
REQUEST_IMAGE_LIMIT = 16 * 1024 * 1024
MAX_IMAGES = 4
MIME_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
INDEX = "attachments/images.json"


class ImageOut(BaseModel):
    id: UUID
    name: str
    size: int
    mediaType: Literal["image/png", "image/jpeg", "image/webp"]
    width: int
    height: int


def validate_image(contents: bytes, mime: str) -> tuple[int, int]:
    if mime not in MIME_FORMATS:
        raise ApiError(415, "image_type_unsupported", "请选择 PNG、JPEG 或 WebP 图片。")
    if not contents or len(contents) > IMAGE_LIMIT:
        raise ApiError(413, "image_size_invalid", "单张图片不得超过 8 MiB。")
    try:
        with Image.open(BytesIO(contents), formats=[MIME_FORMATS[mime]]) as image:
            width, height = image.size
            if not 0 < width <= 4096 or not 0 < height <= 4096:
                raise ApiError(
                    422, "image_dimensions_invalid", "图片宽高不得超过 4096 像素。"
                )
            if getattr(image, "n_frames", 1) != 1:
                raise ApiError(422, "image_frames_invalid", "请选择单帧图片。")
            image.load()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise ApiError(422, "image_invalid", "图片格式或内容无效。") from error
    return width, height


class ImageAttachments:
    def __init__(self, store: LocalStore) -> None:
        self.store = store

    @staticmethod
    def _relative(image_id: str) -> str:
        return f"attachments/images/{UUID(image_id)}.bin"

    def save(
        self,
        conversation: str,
        name: str,
        mime: str,
        body: bytes,
        dimensions: tuple[int, int],
    ) -> ImageOut:
        name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not name or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ApiError(422, "image_name_invalid", "图片名称无效。")
        output = ImageOut.model_validate(
            {
                "id": uuid4(),
                "name": name,
                "size": len(body),
                "mediaType": mime,
                "width": dimensions[0],
                "height": dimensions[1],
            }
        )
        rows = self.store.read_items(INDEX)
        self.store.write_bytes(self._relative(str(output.id)), body)
        self.store.write_items(
            INDEX,
            [
                *rows,
                {**output.model_dump(mode="json"), "conversation_id": conversation},
            ],
        )
        return output

    def records(self) -> dict[str, JsonObject]:
        return {row["id"]: row for row in self.store.read_items(INDEX)}

    @staticmethod
    def authorize(
        ids: list[str],
        rows: dict[str, JsonObject],
        conversation: str,
        inherited: set[str],
    ) -> list[JsonObject]:
        if len(ids) > MAX_IMAGES or len(ids) != len(set(ids)):
            raise ApiError(
                422, "image_count_invalid", "每条消息最多添加 4 张不同图片。"
            )
        selected = []
        for image_id in ids:
            row = rows.get(image_id)
            if not row or (
                row.get("conversation_id") != conversation and image_id not in inherited
            ):
                raise ApiError(404, "image_not_found", "图片不存在或不属于当前会话。")
            selected.append(row)
        if sum(row["size"] for row in selected) > REQUEST_IMAGE_LIMIT:
            raise ApiError(
                413, "image_size_invalid", "每条消息的图片总大小不得超过 16 MiB。"
            )
        return selected

    def body(self, row: JsonObject) -> bytes:
        body = self.store.read_bytes(self._relative(row["id"]))
        if body is None or len(body) != row["size"]:
            raise ApiError(404, "image_not_found", "图片文件已不可用。")
        return body

    def model_block(self, row: JsonObject) -> dict[str, Any]:
        return {
            "mediaType": row["mediaType"],
            "width": row["width"],
            "height": row["height"],
            "data": base64.b64encode(self.body(row)).decode("ascii"),
        }
