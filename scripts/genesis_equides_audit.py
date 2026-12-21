"""GENESIS 2 phase 0: registry linkage and historical availability audit ONLY."""
import hashlib
import gzip
import json
import random
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api-equides.org"
MONTHS = ("2026-01", "2026-07", "2026-10")
PER_MONTH = 40
SEED = 20261221
DEPTH = 5
OUTPUT = Path("reports/genesis_equides/pilot")
REQUEST_LIMIT = 2 * len(MONTHS) * PER_MONTH + 2


def norm(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", value.upper())
                            if not unicodedata.combining(c)).split())


def known(value):
    return norm(value) not in {"", "UNKNOWN", "INCONNU", "NON RENSEIGNE", "N/A", "NA", "-", "0"}


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def now():
    return datetime.now(timezone.utc).isoformat()


def descriptor(p, day):
    age = p.get("age")
    return {"name": p.get("nom"), "sire": p.get("nomPere"), "dam": p.get("nomMere"),
            "birth_year": int(day[:4]) - age if type(age) is int and 0 < age < 40 else None}


def make_sample(records, seen=None):
    """Fixed seed per stratum, unfiltered by performance or registry coverage."""
    population = {}
    seen = set() if seen is None else seen
    for race in records:
        for p in race["participants"]:
            if p.get("statut") != "PARTANT":
                continue
            d = descriptor(p, race["date"])
            key = (norm(d["name"]), norm(d["sire"]), norm(d["dam"]), d["birth_year"])
            if key not in seen:
                population.setdefault(key, {**d, "race_id": race["race_id"], "date": race["date"]})
    keys = sorted(population, key=repr)
    rng = random.Random(SEED)
    selected = rng.sample(keys, min(PER_MONTH, len(keys)))
    seen.update(selected)
    return [population[k] for k in selected], len(population)


def resolve(d, page):
    """Reject ambiguous, partial or conflicting identities rather than guess."""
    if not all(known(d.get(k)) for k in ("name", "sire", "dam")) or d.get("birth_year") is None:
        return "insufficient_source_identity", None
    rows = page.get("donnees")
    total = page.get("total")
    if not isinstance(rows, list) or type(total) is not int or total < len(rows):
        raise ValueError("unexpected registry list schema")
    if total != len(rows):
        return "truncated_candidates", None
    exact = [r for r in rows if norm(r.get("nom")) == norm(d["name"])]
    if not exact:
        return "name_not_found", None
    confirmed = [r for r in exact
                 if r.get("annee_naissance") == d["birth_year"]
                 and norm((r.get("pere") or {}).get("nom")) == norm(d["sire"])
                 and norm((r.get("mere") or {}).get("nom")) == norm(d["dam"])]
    if len(confirmed) != 1:
        return ("ambiguous" if confirmed else "parent_or_year_conflict"), None
    result = confirmed[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{22}", str(result.get("id", ""))):
        raise ValueError("invalid IFCE ID")
    return "matched", result


def index_inventory(fiche):
    """Never use post-hoc performance/genetic numbers as historical features."""
    out = []
    for block in fiche.get("performances", []) or []:
        for index in block.get("indices", []) or []:
            if index.get("code") in ("ITR", "BTR"):
                out.append({"code": index["code"], "year": index.get("annee"),
                            "coefficient": index.get("coefficient"),
                            "publication_date_verified": False})
    return out


def pedigree_inventory(obj, expected_id):
    root = obj["arbre"]
    if root.get("id") != expected_id or obj["generations"] != DEPTH:
        raise ValueError("pedigree root/depth mismatch")
    levels = Counter()
    ancestors = Counter()

    def visit(node, generation, path):
        if not node:
            return
        identifier = node.get("id")
        if not identifier:
            return
        if identifier in path or node.get("generation") != generation or generation > DEPTH:
            raise ValueError("cyclic or inconsistent pedigree")
        levels[generation] += 1
        if generation:
            ancestors[identifier] += 1
        if generation < DEPTH:
            for role in ("pere", "mere"):
                visit(node.get(role), generation + 1, path | {identifier})

    visit(root, 0, set())
    return {"known_slots_by_generation": {str(i): levels[i] for i in range(1, DEPTH + 1)},
            "theoretical_slots": sum(2**i for i in range(1, DEPTH + 1)),
            "known_slots": sum(levels[i] for i in range(1, DEPTH + 1)),
            "distinct_ancestors": len(ancestors),
            "repeated_ancestor_ids": sum(n > 1 for n in ancestors.values()),
            "reported_nodes": obj["noeuds"], "reported_theoretical_nodes": obj["noeuds_theoriques"]}


class Client:
    def __init__(self, output):
        self.output = output
        self.requests = 0

    def get(self, route, **params):
        if self.requests >= REQUEST_LIMIT:
            raise RuntimeError("request budget reached")
        url = BASE + route + ("?" + urlencode(params) if params else "")
        self.requests += 1
        time.sleep(1)
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "TurfLab-Genesis-Research/1.0"})
        with urlopen(request, timeout=20) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("response above 2 MB")
            status = response.status
            etag = response.headers.get("ETag")
        data = json.loads(raw)
        evidence = self.output / "evidence"
        evidence.mkdir(parents=True, exist_ok=True)
        raw_path = evidence / f"{self.requests:04d}.body.json.gz"
        raw_path.write_bytes(gzip.compress(raw, mtime=0))
        write_json(evidence / f"{self.requests:04d}.json",
                   {"url": url, "retrieved_at": now(), "status": status, "etag": etag,
                    "body_sha256": hashlib.sha256(raw).hexdigest(),
                    "body_file": raw_path.name})
        return data


def run():
    from turf_lab.history_sync import History, read_gzip
    if OUTPUT.exists():
        raise RuntimeError("use a new run directory; do not overwrite evidence")
    OUTPUT.mkdir(parents=True)
    history = History()
    policy = json.loads(Path("config/full_history_protocol.json").read_text())
    excluded = set(policy["excluded_races"])
    seen = set()
    sample, strata = [], {}
    for month in MONTHS:
        if month in policy["excluded_months"]:
            raise ValueError("sample month excluded by history policy")
        entries = [(rid, meta) for rid, meta in sorted(history.entries.items())
                   if rid.startswith(month) and rid not in excluded]
        def records():
            for rid, meta in entries:
                r = read_gzip(meta["file"], meta["sha256"])
                if r["race_id"] != rid or r["date"] != rid[:10] or r["country"] != "FRA":
                    raise ValueError("source race mismatch")
                yield r
        group, n = make_sample(records(), seen)
        if not group:
            raise ValueError("empty sample stratum: " + month)
        sample.extend(group)
        strata[month] = {"archived_races": len(entries), "eligible_identity_keys": n,
                         "sample": len(group)}
    write_json(OUTPUT / "sample.json", {"strata": strata, "seed": SEED, "horses": sample})
    client = Client(OUTPUT)
    rows, start_meta, end_meta = [], None, None
    error = None
    try:
        start_meta = client.get("/v1/meta")
        for d in sample:
            row = dict(d)
            if not all(known(d[k]) for k in ("name", "sire", "dam")) or d["birth_year"] is None:
                row["status"] = "insufficient_source_identity"
            else:
                status, fiche = resolve(d, client.get("/v1/equides", nom=d["name"], vue="complet", limite=100))
                row["status"] = status
                if fiche:
                    row["ifce_id"] = fiche["id"]
                    row["indices_inventory_only"] = index_inventory(fiche)
                    row["pedigree"] = pedigree_inventory(
                        client.get("/v1/equides/" + fiche["id"] + "/pedigree", generations=DEPTH), fiche["id"])
            rows.append(row)
            write_json(OUTPUT / "rows.json", rows)
            print("audit progress", len(rows), "/", len(sample), flush=True)
        end_meta = client.get("/v1/meta")
        if start_meta != end_meta:
            raise ValueError("source metadata changed during audit; inspect before reuse")
    except Exception as exc:
        error = type(exc).__name__ + ": " + str(exc)
    finally:
        ids = Counter(r["ifce_id"] for r in rows if r.get("ifce_id"))
        matched = [r for r in rows if r.get("ifce_id") and ids[r["ifce_id"]] == 1]
        summary = {"research_only": True, "model_modified": False, "training_performed": False,
                   "promotion_allowed": False, "source": BASE, "source_meta_start": start_meta,
                   "source_meta_end": end_meta, "captured_at": now(), "strata": strata,
                   "status": "FAILED_OR_PARTIAL" if error else "COMPLETED",
                   "error": error, "sample_size": len(sample), "processed": len(rows),
                   "status_counts": dict(Counter(r["status"] for r in rows)),
                   "duplicate_ifce_ids": [k for k, n in ids.items() if n > 1],
                   "unique_matched": len(matched), "requests": client.requests,
                   "itr_available": sum(any(i["code"] == "ITR" for i in r["indices_inventory_only"]) for r in matched),
                   "btr_available": sum(any(i["code"] == "BTR" for i in r["indices_inventory_only"]) for r in matched),
                   "mean_pedigree_coverage": (sum(r["pedigree"]["known_slots"] / r["pedigree"]["theoretical_slots"]
                                                  for r in matched) / len(matched)) if matched else None,
                   "historical_indices_eligible": 0}
        write_json(OUTPUT / "summary.json", summary)
        print(json.dumps({k: v for k, v in summary.items() if not k.startswith("source_meta")}, ensure_ascii=False))
    if error:
        raise RuntimeError(error)


if __name__ == "__main__":
    run()
