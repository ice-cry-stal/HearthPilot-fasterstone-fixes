"""Validate a matchups plan with the existing parser and optionally stage an exact copy."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
EXP = REPO / "exp"
if str(EXP) not in sys.path:
    sys.path.insert(0, str(EXP))

from deck_pool import read_plan  # noqa: E402


def validate(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("排表必须是 JSON 对象")
    pairs = read_plan(Path(path), {})
    decks = raw.get("Decks")
    if not isinstance(decks, list) or len(decks) < 2:
        raise ValueError("排表 Decks 至少需要两套牌")
    codes = set()
    for deck in decks:
        if not isinstance(deck, dict):
            raise ValueError("排表 Decks 项必须是对象")
        label, code = deck.get("Label"), deck.get("Code")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"排表 Deck Label 无效: {label!r}")
        if not isinstance(code, str) or not code.strip() or code.startswith("@"):
            raise ValueError(f"排表 Deck Code 无效: {code!r}")
        if code in codes:
            raise ValueError(f"排表 Deck Code 重复: {code!r}")
        codes.add(code)
    if len(pairs) > 2**31 // 2:
        raise ValueError("排表种子数过大")
    return raw["First"], len(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--copy-to", type=Path, help="把校验过的同一份字节写到该路径（原子替换）")
    args = parser.parse_args()
    pending = None
    try:
        if args.copy_to is None:
            first, seeds = validate(args.plan)
        else:
            data = args.plan.read_bytes()
            args.copy_to.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=args.copy_to.name + ".", suffix=".tmp", dir=args.copy_to.parent)
            pending = Path(name)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            first, seeds = validate(pending)
            os.replace(pending, args.copy_to)
            pending = None
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        if pending is not None:
            pending.unlink(missing_ok=True)
        raise SystemExit(f"排表校验失败: {error}") from error
    print(first, seeds)


if __name__ == "__main__":
    main()
