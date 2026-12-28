"""Turns transactions into holdings, closed trades and performance, in US dollars.

Every amount is converted at the exchange rate of the day it happened: purchases at
the purchase day's rate, sales at the sale day's, and each day's portfolio value at
that day's rate. Nothing is converted at today's rate except today's value.
"""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from math import sqrt
from statistics import mean, stdev

from importers import BALANZ, BOND, CEDEAR, FUND, IEB, MONTHLY_FEE, STOCK
from market import split_day

ALL = "all"
EQUITY = {CEDEAR, STOCK}
RISK_FREE = 0.04  # yearly, US Treasury bills
YEAR = 252  # trading days
DUST = 1e-6


class Portfolio:
    """One view of the ledger. broker: 'all', 'Balanz' or 'IEB'; scope: 'all' or 'equity'.

    Moving a holding from Balanz to IEB is not a sale: the lot keeps its purchase date
    and cost. Its whole history, from the purchase at Balanz, belongs to the IEB view.
    The Balanz view has only what was bought and sold there, so the two add up to 'all'."""

    def __init__(self, ledger, market, broker=ALL, scope=ALL):
        self.ledger, self.market, self.broker, self.scope = ledger, market, broker, scope
        self.lots = []    # open: {asset, broker, qty, day, cost, ...}
        self.closed = []  # one entry per lot sold
        self.income, self.charges, self.deposits = [], [], []
        self.flows = []   # (day, asset, broker, money in, money out, trade fee)
        self.steps = defaultdict(list)  # (asset, broker) -> [(day, change in units, factor)]
        self.carried = []  # lots that came from Balanz, as they were on arrival
        self.trades = []  # buys and sells for the activity list
        self.moves = []   # (day, asset, units, value) that came from elsewhere, or left, without being bought or sold
        self.warnings = []
        self._build()
        self._value()

    # ── Lots ────────────────────────────────────────────────────────────────

    def _share(self, txn):
        """How much of a transaction belongs to this view, from 0 to 1."""
        if self.broker == ALL:
            return 1.0
        moved = 0.0
        if txn.broker == IEB:
            moved = 1.0
        elif txn.lot is not None and txn.lot in self._moved_lots:
            moved = 1.0
        elif txn.kind in ("income", "charge") and txn.asset:
            # A Balanz dividend, and its cost, is split by the units that later moved and those sold there
            held = moving = 0.0
            for lot, (asset, qty, bought, left) in self._balanz_lots.items():
                if asset == txn.asset and bought <= txn.day <= left:
                    held += qty
                    moving += qty if lot in self._moved_lots else 0.0
            moved = moving / held if held else 0.0
        return moved if self.broker == IEB else 1.0 - moved

    def _included(self, txn):
        if self.scope == "equity":
            return bool(txn.asset) and self.ledger.assets[txn.asset]["type"] in EQUITY
        return True

    def _build(self):
        usd = self.market.usd
        transfers = self._transfers = self._match_transfers()
        self._moved_lots = {t.lot for t in self.ledger.txns if id(t) in transfers}
        sold = {t.lot: t.day for t in self.ledger.txns if t.broker == BALANZ and t.kind in ("sell", "transfer_out")}
        self._balanz_lots = {t.lot: (t.asset, t.qty, t.day, sold.get(t.lot, date.max))
                             for t in self.ledger.txns if t.broker == BALANZ and t.kind == "buy"}
        books = defaultdict(list)  # (asset, broker) -> open lots, oldest first
        by_lot = {}
        order = {"buy": 0, "split": 1, "transfer_out": 2, "transfer_in": 3, "sell": 4}
        txns = sorted(self.ledger.txns, key=lambda t: (self._effective(t), order.get(t.kind, 5)))

        for t in txns:
            share = self._share(t)
            if not share or not self._included(t):
                continue
            day, key = self._effective(t), (t.asset, t.broker)
            value = usd(t.amount, t.ccy, t.day) * share
            fee = usd(t.fee, t.fee_ccy, t.day)

            if t.kind == "buy":
                lot = {"asset": t.asset, "broker": t.broker, "qty": t.qty, "day": t.day, "cost": value + fee, "fee": fee, "bought_at": t.broker}
                books[key].append(lot)
                if t.lot is not None:
                    by_lot[t.lot] = lot
                self._flow(day, key, value + fee, 0, fee)
                self.steps[key].append((day, t.qty, 1))
                self.trades.append(self._trade(t, "Buy", value, fee))

            elif t.kind == "transfer_in":
                pieces = transfers.get(id(t))
                if pieces:
                    books[key] += [dict(lot, broker=t.broker) for lot in pieces]
                    self.carried += [dict(lot, moved=t.day, moved_value=value * lot["qty"] / t.qty) for lot in pieces]
                    books[key].sort(key=lambda lot: lot["day"])  # sales use the oldest purchase first
                else:
                    books[key].append({"asset": t.asset, "broker": t.broker, "qty": t.qty, "day": t.day, "cost": value, "fee": 0.0, "bought_at": t.broker})
                    self._flow(day, key, value, 0, 0)
                    self.moves.append((day, t.asset, t.qty, value))
                self.steps[key].append((day, t.qty, 1))

            elif t.kind == "split":
                for lot in books[key]:
                    lot["qty"] *= t.qty
                self.steps[key].append((day, 0, t.qty))

            elif t.kind == "transfer_out" and id(t) in transfers:
                lot, arrival = by_lot.get(t.lot), transfers[id(t)]
                self.steps[key].append((day, -t.qty, 1))
                books[key].remove(lot)
                # Hand the untouched lot over to the receiving broker
                transfers.setdefault(id(arrival), []).append(lot)

            elif t.kind in ("sell", "transfer_out"):
                self._flow(day, key, 0, value - fee, fee)
                self.steps[key].append((day, -t.qty, 1))
                note = "Moved out" if t.kind == "transfer_out" else ""
                if t.kind == "sell":
                    self.trades.append(self._trade(t, "Sell", value, fee))
                else:
                    self.moves.append((day, t.asset, -t.qty, value - fee))
                self._sell(books[key], by_lot.get(t.lot), t, value - fee, fee, note)

            elif t.kind == "income":
                self.income.append({"day": t.day, "asset": t.asset, "broker": t.broker, "label": t.label, "usd": value})
            elif t.kind == "charge":
                self.charges.append({"day": t.day, "asset": t.asset, "broker": t.broker, "label": t.label, "usd": value})
            elif t.kind == "deposit":
                self.deposits.append({"day": t.day, "broker": t.broker, "usd": value})

        self.lots = [lot for book in books.values() for lot in book if lot["qty"] > DUST]

    def _match_transfers(self):
        """Pairs what left Balanz with what arrived at IEB: same security, same units,
        a few days apart. Returns {id(departure): arrival}."""
        out = defaultdict(list)
        for t in self.ledger.txns:
            if t.kind == "transfer_out" and t.broker == BALANZ:
                out[t.asset].append(t)
        pairs = {}
        for arrival in self.ledger.txns:
            if arrival.kind != "transfer_in" or arrival.broker != IEB:
                continue
            near = [t for t in out[arrival.asset] if abs((t.day - arrival.day).days) <= 10 and id(t) not in pairs]
            # All of them, or those of one transfer or one day when it was moved in parts
            parts = [near] + [[t for t in near if by(t) == x] for by in (lambda t: t.ref, lambda t: t.day) for x in dict.fromkeys(map(by, near))]
            whole = next((p for p in parts if p and abs(sum(t.qty for t in p) - arrival.qty) < 0.01), None)
            if whole:
                pairs.update({id(t): arrival for t in whole})
            elif near:
                self.warnings.append(f"{arrival.asset}: {sum(t.qty for t in near):,.0f} units left Balanz but {arrival.qty:,.0f} "
                                     "reached IEB, so the original cost couldn't be carried over.")
        return pairs

    def _effective(self, t):
        """A split counts from the day the quoted price adjusts, which can be a few days
        before the broker books it. Linked transfers leave on the day they arrive."""
        if t.kind == "split":
            return split_day(self.market.prices[t.asset], t.day, t.qty)
        arrival = self._transfers.get(id(t)) if t.kind == "transfer_out" else None
        return arrival.day if arrival else t.day

    def _sell(self, book, lot, t, proceeds, fee, note):
        left, here = t.qty, sum(x["qty"] for x in book)
        if 0 < left - here < 0.05 and here and proceeds * (left - here) / left < 1:
            # IEB rounds fund units: the last hundredth sold may never have been listed as bought
            self.steps[(t.asset, t.broker)].append((t.day, left - here, 1))
            t = replace(t, qty=here)
            left = here
        for current in ([lot] if lot in book else list(book)):
            if left <= DUST:
                break
            take = min(left, current["qty"])
            self._close(current, take, proceeds * take / t.qty, fee * take / t.qty, t.day, note)
            left -= take
            if current["qty"] <= DUST:
                book.remove(current)
        if left > max(DUST, t.qty * 1e-6):
            part = proceeds * left / t.qty
            self.warnings.append(f"{t.asset}: {left:,.2f} units sold on {t.day:%d/%m/%Y} have no recorded purchase; "
                                 "counted with no gain or loss.")
            self._flow(t.day, (t.asset, t.broker), part, 0, 0)
            self.steps[(t.asset, t.broker)].append((t.day, left, 1))

    def _close(self, lot, qty, proceeds, sell_fee, day, note):
        share = qty / lot["qty"]
        cost, fee = lot["cost"] * share, lot["fee"] * share
        lot["qty"] -= qty
        lot["cost"] -= cost
        lot["fee"] -= fee
        self.closed.append({"asset": lot["asset"], "broker": lot["broker"], "qty": qty, "bought": lot["day"], "sold": day,
                            "cost": cost, "proceeds": proceeds, "fees": fee + sell_fee, "pnl": proceeds - cost, "note": note,
                            "bought_at": lot["bought_at"]})

    def _flow(self, day, key, money_in, money_out, fee):
        self.flows.append((day, key[0], key[1], money_in, money_out, fee))

    def _trade(self, t, side, value, fee):
        return {"day": t.day, "side": side, "asset": t.asset, "broker": t.broker, "qty": t.qty,
                "price": value / t.qty, "usd": value, "fee": fee, "rate": self.market.fx.at(t.day), "ccy": t.ccy}

    # ── Daily values ────────────────────────────────────────────────────────

    def _value(self):
        """self.days and, per (asset, broker), the value in dollars on each weekday."""
        starts = [d for steps in self.steps.values() for d, *_ in steps]
        # Up to the last day with prices, not the date the statement was printed
        latest = [t.day for t in self.ledger.txns] + [c[0] for c in self.ledger.cash] + ([self.market.last_day] if self.market.last_day else [])
        self.as_of = min(max(latest), date.today()) if latest else date.today()
        self.days = []
        day = min(starts, default=self.as_of)
        while day <= self.as_of:
            if day.weekday() < 5:
                self.days.append(day)
            day += timedelta(days=1)
        if not self.days:
            self.days = [self.as_of]
        self.as_of = self.days[-1]
        self.units, self.values = {}, {}
        for key, steps in self.steps.items():
            steps, i, units, held, worth = sorted(steps, key=lambda s: (s[0], -s[1])), 0, 0.0, [], []
            ccy = self.ledger.assets[key[0]]["ccy"]
            for day in self.days:
                while i < len(steps) and steps[i][0] <= day:
                    units = (units + steps[i][1]) * steps[i][2]
                    i += 1
                units = 0.0 if abs(units) < 1e-3 else units
                held.append(units)
                worth.append(units * self.market.price_usd(key[0], ccy, day) if units else 0.0)
            self.units[key], self.values[key] = held, worth
        self.total = [sum(v[i] for v in self.values.values()) for i in range(len(self.days))]

    def cash_usd(self, day):
        """Cash in the IEB account (Balanz's export doesn't include its cash)."""
        if self.broker == BALANZ or self.scope != ALL or not self.ledger.cash:
            return 0.0
        ars = self.ledger.opening_cash[0] + sum(c[1] for c in self.ledger.cash if c[0] <= day)
        usd = self.ledger.opening_cash[1] + sum(c[2] for c in self.ledger.cash if c[0] <= day)
        usd += sum(a[1] for a in self.ledger.apart if a[0] <= day)
        return self.market.usd(ars, "ARS", day) + usd

    def _index(self, day):
        """Position of the trading day an event counts on (weekends go to Monday)."""
        return min(bisect_left(self.days, day), len(self.days) - 1)

    def daily(self):
        """Per weekday: money in, money out, income, account charges, trade fees."""
        n = len(self.days)
        out = {k: [0.0] * n for k in ("in", "out", "income", "charges", "fees")}
        for day, _, _, money_in, money_out, fee in self.flows:
            i = self._index(day)
            out["in"][i] += money_in
            out["out"][i] += money_out
            out["fees"][i] += fee
        for name in ("income", "charges"):
            for e in getattr(self, name):
                out[name][self._index(e["day"])] += e["usd"]
        return out

    # ── Performance over a period ───────────────────────────────────────────

    def performance(self, start=None):
        """Everything measured between the close before `start` and today."""
        days, total, flow = self.days, self.total, self.daily()
        first = bisect_left(days, start) if start else 0
        first = min(first, len(days) - 1)
        opening = total[first - 1] if first else 0.0

        returns, gains, growth, index = [], [], 1.0, []
        previous = opening
        for i in range(first, len(days)):
            money_in, money_out = flow["in"][i], flow["out"][i]
            gain = total[i] - previous - money_in + money_out + flow["income"][i] - flow["charges"][i]
            # Capital at work that day. Selling one holding to buy another isn't new
            # capital, so only the net amount added counts.
            base = max(previous + max(money_in - money_out, 0.0), money_in)
            r = gain / base if base > 1 else 0.0
            returns.append(r)
            gains.append(gain)
            growth *= 1 + r
            index.append(growth - 1)
            previous = total[i]
        span = slice(first, len(days))
        money_in, money_out = sum(flow["in"][span]), sum(flow["out"][span])
        income, charges, fees = (sum(flow[k][span]) for k in ("income", "charges", "fees"))
        profit = total[-1] - opening - money_in + money_out + income - charges

        cash_flows = [(days[first], -opening)] if opening else []
        cash_flows += [(days[i], flow["out"][i] + flow["income"][i] - flow["charges"][i] - flow["in"][i]) for i in range(first, len(days))]
        cash_flows.append((days[-1], total[-1]))
        # The average amount at work, which is what the profit was earned on
        at_work = [t for t in total[span] if t > 1]
        years = max((days[-1] - days[first]).days, 1) / 365.25
        per_year = lambda grown: (1 + grown) ** (1 / years) - 1 if years >= 1 and grown > -1 else None  # CAGR

        benchmarks = {}
        for name, series in self.market.benchmarks.items():
            if not series:
                continue
            base = series.at(days[first - 1] if first else days[first])
            line = [series.at(d) / base - 1 for d in days[span]]
            daily = [(1 + b) / (1 + a) - 1 for a, b in zip([0.0] + line, line)]
            # The same dollars on the same days, in the benchmark instead
            shares = opening / base
            for i in range(first, len(days)):
                shares += (flow["in"][i] - flow["out"][i]) / series.at(days[i])
            alternative = shares * series.at(days[-1]) - opening - money_in + money_out
            # The same purchases, but never selling. Only new money goes in: what's bought with
            # the proceeds of a sale was already in the index
            kept, net, added = opening / base, 0.0, 0.0
            for i in range(first, len(days)):
                net += flow["in"][i] - flow["out"][i]
                if net > added:
                    kept += (net - added) / series.at(days[i])
                    added = net
            benchmarks[name] = {"index": line, "returns": daily, "twr": line[-1], "annualised": per_year(line[-1]), "profit": alternative,
                                "kept": kept * series.at(days[-1]) - opening - added}

        invested, running = [], 0.0
        for i in range(len(days)):
            running += flow["in"][i] - flow["out"][i] - flow["income"][i] + flow["charges"][i]
            invested.append(running)

        # Known cash goes into both lines of the value chart: money waiting between a
        # sale and the next purchase is still part of the portfolio
        cash = [self.cash_usd(d) for d in days[span]]

        # The user's own money in today's value. Without the cash it can't be told from past profits
        put_in = total[-1] + cash[-1] - profit if self.scope == ALL and self.broker != BALANZ and self.ledger.cash else 0.0

        rate = xirr(cash_flows) if years > 0.08 else None
        return {
            "days": days[span], "value": [t + c for t, c in zip(total[span], cash)],
            "invested": [v + c for v, c in zip(invested[span], cash)], "index": index, "returns": returns, "gains": gains,
            "opening": opening, "profit": profit, "put_in": put_in if put_in > 1 else None, "income": income, "charges": charges, "fees": fees,
            "price_gain": profit - income + charges + fees, "twr": index[-1], "years": years,
            "annualised": per_year(index[-1]),
            "xirr": rate, "average": mean(at_work) if at_work else 0.0, "benchmarks": benchmarks,
            "drawdown": drawdown(index), "risk": self._risk(days[span], returns, index, benchmarks),
            "monthly": monthly(days[span], returns)}

    def _risk(self, days, returns, index, benchmarks):
        if len(returns) < 20:
            return None
        average, deviation = mean(returns), stdev(returns)
        daily_free = RISK_FREE / YEAR
        downside = sqrt(mean(min(r - daily_free, 0) ** 2 for r in returns))
        low = drawdown(index)
        trough = low.index(min(low))
        peak = max(range(trough + 1), key=lambda i: index[i])
        recovered = next((days[i] for i in range(trough, len(days)) if index[i] >= index[peak]), None)
        months = [m for y in monthly(days, returns).values() for m in y["months"] if m is not None]
        out = {
            "volatility": deviation * sqrt(YEAR),
            "sharpe": (average - daily_free) * YEAR / (deviation * sqrt(YEAR)) if deviation else None,
            "sortino": (average - daily_free) * YEAR / (downside * sqrt(YEAR)) if downside else None,
            "max_drawdown": low[trough], "peak": days[peak], "trough": days[trough], "recovered": recovered,
            "drawdown_now": low[-1], "var95": sorted(returns)[int(len(returns) * 0.05)],
            "best_day": max(zip(returns, days)), "worst_day": min(zip(returns, days)),
            "positive_months": sum(m > 0 for m in months), "months": len(months)}
        reference = benchmarks.get("S&P 500")
        if reference:
            other = reference["returns"]
            my, theirs = average, mean(other)
            covariance = sum((a - my) * (b - theirs) for a, b in zip(returns, other)) / (len(returns) - 1)
            spread = stdev(other)
            if spread and deviation:
                out["beta"], out["correlation"] = covariance / spread ** 2, covariance / (spread * deviation)
        return out

    # ── Tables ──────────────────────────────────────────────────────────────

    def holdings(self):
        groups = defaultdict(list)
        for lot in self.lots:
            groups[lot["asset"]].append(lot)
        rows, total = [], self.total[-1] + self.cash_usd(self.as_of)
        for key, lots in groups.items():
            asset = self.ledger.assets[key]
            qty, cost = sum(x["qty"] for x in lots), sum(x["cost"] for x in lots)
            price = self.market.price_usd(key, asset["ccy"], self.as_of)
            history = [0.0] * len(self.days)
            for (a, _), values in self.values.items():
                if a == key:
                    history = [x + y for x, y in zip(history, values)]
            value = history[-1]
            before = self.market.price_usd(key, asset["ccy"], self.days[-2]) if len(self.days) > 1 else price
            # The US share price at which selling would return the cost, if the CEDEAR follows it
            us = self.market.us_close(key, self.as_of)
            us = us and {**us, "breakeven": us["price"] * (cost / qty) / price}
            realised = sum(c["pnl"] for c in self.closed if c["asset"] == key)
            income = sum(i["usd"] for i in self.income if i["asset"] == key) - sum(c["usd"] for c in self.charges if c["asset"] == key)
            rows.append({**asset, "brokers": sorted({x["broker"] for x in lots}), "qty": qty, "cost": cost,
                         "average": cost / qty, "price": price, "value": value, "weight": value / total if total else 0,
                         "unrealised": value - cost, "unrealised_pct": value / cost - 1 if cost else None,
                         "day": value - qty * before, "day_pct": price / before - 1 if before else None,
                         "day_us": self.market.us_move(key, self.days[-2], self.as_of) if len(self.days) > 1 else None,
                         "us": us, "since": min(x["day"] for x in lots), "realised": realised, "income": income,
                         "total": value - cost + realised + income,
                         "spark": [self.market.price_usd(key, asset["ccy"], d) for d in self.days[-90:]]})
        return sorted(rows, key=lambda r: -r["value"])

    def contributions(self, start=None):
        """What each holding, open or sold, added to or took from the result."""
        first = min(bisect_left(self.days, start), len(self.days) - 1) if start else 0
        result = defaultdict(lambda: {"profit": 0.0, "income": 0.0})
        for (asset, _), values in self.values.items():
            result[asset]["profit"] += values[-1] - (values[first - 1] if first else 0.0)
        for day, asset, _, money_in, money_out, _ in self.flows:
            if self._index(day) >= first:
                result[asset]["profit"] += money_out - money_in
        for sign, entries in ((1, self.income), (-1, self.charges)):
            for e in entries:
                if self._index(e["day"]) >= first:
                    name = e["asset"] or ("Cauciones" if "Caución" in e["label"] else "Account fees")
                    result[name]["profit"] += sign * e["usd"]
                    result[name]["income"] += sign * e["usd"]
        held = {lot["asset"] for lot in self.lots}
        rows = [{"key": k, "name": self.ledger.assets.get(k, {}).get("name", k), "type": self.ledger.assets.get(k, {}).get("type", ""),
                 "held": k in held, **v} for k, v in result.items() if abs(v["profit"]) >= 0.005]
        return sorted(rows, key=lambda r: -r["profit"])

    def movers(self, day):
        """What each holding added to or took from one day's result, largest first."""
        i = self._index(day)
        rows = defaultdict(lambda: {"gain": 0.0, "bought": 0.0, "sold": 0.0, "income": 0.0, "held": 0.0, "change": None, "us": None})
        for key, values in self.values.items():
            before, units = (values[i - 1], self.units[key][i - 1]) if i else (0.0, 0.0)
            if not (before or values[i] or units):
                continue
            row = rows[key[0]]
            row["gain"] += values[i] - before
            row["held"] += values[i]
            if units and i:
                price = lambda d: self.market.price_usd(key[0], self.ledger.assets[key[0]]["ccy"], d)
                split = self.market.today_units(key[0], self.days[i - 1]) / self.market.today_units(key[0], self.days[i])
                row["change"] = price(self.days[i]) * split / price(self.days[i - 1]) - 1
        for when, asset, _, money_in, money_out, _ in self.flows:
            if self._index(when) == i:
                rows[asset]["gain"] += money_out - money_in
                rows[asset]["bought"] += money_in
                rows[asset]["sold"] += money_out
        for sign, entries in ((1, self.income), (-1, self.charges)):
            for e in entries:
                if self._index(e["day"]) == i:
                    name = e["asset"] or ("Cauciones" if "Caución" in e["label"] else "Account fees")
                    rows[name]["gain"] += sign * e["usd"]
                    rows[name]["income"] += sign * e["usd"]
        for key, row in rows.items():
            if i:
                row["us"] = self.market.us_move(key, self.days[i - 1], self.days[i])
        return sorted(({"key": k, **r} for k, r in rows.items()), key=lambda r: -abs(r["gain"]))

    def broker_costs(self, start=None):
        """What each broker charged, on trades by kind of security and for the rest by label."""
        late = lambda rows: [r for r in rows if not start or r["day"] >= start]
        out = {b: {"broker": b, "trades": {}, "other": {}, "total": 0.0} for b in sorted({s["broker"] for s in self.ledger.sources})}
        for t in late(self.trades):
            kind = self.ledger.assets[t["asset"]]["type"]
            row = out[t["broker"]]["trades"].setdefault("Shares" if kind in EQUITY else kind, {"count": 0, "traded": 0.0, "fees": 0.0})
            row["count"] += 1
            row["traded"] += t["usd"]
            row["fees"] += t["fee"]
            out[t["broker"]]["total"] += t["fee"]
        for c in late(self.charges):
            other = out[c["broker"]]["other"]
            other[c["label"]] = other.get(c["label"], 0.0) + c["usd"]
            out[c["broker"]]["total"] += c["usd"]
        for row in out.values():
            for x in row["trades"].values():
                x["rate"] = x["fees"] / x["traded"] if x["traded"] else None
        # What the cheaper broker's trades would have cost at the other one's rate. A fee
        # for the months with trades is part of the price of trading there.
        rated = sorted((r["trades"]["Shares"]["rate"], b) for b, r in out.items() if r["trades"].get("Shares", {}).get("rate") is not None)
        saving = None
        if len(rated) > 1 and rated[0][0] < rated[-1][0]:
            cheap, rate = out[rated[0][1]]["trades"]["Shares"], rated[-1][0]
            saving = {"broker": rated[0][1], "at": rated[-1][1], "paid": cheap["fees"], "would": cheap["traded"] * rate,
                      "monthly": out[rated[0][1]]["other"].get(MONTHLY_FEE, 0.0)}
        return {"brokers": list(out.values()), "saving": saving}

    def with_hindsight(self, rows):
        """Adds to each stock or CEDEAR sale what the same units would be worth now."""
        out = []
        for r in rows:
            if r["type"] not in EQUITY or r["note"]:
                continue
            price = self.market.price_since(r["asset"], self.ledger.assets[r["asset"]]["ccy"], r["sold"], self.as_of)
            worth = None if price is None else r["qty"] * price
            out.append({"asset": r["asset"], "sold": r["sold"], "broker": r["broker"], "qty": r["qty"], "proceeds": r["proceeds"],
                        "units_now": r["qty"] * self.market.today_units(r["asset"], r["sold"]), "worth": worth,
                        "saved": None if worth is None else r["proceeds"] - worth})
        return out

    def never_sold(self, start=None):
        """What the stocks and CEDEARs made, against having sold none of them in the period. Then you'd
        have what you held at its start and what new money bought. What was bought with the money of a
        sale you wouldn't have, so a day's purchases count only for what they add to the most ever put in.
        Without dividends on either side: those of shares already sold aren't known. None without sales."""
        first = min(bisect_left(self.days, start), len(self.days) - 1) if start else 0
        equity = lambda key: self.ledger.assets[key]["type"] in EQUITY
        days = defaultdict(lambda: {"Buy": [], "Sell": [], "moves": []})
        for t in self.trades:
            if equity(t["asset"]) and self._index(t["day"]) >= first:
                days[t["day"]][t["side"]].append(t)
        if not any(d["Sell"] for d in days.values()):
            return None
        for move in self.moves:
            if equity(move[1]) and self._index(move[0]) >= first:
                days[move[0]]["moves"].append(move)

        kept, unsure = defaultdict(lambda: {"units": 0.0, "paid": 0.0, "worth": 0.0}), set()

        def keep(key, day, qty, paid):
            price, row = self.market.price_since(key, self.ledger.assets[key]["ccy"], day, self.as_of), kept[key]
            if price is None:
                unsure.add(key)
            row["units"] += qty * self.market.today_units(key, day)
            row["paid"] += paid
            row["worth"] += qty * (price or 0.0)

        if first:
            for (key, _), units in self.units.items():
                if equity(key) and units[first - 1]:
                    keep(key, self.days[first - 1], units[first - 1], self.values[key, _][first - 1])
        net = most = 0.0
        for day, d in sorted(days.items()):
            for _, key, qty, value in d["moves"]:
                here = kept[key]["units"] / self.market.today_units(key, day)
                part = min(1.0, here / -qty) if qty < 0 else 1.0
                keep(key, day, qty * part, value * part if qty > 0 else -value * part)
            spent = sum(t["usd"] + t["fee"] for t in d["Buy"])
            net += spent - sum(t["usd"] - t["fee"] for t in d["Sell"])
            for t in d["Buy"]:
                part = max(net - most, 0.0) / spent
                if part:
                    keep(t["asset"], day, t["qty"] * part, (t["usd"] + t["fee"]) * part)
            most = max(most, net)
        rows = [{"asset": key, **row, "result": row["worth"] - row["paid"]} for key, row in kept.items() if key not in unsure and row["units"] > DUST]
        return {"made": sum(c["profit"] - c["income"] for c in self.contributions(start) if c["type"] in EQUITY and c["key"] not in unsure),
                "kept": sum(row["worth"] - row["paid"] for key, row in kept.items() if key not in unsure),
                "holdings": sorted(rows, key=lambda r: -r["worth"]), "unsure": sorted(unsure)}

    def in_the_index(self, name="S&P 500"):
        """{asset: profit of putting each purchase's dollars in the index instead, on the
        same day, and taking them out the day those units were sold}. Dividends included."""
        series, out = self.market.benchmarks.get(name), defaultdict(float)
        if not series:
            return {}
        for lot in self.closed:
            out[lot["asset"]] += lot["cost"] * (series.at(lot["sold"]) / series.at(lot["bought"]) - 1)
        for lot in self.lots:
            out[lot["asset"]] += lot["cost"] * (series.at(self.as_of) / series.at(lot["day"]) - 1)
        return {k: v for k, v in out.items() if self.ledger.assets[k]["type"] in EQUITY}

    def closed_trades(self, start=None):
        """One row per sale, joining the lots it closed."""
        groups = defaultdict(list)
        for c in self.closed:
            if not start or c["sold"] >= start:
                groups[(c["asset"], c["broker"], c["sold"], c["note"])].append(c)
        rows = []
        for (asset, broker, sold, note), lots in groups.items():
            cost = sum(c["cost"] for c in lots)
            info = self.ledger.assets[asset]
            rows.append({"asset": asset, "name": info["name"], "type": info["type"], "broker": broker, "sold": sold, "note": note,
                         "bought": min(c["bought"] for c in lots), "qty": sum(c["qty"] for c in lots), "cost": cost,
                         "proceeds": sum(c["proceeds"] for c in lots), "fees": sum(c["fees"] for c in lots),
                         "pnl": sum(c["pnl"] for c in lots), "bought_at": sorted({c["bought_at"] for c in lots}), "pct": sum(c["pnl"] for c in lots) / cost if cost else None,
                         "held_days": sum((c["sold"] - c["bought"]).days * c["cost"] for c in lots) / cost if cost else 0})
        return sorted(rows, key=lambda r: r["sold"], reverse=True)


def trade_stats(rows):
    """The money totals count every sale. Win rate and friends leave out funds and same-day
    bond conversions: those move cash or change currency, so they'd only distort them."""
    if not rows:
        return None
    judged = [r for r in rows if r["type"] != FUND and not (r["type"] == BOND and r["sold"] == r["bought"])]
    wins, losses = [r for r in judged if r["pnl"] > 0], [r for r in judged if r["pnl"] <= 0]
    gained, lost = sum(r["pnl"] for r in wins), -sum(r["pnl"] for r in losses)
    return {"sales": len(rows), "count": len(judged), "wins": len(wins), "win_rate": len(wins) / len(judged) if judged else None,
            "average_win": gained / len(wins) if wins else None, "average_loss": -lost / len(losses) if losses else None,
            "profit_factor": gained / lost if lost else None, "realised": sum(r["pnl"] for r in rows),
            "cost": sum(r["cost"] for r in rows), "proceeds": sum(r["proceeds"] for r in rows),
            "held_days": mean(r["held_days"] for r in judged) if judged else None,
            "best": max(judged, key=lambda r: r["pnl"], default=None), "worst": min(judged, key=lambda r: r["pnl"], default=None)}


def drawdown(index):
    out, peak = [], 1.0
    for v in index:
        peak = max(peak, 1 + v)
        out.append((1 + v) / peak - 1)
    return out


def monthly(days, returns):
    """{year: {"months": [12 returns or None], "total": year's return}}"""
    growth = {}
    for day, r in zip(days, returns):
        months = growth.setdefault(day.year, [None] * 12)
        months[day.month - 1] = (months[day.month - 1] or 1.0) * (1 + r)
    out = {}
    for year, months in growth.items():
        whole = 1.0
        for m in months:
            whole *= m if m is not None else 1.0
        out[year] = {"months": [m - 1 if m is not None else None for m in months], "total": whole - 1}
    return out


def xirr(flows):
    """Yearly rate that explains the final value given when money went in and out."""
    flows = [(d, a) for d, a in flows if a]
    if not flows or not (any(a > 0 for _, a in flows) and any(a < 0 for _, a in flows)):
        return None
    start = flows[0][0]
    worth = lambda rate: sum(a / (1 + rate) ** ((d - start).days / 365.0) for d, a in flows)
    low, high = -0.99, 0.1
    while worth(high) > 0:
        high *= 2
        if high > 1000:
            return None
    if worth(low) < 0:
        return None
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if worth(middle) > 0 else (low, middle)
    return (low + high) / 2
