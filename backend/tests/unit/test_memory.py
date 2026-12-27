import pytest

from app.genie.memory import asks_for_usual, public


@pytest.mark.parametrize("text", ["my usual", "Order the usual please", "same as last time", "repeat my last order",
                                  "reorder", "order that again", "wahi wala bhejo", "phir se wahi"])
def test_usual_phrases(text: str) -> None:
    assert asks_for_usual(text)


@pytest.mark.parametrize("text", ["usually I like spicy food", "something unusual", "biryani", "track my order",
                                  "cancel my order", "the same restaurant but less spicy"])
def test_not_usual(text: str) -> None:
    assert not asks_for_usual(text)


def test_public_view_hides_ids() -> None:
    u = {"restaurant_id": "R001", "restaurant_name": "Chaat Hub 1", "times_ordered": 3, "last_total_inr": 400,
         "items": [{"dish_id": "D0001", "name": "Masala Dosa", "quantity": 2}]}
    assert public(u) == {"restaurant_name": "Chaat Hub 1", "times_ordered": 3, "last_total_inr": 400,
                         "items": [{"name": "Masala Dosa", "quantity": 2}]}
    assert public(None) is None
