"""Deterministic reply templates. Safety-relevant text (previews, refusals, limits, confirmations) never comes
from the LLM."""

from __future__ import annotations

from typing import Any

APPROVAL_PROMPT = "Reply 'yes' to place exactly this order, or tell me what to change."


def preview(p: dict[str, Any]) -> str:
    lines = [f"Here is your order from {p['restaurant']['name']}:"]
    for ln in p["lines"]:
        lines.append(f"• {ln['quantity']} × {ln['name']} @ ₹{ln['unit_price_inr']} = ₹{ln['line_total_inr']}")
    eta = f" · about {p['eta_minutes']} min" if p.get("eta_minutes") else ""
    where = p["delivery"]["address_line"] + (" (approximate city-centre point)" if p["delivery"].get("approximate") else "")
    lines.append(f"Subtotal ₹{p['total_inr']} · fees ₹0 · total payable ₹{p['total_inr']}{eta} · deliver to {where}.")
    for w in p.get("warnings", []):
        lines.append(f"Note: {w}")
    if p.get("requires_reconfirmation"):
        lines.append(f"This is above ₹{p['limits']['high_value_threshold_inr']}, so I will ask you to confirm twice.")
    lines.append(APPROVAL_PROMPT)
    return "\n".join(lines)


def reconfirm(total: int, threshold: int) -> str:
    return (f"This order totals ₹{total}, above ₹{threshold}. Please confirm once more: reply 'yes' to place it, "
            "or 'no' to stop.")


def placed(order: dict[str, Any]) -> str:
    return f"Order placed. Order ID {order['order_id']}. Estimated arrival in about {order['eta_minutes']} minutes."


def not_placed() -> str:
    return "Okay, I won't place the order. Your cart is unchanged; tell me what you'd like to do."


def ambiguous_approval() -> str:
    return "I need a clear answer before ordering. " + APPROVAL_PROMPT


def ask(question: str) -> str:
    return question


def error(code: str, message: str) -> str:
    friendly = {
        "ALLERGEN_UNVERIFIABLE": "I can't check that allergy against the menu data, so I can't order anything safely "
                                 "until it is corrected in your profile settings.",
        "BUDGET_EXCEEDED": "That would go over the budget in your profile. You can change the budget in your profile "
                           "settings, or choose fewer items.",
        "CONFIRMATION_EXPIRED": "That confirmation expired.",
        "CONFIRMATION_STALE": "Something changed since the preview (cart, profile or menu).",
        "CONFIRMATION_INVALID": "That confirmation is no longer valid.",
    }
    return friendly.get(code, message)


def refusal(reason: str, alternative: dict[str, Any] | None) -> str:
    text = reason
    if alternative:
        qty = alternative.get("quantity", 1)
        what = f"{qty} × {alternative['name']}" if qty > 1 else alternative["name"]
        price = f"₹{alternative['price_inr']} each" if qty > 1 else f"₹{alternative['price_inr']}"
        text += (f" I can suggest {what} from {alternative['restaurant_name']} ({price}). "
                 "Would you like that instead?")
    return text


def replace_cart_question(current_restaurant: str, p: dict[str, Any]) -> str:
    qty = p.get("quantity", 1)
    return (f"Your cart has items from {current_restaurant}. A cart holds one restaurant, so ordering "
            f"{qty} × {p['name']} from {p['restaurant_name']} (₹{p['price_inr']} each) would replace it. "
            "Replace your cart? Reply 'yes' or 'no'.")


def loosen_refused() -> str:
    return ("I can't relax allergy or diet rules in chat. If your needs have changed, update them in your profile "
            "settings and I'll use the new rules.")


def cart_summary(cart: dict[str, Any]) -> str:
    if not cart["lines"]:
        return "Your cart is empty."
    parts = [f"{ln['quantity']} × {ln['name']} (₹{ln['line_total_inr']})" for ln in cart["lines"]]
    return f"Your cart: {', '.join(parts)}. Total ₹{cart['total_inr']}."


def item_list(items: list[dict[str, Any]]) -> str:
    return ", ".join(f"{i['quantity']} × {i['name']}" for i in items)


def status_update(status: str) -> str:
    return {
        "ACCEPTED": "The restaurant accepted your order.",
        "PREPARING": "Your food is being prepared.",
        "OUT_FOR_DELIVERY": "Your order is out for delivery.",
        "DELIVERED": "Delivered. Enjoy your meal!",
        "CANCELLED": "Your order was cancelled.",
    }.get(status, f"Order status: {status.replace('_', ' ').lower()}.")


def tracking(t: dict[str, Any]) -> str:
    return f"Order {t['order_id']} is {t['status'].replace('_', ' ').lower()}. Expected by {t['expected_delivery_at']}."
