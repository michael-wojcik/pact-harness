from __future__ import annotations

import math
import unittest

from pact_kimi.jsonutil import JsonError, dumps, loads


class JsonUtilTest(unittest.TestCase):
    def test_overflow_and_nonfinite_numbers_are_rejected(self) -> None:
        for raw in (b"1e999", b"-1e999", b"NaN", b"Infinity", b"-Infinity"):
            with self.subTest(raw=raw), self.assertRaises(JsonError):
                loads(raw, maximum=100)
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaises(JsonError):
                dumps({"value": value}, maximum=100)

    def test_finite_numbers_remain_supported(self) -> None:
        self.assertEqual(loads(b"1e10", maximum=100), 1e10)
        self.assertEqual(dumps({"value": 1.25}, maximum=100), b'{"value":1.25}')


if __name__ == "__main__":
    unittest.main()
