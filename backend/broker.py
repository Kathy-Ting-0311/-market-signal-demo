import math
from datetime import datetime

import httpx

from .assets import alpaca_symbol, canonical
from .market import CALENDAR, ET, is_open, iso, now, session
from .store import unpack

ACTIVE = {"pending_submission", "pending_reconciliation", "open", "partially_filled"}
FINAL = {"filled", "canceled", "rejected"}
BANK = 50_000
STARTING = {"SPY": 8, "BND": 60}
MODES = {"local": "Local simulation · Paper", "paper": "Alpaca Paper", "live": "Alpaca Live"}


class BrokerError(Exception):
    pass


class Rejected(BrokerError):
    pass


def position(symbol, quantity, price, previous, cost):
    return {"symbol": symbol, "quantity": quantity, "price": price, "value": quantity * price,
            "daily_pnl": quantity * (price - previous), "unrealized_pnl": quantity * price - cost}


class Simulation:
    mode = "local"
    account = "Local paper account"

    def __init__(self, store, market):
        self.store = store
        self.market = market

    def quote(self, symbol, side):
        return self.market.reference(symbol)

    def snapshot(self, scope):
        with self.store.connection() as db:
            rows = db.execute("SELECT status, broker_record FROM orders WHERE scope=?", (scope,)).fetchall()
        cash = BANK
        quantities = {**STARTING} if self.market.replay else {}
        costs = {}
        marks = {}
        intraday = {}
        reporting_session = session(self.market.clock().astimezone(ET).date())
        opening = CALENDAR.session_open(reporting_session)
        for symbol, quantity in quantities.items():
            frame = self.market.read(symbol, "1d")[0]
            charges = round(float(frame.Close.iloc[-2]) * quantity, 2)
            cash -= charges
            costs[symbol] = charges
        active = []
        for row in sorted(rows, key=lambda row: unpack(row["broker_record"]).get("filled_at") or ""):
            order = unpack(row["broker_record"])
            if row["status"] in ACTIVE:
                active.append(order)
            if not order.get("filled_qty"):
                continue
            symbol = order["symbol"]
            qty = order["filled_qty"]
            amount = round(qty * order["filled_avg_price"], 2)
            held = quantities.get(symbol, 0)
            if order["side"] == "buy":
                quantities[symbol] = held + qty
                cash -= amount
                costs[symbol] = costs.get(symbol, 0) + amount
            else:
                quantities[symbol] = held - qty
                cash += amount
                costs[symbol] *= (held - qty) / held
            marks[symbol] = order["filled_avg_price"]
            if order.get("market_fill_at", "") >= iso(opening):
                flow = intraday.setdefault(symbol, {"shares": 0, "cash": 0.})
                flow["shares"] += qty if order["side"] == "buy" else -qty
                flow["cash"] += -amount if order["side"] == "buy" else amount
        positions = []
        total_daily_pnl = 0.
        for symbol, quantity in quantities.items():
            if not quantity and symbol not in intraday:
                continue
            snapshot = self.market.bars(symbol, "1d", "1m")
            bars = snapshot["bars"]
            daily = self.market.read(symbol, "1d")[0]
            # Daily adjusted marks are comparable to raw prices only up to the
            # last completed anchor. Use raw intraday for current valuation.
            previous_rows = daily if not bars else daily[daily.index.date < datetime.fromtimestamp(bars[-1]["time"], ET).date()]
            price = bars[-1]["close"] if bars else marks.get(symbol, costs[symbol] / max(1, quantity))
            previous = float(previous_rows.Close.iloc[-1]) if not previous_rows.empty else price
            flow = intraday.get(symbol, {"shares": 0, "cash": 0.})
            pnl = quantity * price - round((quantity - flow["shares"]) * previous, 2) + flow["cash"]
            total_daily_pnl += pnl
            if quantity:
                positions.append({**position(symbol, quantity, price, previous, costs[symbol]), "daily_pnl": pnl,
                                  "price_at": snapshot["market_at"], "price_time_kind": "market",
                                  "sellable_quantity": max(0., quantity - sum(
                                      o["quantity"] - (o.get("filled_qty") or 0) for o in active
                                      if o["symbol"] == symbol and o["side"] == "sell"))})
        reserved = sum((o["quantity"] - (o.get("filled_qty") or 0)) * o["limit_price"] for o in active if o["side"] == "buy")
        return {"account": self.account, "cash": round(cash, 2), "buying_power": max(0., cash - reserved),
                "value": cash + sum(p["value"] for p in positions),
                "daily_pnl": total_daily_pnl,
                "positions": positions, "active": active, "observed_at": iso(now()),
                "prior_value": cash + sum(p["value"] for p in positions) - total_daily_pnl, "flows": []}

    def submit(self, draft, client_id):
        return {"brokerage_id": client_id, "status": "open"}

    def lookup(self, details, record):
        if record["status"] == "pending_submission":
            return {"brokerage_id": record["client_order_id"], "status": "open"}
        if record["status"] != "open":
            return None
        approved = datetime.fromisoformat(record["approved_at"].replace("Z", "+00:00"))
        if (now() - approved).total_seconds() < 2:
            return None
        if not self.market.replay:
            order_session = session(approved.astimezone(ET).date(), direction="next")
            if approved >= CALENDAR.session_close(order_session):
                order_session = CALENDAR.next_session(order_session)
            if self.market.clock() >= CALENDAR.session_close(order_session):
                return {"brokerage_id": record["client_order_id"], "status": "canceled"}
            if not is_open(self.market.clock()):
                return None
        quote = self.quote(details["symbol"], details["side"])
        price = round(quote["price"], 2) if quote else None
        limit = details["limit_price"]
        if price is None or (price > limit if details["side"] == "buy" else price < limit):
            return None
        return {"brokerage_id": record["client_order_id"], "status": "filled", "filled_qty": details["quantity"],
                "filled_avg_price": price, "filled_at": iso(now()), "market_fill_at": iso(self.market.clock())}


class Alpaca:
    def __init__(self, mode, account_id, key, secret, feed):
        self.mode = mode
        self.account_id = account_id
        self.account = f"Alpaca account …{account_id[-6:]}"
        self.feed = feed
        self.base = "https://paper-api.alpaca.markets" if mode == "paper" else "https://api.alpaca.markets"
        self.client = httpx.Client(timeout=6, headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def request(self, method, url, *, allow_missing=False, **kwargs):
        try:
            response = self.client.request(method, url, **kwargs)
            if response.status_code == 404 and allow_missing:
                return None
            if response.status_code >= 400:
                if method == "POST" and response.status_code in {400, 403, 422}:
                    message = response.json().get("message", "")
                    if "client_order_id" not in message.lower() and "duplicate" not in message.lower():
                        raise Rejected("Alpaca rejected the order. Review account buying power, permissions and order rules.")
                raise BrokerError(f"Alpaca returned HTTP {response.status_code}.")
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BrokerError("Alpaca request could not be confirmed.") from exc

    def owned_account(self):
        result = self.request("GET", self.base + "/v2/account")
        if result.get("id") != self.account_id:
            raise BrokerError("Configured credentials do not own the configured Alpaca account.")
        return result

    def quote(self, symbol, side):
        result = self.request("GET", f"https://data.alpaca.markets/v2/stocks/{alpaca_symbol(symbol)}/quotes/latest",
                              params={"feed": self.feed})
        quote = result.get("quote") or {}
        price = quote.get("ap" if side == "buy" else "bp")
        timestamp = quote.get("t")
        if not price or not timestamp or not math.isfinite(price) or price < .01:
            return None
        age = (now() - datetime.fromisoformat(timestamp.replace("Z", "+00:00"))).total_seconds()
        if not -5 <= age <= 90:
            return None
        return {"price": price, "timestamp": iso(datetime.fromisoformat(timestamp.replace("Z", "+00:00"))),
                "source": f"Alpaca {self.feed.upper()}"}

    def open_orders(self):
        orders = []
        until = None
        while True:
            params = {"status": "open", "limit": 500, "direction": "desc"}
            if until:
                params["until"] = until
            page = self.request("GET", self.base + "/v2/orders", params=params)
            orders.extend(page)
            if len(page) < 500:
                break
            next_until = page[-1].get("submitted_at")
            if not next_until or next_until == until:
                raise BrokerError("Alpaca open orders could not be paginated safely.")
            until = next_until
        return orders

    def snapshot(self, _scope):
        initial = self.owned_account()
        before = self.open_orders()
        positions = self.request("GET", self.base + "/v2/positions")
        orders = self.open_orders()
        account = self.owned_account()

        def signature(rows):
            return sorted((row["id"], row.get("filled_qty"), row["status"]) for row in rows)

        if signature(before) != signature(orders) or any(
                initial[field] != account[field] for field in ("cash", "buying_power")):
            raise BrokerError("Brokerage orders or funds changed during the snapshot. Refresh after the fill.")
        observed = iso(now())
        blocked = (account.get("status") != "ACTIVE" or account.get("trading_blocked")
                   or account.get("trade_suspended_by_user") or account.get("account_blocked"))
        return {"account": self.account, "cash": float(account["cash"]),
                "buying_power": max(0., min(float(account["cash"]), float(account["buying_power"]))),
                "value": float(account["equity"]), "daily_pnl": float(account["equity"]) - float(account["last_equity"]),
                "blocked": bool(blocked), "observed_at": observed, "prior_value": float(account["last_equity"]),
                "positions": [{**position(canonical(p["symbol"]) or p["symbol"], float(p["qty"]), float(p["current_price"]),
                                          float(p["lastday_price"]), float(p["cost_basis"])),
                               "daily_pnl": float(p["unrealized_intraday_pl"]),
                               "sellable_quantity": float(p.get("qty_available") if p.get("qty_available") is not None else p["qty"]),
                               "price_at": observed, "price_time_kind": "observed"} for p in positions],
                "active": [{"symbol": canonical(o["symbol"]) or o["symbol"], "side": o["side"], "client_order_id": o["client_order_id"],
                            "quantity": float(o.get("qty") or 0), "filled_qty": float(o.get("filled_qty") or 0),
                            "limit_price": float(o.get("limit_price") or 0), "status": self.normalize(o)["status"],
                            "brokerage_id": o["id"], "submitted_at": o.get("submitted_at")} for o in orders]}

    @staticmethod
    def normalize(order):
        status = order["status"]
        mapped = {"filled": "filled", "partially_filled": "partially_filled", "canceled": "canceled",
                  "expired": "canceled", "replaced": "canceled", "done_for_day": "canceled", "rejected": "rejected"}
        reason = order.get("reject_reason") or order.get("rejected_reason")
        return {**({"message": reason} if status == "rejected" and isinstance(reason, str) else {}),
                "brokerage_id": order["id"], "status": mapped.get(status, "open"),
                "filled_qty": float(order.get("filled_qty") or 0),
                "filled_avg_price": float(order["filled_avg_price"]) if order.get("filled_avg_price") else None,
                "filled_at": order.get("filled_at"), "fees": (
                    float(order["fees"]) if order.get("fees") not in (None, "") else
                    float(order["commission"]) if order.get("commission") not in (None, "") else None)}

    def lookup(self, _details, record):
        self.owned_account()
        result = self.request("GET", self.base + "/v2/orders:by_client_order_id", allow_missing=True,
                              params={"client_order_id": record["client_order_id"]})
        return self.normalize(result) if result else None

    def equity_history(self, start, end):
        self.owned_account()
        result = self.request("GET", self.base + "/v2/account/portfolio/history", params={
            "start": iso(start), "end": iso(end), "timeframe": "1D", "cashflow_types": "NONE",
        })
        # Equity is the broker balance. The endpoint's P&L and cashflow fields
        # are intentionally unused; account activities supply the flows once.
        stamps, equity = result.get("timestamp", []), result.get("equity", [])
        if len(stamps) != len(equity):
            raise BrokerError("Alpaca daily equity history is incomplete.")
        return {datetime.fromtimestamp(stamp, ET).date(): float(value) for stamp, value in zip(stamps, equity)
                if value is not None and math.isfinite(float(value))}

    def cash_flows(self, start, end):
        params = {"activity_types": "CSD,CSW", "after": start, "until": end, "page_size": 100, "direction": "asc"}
        flows = []
        seen = set()
        while True:
            page = self.request("GET", self.base + "/v2/account/activities", params=params)
            for activity in page:
                identifier = activity.get("id")
                if identifier and identifier in seen:
                    continue
                if identifier:
                    seen.add(identifier)
                stamp = activity.get("transaction_time") or activity.get("date")
                if not stamp or activity.get("net_amount") is None:
                    raise BrokerError("External cash activity is missing its date or amount.")
                timed = "T" in stamp
                if not timed:
                    stamp += "T23:59:59Z"
                amount = abs(float(activity["net_amount"]))
                if activity["activity_type"] == "CSW":
                    amount = -amount
                flows.append({"timestamp": stamp, "amount": amount, "date_only": not timed})
            if len(page) < 100:
                return flows
            token = page[-1]["id"]
            if params.get("page_token") == token:
                raise BrokerError("Cash activity could not be paginated safely.")
            params["page_token"] = token

    def submit(self, draft, client_id):
        self.owned_account()
        if not is_open(now()):
            raise Rejected("The regular U.S. session closed before submission.")
        result = self.request("POST", self.base + "/v2/orders", json={
            "symbol": alpaca_symbol(draft["symbol"]), "side": draft["side"], "qty": str(draft["quantity"]),
            "type": "limit", "time_in_force": draft["time_in_force"], "limit_price": f'{draft["limit_price"]:.2f}',
            "client_order_id": client_id, "extended_hours": False,
        })
        return self.normalize(result)
