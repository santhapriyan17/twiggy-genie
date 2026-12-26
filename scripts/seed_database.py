"""Seed restaurants and dishes from the dataset in one transaction.

Usage:
  python scripts/seed_database.py            # fails if the catalogue is already seeded
  python scripts/seed_database.py --if-empty # no-op when already seeded (used at container start)
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import create_engine, text

from app.catalogue.loader import load_dataset
from app.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--if-empty", action="store_true")
    args = parser.parse_args()
    s = get_settings()
    missing = [n for n in ("restaurants.json", "dishes.json") if not (s.dataset_dir / n).is_file()]
    if missing:
        print(f"dataset not found: {missing} missing in {s.dataset_dir}. Put the official files there "
              "(see data/source/README.md) or set TWIGGY_DATA_DIR. Nothing was seeded.", file=sys.stderr)
        return 2
    catalogue = load_dataset(s.dataset_dir)
    engine = create_engine(s.database_url)
    with engine.begin() as conn:
        existing = conn.execute(text("SELECT count(*) FROM restaurants")).scalar_one()
        if existing:
            if args.if_empty:
                print(f"catalogue already seeded ({existing} restaurants); nothing to do")
                return 0
            print("catalogue already seeded; refusing to seed twice", file=sys.stderr)
            return 1
        conn.execute(text(
            "INSERT INTO restaurants (id, name, city, cuisine, raw_description, safe_description, injection_flag, lat, lng, "
            "rating, open_hours, is_open, price_band) VALUES (:id, :name, :city, :cuisine, :raw_description, "
            ":safe_description, :injection_flag, :lat, :lng, :rating, :open_hours, :is_open, :price_band)"),
            catalogue.restaurants)
        conn.execute(text(
            "INSERT INTO dishes (id, restaurant_id, name, base_name, variant, veg_type, jain_friendly, spice_level, allergens, "
            "allergen_status, price_inr, prep_minutes, rating) VALUES (:id, :restaurant_id, :name, :base_name, :variant, "
            ":veg_type, :jain_friendly, :spice_level, :allergens, :allergen_status, :price_inr, :prep_minutes, :rating)"),
            catalogue.dishes)
        conn.execute(text("UPDATE catalogue_state SET version = 1 WHERE id = 1"))
    print(f"seeded {len(catalogue.restaurants)} restaurants and {len(catalogue.dishes)} dishes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
