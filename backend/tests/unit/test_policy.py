from app.domain.models import CartConstraints, CartLine, Dish, Profile, Restaurant
from app.policy import engine as p

R = Restaurant("R1", "Test", "Bengaluru", "North Indian", "x", 12.97, 77.59, 4.5, "10:00-23:00", True, 2)
CLOSED = Restaurant("R2", "Shut", "Bengaluru", "North Indian", "x", 12.97, 77.59, 4.5, "10:00-23:00", False, 2)


def dish(**kw) -> Dish:
    base = dict(id="D1", restaurant=R, name="Paneer Tikka", base_name="Paneer Tikka", variant=None, veg_type="veg",
                jain_friendly=False, spice_level=3, allergens=("dairy",), allergen_status="LISTED_ALLERGENS",
                price_inr=250, prep_minutes=20, rating=4.4)
    base.update(kw)
    return Dish(**base)


def profile(**kw) -> Profile:
    base = dict(user_id="u", version=1, city="Bengaluru", diet="veg", allergens=frozenset(), untracked_allergens=(),
                alias_version="v1", budget_inr=None, address_line="x", delivery_lat=12.97, delivery_lng=77.59,
                delivery_point_source="city_centroid")
    base.update(kw)
    return Profile(**base)


def codes(vs):
    return {v.code for v in vs}


def test_clean_dish_passes():
    assert p.evaluate_dish(profile(), CartConstraints(), dish()) == []


def test_each_hard_rule():
    assert "ALLERGEN" in codes(p.evaluate_dish(profile(allergens=frozenset({"dairy"})), CartConstraints(), dish()))
    assert "ALLERGEN" in codes(p.evaluate_dish(profile(), CartConstraints(extra_allergens=frozenset({"dairy"})), dish()))
    assert "DIET_VIOLATION" in codes(p.evaluate_dish(profile(diet="jain"), CartConstraints(), dish()))
    assert "DIET_VIOLATION" in codes(p.evaluate_dish(profile(), CartConstraints(), dish(veg_type="nonveg")))
    assert "RESTAURANT_CLOSED" in codes(p.evaluate_dish(profile(), CartConstraints(), dish(restaurant=CLOSED)))
    assert "OUT_OF_CITY" in codes(p.evaluate_dish(profile(city="Mumbai"), CartConstraints(), dish()))
    assert "ALLERGEN_DATA_UNVERIFIED" in codes(p.evaluate_dish(profile(), CartConstraints(), dish(allergen_status="UNVERIFIED")))
    assert "ALLERGEN_UNVERIFIABLE" in codes(p.evaluate_dish(profile(untracked_allergens=("sesame",)), CartConstraints(), dish()))
    assert "ITEM_PRICE_LIMIT" in codes(p.evaluate_dish(profile(), CartConstraints(max_item_price_inr=200), dish()))
    assert "ETA_LIMIT_EXCEEDED" in codes(p.evaluate_dish(profile(), CartConstraints(max_eta_minutes=10), dish()))
    far = profile(delivery_lat=13.5, delivery_lng=77.59)
    assert "DELIVERY_OUT_OF_RANGE" in codes(p.evaluate_dish(far, CartConstraints(), dish()))


def test_cart_limits_are_separate():
    lines = [CartLine(dish(), 4)]  # 1000
    ev = p.evaluate_cart(profile(budget_inr=900), CartConstraints(order_max_total_inr=800), lines)
    assert {"ORDER_LIMIT_EXCEEDED", "BUDGET_EXCEEDED"} <= codes(ev.cart_violations)
    assert ev.limits.effective_order_cap_inr == 800
    assert not ev.allowed


def test_threshold_applies_to_subtotal():
    ev = p.evaluate_cart(profile(), CartConstraints(), [CartLine(dish(), 8)])  # 2000: not above threshold
    assert ev.allowed and not ev.requires_reconfirmation
    ev = p.evaluate_cart(profile(), CartConstraints(), [CartLine(dish(), 9)])  # 2250
    assert ev.allowed and ev.requires_reconfirmation


def test_mixed_restaurants_rejected():
    other = dish(id="D2", restaurant=Restaurant("R3", "O", "Bengaluru", "x", "x", 12.97, 77.59, 4, "x", True, 1))
    ev = p.evaluate_cart(profile(), CartConstraints(), [CartLine(dish(), 1), CartLine(other, 1)])
    assert "CART_RESTAURANT_MISMATCH" in codes(ev.cart_violations)
