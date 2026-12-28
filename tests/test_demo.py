"""Offline regression checks. Run with python -m unittest discover -s tests."""

import math
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import demo
from quantminer.dividends import settle
from quantminer.factors import REGISTRY
from report import chart, render


class DatasetTests(unittest.TestCase):
    def test_invalid_panel_never_becomes_an_input(self):
        original = demo.fixtures(20)
        first = original[0]
        for problem in [
            [],
            original[:-1],
            original + original[:1],
            [(*first[:4], -1.0, *first[5:]), *original[1:]],
            [(*first[:3], float("nan"), *first[4:]), *original[1:]],
            [(first[0], first[1], "invalid", *first[3:]), *original[1:]],
            [(*first[:-1], 0), *original[1:]],
        ]:
            with self.subTest(rows=len(problem)), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "invalid.parquet"
                with self.assertRaises(ValueError):
                    demo.freeze(problem, path)
                self.assertFalse(path.exists())

    def test_frozen_artifact_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bars.parquet"
            demo.freeze(demo.fixtures(20), path)
            original = path.read_bytes()
            with self.assertRaises(FileExistsError):
                demo.freeze(demo.fixtures(21), path)
            self.assertEqual(path.read_bytes(), original)

    def test_future_changes_do_not_affect_past_scores(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            short = demo.score(demo.freeze(demo.fixtures(25), base / "first.parquet"))
            long = demo.score(demo.freeze(demo.fixtures(35), base / "second.parquet"))
            self.assertTrue(short.equals(long.head(len(short))))
            self.assertEqual(short["score"].null_count(), demo.WINDOW * 6)
            self.assertEqual(short["symbol"].n_unique(), 6)

    def test_equal_scores_are_order_independent(self):
        given = [
            {"pool": "gold", "symbol": "Z", "score": 1},
            {"pool": "gold", "symbol": "A", "score": 1},
        ]
        self.assertEqual(demo.select(given), {"gold": "A"})
        self.assertEqual(demo.select(given), demo.select(given[::-1]))

    def test_invalid_weights_fail_closed(self):
        for w in [(1.0,), (1.0, 1.0, 1.0), (-0.1, 0.6, 0.5), (0.0, math.nan, 1.0)]:
            with self.assertRaises(ValueError):
                demo.allocate({}, w)

    def test_private_factors_are_absent(self):
        self.assertGreater(len(REGISTRY), 0)
        self.assertTrue(all(not f.private for f in REGISTRY.values()))


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(
            socket.socket, "connect", side_effect=AssertionError("unexpected network")
        ):
            cls.rows, cls.signals, cls.books = demo.run()

    def test_pools_and_coverage(self):
        self.assertEqual(self.rows, 540)
        self.assertEqual(len(self.signals), 16)
        for _, chosen in self.signals:
            self.assertEqual(set(chosen), set(demo.POOLS))

    def test_real_engine_and_lagged_execution(self):
        from vnpy.alpha import BacktestingEngine

        for book in self.books.values():
            self.assertIsInstance(book, BacktestingEngine)
            self.assertTrue(book.fills)
            self.assertFalse(book.pending)
            self.assertTrue(all(fill["signal"] < fill["date"] for fill in book.fills))
            self.assertEqual(len(book.fills), len(book.trades))

    def test_cash_and_positions_reconcile(self):
        for book in self.books.values():
            self.assertEqual(len(book.daily), demo.SESSIONS)
            self.assertTrue(all(row["cash"] >= -1e-6 for row in book.daily))
            total = math.fsum(x["pnl"] for x in book.ledger)
            self.assertAlmostEqual(book.equity() - demo.CAPITAL, total, places=6)
            self.assertAlmostEqual(sum(x["pnl"] for x in book.daily), total, places=6)
            self.assertGreater(sum(x["fees"] for x in book.daily), 0)
        self.assertNotEqual(self.books["equal"].equity(), self.books["tilted"].equity())

    def test_missing_payment_evidence_stays_receivable(self):
        claim = {"due": None, "ex_date": "2000-01-05", "source": None, "amount": 10.0}
        outstanding, paid = settle([claim], demo.date(2000, 1, 10))
        self.assertEqual(outstanding, [claim])
        self.assertFalse(paid)

    def test_offline_report(self):
        svg = chart(self.books)
        ElementTree.fromstring(svg)
        preview = Path(__file__).resolve().parents[1] / "docs/demo.svg"
        self.assertEqual(svg, preview.read_text(encoding="utf8"))
        page = render(self.books, self.signals)
        self.assertIn("合成行情", page)
        self.assertNotIn("<script", page)
        self.assertNotIn("https://", page)
        self.assertNotIn("<img", page)


if __name__ == "__main__":
    unittest.main()
