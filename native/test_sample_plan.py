"""Use stubs to check sample.sh --plan without models, CUDA, or GNU-only tools."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REALPATH_SHIM = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

mode = "e"
nul = False
paths = []
for arg in sys.argv[1:]:
    if arg in ("-e", "-m"):
        mode = arg[1:]
    elif arg == "-z":
        nul = True
    elif arg == "--":
        continue
    elif arg.startswith("-"):
        pass
    else:
        paths.append(arg)
separator = "\\0" if nul else "\\n"
for path in paths:
    if mode == "e":
        resolved = str(Path(path).resolve(strict=True))
    else:
        resolved = os.path.realpath(path)
    sys.stdout.write(resolved + separator)
"""

REPO = Path(__file__).resolve().parents[1]
DECKS = json.loads((REPO / "exp/standard-decks-v3722.json").read_text(encoding="utf-8"))
CODES = list(DECKS.values())[:2]


class PlanSample(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        build = self.root / "native/build"
        build.mkdir(parents=True)
        shutil.copyfile(Path(__file__).with_name("sample.sh"), self.root / "native/sample.sh")
        shutil.copyfile(Path(__file__).with_name("plan_info.py"), self.root / "native/plan_info.py")
        (self.root / "exp").mkdir()
        shutil.copyfile(REPO / "exp/deck_pool.py", self.root / "exp/deck_pool.py")
        (self.root / "fasterstone/facts").mkdir(parents=True)
        shutil.copyfile(REPO / "fasterstone/facts/violet-hold-2026-09.json",
                        self.root / "fasterstone/facts/violet-hold-2026-09.json")

        def stub(name, body):
            path = self.root / name
            path.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
            path.chmod(0o755)

        stub("native/build/matchups", r"""
printf '%s\0' "$@" >> "$0.called"
echo '{}'
""")
        stub("native/build/check_matchups", 'echo \'{"checked":true}\'\n')
        stub("native/build/check_matchups_zstd", r"""
if [[ $1 == --pack ]]; then exec cat; fi
[[ $2 == --training ]]
echo '{"checked":true}'
""")
        stub("server", r"""
if [[ -e launched ]]; then port=31202; else port=1; fi
printf '%s\0' "$0" "$1" >> launched
echo "READY $port"
exec sleep 10
""")
        stub("Experiment", r"""
for arg; do
    case $arg in
        out=*) out=${arg#out=} ;;
    esac
done
echo 'AutoStone opponent hand age: masked'
echo 'Public population installed: 2'
echo "$0"
printf '%s\0' "$@" > "$out"
""")
        (build / "cpp").symlink_to(self.root)
        (build / "policy_server").symlink_to(self.root / "server")
        self.policy = self.root / "alias.pt"
        self.policy.write_text("stub", encoding="utf-8")
        self.run_dir = self.root / "out"
        self.env = dict(os.environ)
        probe = subprocess.run(["realpath", "-e", "--", str(self.root)], capture_output=True)
        if probe.returncode != 0:
            shim = self.root / "shim"
            shim.mkdir()
            script = shim / "realpath"
            script.write_text(REALPATH_SHIM, encoding="utf-8")
            script.chmod(0o755)
            self.env["PATH"] = str(shim) + os.pathsep + self.env["PATH"]

    def write_plan(self, name="plan.json", first=11200000, pairs=None, decks=None):
        if pairs is None:
            pairs = [[0, 1], [0, 0], [0, 1], [0, 0]]
        if decks is None:
            decks = [{"Label": "A", "Code": CODES[0]}, {"Label": "B", "Code": CODES[1]}]
        path = self.root / name
        path.write_text(json.dumps({"First": first, "Decks": decks, "Pairs": pairs}), encoding="utf-8")
        return path

    def run_sample(self, *args):
        return subprocess.run(["bash", "native/sample.sh", *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=5)

    def args_of(self, path):
        return path.read_bytes().decode().split("\0")[:-1]

    def test_plan_rollout_default_shards_and_workers(self):
        plan = self.write_plan()
        result = self.run_sample("--plan", str(plan), "alias.pt", "out")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.run_dir / "plan.json").read_bytes(), plan.read_bytes())
        self.assertFalse((self.root / "native/build/matchups.called").exists())
        self.assertEqual((self.run_dir / "checked.json").read_text(), '{"checked":true}\n')
        self.assertEqual((self.root / "launched").read_bytes().decode().split("\0")[:-1],
                         [str(self.root / "native/build/policy_server"), str(self.policy)])
        self.assertEqual(len(list(self.run_dir.glob("rollout-*.jsonl"))), 4)
        warm = self.args_of(self.run_dir / "warm.jsonl")
        self.assertIn("decks=exp/standard-decks-v3722.json", warm)
        self.assertIn("first=6809998", warm)
        self.assertIn("seeds=1", warm)
        self.assertIn("workers=2", warm)
        for index in range(4):
            args = self.args_of(self.run_dir / f"rollout-{index}.jsonl")
            self.assertEqual(args[0], "autostone-rollout")
            self.assertIn("model=gpu:127.0.0.1:1/0", args)
            self.assertIn("opp_model=self", args)
            self.assertIn(f"matchups={self.run_dir / 'plan.json'}", args)
            self.assertIn(f"first={11200000 + index}", args)
            self.assertIn("seeds=1", args)
            self.assertIn("workers=6", args)
            for flag in ("group_k=1", "plan_reuse=0", "include_privileged=1"):
                self.assertIn(flag, args)

    def test_plan_explicit_shards_workers_and_population(self):
        plan = self.write_plan(first=11200005, pairs=[[0, 1], [0, 0], [0, 1], [0, 0], [0, 1]])
        population = self.root / "population.json"
        population.write_text(json.dumps({"A": CODES[0], "B": CODES[1]}), encoding="utf-8")
        result = self.run_sample("--population", str(population), "--plan", str(plan),
                                 "alias.pt", "out", "2", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.run_dir / "population.json").read_text(encoding="utf-8")),
                         {"A": CODES[0], "B": CODES[1]})
        self.assertEqual(len(list(self.run_dir.glob("rollout-*.jsonl"))), 2)
        for index, (first, seeds) in enumerate(((11200005, 2), (11200007, 3))):
            args = self.args_of(self.run_dir / f"rollout-{index}.jsonl")
            self.assertIn(f"population={self.run_dir / 'population.json'}", args)
            self.assertIn(f"first={first}", args)
            self.assertIn(f"seeds={seeds}", args)
            self.assertIn("workers=3", args)

    def test_plan_zstd(self):
        plan = self.write_plan()
        result = self.run_sample("--zstd", "--plan", str(plan), "alias.pt", "out", "2", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.run_dir / "checked.json").read_text(), '{"checked":true}\n')
        parts = sorted(self.run_dir.glob("rollout-*.jsonl.zst"))
        self.assertEqual(len(parts), 2)
        self.assertIn(f"matchups={self.run_dir / 'plan.json'}", self.args_of(parts[0]))

    def test_plan_rejects_bad_input_before_server(self):
        valid = self.write_plan()
        good_decks = [{"Label": "A", "Code": CODES[0]}, {"Label": "B", "Code": CODES[1]}]
        bad_plans = {
            "malformed.json": "{",
            "empty-pairs.json": json.dumps({"First": 0, "Decks": good_decks, "Pairs": []}),
            "duplicate-label.json": json.dumps({"First": 0, "Decks": [{"Label": "A", "Code": CODES[0]}, {"Label": "A", "Code": CODES[1]}], "Pairs": [[0, 1]]}),
            "duplicate-code.json": json.dumps({"First": 0, "Decks": [{"Label": "A", "Code": CODES[0]}, {"Label": "B", "Code": CODES[0]}], "Pairs": [[0, 1]]}),
            "bad-code.json": json.dumps({"First": 0, "Decks": [{"Label": "A", "Code": "AAAA"}, {"Label": "B", "Code": CODES[1]}], "Pairs": [[0, 1]]}),
            "bad-index.json": json.dumps({"First": 0, "Decks": good_decks, "Pairs": [[0, 2]]}),
            "negative-first.json": json.dumps({"First": -1, "Decks": good_decks, "Pairs": [[0, 1]]}),
            "overflow.json": json.dumps({"First": 2**31 - 1, "Decks": good_decks, "Pairs": [[0, 1], [0, 1]]}),
        }
        for name, text in bad_plans.items():
            (self.root / name).write_text(text, encoding="utf-8")
            result = self.run_sample("--plan", str(self.root / name), "alias.pt", "out")
            self.assertNotEqual(result.returncode, 0, name)
            self.assertFalse((self.root / "launched").exists(), name)
            self.assertFalse(self.run_dir.exists(), name)
            self.assertEqual([path for path in self.root.iterdir() if path.name.endswith(".tmp")], [], name)
        for args in (
            ("--plan", str(valid), "alias.pt", "out", "100", "11200000", "2"),
            ("--plan", str(valid), "--duel", "alias.pt", "alias.pt", "out", "100", "11200000", "2"),
            ("--plan", str(self.root / "missing.json"), "alias.pt", "out"),
        ):
            result = self.run_sample(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertFalse((self.root / "launched").exists(), args)
            self.assertFalse(self.run_dir.exists(), args)

    def test_default_top100_rollout_unchanged(self):
        result = self.run_sample("alias.pt", "out", "100", "11200000", "2", "8", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        called = self.args_of(self.root / "native/build/matchups.called")
        self.assertEqual(called, ["native/hsguru-37.2.2-20261214.tsv", "100", "11200000", "2"])
        self.assertEqual(len(list(self.run_dir.glob("rollout-*.jsonl"))), 2)
        for index in range(2):
            args = self.args_of(self.run_dir / f"rollout-{index}.jsonl")
            self.assertIn(f"first={11200000 + index}", args)
            self.assertIn("seeds=1", args)
            self.assertIn("workers=3", args)


if __name__ == "__main__":
    unittest.main()
