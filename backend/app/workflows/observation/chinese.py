from functools import lru_cache

from opencc import OpenCC


@lru_cache(maxsize=1)
def _converter() -> OpenCC:
    return OpenCC("t2s.json")


def to_simplified(text: str) -> str:
    return _converter().convert(text)
