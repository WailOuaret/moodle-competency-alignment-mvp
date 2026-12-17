"""Seven full-catalogue rankers for the corrected F2 feature contract.

Faithful port of the archived P123 ``competency_retrieval`` formulas (BM25,
LBG-compatible BM25, character TF-IDF, E5, BGE-M3 CLS adapter, RRF-E5, RRF-BGE)
so the experimental runtime does not import archive or training code. Every
ranker returns a :class:`CompetencyRanking` keyed by canonical competency ID.

Declared dependency: TF-IDF is fitted on the catalogue profiles plus the batch of
query texts scored together (as in P123), so its scores depend on that batch.
The batch fingerprint is part of every decision record.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Callable, Mapping, Sequence

import numpy as np

from moodle_competency.f2_rank_features import RANKERS, CompetencyRanking

E5_REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"
BGE_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
E5_WEIGHTS_SHA256 = "a18a44fad1d0b46ded15928144138cff1135d5cc8233bdd90be5f18822de09a7"
RRF_K = 60
_WORD = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)

Encoder = Callable[[Sequence[str]], np.ndarray]


def _strings(value) -> list[str]:
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def taxonomy_profile(entry: Mapping[str, object]) -> str:
    """P123 BILINGUAL profile: label, description, label_en, label_fr, aliases (deduplicated)."""
    pieces: list[str] = []
    for field in ("label", "description", "label_en", "label_fr", "aliases_en", "aliases_fr"):
        pieces.extend(_strings(entry.get(field)))
    return "\n".join(dict.fromkeys(pieces))


def lbg_profile(entry: Mapping[str, object]) -> str:
    """P123 LBG-compatible profile reconstruction."""
    labels = [entry[k] for k in ("label_fr", "label_en") if entry.get(k)]
    if not labels and entry.get("label"):
        labels.append(entry["label"])
    parts = [" ".join(labels), entry.get("description", "") or ""]
    keywords = entry.get("keywords") or []
    if isinstance(keywords, list):
        parts.append(" ".join(x for x in keywords if isinstance(x, str)))
    aliases = [x for key in ("aliases_fr", "aliases_en") for x in (entry.get(key) or []) if isinstance(x, str)]
    if aliases:
        parts.append(" ".join(aliases))
    return " ".join(x for x in parts if x).strip()


def _ranking(ids: Sequence[str], scores: Sequence[float]) -> CompetencyRanking:
    values = {cid: float(s) for cid, s in zip(ids, scores, strict=True)}
    return CompetencyRanking(sorted(ids, key=lambda cid: (-values[cid], cid)), values, ids)


def _rrf(first: CompetencyRanking, second: CompetencyRanking, ids: Sequence[str]) -> CompetencyRanking:
    scores = {cid: 1.0 / (RRF_K + first.ranks_by_id[cid]) + 1.0 / (RRF_K + second.ranks_by_id[cid]) for cid in ids}
    return _ranking(ids, [scores[c] for c in ids])


def ranking_fingerprint(ranking: CompetencyRanking) -> str:
    payload = {"order": list(ranking.ranked_ids), "scores": {k: ranking.scores_by_id[k] for k in sorted(ranking.scores_by_id)}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass
class DenseEncoders:
    """Query/passage encoders for E5 and BGE. Injectable for tests."""

    e5_query: Encoder
    e5_passage: Encoder
    bge: Encoder


def local_dense_encoders(models_root: Path, device: str = "cuda") -> DenseEncoders:
    """Load the pinned local E5 and BGE-M3 snapshots (no network, no remote code)."""
    e5_path = Path(models_root) / "huggingface/hub/models--intfloat--multilingual-e5-base/snapshots" / E5_REVISION
    bge_path = Path(models_root) / "aareco_p123_upstream_cache/bge"
    with (e5_path / "model.safetensors").open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != E5_WEIGHTS_SHA256:
            raise ValueError("E5 weights do not match the frozen revision")
    manifest = json.loads((bge_path / "manifest.json").read_bytes())
    if manifest.get("revision") != BGE_REVISION:
        raise ValueError("BGE snapshot revision differs from the frozen revision")
    for name, expected in manifest["files"].items():
        with (bge_path / name).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError(f"BGE file hash differs: {name}")
    # transformers 5.x materializes weights in a 4-thread pool; on this Windows host that loader crashed
    # (access violation in core_model_loading._materialize_copy, 2026-12-13). Sequential loading, same weights.
    import os
    os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")
    cache: dict[str, object] = {}

    def e5(prefix: str) -> Encoder:
        def encode(texts: Sequence[str]) -> np.ndarray:
            from sentence_transformers import SentenceTransformer
            if "e5" not in cache:
                import torch
                model = SentenceTransformer(str(e5_path), device=device, local_files_only=True, trust_remote_code=False,
                                            model_kwargs={"torch_dtype": torch.float32, "device_map": device})
                model.max_seq_length = 512
                cache["e5"] = model
            raw = cache["e5"].encode([prefix + t for t in texts], batch_size=8, normalize_embeddings=True,
                                     show_progress_bar=False, convert_to_numpy=True)
            return np.asarray(raw, dtype=np.float32)
        return encode

    def bge(texts: Sequence[str]) -> np.ndarray:
        import torch
        from transformers import AutoModel, AutoTokenizer
        if "bge" not in cache:
            cache["bge_tok"] = AutoTokenizer.from_pretrained(str(bge_path), local_files_only=True, trust_remote_code=False)
            # Load the same fp32 weights directly onto the device: on Windows/WDDM a host fp32 copy plus the
            # device copy doubled peak commit and failed under memory pressure (2026-12-12). Numerics unchanged.
            cache["bge"] = AutoModel.from_pretrained(str(bge_path), local_files_only=True, trust_remote_code=False,
                                                     torch_dtype=torch.float32, device_map=device).eval()
        tok, model, out = cache["bge_tok"], cache["bge"], []
        with torch.inference_mode():
            for start in range(0, len(texts), 8):
                batch = tok(list(texts[start:start + 8]), return_tensors="pt", padding=True, truncation=True,
                            max_length=512).to(device)
                out.append(torch.nn.functional.normalize(model(**batch).last_hidden_state[:, 0], p=2, dim=-1).cpu().numpy())
        return np.asarray(np.concatenate(out), dtype=np.float32)

    return DenseEncoders(e5("query: "), e5("passage: "), bge)


def warm_dense_encoders(encoders: DenseEncoders) -> None:
    """Load both encoders now (service startup), so device memory is claimed before a local LLM
    server grows into it and a load failure surfaces at startup rather than inside a request.
    Encoding is per-input deterministic; warming does not change any later vector."""
    encoders.e5_query(["warm-up"])
    encoders.bge(["warm-up"])


class RankerSuite:
    """Compute all seven full-catalogue rankings for a batch of source texts."""

    def __init__(self, catalogue: Mapping[str, Mapping[str, object]], encoders: DenseEncoders):
        if not catalogue:
            raise ValueError("empty catalogue")
        self.ids = tuple(sorted(catalogue))
        self.catalogue = catalogue
        self.profiles = {cid: taxonomy_profile(catalogue[cid]) for cid in self.ids}
        self.lbg_profiles = {cid: lbg_profile(catalogue[cid]) for cid in self.ids}
        self.encoders = encoders
        self._passages: dict[str, np.ndarray] = {}

    def _passage(self, name: str) -> np.ndarray:
        if name not in self._passages:
            docs = [self.profiles[c] for c in self.ids]
            self._passages[name] = self.encoders.e5_passage(docs) if name == "e5" else self.encoders.bge(docs)
        return self._passages[name]

    def rank(self, texts: Mapping[str, str]) -> tuple[dict[str, dict[str, CompetencyRanking]], str]:
        """Return rankings per text ID and the TF-IDF batch fingerprint."""
        from rank_bm25 import BM25Okapi
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        keys = list(texts)
        if not keys or any(not isinstance(texts[k], str) for k in keys):
            raise ValueError("texts must be a nonempty mapping of strings")
        token = lambda s: [w.casefold() for w in _WORD.findall(s)]
        bm25 = BM25Okapi([token(self.profiles[c]) or [""] for c in self.ids], k1=1.5, b=.75, epsilon=.25)
        lbg = BM25Okapi([self.lbg_profiles[c].lower().split() or [""] for c in self.ids])
        vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, lowercase=True, dtype=np.float32)
        matrix = vectorizer.fit_transform([self.profiles[c] for c in self.ids] + [texts[k] for k in keys])
        tfidf = cosine_similarity(matrix[len(self.ids):], matrix[:len(self.ids)], dense_output=True)
        source = [texts[k] for k in keys]
        e5 = self.encoders.e5_query(source) @ self._passage("e5").T
        bge = self.encoders.bge(source) @ self._passage("bge").T
        out: dict[str, dict[str, CompetencyRanking]] = {}
        for i, key in enumerate(keys):
            text = texts[key]
            r = {"bm25": _ranking(self.ids, bm25.get_scores(token(text))),
                 "lbg_bm25": _ranking(self.ids, lbg.get_scores(text.lower().split())),
                 "tfidf": _ranking(self.ids, tfidf[i]),
                 "e5": _ranking(self.ids, e5[i]),
                 "bge": _ranking(self.ids, bge[i])}
            r["rrf_e5"] = _rrf(r["bm25"], r["e5"], self.ids)
            r["rrf_bge"] = _rrf(r["bm25"], r["bge"], self.ids)
            assert tuple(r) == ("bm25", "lbg_bm25", "tfidf", "e5", "bge", "rrf_e5", "rrf_bge") and set(r) == set(RANKERS)
            out[key] = r
        batch = hashlib.sha256(json.dumps(sorted(hashlib.sha256(t.encode()).hexdigest() for t in texts.values())).encode()).hexdigest()
        return out, batch
