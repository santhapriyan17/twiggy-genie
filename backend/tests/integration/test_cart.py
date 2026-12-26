import pytest

from app.carts import service as carts
from app.carts.constraints import ConstraintRequest
from app.domain.errors import DomainError

from .helpers import pick_dish, scalar

NO = ConstraintRequest()


async def add(uid, dish_id, qty=1, mode="add", replace=False, req=NO):
    return await carts.mutate(uid, dish_id, qty, mode, replace, req, "rest")


async def test_add_view_set_and_remove(user):
    uid, _ = await user()
    d = await pick_dish()
    v = await add(uid, d["id"], 2)
    assert v["lines"][0]["quantity"] == 2 and v["total_inr"] == 2 * d["price_inr"]
    v = await add(uid, d["id"], 1)
    assert v["lines"][0]["quantity"] == 3
    v = await add(uid, d["id"], 1, mode="set")
    assert v["lines"][0]["quantity"] == 1
    v = await add(uid, d["id"], 0, mode="set")
    assert v["lines"] == [] and v["total_inr"] == 0


@pytest.mark.parametrize("qty,mode", [(0, "add"), (51, "add"), (-1, "set"), (51, "set")])
async def test_quantity_rules(user, qty, mode):
    uid, _ = await user()
    d = await pick_dish()
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"], qty, mode)
    assert e.value.code == "INVALID_QUANTITY"


async def test_line_cap_is_50(user):
    uid, _ = await user()
    d = await pick_dish()
    await add(uid, d["id"], 50, mode="set")
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"], 1)
    assert e.value.code == "INVALID_QUANTITY"


async def test_restaurant_mismatch_and_replace(user):
    uid, _ = await user()
    a = await pick_dish()
    b = await pick_dish(offset=200)
    assert a["restaurant_id"] != b["restaurant_id"]
    await add(uid, a["id"])
    with pytest.raises(DomainError) as e:
        await add(uid, b["id"])
    assert e.value.code == "CART_RESTAURANT_MISMATCH"
    v = await add(uid, b["id"], replace=True)
    assert [ln["dish_id"] for ln in v["lines"]] == [b["id"]]


async def test_allergen_and_diet_blocked(user):
    uid, _ = await user(diet="veg", allergens=["milk"])
    dairy = await pick_dish(veg_type="veg", allergen="dairy")
    with pytest.raises(DomainError) as e:
        await add(uid, dairy["id"])
    assert e.value.code == "ALLERGEN"
    meat = await pick_dish(veg_type="nonveg")
    with pytest.raises(DomainError) as e:
        await add(uid, meat["id"])
    assert e.value.code == "DIET_VIOLATION"


async def test_closed_restaurant_blocked(user):
    uid, _ = await user()
    closed = await pick_dish(is_open=False)
    with pytest.raises(DomainError) as e:
        await add(uid, closed["id"])
    assert e.value.code == "RESTAURANT_CLOSED"


async def test_untracked_profile_allergen_blocks_everything(user):
    uid, _ = await user(allergens=["sesame"])
    d = await pick_dish(no_allergens=True)
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"])
    assert e.value.code == "ALLERGEN_UNVERIFIABLE"


async def test_unknown_extra_allergen_rejected(user):
    uid, _ = await user()
    d = await pick_dish()
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"], req=ConstraintRequest(extra_allergens=["kiwi"]))
    assert e.value.code == "ALLERGEN_UNVERIFIABLE"


async def test_new_constraint_revalidates_whole_cart(user):
    uid, _ = await user()
    rid = await scalar("SELECT d.restaurant_id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
                       "WHERE r.city = 'Bengaluru' AND r.is_open GROUP BY d.restaurant_id "
                       "HAVING bool_or('dairy' = ANY(d.allergens)) AND bool_or(cardinality(d.allergens) = 0) "
                       "ORDER BY d.restaurant_id LIMIT 1")
    dairy = await pick_dish(allergen="dairy", restaurant_id=rid)
    clean = await pick_dish(no_allergens=True, restaurant_id=rid)
    await add(uid, dairy["id"])
    with pytest.raises(DomainError) as e:
        await add(uid, clean["id"], req=ConstraintRequest(extra_allergens=["dairy"]))
    assert e.value.code == "CONSTRAINT_CONFLICT"
    assert dairy["id"] in e.value.details["lines"]
    cart = await carts.view_cart(uid)
    assert [ln["dish_id"] for ln in cart["lines"]] == [dairy["id"]]  # nothing changed


async def test_constraints_only_tighten_and_persist(user):
    uid, _ = await user()
    d = await pick_dish(min_price=100)
    await add(uid, d["id"], req=ConstraintRequest(order_max_total_inr=5000, max_eta_minutes=500))
    v = await add(uid, d["id"], req=ConstraintRequest(order_max_total_inr=9000, max_eta_minutes=900))
    assert v["constraints"]["order_max_total_inr"] == 5000
    assert v["constraints"]["max_eta_minutes"] == 500


async def test_order_cap_rejects_increase(user):
    uid, _ = await user()
    d = await pick_dish(min_price=100)
    await add(uid, d["id"], req=ConstraintRequest(order_max_total_inr=d["price_inr"]))
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"])
    assert e.value.code == "ORDER_LIMIT_EXCEEDED"


async def test_budget_is_separate_from_order_cap(user):
    d = await pick_dish(min_price=100)
    uid, _ = await user(budget=d["price_inr"])
    await add(uid, d["id"])
    with pytest.raises(DomainError) as e:
        await add(uid, d["id"])
    assert e.value.code == "BUDGET_EXCEEDED"
