"""个人云备份与投稿共用蓝图校验规则，文件名和客户端声明不作为依据。"""

from .bpcheck import (
    DYSON_PREFIX, MAX_TEXT_BYTES, MECHA_MAGIC, inspect_blueprint_text, inspect_dyson_text,
    inspect_mecha_bytes,
)


def identify(data: bytes) -> tuple[str, str]:
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_TEXT_BYTES:
        raise ValueError("蓝图为空或超过 16 MiB。")
    if data.startswith((MECHA_MAGIC, b"\x12" + MECHA_MAGIC)):
        return "mecha", inspect_mecha_bytes(data)["fingerprint"]
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError as exc:
        raise ValueError("蓝图不是 UTF-8 文本或机甲原件。") from exc
    if text.startswith(DYSON_PREFIX):
        return "dyson_sphere", inspect_dyson_text(text)["fingerprint"]
    return "factory", inspect_blueprint_text(text)["fingerprint"]
