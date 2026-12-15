"""Small offline WordPiece encoder for project memory. See recall_vectors.LICENSE.

There is no model downloader or dynamic code. Only public vocabulary rows are
cached across turns. User words, queries and note vectors live in the caller.
"""
from functools import lru_cache
from hashlib import sha256
from math import sqrt
from pathlib import Path
import re

from proto_mind.project_recall_terms import STOP_WORDS
from proto_mind.text_normalization import normalize_text

FILE = Path(__file__).with_suffix(".bin")
DIGEST = "bc440200d0add4814c5ab94974716f57c413f96863fb896e90569ac3ee1b3cda"
SIZE = 11845061
WIDTH = 256
STRIDE = 129
WORD = re.compile("[a-zа-яёіїєґ]{2,80}")
FILLER = frozenset("""
при для вот еще все так уже снова опять свой свою после без как надо помоги почему появился просто
вывод будущее урок брат помни запомни при це ще знову після майбутнє висновок потрібно чи після
for but the again now already when this that remember future learned lesson please just without
""".split())


@lru_cache(maxsize=1)
def table():
    try:
        if FILE.is_symlink() or FILE.stat().st_size != SIZE:
            return None
        data = FILE.read_bytes()
    except OSError:
        return None
    if sha256(data).hexdigest() != DIGEST:
        return None
    start = data.index(b"\0", 4) + 1
    keys = data[4:start-1].decode("utf8").split("\n")
    return {key: start + i * STRIDE for i, key in enumerate(keys)}, data


@lru_cache(maxsize=4096)
def _row(index):
    _, raw = table()
    scale = raw[index]
    return tuple((code - 7) * scale for packed in raw[index + 1:index + STRIDE]
                 for code in (packed >> 4, packed & 15))


def _pieces(word, keys):
    i = 0
    while i < len(word):
        prefix = "##" if i else ""
        for j in range(min(len(word), i + 32), i, -1):
            index = keys.get(prefix + word[i:j])
            if index is not None:
                yield index
                i = j
                break
        else:
            return


def encode(text):
    """Pooled, L2-normalized embedding. Bound work on long/synthetic input."""
    model = table()
    if model is None:
        return ()
    words = dict.fromkeys(word for word in WORD.findall(normalize_text(text[:4096]))
                          if word not in STOP_WORDS and word not in FILLER)
    pieces = []
    for word in words:
        pieces.extend(_pieces(word, model[0]))
        if len(pieces) >= 96:
            break
    if not pieces:
        return ()
    pooled = tuple(map(sum, zip(*(_row(i) for i in pieces[:96]))))
    norm = sqrt(sum(x * x for x in pooled))
    return tuple(x / norm for x in pooled) if norm else ()


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) if a and b else 0.0
