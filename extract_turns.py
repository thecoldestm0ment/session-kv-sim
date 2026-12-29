"""Reduce the public Weka trace to the few numbers per turn that the simulator needs.

Usage: python extract_turns.py traces.jsonl [data/turns.json]
"""
import hashlib
import json
import sys

DATASET = "semianalysisai/cc-traces-weka-062126-256k"
REVISION = "8fecd2fc56694469f758f0afbbb6335ad3043740"
SHA256 = "e39cd2ff3eba21d4a3664be51da743ac3d2149a1933898cafc7bfeac8147eeef"
BLOCK = 64          # tokens per hash id
GAP_CAP = 600.0     # seconds


def session_turns(d):
    """[[prompt, reuse, out, gap], ...] for the main agent of one session.

    prompt, reuse, out: tokens. reuse is the prefix shared with the previous prompt.
    gap: seconds from the end of this turn to the next one (None for the last turn).
    Gaps are capped at GAP_CAP; overlapping turns get a gap of 0.
    """
    main = [r for r in d["requests"] if "hash_ids" in r]
    out = []
    for i, r in enumerate(main):
        reuse = 0
        if i:
            for x, y in zip(main[i - 1]["hash_ids"], r["hash_ids"]):
                if x != y:
                    break
                reuse += 1
        gap = None
        if i + 1 < len(main):
            gap = min(GAP_CAP, max(0.0, main[i + 1]["t"] - r["t"] - r["api_time"]))
        out.append([BLOCK * len(r["hash_ids"]), BLOCK * reuse, r["out"], gap])
    return out


def is_calibration(session_id):
    """A fixed third of the sessions, chosen by hash, is used only to pick settings."""
    return int(hashlib.sha256(session_id.encode()).hexdigest(), 16) % 3 == 0


def main():
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else "data/turns.json"
    sha = hashlib.sha256()
    split = {"calibration": [], "evaluation": []}
    with open(src, "rb") as f:
        for line in f:
            sha.update(line)
            d = json.loads(line)
            split["calibration" if is_calibration(d["id"]) else "evaluation"].append(session_turns(d))
    if sha.hexdigest() != SHA256:
        sys.exit(f"unexpected trace file: sha256 {sha.hexdigest()}")
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dict(dataset=DATASET, revision=REVISION, sha256=SHA256, **split), f, separators=(",", ":"))
    print({k: len(v) for k, v in split.items()}, "sessions ->", dst)


if __name__ == "__main__":
    main()
