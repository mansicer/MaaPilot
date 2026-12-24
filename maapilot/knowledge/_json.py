"""读取本地 JSON；会热更新的文件按路径和文件版本区分。"""
import json
from functools import lru_cache
from pathlib import Path


def read_json(path: Path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def version(path: Path) -> tuple[int, int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size, st.st_ino


@lru_cache(maxsize=4)
def _cached(path: Path, stamp: tuple[int, int, int], reader=None):
    return (reader or read_json)(path)


def cached_json(path: Path, *, reader=None):
    """只供内部只读使用；解析失败不缓存，返回给调用方的结果应另行构造。可指定一次读完的快照解析器。"""
    path = path.absolute()
    return _cached(path, version(path), reader)
