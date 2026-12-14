"""A package with two compatible wheels must be attributed to the one actually installed."""

import unittest
from pathlib import Path

from windows.packaging.notices import installed_hashes


def wheel(name, version, sha256):
    return {
        "metadata": {"name": name, "version": version},
        "download_info": {"archive_info": {"hashes": {"sha256": sha256}}},
    }


class InventoryTests(unittest.TestCase):
    def test_all_pins_support_the_last_accepted_hash(self):
        packaging = Path(__file__).resolve().parents[1] / "packaging"
        for name in ("ui", "claude", "documents"):
            lock = (packaging / (name + ".txt")).read_text()
            records = []
            for line in lock.splitlines():
                if line.startswith("#") or not line.strip():
                    continue
                requirement, *options = line.split()
                package, version = requirement.split("==")
                records.append(wheel(package.replace("_", "-"), version, options[-1].split(":")[1]))
            self.assertEqual(len(installed_hashes(lock, {"install": records})), len(records))

    def test_missing_unpinned_and_duplicate_wheels_are_rejected(self):
        lock = "example==2 --hash=sha256:" + "a" * 64
        match = wheel("example", "2", "a" * 64)
        for values in ([], [wheel("example", "2", "b" * 64)], [match, match]):
            with self.assertRaises(ValueError):
                installed_hashes(lock, {"install": values})
