"""Rebuild Proto-Mind's small RU/UK/EN WordPiece table from the pinned public model.

Usage: python3 scripts/build_recall_vectors.py /folder/with/original/model
The two upstream files and the license are listed in proto_mind/recall_vectors.LICENSE.
This offline conversion never reads any project, user data or executable model code.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

SOURCE = {"model.safetensors": "728507cfe6788644c6186c18d883c3804468cd14fa317d938a596c12b34df88d",
          "tokenizer.json": "ef35c27d219591f17dede1e0c14f4c5b9ccf5240faad4b1bb24bcbf51470b97d"}


def read(path, name):
    data = (path / name).read_bytes()
    if sha256(data).hexdigest() != SOURCE[name]:
        raise ValueError(f"Unexpected source bytes for {name}")
    return data


def build(path):
    words = json.loads(read(path, "tokenizer.json"))["model"]["vocab"]
    raw = read(path, "model.safetensors")
    start = 8 + struct.unpack_from("<Q", raw)[0]
    header = json.loads(raw[8:start])["embeddings"]
    if header != {"dtype": "I8", "shape": [250000, 256], "data_offsets": [0, 64000000]}:
        raise ValueError("Unexpected embedding layout")
    # Keep native weights between words, quantize within each row to signed 4-bit values.
    keys = []
    vectors = bytearray()
    for piece, position in sorted(words.items()):
        if not re.fullmatch(r"(?:##)?[a-zа-яёіїєґ]+", piece):
            continue
        weights = struct.unpack_from("256b", raw, start + 256 * position)
        scale = max(1, max(map(abs, weights)))
        codes = [round(value * 7 / scale) + 7 for value in weights]
        keys.append(piece.encode())
        vectors.append(scale)
        vectors.extend(a * 16 + b for a, b in zip(codes[::2], codes[1::2]))
    return b"PMV1" + b"\n".join(keys) + b"\0" + vectors


if __name__ == "__main__":
    payload = build(Path(sys.argv[1]))
    output = Path(__file__).resolve().parents[1] / "proto_mind" / "recall_vectors.bin"
    output.write_bytes(payload)
    print(output.name, len(payload), sha256(payload).hexdigest())
