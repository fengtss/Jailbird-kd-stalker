"""
Lightweight unit tests for pure, dependency-free helpers.

Run with:
    python -m unittest tests.test_core -v
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load(name: str, rel: str):
    """Load a module by file path without executing package __init__ side-effects."""
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# Load pure modules directly so we don't need discord / easyocr installed.
hashing = _load("utils.hashing", "utils/hashing.py")
database = _load("database", "database.py")
duplicates = _load("duplicates", "duplicates.py")

# ocr.py imports config at module level; config is pure enough.
ocr = _load("ocr", "ocr.py")


class TestNormalizeAndKdr(unittest.TestCase):
    def test_normalize_strips_and_lowers(self):
        self.assertEqual(database.normalize_key("  AstRo  "), "astro")
        self.assertEqual(database.normalize_key("ASTRO"), "astro")

    def test_kdr_normal(self):
        self.assertEqual(database.compute_kdr(10, 5), 2.0)
        self.assertEqual(database.compute_kdr(3, 2), 1.5)

    def test_kdr_zero_deaths(self):
        self.assertEqual(database.compute_kdr(7, 0), 7.0)
        self.assertEqual(database.compute_kdr(0, 0), 0.0)


class TestHashing(unittest.TestCase):
    def test_data_hash_order_independent(self):
        a = [
            {"username": "Alice", "kills": 5, "deaths": 1},
            {"username": "Bob", "kills": 3, "deaths": 2},
        ]
        b = [
            {"username": "bob", "kills": 3, "deaths": 2},
            {"username": "alice", "kills": 5, "deaths": 1},
        ]
        self.assertEqual(
            hashing.data_hash_for_entries(a), hashing.data_hash_for_entries(b)
        )

    def test_data_hash_changes_on_stats(self):
        a = [{"username": "Alice", "kills": 5, "deaths": 1}]
        b = [{"username": "Alice", "kills": 6, "deaths": 1}]
        self.assertNotEqual(
            hashing.data_hash_for_entries(a), hashing.data_hash_for_entries(b)
        )

    def test_image_hash_deterministic(self):
        data = b"fake-image-bytes"
        self.assertEqual(hashing.hash_image_bytes(data), hashing.hash_image_bytes(data))
        self.assertIsNone(hashing.hash_image_bytes(b""))


class TestLevenshtein(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(duplicates.levenshtein("koghz", "koghz"), 0)

    def test_one_edit(self):
        self.assertEqual(duplicates.levenshtein("koghz", "koqhz"), 1)

    def test_capped(self):
        self.assertEqual(duplicates.levenshtein("abcdef", "ghijkl", cap=2), 3)

    def test_length_diff(self):
        self.assertEqual(duplicates.levenshtein("abc", "abcdef", cap=2), 3)


class TestStripGangTag(unittest.TestCase):
    def test_strips_known_tag(self):
        self.assertEqual(ocr.strip_gang_tag("MRCRYjuq", ["MRCRY"]), "juq")
        self.assertEqual(ocr.strip_gang_tag("SEERjah", ["SEER", "puppyboy"]), "jah")

    def test_longest_first(self):
        self.assertEqual(
            ocr.strip_gang_tag("puppyboyizumi", ["PUPPY", "puppyboy"]), "izumi"
        )

    def test_leaves_when_remainder_invalid(self):
        # Too short after strip → leave the original alone
        self.assertEqual(ocr.strip_gang_tag("SEER", ["SEER"]), "SEER")
        self.assertEqual(ocr.strip_gang_tag("juq", ["MRCRY"]), "juq")
        # Genuine username that starts with tag letters *is* stripped when the
        # remainder is still a valid Roblox name; /rename is the recovery path.
        self.assertEqual(ocr.strip_gang_tag("SEERgio", ["SEER"]), "gio")

    def test_empty_tags(self):
        self.assertEqual(ocr.strip_gang_tag("MRCRYjuq", []), "MRCRYjuq")


class TestUsernameRegex(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(ocr._USERNAME_RE.match("Astro"))
        self.assertTrue(ocr._USERNAME_RE.match("a_b_c"))
        self.assertTrue(ocr._USERNAME_RE.match("x" * 20))

    def test_invalid(self):
        self.assertFalse(ocr._USERNAME_RE.match("ab"))
        self.assertFalse(ocr._USERNAME_RE.match("x" * 21))
        self.assertFalse(ocr._USERNAME_RE.match("_astro"))
        self.assertFalse(ocr._USERNAME_RE.match("astro_"))
        self.assertFalse(ocr._USERNAME_RE.match("ast__ro"))


if __name__ == "__main__":
    unittest.main()
