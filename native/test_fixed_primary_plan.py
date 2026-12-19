"""Check fixed-primary plan generation without models or CUDA."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "exp"))

import fixed_primary_plan as generator  # noqa: E402
from deck_pool import read_plan  # noqa: E402

DECKS = json.loads((REPO / "exp/standard-decks-v3722.json").read_text(encoding="utf-8"))


def make_pool(size, mirror=False):
    labels = list(DECKS)[:size]
    pool = {label: DECKS[label] for label in labels}
    if mirror:
        pool["Mirror Opponent"] = DECKS[labels[0]]
    return pool


def pair_counts(plan, mirror_label):
    labels = {index: deck["Label"] for index, deck in enumerate(plan["Decks"])}
    counts = Counter()
    for primary, opponent in plan["Pairs"]:
        assert primary == 0
        if opponent == 0:
            assert mirror_label is not None
            counts[mirror_label] += 1
        else:
            counts[labels[opponent]] += 1
    return dict(counts)


class FixedPrimaryPlan(unittest.TestCase):
    def test_bronze_smoke_balance_and_mirror(self):
        pool = make_pool(30, mirror=True)
        primary = next(iter(pool))
        plan, population, summary = generator.build_plan(pool, primary, 11200000, 256)
        self.assertEqual(plan["First"], 11200000)
        self.assertEqual(len(plan["Pairs"]), 256)
        self.assertEqual(len(plan["Decks"]), 30)
        self.assertEqual(summary["opponent_slots"], 30)
        self.assertEqual(summary["mirror_slots"], ["Mirror Opponent"])
        self.assertEqual(summary["validation"]["seeds"], 26)
        self.assertEqual(summary["validation"]["covered"], 26)
        self.assertEqual(len(summary["validation"]["uncovered"]), 4)
        self.assertEqual(summary["training"]["min"], 7)
        self.assertEqual(summary["training"]["max"], 8)
        self.assertEqual(summary["full"]["min"], 8)
        self.assertEqual(summary["full"]["max"], 9)
        self.assertEqual(summary["full"]["counts"], pair_counts(plan, "Mirror Opponent"))
        self.assertEqual(sum(summary["full"]["counts"].values()), 256)
        self.assertGreater(sum(1 for a, b in plan["Pairs"] if a == b), 0)
        self.assertEqual(len({d["Label"] for d in plan["Decks"]}), 30)
        self.assertEqual(len({d["Code"] for d in plan["Decks"]}), 30)
        self.assertEqual(len(population), 30)
        self.assertEqual(len(set(population.values())), 30)
        self.assertNotIn("Mirror Opponent", population)

    def test_formal_and_evaluation_balance(self):
        for pool_size, mirror, slots, cases in (
            (30, True, 30, [(11210000, 2048, 205, 6, 7, 68, 69), (11220000, 1024, 103, 3, 4, 34, 35)]),
            (21, False, 20, [(11210000, 2048, 205, 10, 11, 102, 103), (11220000, 1024, 103, 5, 6, 51, 52)]),
        ):
            pool = make_pool(pool_size, mirror=mirror)
            primary = next(iter(pool))
            mirror_label = "Mirror Opponent" if mirror else None
            for first, seeds, val_seeds, val_min, val_max, full_min, full_max in cases:
                with self.subTest(slots=slots, first=first):
                    plan, _, summary = generator.build_plan(pool, primary, first, seeds)
                    self.assertEqual(summary["opponent_slots"], slots)
                    self.assertEqual(len(plan["Decks"]), slots if mirror else slots + 1)
                    self.assertEqual(summary["validation"]["seeds"], val_seeds)
                    self.assertEqual(summary["validation"]["min"], val_min)
                    self.assertEqual(summary["validation"]["max"], val_max)
                    self.assertEqual(summary["validation"]["covered"], slots)
                    self.assertEqual(summary["full"]["min"], full_min)
                    self.assertEqual(summary["full"]["max"], full_max)
                    self.assertEqual(summary["full"]["counts"], pair_counts(plan, mirror_label))
                    self.assertEqual(sum(summary["full"]["counts"].values()), seeds)
                    counts = list(summary["full"]["counts"].values())
                    self.assertLessEqual(max(counts) - min(counts), 1)
                    self.assertEqual(len(plan["Pairs"]), seeds)

    def test_absolute_seed_split_and_small_range(self):
        pool = make_pool(10)
        primary = next(iter(pool))
        plan, _, summary = generator.build_plan(pool, primary, 11200005, 100)
        self.assertEqual(len(plan["Pairs"]), 100)
        self.assertEqual(summary["validation"]["seeds"], 10)
        self.assertEqual(summary["training"]["seeds"], 90)
        self.assertLessEqual(summary["validation"]["max"] - summary["validation"]["min"], 1)
        self.assertLessEqual(summary["training"]["max"] - summary["training"]["min"], 1)
        self.assertLessEqual(summary["full"]["max"] - summary["full"]["min"], 1)
        no_val, _, summary = generator.build_plan(pool, primary, 11200001, 5)
        self.assertEqual(summary["validation"]["seeds"], 0)
        self.assertEqual(summary["training"]["seeds"], 5)
        self.assertEqual(summary["full"]["max"] - summary["full"]["min"], 1)
        self.assertEqual(len(no_val["Pairs"]), 5)

    def test_deterministic(self):
        pool = make_pool(30, mirror=True)
        primary = next(iter(pool))
        first = generator.build_plan(pool, primary, 11200000, 256)
        second = generator.build_plan(pool, primary, 11200000, 256)
        self.assertEqual(first, second)
        other = generator.build_plan(pool, primary, 11200001, 256)
        self.assertNotEqual(first[0]["Pairs"], other[0]["Pairs"])

    def test_reject_bad_pools_and_ranges(self):
        pool = make_pool(4)
        primary = next(iter(pool))
        with self.assertRaises(ValueError):
            generator.build_plan(pool, "missing", 11200000, 10)
        with self.assertRaises(ValueError):
            generator.build_plan(pool, primary, 11200000, 0)
        with self.assertRaises(ValueError):
            generator.build_plan(pool, primary, -1, 10)
        with self.assertRaises(ValueError):
            generator.build_plan(pool, primary, 2**31 - 1, 2)
        duplicate = dict(pool)
        opponent = next(label for label in pool if label != primary)
        duplicate["Other"] = pool[opponent]
        with self.assertRaises(ValueError):
            generator.build_plan(duplicate, primary, 11200000, 10)
        mirror_only = {primary: pool[primary], "Mirror": pool[primary]}
        with self.assertRaises(ValueError):
            generator.build_plan(mirror_only, primary, 11200000, 10)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            duplicate_path = root / "duplicate.json"
            duplicate_path.write_text(json.dumps(duplicate, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                generator.build_plan(generator.load_pool(duplicate_path), primary, 11200000, 10)
            label_path = root / "labels.json"
            label_path.write_text('{"A":"x","A":"y"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                generator.load_pool(label_path)
            bad_code_path = root / "bad-code.json"
            bad_code_path.write_text(json.dumps({"A": "AAAA", "B": pool[opponent]}, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                generator.load_pool(bad_code_path)

    def test_cli_rejects_same_output_and_stages_before_publish(self):
        pool = make_pool(4)
        primary = next(iter(pool))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pool_path = root / "pool.json"
            pool_path.write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(HERE / "fixed_primary_plan.py"),
                    "--pool", str(pool_path), "--primary", primary, "--first", "11200000", "--seeds", "16"]
            same = root / "same.json"
            same.write_text("keep", encoding="utf-8")
            result = subprocess.run([*base, "--plan", str(same), "--population", str(same)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(same.read_text(encoding="utf-8"), "keep")
            self.assertEqual([path for path in root.iterdir() if path.name.endswith(".tmp")], [])

            plan_path = root / "plan.json"
            blocker = root / "blocker"
            blocker.write_text("not a directory", encoding="utf-8")
            result = subprocess.run([*base, "--plan", str(plan_path), "--population", str(blocker / "population.json")],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(plan_path.exists())
            self.assertEqual([path for path in root.iterdir() if path.name.endswith(".tmp")], [])

    def test_cli_writes_valid_plan(self):
        pool = make_pool(21, mirror=False)
        primary = next(iter(pool))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pool_path = root / "pool.json"
            pool_path.write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
            plan_path = root / "plan.json"
            population_path = root / "population.json"
            output = subprocess.check_output([
                sys.executable, str(HERE / "fixed_primary_plan.py"),
                "--pool", str(pool_path), "--primary", primary,
                "--first", "11200000", "--seeds", "256",
                "--plan", str(plan_path), "--population", str(population_path),
            ], text=True)
            summary = json.loads(output)
            self.assertEqual(summary["decks"], 21)
            self.assertEqual(summary["games"], 512)
            pairs = read_plan(plan_path, {})
            self.assertEqual(len(pairs), 256)
            self.assertEqual(pairs[11200000][0], primary)
            population = json.loads(population_path.read_text(encoding="utf-8"))
            self.assertEqual(len(population), 21)
            self.assertEqual(len(set(population.values())), 21)


if __name__ == "__main__":
    unittest.main()
