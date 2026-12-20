"""Dataset Provenance Manifest.

Training and evaluation data is assembled from many sources: scraped pages,
licensed collections, customer records, model-generated examples. Months later
someone asks "can we use this commercially?", "the licence on source X ended,
which models used it?" or "a customer asked us to delete their data". Without a
record of where each example came from, nobody can answer.

Every source is registered once (origin, licence, the uses it allows, when the
permission expires). Every record points to a source and is identified by a
hash of its content. A build for a given use (train, eval) includes only records
whose source is registered, licensed for that use and not expired, and writes a
manifest: which record hash came from which source, plus one dataset hash over
all of it. The dataset hash is the dataset's name, so a model trained on it can
be traced back, and a changed record can't hide.

One more check catches laundering: if the same content appears under a source
that is refused, the copy under a permissive source is refused too.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Source:
    source_id: str
    origin: str  # where it came from: a URL, a vendor contract, an internal system
    license: str  # an SPDX identifier where one exists, else a contract reference
    allowed_uses: frozenset[str]  # e.g. {"train", "eval"}
    expires: date | None = None  # when the permission ends, if it does


@dataclass(frozen=True)
class Record:
    record_id: str
    source_id: str
    text: str


@dataclass
class Build:
    use: str
    dataset_hash: str
    rows: list[dict]  # one per included record: record_id, source_id, content hash
    rejected: dict[str, str]  # record_id -> reason

    def sources(self) -> set[str]:
        return {row["source_id"] for row in self.rows}


def content_hash(text: str) -> str:
    # Normalise whitespace so a reformatted copy hashes the same as the original.
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


@dataclass
class ProvenanceRegistry:
    sources: dict[str, Source] = field(default_factory=dict)
    license_allowlist: dict[str, set[str]] = field(default_factory=dict)  # use -> licences legal has cleared

    def register(self, source: Source) -> None:
        self.sources[source.source_id] = source

    def build(self, records: list[Record], use: str, today: date) -> Build:
        rejected: dict[str, str] = {}
        candidates: list[tuple[Record, str]] = []
        for record in records:
            reason = self._refusal(record, use, today)
            if reason:
                rejected[record.record_id] = reason
            else:
                candidates.append((record, content_hash(record.text)))

        # Laundering: the same text refused under one source can't come in under another.
        refused_hashes = {
            content_hash(r.text): r.source_id for r in records if r.record_id in rejected
        }
        rows, seen = [], set()
        for record, digest in candidates:
            if digest in refused_hashes:
                rejected[record.record_id] = f"same content as a refused record from {refused_hashes[digest]}"
                continue
            if digest in seen:
                rejected[record.record_id] = "duplicate content"
                continue
            seen.add(digest)
            rows.append({"record_id": record.record_id, "source_id": record.source_id, "sha256": digest})

        return Build(use, dataset_hash(rows), rows, rejected)

    def _refusal(self, record: Record, use: str, today: date) -> str | None:
        source = self.sources.get(record.source_id)
        if source is None:
            return f"unregistered source {record.source_id!r}"
        if source.license not in self.license_allowlist.get(use, set()):
            return f"licence {source.license} is not cleared for {use}"
        if use not in source.allowed_uses:
            return f"source allows {sorted(source.allowed_uses)}, not {use}"
        if source.expires is not None and today >= source.expires:
            return f"permission expired on {source.expires.isoformat()}"
        return None


def dataset_hash(rows: list[dict]) -> str:
    """One hash for the whole dataset, independent of record order."""
    lines = sorted(f"{row['sha256']} {row['source_id']}" for row in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def verify(build: Build, records: list[Record]) -> list[str]:
    """Record ids whose content no longer matches the manifest, or that are missing.
    Run it before training on a stored dataset and before reporting an eval score."""
    by_id = {r.record_id: r for r in records}
    problems = []
    for row in build.rows:
        record = by_id.get(row["record_id"])
        if record is None or content_hash(record.text) != row["sha256"]:
            problems.append(row["record_id"])
    return problems


def affected_by(builds: dict[str, Build], source_id: str) -> list[str]:
    """Which datasets (and so which models trained on them) contain this source.
    The first question after a takedown request or a licence ending."""
    return sorted(name for name, build in builds.items() if source_id in build.sources())
