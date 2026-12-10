"""Transitive dependency fingerprints for a registered SLEDGEHAMMER study (platform independent).

`protocol_sha256()` in each research module hashes a hand-written file list and the raw bytes on disk. Two gaps:
a CRLF checkout (Windows) yields different digests for identical code, and a dependency missing from the list
(e.g. `scalp_targets` -> `telegram_policy`) can change behaviour without changing the digest. This tool walks the
local import graph (AST, `scripts/` and `src/` only) from each entry module and records the SHA-256 of every reached
file with line endings normalised to LF, so the registry pins the complete code that can run, and `verify` refuses
any drift before a freeze, export or evaluation:
    python scripts/registry_fingerprints.py compute research_joint_bid research_bid_intervals ...
    python scripts/registry_fingerprints.py verify --registry plan.json --registry-sha256 <sha>
"""
import argparse
import ast
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
TARGET_TABLE = "research_artifacts/hznp/target_table_v1.json"
POLICY = ("SCALP_MIN_BUY", "SCALP_PREFERRED_MAX_BUY", "SCALP_MAX_BUY", "SCALP_HIGH_PRICE_MIN_NET",
          "SCALP_VALIDATED_BELOW_MIN", "SCALP_VALIDATED_HIGH_BAND")


def canonical_sha256(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _resolve(name):
    """Local module name -> repo-relative path, or None for stdlib/third-party."""
    parts = name.split(".")
    for base in (SCRIPTS, ROOT):
        cand = base.joinpath(*parts)
        if cand.with_suffix(".py").is_file():
            return cand.with_suffix(".py")
        if (cand / "__init__.py").is_file():
            return cand / "__init__.py"
    return None


def closure(entries):
    seen, todo = {}, [_resolve(e) or SCRIPTS / f"{e}.py" for e in entries]
    while todo:
        path = todo.pop()
        rel = path.relative_to(ROOT).as_posix()
        if rel in seen:
            continue
        if not path.is_file():
            raise SystemExit(f"missing module {rel}")
        seen[rel] = canonical_sha256(path)
        for node in ast.walk(ast.parse(path.read_bytes())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for n in names:
                dep = _resolve(n)
                if dep is not None:
                    todo.append(dep)
    return dict(sorted(seen.items()))


def verify(plan):
    spec = plan.get("dependency_fingerprints")
    if not isinstance(spec, dict) or not spec.get("entries") or not spec.get("files"):
        raise SystemExit("registry has no dependency_fingerprints")
    now = closure(spec["entries"])
    if now != spec["files"]:
        drift = sorted(set(now) ^ set(spec["files"]) | {k for k in now if spec["files"].get(k) != now[k]})
        raise SystemExit(f"code drift since registration: {drift}")
    sys.path.insert(0, str(SCRIPTS))
    for key, module in (("bid_protocol_sha256", "research_bid_intervals"), ("exit_protocol_sha256", "research_exit_confirmation"),
                        ("joint_bid_protocol_sha256", "research_joint_bid"),
                        ("master_v1_candidate_protocol_sha256", "research_master_v1_frozen")):
        if key in plan and __import__(module).protocol_sha256() != plan[key]:
            raise SystemExit(f"{key} mismatch (CRLF checkout? see .gitattributes)")
    if "artifact_sha256" in plan:
        artifact = ROOT / TARGET_TABLE
        actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
        if plan["artifact_sha256"] != {TARGET_TABLE: actual}:
            raise SystemExit("registered target-table bytes differ")
    if "entry_policy" in plan:
        import telegram_policy
        if plan["entry_policy"] != {key: getattr(telegram_policy, key) for key in POLICY}:
            raise SystemExit("registered entry policy differs")
    return len(now)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compute")
    c.add_argument("entries", nargs="+")
    v = sub.add_parser("verify")
    v.add_argument("--registry", type=Path, required=True)
    v.add_argument("--registry-sha256", required=True)
    a = ap.parse_args()
    if a.cmd == "compute":
        print(json.dumps({"entries": a.entries, "files": closure(a.entries)}, indent=1))
    else:
        raw = a.registry.read_bytes()
        if hashlib.sha256(raw).hexdigest() != a.registry_sha256:
            raise SystemExit("registry SHA-256 mismatch")
        print(f"OK: {verify(json.loads(raw))} files match the registered fingerprints")


if __name__ == "__main__":
    main()
