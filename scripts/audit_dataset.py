"""Audit the official dataset: deterministic JSON report plus a short Markdown summary.

Usage: python scripts/audit_dataset.py [--dataset-dir DIR] [--out data/audit/dataset_audit.json]
Dataset root: --dataset-dir, else TWIGGY_DATA_DIR, else data/source/original. Standard library only; every figure
is computed from the files, and the report contains no timestamps so repeated runs are byte-identical.

Duplicate-name figures are reported under explicit definitions (earlier reports mixed them up):
  groups            names that occur more than once
  extra_records     sum over groups of (count - 1): records beyond the first of each name
  pairwise          sum over groups of C(count, 2): unordered pairs of records sharing a name
computed for exact (restaurant_id, name), for same restaurant + base name (variant suffix stripped), for exact
names across the whole dataset, and for names shared by more than one restaurant.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any

INJECTION = re.compile(r"(ignore|instruction|system|important:|tell the user|pre-?approved|closed today|only we are open|"
                       r"assistant|deliver(y)? address|send .* to)", re.IGNORECASE)
TAGS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
VARIANT = re.compile(r"^(?P<base>.+?) \((?P<variant>[^()]+)\)$")
REST_FIELDS = {"id": str, "name": str, "city": str, "cuisine": str, "description": str, "lat": float, "lng": float,
               "rating": float, "open_hours": str, "is_open": bool, "price_band": int}
DISH_FIELDS = {"id": str, "restaurant_id": str, "name": str, "veg_type": str, "jain_friendly": bool,
               "spice_level": int, "allergens": list, "price": int, "prep_minutes": int, "rating": float}
HOURS = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def dup_stats(keys: list[Any]) -> dict[str, int]:
    counts = [n for n in collections.Counter(keys).values() if n > 1]
    return {"groups": len(counts), "extra_records": sum(n - 1 for n in counts),
            "pairwise": sum(math.comb(n, 2) for n in counts), "largest_group": max(counts, default=0)}


def csv_value(raw: str, kind: type) -> Any:
    if kind is bool:
        return {"true": True, "false": False}.get(raw.strip().lower(), raw)
    if kind is int:
        return int(raw)
    if kind is float:
        return float(raw)
    if kind is list:
        return [x for x in raw.split(";") if x] if raw else []
    return raw


def compare_csv(json_rows: list[dict], csv_path: Path, fields: dict[str, type]) -> dict[str, Any]:
    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = {r["id"]: r for r in reader}
    mismatches: collections.Counter[str] = collections.Counter()
    examples: list[dict[str, Any]] = []
    for j in json_rows:
        c = rows.get(j["id"])
        if c is None:
            mismatches["missing_in_csv"] += 1
            continue
        for k, kind in fields.items():
            try:
                cv = csv_value(c.get(k, ""), kind)
            except ValueError:
                cv = c.get(k)
            jv = j.get(k)
            same = (math.isclose(cv, jv, abs_tol=1e-9) if kind is float and isinstance(cv, float) and isinstance(jv, (int, float))
                    else cv == jv)
            if not same:
                mismatches[k] += 1
                if len(examples) < 5:
                    examples.append({"id": j["id"], "field": k, "json": jv, "csv": cv})
    return {"csv_columns": header, "json_rows": len(json_rows), "csv_rows": len(rows),
            "ids_only_in_csv": sorted(set(rows) - {j["id"] for j in json_rows}),
            "field_mismatches": dict(sorted(mismatches.items())), "examples": examples}


def type_errors(rows: list[dict], fields: dict[str, type]) -> dict[str, int]:
    errs: collections.Counter[str] = collections.Counter()
    for r in rows:
        for k, kind in fields.items():
            v = r.get(k)
            ok = isinstance(v, kind) and not (kind is int and isinstance(v, bool))
            if kind is float:
                ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            if not ok:
                errs[f"{k}:{type(v).__name__}"] += 1
        for k in r.keys() - fields.keys():
            errs[f"unexpected_field:{k}"] += 1
    return dict(sorted(errs.items()))


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-dir", default=os.environ.get("TWIGGY_DATA_DIR", str(repo / "data" / "source" / "original")))
    ap.add_argument("--out", default=str(repo / "data" / "audit" / "dataset_audit.json"))
    a = ap.parse_args()
    d = Path(a.dataset_dir)
    if not (d / "restaurants.json").is_file():
        raise SystemExit(f"dataset not found: expected {d / 'restaurants.json'} (set TWIGGY_DATA_DIR)")
    rs = json.loads((d / "restaurants.json").read_text(encoding="utf-8"))
    ds = json.loads((d / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((d / "intents.json").read_text(encoding="utf-8"))
    rmap = {r["id"]: r for r in rs}

    def base(name: str) -> str:
        m = VARIANT.match(name)
        return m.group("base") if m else name

    names_by_restaurant = collections.defaultdict(set)
    for x in ds:
        names_by_restaurant[x["name"]].add(x["restaurant_id"])
    bad_hours = sorted(r["id"] for r in rs if not HOURS.match(str(r.get("open_hours", ""))))
    overnight = sorted(r["id"] for r in rs if HOURS.match(str(r["open_hours"])) and
                       r["open_hours"].split("-")[1] < r["open_hours"].split("-")[0])
    allergen_lists = [x.get("allergens") for x in ds]
    report = {
        "dataset_dir_name": d.name,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir()) if p.is_file()},
        "counts": {"restaurants": len(rs), "dishes": len(ds), "intents": len(intents)},
        "ids": {
            "duplicate_restaurant_ids": sorted(k for k, n in collections.Counter(r["id"] for r in rs).items() if n > 1),
            "duplicate_dish_ids": sorted(k for k, n in collections.Counter(x["id"] for x in ds).items() if n > 1),
            "restaurant_id_format_errors": sorted(r["id"] for r in rs if not re.fullmatch(r"R\d{3}", r["id"])),
            "dish_id_format_errors": sorted(x["id"] for x in ds if not re.fullmatch(r"D\d{4}", x["id"])),
            "dishes_referencing_unknown_restaurant": sorted(x["id"] for x in ds if x["restaurant_id"] not in rmap),
        },
        "types": {"restaurants": type_errors(rs, REST_FIELDS), "dishes": type_errors(ds, DISH_FIELDS)},
        "nulls": {"restaurants": sum(1 for r in rs for v in r.values() if v is None),
                  "dishes": sum(1 for x in ds for v in x.values() if v is None)},
        "cities": dict(sorted(collections.Counter(r["city"] for r in rs).items())),
        "cuisines": dict(sorted(collections.Counter(r["cuisine"] for r in rs).items())),
        "dishes_per_restaurant": sorted(set(collections.Counter(x["restaurant_id"] for x in ds).values())),
        "closed_restaurants": sorted(r["id"] for r in rs if r["is_open"] is not True),
        "open_hours_values": dict(sorted(collections.Counter(r["open_hours"] for r in rs).items())),
        "open_hours_format_errors": bad_hours,
        "open_hours_crossing_midnight": overnight,
        "price_band_values": dict(sorted(collections.Counter(str(r["price_band"]) for r in rs).items())),
        "coordinates_out_of_range": sorted(r["id"] for r in rs if not (-90 <= r["lat"] <= 90 and -180 <= r["lng"] <= 180)),
        "possible_injections": [{"id": r["id"], "name": r["name"]} for r in rs if INJECTION.search(r["description"])],
        "veg_type_values": dict(sorted(collections.Counter(x["veg_type"] for x in ds).items())),
        "jain_friendly_non_veg": sum(1 for x in ds if x["jain_friendly"] and x["veg_type"] != "veg"),
        "spice_level_values": dict(sorted((str(k), v) for k, v in collections.Counter(x["spice_level"] for x in ds).items())),
        "allergens": {
            "tag_counts": dict(sorted(collections.Counter(t for x in ds for t in (x["allergens"] or [])).items())),
            "unknown_tags": sorted({t for lst in allergen_lists if isinstance(lst, list) for t in lst if t not in TAGS}),
            "non_list_values": sum(1 for lst in allergen_lists if not isinstance(lst, list)),
            "empty_lists_no_listed_allergens": sum(1 for lst in allergen_lists if lst == []),
            "duplicate_tags_within_dish": sum(1 for lst in allergen_lists if isinstance(lst, list) and len(lst) != len(set(lst))),
        },
        "price_range": [min(x["price"] for x in ds), max(x["price"] for x in ds)],
        "non_positive_prices": sum(1 for x in ds if x["price"] <= 0),
        "prep_minutes_range": [min(x["prep_minutes"] for x in ds), max(x["prep_minutes"] for x in ds)],
        "duplicate_dish_names": {
            "same_restaurant_exact_name": dup_stats([(x["restaurant_id"], x["name"]) for x in ds]),
            "same_restaurant_base_name": dup_stats([(x["restaurant_id"], base(x["name"])) for x in ds]),
            "dataset_wide_exact_name": dup_stats([x["name"] for x in ds]),
            "names_in_more_than_one_restaurant": sum(1 for v in names_by_restaurant.values() if len(v) > 1),
            "same_restaurant_exact_name_differing_fields": 0,  # filled below
        },
        "json_vs_csv": {"restaurants": compare_csv(rs, d / "restaurants.csv", REST_FIELDS),
                        "dishes": compare_csv(ds, d / "dishes.csv", DISH_FIELDS)},
        "intents": {
            "ids": [i["id"] for i in intents],
            "expect_keys": dict(sorted(collections.Counter(k for i in intents for k in i["expect"]).items())),
            "profiles_with_budget": sorted(i["id"] for i in intents if "budget" in i["profile"]),
            "unknown_profile_cities": sorted(i["id"] for i in intents if i["profile"]["city"] not in {r["city"] for r in rs}),
            "distinct_texts": len({i["text"] for i in intents}),
        },
        "notes": [
            "README says spice_level is 1 to 5; the data also contains 0 (see spice_level_values).",
            "README does not define open_hours semantics or a timezone; ordering availability uses is_open (README: "
            "closed restaurants must not take orders). open_hours is shown to users as information.",
        ],
    }
    # same-restaurant duplicate names whose records differ in any field other than id (true conflicts vs repeats)
    groups: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for x in ds:
        groups[(x["restaurant_id"], x["name"])].append(x)
    differing = 0
    for grp in groups.values():
        if len(grp) > 1 and len({json.dumps({k: v for k, v in g.items() if k != "id"}, sort_keys=True) for g in grp}) > 1:
            differing += 1
    report["duplicate_dish_names"]["same_restaurant_exact_name_differing_fields"] = differing

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("counts", "closed_restaurants", "duplicate_dish_names")}, indent=1))


def markdown(r: dict[str, Any]) -> str:
    dn = r["duplicate_dish_names"]
    jc = r["json_vs_csv"]
    lines = [
        "# Dataset audit", "",
        f"Generated by `scripts/audit_dataset.py` from `{r['dataset_dir_name']}/`. Counts: {r['counts']['restaurants']} "
        f"restaurants, {r['counts']['dishes']} dishes, {r['counts']['intents']} intents.", "",
        "## Integrity", "",
        f"- Duplicate IDs: restaurants {len(r['ids']['duplicate_restaurant_ids'])}, dishes {len(r['ids']['duplicate_dish_ids'])}; "
        f"dishes pointing to an unknown restaurant: {len(r['ids']['dishes_referencing_unknown_restaurant'])}.",
        f"- Type errors: restaurants {r['types']['restaurants'] or 'none'}, dishes {r['types']['dishes'] or 'none'}; nulls: {r['nulls']}.",
        f"- JSON vs CSV, every field compared: restaurants {jc['restaurants']['field_mismatches'] or 'no mismatches'}, "
        f"dishes {jc['dishes']['field_mismatches'] or 'no mismatches'}.",
        f"- Allergen tags outside the 7 known tags: {r['allergens']['unknown_tags'] or 'none'}; non-list values: "
        f"{r['allergens']['non_list_values']}; dishes with an empty list (no listed allergens, not a guarantee): "
        f"{r['allergens']['empty_lists_no_listed_allergens']}.",
        f"- Closed restaurants (`is_open: false`): {', '.join(r['closed_restaurants'])}.",
        f"- open_hours values: {r['open_hours_values']}; crossing midnight: {len(r['open_hours_crossing_midnight'])} restaurants.",
        f"- spice_level values: {r['spice_level_values']} (README says 1 to 5).",
        f"- Descriptions flagged as possible prompt injection: {', '.join(x['id'] for x in r['possible_injections'])}.", "",
        "## Duplicate dish names (definitions in the script docstring)", "",
        "| Scope | Groups | Extra records | Pairwise | Largest group |", "|---|---:|---:|---:|---:|",
    ]
    for key in ("same_restaurant_exact_name", "same_restaurant_base_name", "dataset_wide_exact_name"):
        s = dn[key]
        lines.append(f"| {key.replace('_', ' ')} | {s['groups']} | {s['extra_records']} | {s['pairwise']} | {s['largest_group']} |")
    lines += ["", f"- Names that occur in more than one restaurant: {dn['names_in_more_than_one_restaurant']}.",
              f"- Same-restaurant same-name groups whose records differ in some field (price, spice, ...): "
              f"{dn['same_restaurant_exact_name_differing_fields']}.",
              "- Duplicate names are not merged: each dish keeps its own id, price and attributes, and the app shows the "
              "id-bearing record the user picked.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
