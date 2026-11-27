
# Option order carries no scoring meaning. Rules below are the policy source.
QUESTIONS = [
    ("goal", "What is your main investment goal?", {"preserve": "Preserve capital", "income": "Generate income", "growth": "Grow capital"}),
    ("horizon", "When will you need most of this money?", {"short": "Within 2 years", "medium": "2–5 years", "long": "More than 5 years"}),
    ("withdrawal", "How much will you withdraw in the next 12 months?", None),
    ("funds", "How much is available to invest (USD)?", None),
    ("emergency", "How many months of essential expenses are in emergency savings?", {"low": "Under 3 months", "mid": "3–6 months", "high": "Over 6 months"}),
    ("essentials", "Could an investment loss affect essential expenses?", {"yes": "Yes", "no": "No"}),
    ("drawdown", "What temporary decline could you tolerate?", {"low": "Up to 5%", "mid": "Up to 15%", "high": "Up to 30%"}),
    ("scenario", "If USD 10,000 fell to USD 8,500, what would you do?", {"sell": "Sell most of it", "hold": "Hold", "buy": "Consider buying more"}),
    ("history", "How long have you managed investments?", {"none": "Never", "some": "Under 3 years", "many": "3 years or more"}),
    ("frequency", "How often did you trade in the last 12 months?", {"none": "Never", "few": "1–5 times", "often": "6 or more times"}),
    ("products", "What is the most advanced product you have traded?", {"none": "None", "funds": "ETFs or mutual funds", "stock": "Individual stocks", "derivatives": "Options or other derivatives"}),
    ("limit", "Which statement describes your experience with limit orders?", {
        "new": "I have never used one. It may go unfilled if the limit cannot be met.",
        "used": "I have placed one. It may go unfilled if the limit cannot be met.",
        "incorrect": "It always executes at the specified price, even if the market never reaches it.",
    }),
]
ASSETS = ("SPY", "VXUS", "BND", "USD")
STOCK_CAP = .05
STOCKS = ("AAPL", "MSFT", "NVDA")
SYMBOLS = ASSETS[:-1] + STOCKS
LEVELS = ("Conservative", "Balanced", "Growth")
POLICY = (
    {"equity_cap": .35, "cash_floor": .20, "vol_budget": .08, "caps": [.30, .20, .65, 1]},
    {"equity_cap": .65, "cash_floor": .10, "vol_budget": .13, "caps": [.50, .35, .65, 1]},
    {"equity_cap": .85, "cash_floor": .05, "vol_budget": .19, "caps": [.60, .45, .65, 1]},
)


def assess(answers):
    errors = {}
    for key, _, options in QUESTIONS:
        value = answers.get(key)
        if options is not None:
            if not isinstance(value, str) or value not in options:
                errors[key] = "Choose an answer."
        elif type(value) not in (int, float) or not 0 <= value <= 1e9 or (key == "funds" and value == 0):
            errors[key] = "Enter a valid USD amount (investable funds must be positive)."
    if errors:
        return {"errors": errors}
    withdrawal_ratio = answers["withdrawal"] / answers["funds"]
    if withdrawal_ratio > 1:
        errors["withdrawal"] = "Planned withdrawals exceed investable funds. Check both amounts."
    if answers["history"] == "none" and (answers["frequency"] != "none" or answers["products"] != "none"):
        errors["history"] = "Your trading answers show prior experience. Review your investing history and products."
    if answers["products"] == "none" and answers["frequency"] != "none":
        errors["products"] = "You reported trades in the past year. Select a product you traded."
    if errors:
        return {"errors": errors}

    capacity = 2
    capacity_notes = []
    for condition, ceiling, note in (
        (answers["horizon"] == "short", 0, "A horizon under two years limits financial capacity to Conservative."),
        (answers["horizon"] == "medium", 1, "A two- to five-year horizon limits financial capacity to Balanced."),
        (answers["emergency"] == "low", 0, "Emergency savings below three months limit financial capacity to Conservative."),
        (answers["emergency"] == "mid", 1, "Three to six months of emergency savings limits financial capacity to Balanced."),
        (answers["essentials"] == "yes", 0, "Losses could affect essential expenses."),
        (withdrawal_ratio >= .35, 0, "Withdrawals of at least 35% limit financial capacity to Conservative."),
        (withdrawal_ratio > 0, 1, f"Planned withdrawals reserve at least {withdrawal_ratio:.1%} in cash."),
    ):
        if condition:
            capacity = min(capacity, ceiling)
            capacity_notes.append(note)

    factors = {
        "Capital preservation / income / growth goal": {"preserve": 0, "income": 1, "growth": 2}[answers["goal"]],
        "Acceptable temporary drawdown": {"low": 0, "mid": 1, "high": 2}[answers["drawdown"]],
        "Response to a 15% decline": {"sell": 0, "hold": 1, "buy": 2}[answers["scenario"]],
    }
    tolerance = min(factors.values())
    level = min(capacity, tolerance)
    experienced = (answers["limit"] == "used" and answers["history"] == "many"
                   and answers["frequency"] == "often" and answers["products"] in {"stock", "derivatives"})
    intermediate = answers["history"] != "none" and answers["products"] != "none" and answers["limit"] != "incorrect"
    experience = "Experienced" if experienced else "Intermediate" if intermediate else "Foundational"
    explanation = {
        "Foundational": "ETFs and USD are eligible. A limit buy can execute only at or below its limit, and a limit sell only at or above it. Either can remain unfilled.",
        "Intermediate": "ETFs and USD are eligible. Review the target gap, available cash or shares, and the limit price before approving.",
        "Experienced": "Individual U.S. stocks are eligible for custom allocation analysis under a 5% per-stock ceiling.",
    }[experience]
    policy = POLICY[level]
    return {
        "capacity": LEVELS[capacity], "tolerance": LEVELS[tolerance], "category": LEVELS[level],
        "experience": experience, "eligible": list(ASSETS) + (list(STOCKS) if experienced else []),
        "stock_cap": STOCK_CAP if experienced else 0,
        "capacity_notes": capacity_notes or ["Your horizon, savings and essential-expense answers support Growth capacity."],
        "tolerance_notes": [{"answer": name, "category": LEVELS[score]} for name, score in factors.items()],
        "explanation": explanation,
        "base_cash_floor": policy["cash_floor"],
        "constraints": {**policy, "cash_floor": max(policy["cash_floor"], withdrawal_ratio)},
    }
