"""Fixed vocabularies taken from the dataset (verified by scripts/audit_dataset.py)."""

CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
CUISINES = ("South Indian", "Chinese", "Street Food", "Healthy", "North Indian", "Seafood", "Biryani", "Desserts")
VARIANTS = ("Regular", "Large", "Combo", "Special")

# Words in a user query that name a cuisine rather than a dish.
CUISINE_SYNONYMS: dict[str, str] = {
    "south indian": "South Indian",
    "chinese": "Chinese",
    "indo chinese": "Chinese",
    "street food": "Street Food",
    "chaat": "Street Food",
    "healthy": "Healthy",
    "north indian": "North Indian",
    "punjabi": "North Indian",
    "seafood": "Seafood",
    "sea food": "Seafood",
    "biryani": "Biryani",
    "dessert": "Desserts",
    "desserts": "Desserts",
    "sweet": "Desserts",
    "sweets": "Desserts",
}

SPICE_LEVELS = {  # spice words -> (min_level, max_level); scale is 0-5 in the dataset
    "mild": (0, 1),
    "medium": (2, 3),
    "spicy": (3, 5),
    "very_spicy": (4, 5),
}
