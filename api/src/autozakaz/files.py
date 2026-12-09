import json
import os
import re
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    previous_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    temp = None
    try:
        with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8", newline="") as file:
            temp = Path(file.name)
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        if previous_mode is not None:
            os.chmod(temp, previous_mode)
        os.replace(temp, path)
    except BaseException:
        if temp is not None:
            temp.unlink(missing_ok=True)
        raise


def write_json_atomic(path: Path, payload, **kwargs) -> None:
    write_text_atomic(path, json.dumps(payload, **kwargs))


def replay_csv_path(directory: Path, month: dict) -> Path | None:
    name = month.get("replay_csv")
    if isinstance(name, str) and re.fullmatch(r"order-replay-[0-9a-f]{24}\.csv", name):
        return directory / name
    return None
