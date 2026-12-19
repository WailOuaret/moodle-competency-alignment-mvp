#!/usr/bin/env python3
"""Deterministic OATutor panel builder from pinned OATutor-Content commit 5693acd.

Reconstructs the exact item rendering, near-duplicate exclusion (5-gram Jaccard >= 0.85),
lesson-capped sampling (<= 3 problems per lesson), and skill catalogue used in the
December 2026 OATutor external evaluations (College Algebra, Elementary Algebra,
Introductory Statistics).

Usage:
    python data/acquisition/build_oatutor_panels.py \
        --oatutor-repo /path/to/OATutor-Content \
        --panel-name CONF_EA \
        --course "OpenStax: Elementary Algebra" \
        --n-items 200 --seed 20261213 \
        --out-dir ./rebuilt_panels
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import re
import subprocess
import unicodedata
from pathlib import Path

PINNED_COMMIT = "5693acd191b94f35bfc59d7a2f4fd89cce63f32b"
PER_LESSON_CAP = 3


class GitBlobReader:
    def __init__(self, repo: Path, commit: str = PINNED_COMMIT):
        self.commit = commit
        self.proc = subprocess.Popen(
            ["git", "-C", str(repo), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
        )

    def get(self, path: str) -> bytes:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(f"{self.commit}:{path}\n".encode("utf-8"))
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().decode("utf-8").rstrip("\n")
        if header.endswith(" missing") or header.endswith(" ambiguous"):
            raise FileNotFoundError(path)
        size = int(header.split()[2])
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)
        return data

    def ls(self, path: str) -> list[str]:
        raw = self.get(path)
        names, i = [], 0
        while i < len(raw):
            sp = raw.index(b" ", i)
            nul = raw.index(b"\0", sp)
            names.append(raw[sp + 1 : nul].decode("utf-8"))
            i = nul + 21
        return names

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait()


def canon(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def render_visible_text(problem: dict, step: dict) -> str:
    choices = step.get("choices") or []
    parts = [
        problem.get("title", ""),
        problem.get("body", ""),
        step.get("stepTitle", ""),
        step.get("stepBody", ""),
    ]
    text = "\n".join(canon(str(p)) for p in parts if canon(str(p)))
    if choices:
        rendered = [
            canon(c if isinstance(c, str) else json.dumps(c, sort_keys=True))
            for c in choices
        ]
        text += "\nChoices: " + " | ".join(rendered)
    return text


def shingles(text: str, n: int = 5) -> set[tuple[str, ...]]:
    toks = re.findall(r"\w+|[^\w\s]", text.casefold())
    return {tuple(toks[i : i + n]) for i in range(max(1, len(toks) - n + 1))}


def jaccard(a: set, b: set) -> float:
    inter = len(a & b)
    return inter / len(a | b) if inter else 0.0


def build_panel(
    repo: Path,
    panel_name: str,
    course_name: str,
    n_items: int,
    seed: int,
    out_dir: Path,
    exclude_panels: list[Path] | None = None,
    commit: str = PINNED_COMMIT,
) -> dict:
    reader = GitBlobReader(repo, commit)
    try:
        course_plans = json.loads(reader.get("coursePlans.json").decode("utf-8-sig"))
        skill_model = json.loads(reader.get("skillModel.json").decode("utf-8-sig"))
        matches = [c for c in course_plans if c.get("courseName") == course_name]
        if len(matches) != 1:
            raise ValueError(f"Expected 1 course named {course_name!r}, found {len(matches)}")
        lessons = {lesson["id"]: lesson for lesson in matches[0]["lessons"]}
        catalogue = sorted(
            {skill for lesson in lessons.values() for skill in lesson.get("learningObjectives", {})}
        )
        catalogue_set = set(catalogue)

        exposed_texts: list[str] = []
        excluded_problems: set[str] = set()
        for prev in exclude_panels or []:
            if (prev / "items.jsonl").exists():
                for line in (prev / "items.jsonl").read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        exposed_texts.append(json.loads(line)["text"])
            if (prev / "refs.jsonl").exists():
                for line in (prev / "refs.jsonl").read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        pid = json.loads(line).get("problem_id")
                        if pid:
                            excluded_problems.add(pid)
        exposed_sh = [shingles(t) for t in exposed_texts]

        eligible: dict[str, list[dict]] = collections.defaultdict(list)
        for pid in sorted(reader.ls("content-pool")):
            if pid in excluded_problems:
                continue
            try:
                prob = json.loads(reader.get(f"content-pool/{pid}/{pid}.json").decode("utf-8-sig"))
            except (ValueError, FileNotFoundError):
                continue
            lid = prob.get("lessonId")
            if lid not in lessons:
                continue
            try:
                step_dirs = sorted(reader.ls(f"content-pool/{pid}/steps"))
            except FileNotFoundError:
                continue
            for sid in step_dirs:
                if sid not in skill_model:
                    continue
                try:
                    step = json.loads(
                        reader.get(f"content-pool/{pid}/steps/{sid}/{sid}.json").decode("utf-8-sig")
                    )
                except (ValueError, FileNotFoundError):
                    continue
                text = render_visible_text(prob, step)
                if not text:
                    continue
                sh = shingles(text)
                if any(jaccard(sh, e) >= 0.85 for e in exposed_sh):
                    continue
                ref_ids = sorted(set(skill_model[sid]))
                item_id = "oat:" + hashlib.sha256(f"{pid}|{sid}".encode("utf-8")).hexdigest()[:16]
                eligible[lid].append(
                    {
                        "item_id": item_id,
                        "problem_id": pid,
                        "step_id": sid,
                        "lesson_id": lid,
                        "text": text,
                        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        "reference_ids": ref_ids,
                        "reference_ids_in_catalogue": [r for r in ref_ids if r in catalogue_set],
                    }
                )
                break  # one step per problem

        rng = random.Random(seed)
        pool: list[dict] = []
        for lid in sorted(eligible):
            rows = list(eligible[lid])
            rng.shuffle(rows)
            pool.extend(rows[:PER_LESSON_CAP])
        rng.shuffle(pool)
        selected = sorted(pool[:n_items], key=lambda r: r["item_id"])

        dest = out_dir / panel_name
        dest.mkdir(parents=True, exist_ok=True)
        with (dest / "items.jsonl").open("w", encoding="utf-8") as f:
            for r in selected:
                f.write(
                    json.dumps(
                        {"item_id": r["item_id"], "text": r["text"], "text_sha256": r["text_sha256"]},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        with (dest / "catalogue.jsonl").open("w", encoding="utf-8") as f:
            for cid in catalogue:
                label = cid.replace("_", " ")
                f.write(
                    json.dumps(
                        {"competency_id": cid, "label": label, "description": "", "definition": label},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        with (dest / "refs.jsonl").open("w", encoding="utf-8") as f:
            for r in selected:
                f.write(
                    json.dumps(
                        {
                            "item_id": r["item_id"],
                            "problem_id": r["problem_id"],
                            "step_id": r["step_id"],
                            "cluster_id": r["lesson_id"],
                            "reference_ids": r["reference_ids"],
                            "reference_ids_in_catalogue": r["reference_ids_in_catalogue"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        summary = {
            "panel": panel_name,
            "course": course_name,
            "commit": commit,
            "items": len(selected),
            "catalogue_size": len(catalogue),
            "clusters": len({r["lesson_id"] for r in selected}),
            "reference_links": sum(len(r["reference_ids"]) for r in selected),
        }
        return summary
    finally:
        reader.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--oatutor-repo", type=Path, default=Path(os.getenv("AARECO_OATUTOR_REPO", "")))
    ap.add_argument("--panel-name", required=True)
    ap.add_argument("--course", required=True)
    ap.add_argument("--n-items", type=int, required=True)
    ap.add_argument("--seed", type=int, default=20261213)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--exclude-panel", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not args.oatutor_repo or not args.oatutor_repo.is_dir():
        raise SystemExit("Provide --oatutor-repo or set AARECO_OATUTOR_REPO to a local OATutor-Content clone.")
    print(
        json.dumps(
            build_panel(
                args.oatutor_repo,
                args.panel_name,
                args.course,
                args.n_items,
                args.seed,
                args.out_dir,
                exclude_panels=args.exclude_panel,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
