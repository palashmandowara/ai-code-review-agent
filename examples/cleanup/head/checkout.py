def checkout(price):
    def _legacy_fee(amount):
        return amount + 1

    def _apply_discount(amount):
        return amount - 2

    handlers = {"discount": _apply_discount}
    estimate = price + 1
    return handlers["discount"](estimate)
