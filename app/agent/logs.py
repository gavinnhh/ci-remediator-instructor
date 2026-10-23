"""Read the zip the worker already stored. This module does not call GitHub."""

import io
import zipfile

from app.agent.state import LOG_TAIL
from app.s3 import bucket_name, client


def tail(text: str) -> str:
    if len(text) <= LOG_TAIL:
        return text
    return text[-LOG_TAIL:]


def log_text_from_zip(blob: bytes) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            chunks.append(archive.read(info).decode("utf-8", errors="replace"))
    return tail("\n".join(chunks))


def read_archived_logs(log_s3_key: str) -> str:
    blob = client().get_object(Bucket=bucket_name(), Key=log_s3_key)["Body"].read()
    return log_text_from_zip(blob)
