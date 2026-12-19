"""Build a fixed-primary matchups plan and public population from one JSON deck pool.

Every pair is [primary, opponent] and each seed produces two games with swapped
starting seats. Opponents are balanced independently across ExIt's validation
split (Seed % 10 == 0) and training split, and across the full seed range.
The pool JSON is used as-is; pools are never mixed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
EXP = REPO / "exp"
if str(EXP) not in sys.path:
    sys.path.insert(0, str(EXP))

from deck_pool import decode_deck, read_plan  # noqa: E402


MAX_SEED = 2**31 - 1
MAX_SEEDS = MAX_SEED // 2


def load_pool(path):
    def no_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate deck label in pool: {key!r}")
            result[key] = value
        return result

    data = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_duplicate_keys)
    if not isinstance(data, dict) or not data:
        raise ValueError("Expected a nonempty JSON object mapping deck labels to deck codes")
    for label, code in data.items():
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Deck labels must be nonempty strings")
        if not isinstance(code, str) or not code.strip() or code.startswith("@"):
            raise ValueError(f"Invalid deck code for {label!r}")
        try:
            decode_deck(code)
        except ValueError as error:
            raise ValueError(f"Invalid deck code for {label!r}: {error}") from error
    return data


def deterministic_order(size, salt):
    return sorted(range(size), key=lambda index: hashlib.sha256(f"{salt}\0{index}".encode("utf-8")).digest())


def deterministic_shuffle(values, salt):
    return [
        value for _, value in sorted(
            enumerate(values),
            key=lambda item: hashlib.sha256(f"{salt}\0{item[0]}\0{item[1]}".encode("utf-8")).digest(),
        )
    ]


def extra_slots(slots, val_extra, train_extra, salt):
    """Pick extra-opponent sets for each split so both splits and the full range stay balanced."""
    val_order = deterministic_order(slots, f"{salt}:val")
    val = set(val_order[:val_extra])
    train_order = deterministic_order(slots, f"{salt}:train")
    if train_extra == 0:
        train = set()
    elif train_extra <= slots - len(val):
        train = set()
        for slot in train_order:
            if slot not in val:
                train.add(slot)
                if len(train) == train_extra:
                    break
    else:
        # Every slot gets at least one extra across both splits; fill from val slots for the rest.
        train = set(range(slots)) - val
        for slot in train_order:
            if slot in val:
                train.add(slot)
                if len(train) == train_extra:
                    break
    if len(train) != train_extra:
        raise ValueError("Could not balance opponent extras")
    return val, train


def assign_seeds(seeds, counts, salt):
    if sum(counts) != len(seeds):
        raise ValueError("Opponent counts do not match seed count")
    values = [slot for slot, count in enumerate(counts) for _ in range(count)]
    order = deterministic_shuffle(values, salt)
    return {seed: order[index] for index, seed in enumerate(seeds)}


def build_plan(pool, primary, first, seeds):
    if primary not in pool:
        raise ValueError(f"Primary deck not found in pool: {primary!r}")
    if seeds < 1 or seeds > MAX_SEEDS:
        raise ValueError(f"Expected 1..{MAX_SEEDS} seeds")
    if first < 0 or first + seeds - 1 > MAX_SEED:
        raise ValueError("Seed range must fit in signed 32-bit integers")

    primary_code = pool[primary]
    decks = [{"Label": primary, "Code": primary_code}]
    slots = []
    mirror_labels = []
    codes = {primary_code: primary}
    for label, code in pool.items():
        if label == primary:
            continue
        if code == primary_code:
            slots.append((label, 0))
            mirror_labels.append(label)
            continue
        if code in codes:
            raise ValueError(f"Duplicate deck code for {label!r} and {codes[code]!r}")
        codes[code] = label
        slots.append((label, len(decks)))
        decks.append({"Label": label, "Code": code})
    if not slots:
        raise ValueError("Pool needs at least one opponent deck")
    if len(decks) < 2:
        raise ValueError("Pool needs at least one opponent deck with a distinct deck code")

    all_seeds = list(range(first, first + seeds))
    val_seeds = [seed for seed in all_seeds if seed % 10 == 0]
    train_seeds = [seed for seed in all_seeds if seed % 10 != 0]
    slot_count = len(slots)
    val_base, val_extra = divmod(len(val_seeds), slot_count)
    train_base, train_extra = divmod(len(train_seeds), slot_count)
    salt = f"fixed-primary:{first}:{seeds}:{primary}"
    val_set, train_set = extra_slots(slot_count, val_extra, train_extra, salt)
    val_counts = [val_base + int(index in val_set) for index in range(slot_count)]
    train_counts = [train_base + int(index in train_set) for index in range(slot_count)]
    full_counts = [a + b for a, b in zip(val_counts, train_counts)]
    for name, counts in (("validation", val_counts), ("training", train_counts), ("full", full_counts)):
        if max(counts) - min(counts) > 1:
            raise ValueError(f"Unbalanced opponent counts in {name} split: {counts}")

    assignment = assign_seeds(val_seeds, val_counts, f"{salt}:val-seeds")
    assignment.update(assign_seeds(train_seeds, train_counts, f"{salt}:train-seeds"))
    pairs = [[0, slots[assignment[seed]][1]] for seed in all_seeds]
    plan = {"First": first, "Decks": decks, "Pairs": pairs}
    population = {deck["Label"]: deck["Code"] for deck in decks}
    labels = [label for label, _ in slots]
    val_uncovered = [label for label, count in zip(labels, val_counts) if not count]
    summary = {
        "primary": primary,
        "first": first,
        "seeds": seeds,
        "games": 2 * seeds,
        "decks": len(decks),
        "opponent_slots": slot_count,
        "mirror_slots": mirror_labels,
        "validation": {
            "rule": "seed % 10 == 0",
            "seeds": len(val_seeds),
            "min": min(val_counts),
            "max": max(val_counts),
            "covered": slot_count - len(val_uncovered),
            "uncovered": val_uncovered,
        },
        "training": {
            "rule": "seed % 10 != 0",
            "seeds": len(train_seeds),
            "min": min(train_counts),
            "max": max(train_counts),
        },
        "full": {"min": min(full_counts), "max": max(full_counts),
                 "counts": dict(zip(labels, full_counts))},
    }
    return plan, population, summary


def stage_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    pending = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
    except Exception:
        pending.unlink(missing_ok=True)
        raise
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", type=Path, required=True, help="牌组池 JSON（名称 -> 卡组码），单独使用")
    parser.add_argument("--primary", required=True, help="固定我方牌组名称")
    parser.add_argument("--first", type=int, required=True, help="起始种子")
    parser.add_argument("--seeds", type=int, required=True, help="种子数（每个种子两局，交换先后手）")
    parser.add_argument("--plan", type=Path, required=True, help="输出排表 JSON")
    parser.add_argument("--population", type=Path, help="输出公开候选牌池 JSON（卡组码去重）")
    args = parser.parse_args()
    try:
        outputs = [args.plan] + ([args.population] if args.population is not None else [])
        if len({path.resolve() for path in outputs}) != len(outputs):
            raise ValueError("--plan and --population must be different output paths")
        pool = load_pool(args.pool)
        plan, population, summary = build_plan(pool, args.primary, args.first, args.seeds)
        plan_pending = stage_json(args.plan, plan)
        population_pending = None
        try:
            if args.population is not None:
                population_pending = stage_json(args.population, population)
            # Validate the staged plan with the existing parser before publishing either output.
            read_plan(plan_pending, {})
        except Exception:
            plan_pending.unlink(missing_ok=True)
            if population_pending is not None:
                population_pending.unlink(missing_ok=True)
            raise
        plan_pending.replace(args.plan)
        if population_pending is not None:
            population_pending.replace(args.population)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise SystemExit(f"error: {error}") from error
    summary["plan"] = str(args.plan)
    summary["population"] = str(args.population) if args.population is not None else None
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
