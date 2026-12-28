import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import openpyxl

import app
import history
import importers
import market
import moments
from portfolio import Portfolio, trade_stats, xirr

BALANZ_HEADER = ["Cantidad", "Descripcion", "Fecha", "FechaCompra", "Gastos", "Moneda Compra", "Moneda Venta",
                 "Operacion Compra", "Operacion Venta", "Precio Compra", "PrecioVenta", "Ticker", "Tipo",
                 "Tipo Movimiento", "Cupones", "Dividendos", "Intereses"]
IEB_HEADERS = {
    "RESUMEN": ["Archivo", "Desde", "Hasta"],
    "IEB_INCREMENTOSDECREMENTOS_DE_L": ["Fecha Liq.", "Comprobante", "Numero", "Detalle", "Especie", "Cantidad", "Precio",
                                        "T.Cambio", "Importe en Pesos", "Importe en USD"],
    "IEB_DETALLE_DE_MOVIMIENTOS": ["Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Especie", "Cantidad", "Precio",
                                   "Importe en Pesos", "Importe USD", "Importe DOLAR EXT."],
    "IEB_POSICIONES": ["Fecha", "Grupo", "Especie", "Cantidad", "Precio", "Importe en Pesos", "Importe en Dolares"],
    "IEB_MOVIMIENTOS_POR_ESPECIE": ["Especie", "Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Detalle", "Cantidad",
                                    "Precio", "Saldo"],
    "IEB_COMISIONES": ["Fecha", "Comprobante", "Numero", "Especie", "Total Gastos", "Importe"],
    "IEB_SALDOS": ["Fecha", "Tipo", "Saldo en Pesos", "Saldo USD"]}


def balanz(qty, bought, sold, buy, sell, gastos=0, ticker="MSFT", out="Boleto / 2 / VENTA", dividend=None):
    return [qty, ticker, sold, bought, gastos, "Pesos", "Pesos", "Boleto / 1 / COMPRA", out, buy, sell, ticker,
            "Cedears", "Dividendo" if dividend else "Orden", None, dividend, None]


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def book(self, name, sheets):
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, rows in sheets.items():
            ws = wb.create_sheet(title)
            for row in rows:
                ws.append(row)
        path = self.folder / name
        wb.save(path)
        return path, name

    def balanz_file(self, *rows, name="balanz.xlsx"):
        return self.book(name, {"resultados_por_realizado": [BALANZ_HEADER, *rows]})

    def ieb_file(self, start, end, name="ieb.xlsx", **rows):
        sheets = {t: [h] for t, h in IEB_HEADERS.items()}
        sheets["RESUMEN"].append(["x.pdf", start, end])
        for key, extra in rows.items():
            sheets[{"moves": "IEB_DETALLE_DE_MOVIMIENTOS", "deposits": "IEB_INCREMENTOSDECREMENTOS_DE_L",
                    "units": "IEB_MOVIMIENTOS_POR_ESPECIE", "fees": "IEB_COMISIONES", "positions": "IEB_POSICIONES"}[key]] += extra
        return self.book(name, sheets)

    def portfolio(self, files, rates, prices=None, **options):
        """A portfolio over made-up rates ({iso day: pesos}) and prices ({ticker: {iso day: pesos}})."""
        raw = {"fx:ccl": rates, **{f"ba:{k}": v for k, v in (prices or {}).items()}}
        ledger = importers.load(files)
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            return Portfolio(ledger, market.Market(ledger), **options)


class Balanz(Case):
    def test_each_side_uses_the_rate_of_its_own_day(self):
        file = self.balanz_file(balanz(10, "2026-01-05", "2026-02-05", 1000, 1500))
        p = self.portfolio([file], {"2026-01-05": 1000, "2026-02-05": 2000})
        trade = p.closed_trades()[0]
        self.assertAlmostEqual(trade["cost"], 10)       # 10,000 pesos at 1,000
        self.assertAlmostEqual(trade["proceeds"], 7.5)  # 15,000 pesos at 2,000
        self.assertAlmostEqual(p.performance()["profit"], -2.5)  # a gain in pesos, a loss in dollars

    def test_dividend_gastos_is_a_cost_and_overlaps_count_once(self):
        rows = [balanz(10, "2026-01-05", "2026-02-05", 1000, 1000),
                balanz(0, None, "2026-01-20", None, None, gastos=400, dividend=1000)]
        files = [self.balanz_file(*rows), self.balanz_file(*rows, name="again.xlsx")]
        p = self.portfolio(files, {"2026-01-05": 1000})
        self.assertAlmostEqual(p.performance()["profit"], 1 - 0.4)
        self.assertEqual([(c["label"], c["asset"], round(c["usd"], 2)) for c in p.charges], [("Dividend fee", "MSFT", 0.4)])
        self.assertEqual(len(p.closed_trades()), 1)

    def test_equal_fills_in_one_file_are_kept(self):
        row = balanz(10, "2026-01-05", "2026-02-05", 1000, 1100)
        p = self.portfolio([self.balanz_file(row, row)], {"2026-01-05": 1000})
        self.assertAlmostEqual(p.performance()["profit"], 2)


class Ieb(Case):
    def test_purchase_cost_and_withdrawal_missing_from_deposits_table(self):
        day, later = "2026-03-02", "2026-03-10"
        file = self.ieb_file(day, later, moves=[
            [day, day, "COBW", 1, None, None, None, 20000, None, None],
            [day, day, "CPRA", 2, "MSFT CEDEAR MICROSOFT", 10, 1000, -10100, None, None],
            [later, later, "PAGW", 3, None, None, None, -5000, None, None]],
            deposits=[[day, "COBW", 1, "TRANSFERENCIA RECIBIDA WEB", None, None, None, 1000, 20000, 20]],
            fees=[[day, "CPRA", 2, "MSFT", 100]])
        p = self.portfolio([file], {day: 1000, later: 1000}, {"MSFT": {day: 1000, later: 1200}})
        self.assertAlmostEqual(p.holdings()[0]["cost"], 10.1)
        self.assertAlmostEqual(p.performance()["profit"], 1.9)
        self.assertAlmostEqual(p.cash_usd(p.as_of), 4.9)
        self.assertEqual(sorted(round(d["usd"], 2) for d in p.deposits), [-5, 20])

    def test_transfer_keeps_original_cost_and_split_changes_only_units(self):
        moved = balanz(10, "2026-01-05", "2026-02-05", 1000, 1500, out="Transferencia Externa / 9")
        ieb = self.ieb_file("2026-02-01", "2026-03-10", deposits=[
            ["2026-02-05", "DETR", 7, None, "MSFT CEDEAR MICROSOFT", 10, 1500, 1000, 15000, 15]],
            units=[["MSFT CEDEAR MICROSOFT", "2026-02-05", "2026-02-05", "DETR", 7, None, 10, 1500, 10],
                   ["MSFT CEDEAR MICROSOFT", "2026-03-02", "2026-03-02", "DIV", 8, None, 20, None, 30]])
        files = [self.balanz_file(moved), ieb]
        rates = {"2026-01-05": 1000, "2026-03-10": 1000}
        prices = {"MSFT": {"2026-01-05": 1000, "2026-02-05": 1500, "2026-03-02": 600, "2026-03-10": 600}}
        whole = self.portfolio(files, rates, prices)
        held = whole.holdings()[0]
        self.assertAlmostEqual(held["qty"], 30)
        self.assertAlmostEqual(held["cost"], 10)  # what was paid at Balanz, not the transfer value
        self.assertEqual(whole.lots[0]["day"], date(2026, 1, 5))
        self.assertEqual(whole.closed_trades(), [])
        self.assertAlmostEqual(whole.performance()["profit"], 8)

    def test_split_also_adjusts_prices_estimated_from_the_us_quote(self):
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30000, -300000, None, None]],
            units=[["SPY CEDEAR", "2026-03-04", "2026-03-04", "DIV", 8, None, 20, None, 30]])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "us:SPY": {f"2026-03-{d:02}": 600 for d in range(2, 11)},
               "ba:SPY": {"2026-03-02": 30000, "2026-03-03": 30000, "2026-03-04": 10000, "2026-03-10": 10000}}  # 5-9 missing
        ledger = importers.load([file])
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            p = Portfolio(ledger, market.Market(ledger))
        self.assertTrue(all(abs(v - 300) < 0.01 for v in p.total), p.total)

    def test_statement_prices_go_to_the_day_they_belong_to(self):
        """A statement printed on the 10th before trading has the closing prices of the 9th."""
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30000, -300000, None, None]],
            fees=[["2026-03-02", "CPRA", 2, "SPY", 90]],
            positions=[["2026-03-10", None, "SPY CEDEAR", 10, 33000, 330000]])
        rates = {"2026-03-02": 1000, "2026-03-10": 1000}
        prices = {"SPY": {"2026-03-02": 30000, "2026-03-06": 30000, "2026-03-09": 33010}}
        p = self.portfolio([file], rates, prices)
        self.assertEqual(p.as_of, date(2026, 3, 9))
        self.assertAlmostEqual(p.total[-1], 330)
        self.assertAlmostEqual(p.performance()["gains"][-1], 30)

    def test_real_cost_of_a_trade_is_cash_moved_less_amount_traded(self):
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30018, -300180, None, None]],
            fees=[["2026-03-02", "CPRA", 2, "SPY", 90, 300000]])  # IEB lists 90 of the 180 it charged
        p = self.portfolio([file], {"2026-03-02": 1000}, {"SPY": {"2026-03-02": 30000}})
        self.assertAlmostEqual(p.performance()["fees"], 0.18)
        self.assertAlmostEqual(p.trades[0]["price"], 30)
        self.assertAlmostEqual(p.holdings()[0]["cost"], 300.18)

    def test_broker_costs_compare_rates_and_count_the_monthly_fee(self):
        at_balanz = balanz(10, "2026-01-05", "2026-01-20", 1000, 1000, gastos=200)  # 1% of the 20,000 traded
        ieb = self.ieb_file("2026-02-01", "2026-03-10", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30030, -300300, None, None],
            ["2026-03-04", "2026-03-04", "NDMP", 5, None, None, None, -1000, None, None],
            ["2026-03-05", "2026-03-05", "ND", 6, None, None, None, -400, None, None]],
            fees=[["2026-03-02", "CPRA", 2, "SPY", 150, 300000]])
        prices = {"MSFT": {"2026-01-05": 1000}, "SPY": {"2026-03-02": 30000}}
        p = self.portfolio([self.balanz_file(at_balanz), ieb], {"2026-01-05": 1000}, prices)
        costs = p.broker_costs()
        first, second = costs["brokers"]
        self.assertEqual((first["broker"], first["trades"]["Shares"]["count"], first["other"]), ("Balanz", 2, {}))
        self.assertAlmostEqual(first["trades"]["Shares"]["rate"], 0.01)
        self.assertAlmostEqual(second["trades"]["Shares"]["rate"], 0.001)
        self.assertEqual(second["other"], {"Monthly fee": 1.0, "Other account charge": 0.4})
        self.assertAlmostEqual(second["total"], 0.3 + 1.4)
        self.assertEqual((costs["saving"]["broker"], costs["saving"]["at"], costs["saving"]["monthly"]), ("IEB", "Balanz", 1.0))
        self.assertAlmostEqual(costs["saving"]["would"], 3)  # 1% of the 300 dollars bought at IEB
        later = p.broker_costs(date(2026, 2, 1))  # nothing at Balanz, so nothing to compare with
        self.assertEqual((later["brokers"][0]["trades"], later["saving"]), ({}, None))

    def test_dollar_cash_is_checked_at_the_rate_the_statement_implies(self):
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[
            ["2026-03-02", "2026-03-02", "COUW", 1, None, None, None, None, 100, None]],
            positions=[["2026-03-10", "CASH", "DOLARES", 100, 1200, 120000, 100]])
        rates = {"2026-03-02": 1500, "2026-03-10": 1500}
        app.STORE.ledger, app.STORE.markets = importers.load([file]), {}
        self.addCleanup(app.STORE.__init__)
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": rates}}):
            found = {c["name"]: c for c in app.checks(app.STORE.ledger, "ccl", Portfolio(app.STORE.ledger, app.STORE.market("ccl")))}
        self.assertTrue(found["Cash matches IEB"]["ok"], found)
        self.assertIn("120,000.00 here", found["Cash matches IEB"]["detail"])

    def test_opens_on_both_brokers_and_knows_when_everything_was_moved(self):
        moved = balanz(10, "2026-01-05", "2026-02-05", 1000, 1500, out="Transferencia Externa / 9")
        sold = balanz(30, "2026-01-05", "2026-01-30", 1000, 1100)
        arrival = [["2026-02-05", "DETR", 7, None, "MSFT CEDEAR MICROSOFT", 10, 1500, 1000, 15000, 15]]
        still_there = self.book("open.xlsx", {"resultados_por_realizado": [BALANZ_HEADER, moved],
                                              "resultados_por_lotes_finales": [BALANZ_HEADER, balanz(5, "2026-01-06", None, 1000, None)]})
        ieb, other = self.ieb_file("2026-02-01", "2026-03-10", deposits=arrival, units=[
            ["MSFT CEDEAR MICROSOFT", "2026-02-05", "2026-02-05", "DETR", 7, None, 10, 1500, 10]]), self.ieb_file("2026-02-01", "2026-03-10", name="b.xlsx", moves=[
            ["2026-02-05", "2026-02-05", "CPRA", 1, "MSFT CEDEAR", 10, 1500, -15000, None, None]])
        self.addCleanup(app.STORE.__init__)
        for files, all_moved, held in (([self.balanz_file(moved, sold), ieb], True, (1, 0)), ([self.balanz_file(sold, name="sold.xlsx"), other], False, (1, 0)),
                                      ([still_there, ieb], False, (1, 1)), ([ieb], False, (1, 0)), ([self.balanz_file(sold, name="only.xlsx")], False, (0, 0))):
            app.STORE.ledger, app.STORE.markets, app.STORE.portfolios = importers.load(files), {}, {}
            with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": {"2026-01-05": 1000}}}):
                with self.subTest([name for _, name in files]):
                    self.assertEqual(app.view({}, app.STORE.ledger), "all")
                    self.assertEqual(bool(app.all_moved(app.STORE.portfolio("ccl"))), all_moved)
                    self.assertEqual(app.view({"broker": "Balanz"}, app.STORE.ledger), "Balanz" if len(files) > 1 else "all")
                    self.assertEqual(app.still_held(app.STORE.portfolio("ccl")), dict(zip(("IEB", "Balanz"), held)))  # which one needs newer files

    def test_ieb_view_has_the_balanz_buy_price_but_not_balanz_sales(self):
        moved = balanz(10, "2026-01-05", "2026-02-05", 1000, 1500, out="Transferencia Externa / 9")
        sold = balanz(30, "2026-01-05", "2026-01-30", 1000, 1100)
        dividend = balanz(0, None, "2026-01-20", None, None, gastos=2, dividend=4)  # 40 units held, 10 of them moved later
        ieb = self.ieb_file("2026-02-01", "2026-03-10", deposits=[
            ["2026-02-05", "DETR", 7, None, "MSFT CEDEAR MICROSOFT", 10, 1500, 1000, 15000, 15]],
            units=[["MSFT CEDEAR MICROSOFT", "2026-02-05", "2026-02-05", "DETR", 7, None, 10, 1500, 10]])
        files = [self.balanz_file(moved, sold, dividend), ieb]
        rates = {"2026-01-05": 1000, "2026-02-05": 2000, "2026-03-10": 2000}
        prices = {"MSFT": {"2026-01-05": 1000, "2026-01-30": 1100, "2026-02-05": 1500, "2026-03-10": 1500}}
        view = {b: self.portfolio(files, rates, prices, broker=b) for b in ("IEB", "Balanz", "all")}
        held = view["IEB"].holdings()[0]
        self.assertAlmostEqual(held["cost"], 10)  # 10,000 pesos at the purchase day's 1,000, not the transfer day's 2,000
        self.assertAlmostEqual(held["income"], 0.001 - 0.0005)  # its cost is split the same way
        self.assertEqual(view["IEB"].closed_trades(), [])
        self.assertEqual(view["Balanz"].holdings(), [])
        self.assertAlmostEqual(view["Balanz"].performance()["profit"], 3 + 0.003 - 0.0015)
        profit = {b: p.performance()["profit"] for b, p in view.items()}
        self.assertAlmostEqual(profit["IEB"] + profit["Balanz"], profit["all"])


D1, D2, D3 = "2026-03-02", "2026-03-04", "2026-03-10"
RATES = {"2026-01-01": 1000}


def move(day, code, number, name=None, qty=None, price=None, ars=None, usd=None, abroad=None):
    return [day, day, code, number, name, qty, price, ars, usd, abroad]


def unit(name, day, code, number, qty, left):
    return [name, day, day, code, number, None, qty, None, left]


class Faithful(Case):
    """Whatever the brokers print ends up here as they print it, or the tracker says so."""
    BUY = move(D1, "CPRA", 1, "MSFT CEDEAR", 10, 1000, -10000)

    def ieb(self, *moves, prices=None, **rows):
        return self.portfolio([self.ieb_file("2025-01-02", D3, moves=list(moves), **rows)], RATES, prices or {"MSFT": {D1: 1000}})

    def told(self, p):
        self.assertTrue(p.ledger.warnings + p.warnings)

    def usd(self, rows):
        return sorted(round(r["usd"], 2) for r in rows)

    # IEB
    def test_dividends_paid_in_cash_are_income(self):
        for paid in ({"ars": 50000}, {"usd": 50}):
            with self.subTest(paid):
                p = self.ieb(self.BUY, move(D2, "DIV", 2, "MSFT CEDEAR", **paid))
                self.assertEqual((self.usd(p.income), p.charges), ([50], []))

    def test_dividends_waiting_outside_the_cash_account_are_counted(self):
        p = self.ieb(self.BUY, move(D1, "COBW", 3, ars=20000), move(D2, "DIV", 2, "MSFT CEDEAR"),
                     units=[unit("DOLARUSA DOLARES USA ESP 7000", D2, "DIV", 2, 20, 20)], prices={"MSFT": {D1: 1000, D3: 1000}})
        self.assertAlmostEqual(p.cash_usd(p.as_of), 10 + 20)

    def test_a_charge_given_back_lowers_the_charges(self):
        p = self.ieb(self.BUY, move(D2, "NDMP", 2, ars=-6000), move(D3, "NDMP", 3, ars=3000))
        self.assertAlmostEqual(p.performance()["charges"], 3)

    def test_dollars_abroad_are_dollars(self):
        p = self.ieb(move(D1, "COUW", 1, abroad=100), move(D2, "CPRA", 2, "MSFT CEDEAR", 10, 6, abroad=-60))
        self.assertEqual((self.usd(p.deposits), self.usd(p.trades)), ([100], [60]))
        self.assertAlmostEqual(p.cash_usd(p.as_of), 40)

    def test_a_cancelled_purchase_is_undone(self):
        p = self.ieb(self.BUY, move(D2, "CPRA", 2, "MSFT CEDEAR", -10, 1000, 10000))
        self.assertEqual(sum(lot["qty"] for lot in p.lots), 0)
        self.told(p)

    def test_a_trade_without_units_is_reported(self):
        p = self.ieb(self.BUY, move(D2, "CPRA", 2, "MSFT CEDEAR", ars=-500))
        self.assertEqual(len(p.trades), 1)
        self.told(p)

    def test_a_transfer_whose_amount_does_not_add_up_is_reported(self):
        for printed, fine in ((15000, True), (150, True), (51000, False)):  # 10 units at 1,500, or per 100
            with self.subTest(printed):
                p = self.ieb(deposits=[[D1, "DETR", 7, None, "MSFT CEDEAR", 10, 1500, 1000, printed, 15]], units=[unit("MSFT CEDEAR", D1, "DETR", 7, 10, 10)])
                self.assertEqual(any("units times its price" in w for w in p.ledger.warnings), not fine)

    def test_each_caucion_gets_its_own_interest(self):
        """Two in pesos that overlap, the last one returned first, and one in dollars."""
        p = self.ieb(self.BUY, *(move(D1, "CCCD", n, "VARIAS", ars=v) for n, v in ((10, -100000), (20, -50000))), move(D1, "CCCD", 30, "VARIAS", usd=-500),
                     move(D3, "CCTE", 11, "VARIAS", ars=105000), move(D2, "CCTE", 21, "VARIAS", ars=51000), move(D2, "CCTE", 31, "VARIAS", usd=502))
        self.assertEqual(sorted((str(i["day"]), round(i["usd"], 2)) for i in p.income), [(D2, 1), (D2, 2), (D3, 5)])

    def test_costs_go_to_the_right_trade_in_its_currency(self):
        p = self.ieb(move("2025-03-03", "CPRA", 1, "MSFT CEDEAR", 10, 1010, -10100), move(D1, "CPRA", 1, "MSFT CEDEAR", 10, 2020, -20200),
                     move(D2, "CPRA", 5, "MSFT CEDEAR", 10, None, None, -100.6),
                     fees=[["2025-03-03", "CPRA", 1, "MSFT", 50, 10000], [D1, "CPRA", 1, "MSFT", 50, 20000], [D2, "CPRA", 5, "MSFT", 0.5, 100]])
        self.assertEqual(sorted(round(t["fee"], 2) for t in p.trades), [0.1, 0.2, 0.6])

    def test_two_accounts_can_repeat_a_voucher_number(self):
        files = [self.ieb_file(D1, D3, name=f"{n}.xlsx", moves=[move(D1, "CPRA", 1, "MSFT CEDEAR", n, 1000, -1000 * n)]) for n in (10, 5)]
        for (path, name), account in zip(files, ("111", "222")):
            wb = openpyxl.load_workbook(path)
            for ws in wb:
                for i, cell in enumerate(["Comitente"] + [account] * (ws.max_row - 1), 1):
                    ws.cell(i, ws.max_column + (i == 1), cell)
            wb.save(path)
        self.assertEqual(len(self.portfolio(files, RATES, {"MSFT": {D1: 1000}}).trades), 2)

    def test_a_reverse_split_keeps_the_cost(self):
        p = self.ieb(self.BUY, units=[unit("MSFT CEDEAR", D2, "DIV", 8, -8, 2)], prices={"MSFT": {D1: 1000, D2: 5000}})
        self.assertAlmostEqual(sum(lot["qty"] for lot in p.lots), 2)
        self.assertAlmostEqual(sum(lot["cost"] for lot in p.lots), 10)

    def test_fund_prices_per_unit_or_per_thousand(self):
        for printed in (5000, 5000000):
            with self.subTest(printed):
                p = self.ieb(move(D1, "LSFW", 1, "Fondo Uno Clase A", 10, 5000, -50000),
                             positions=[[D3, "FONDOS COMUNES DE INVERSION", "Fondo Uno Clase A", 10, printed, 50000, None]])
                self.assertAlmostEqual(p.holdings()[0]["price"], 5)

    def test_a_fund_sold_with_a_hundredth_too_many_units_leaves_nothing_behind(self):
        p = self.ieb(move(D1, "LSFW", 1, "Fondo Uno Clase A", 10.77, 1000, -10770), move(D2, "LRFW", 2, "Fondo Uno Clase A", 10.78, 1000, 10780))
        self.assertEqual((sum(lot["qty"] for lot in p.lots), p.warnings), (0, []))
        self.assertAlmostEqual(p.closed_trades()[0]["proceeds"], 10.78)  # all the cash that came in

    def test_a_holding_moved_in_two_parts_keeps_what_was_paid(self):
        there = self.balanz_file(balanz(10, "2026-01-05", D1, 1000, 1500, out="Transferencia Externa / 9"),
                                 balanz(5, "2026-01-06", D2, 1000, 1500, out="Transferencia Externa / 10"))
        here = self.ieb_file("2026-02-01", D3, deposits=[[D1, "DETR", 7, None, "MSFT CEDEAR", 10, 1500, 1000, 15000, 15], [D2, "DETR", 8, None, "MSFT CEDEAR", 5, 1500, 1000, 7500, 7.5]],
                             units=[unit("MSFT CEDEAR", D1, "DETR", 7, 10, 10), unit("MSFT CEDEAR", D2, "DETR", 8, 5, 15)])
        p = self.portfolio([there, here], RATES, {"MSFT": {D1: 1000}})
        self.assertAlmostEqual(sum(lot["cost"] for lot in p.lots), 15)
        self.assertEqual(p.warnings, [])

    # Balanz
    ROW = balanz(10, "2026-01-05", "2026-02-05", 1000, 1100)

    def balanz(self, *books):
        """Exports given as (header, rows) or (header, rows, open lots)."""
        files = [self.book(f"{i}.xlsx", {"resultados_por_realizado": [head, *rows], **({"resultados_por_lotes_finales": [BALANZ_HEADER, *still[0]]} if still else {})})
                 for i, (head, rows, *still) in enumerate(books)]
        return self.portfolio(files, RATES, {"MSFT": {D1: 1000}})

    def test_overlapping_exports_count_once_however_they_are_written(self):
        dates = list(self.ROW)
        dates[2], dates[3] = datetime(2026, 2, 5), datetime(2026, 1, 5)
        for name, other in (("another order", (BALANZ_HEADER[::-1], [self.ROW[::-1]])), ("one more column", (BALANZ_HEADER + ["New"], [self.ROW + [None]])),
                            ("real dates", (BALANZ_HEADER, [dates]))):
            with self.subTest(name):
                self.assertEqual([(c["qty"], round(c["pnl"], 2)) for c in self.balanz((BALANZ_HEADER, [self.ROW]), other).closed_trades()], [(10, 1)])

    def test_what_was_open_in_an_old_export_and_sold_later_is_one_purchase(self):
        other = balanz(1, "2026-01-02", "2026-01-10", 1000, 1000, ticker="KO")
        p = self.balanz((BALANZ_HEADER, [other], [balanz(10, "2026-01-05", None, 1000, None)]),
                        (BALANZ_HEADER, [other, balanz(6, "2026-01-05", "2026-02-05", 1000, 1100)], [balanz(4, "2026-01-05", None, 1000, None)]))
        self.assertEqual(sum(lot["qty"] for lot in p.lots), 4)
        self.assertEqual(sum(t["qty"] for t in p.trades if t["asset"] == "MSFT" and t["side"] == "Buy"), 10)

    def test_rows_that_cannot_be_read_are_reported(self):
        for column, value in ((3, "05-Jan-2026"), (0, -10), (5, "Euros")):
            with self.subTest(value):
                bad = list(self.ROW)
                bad[column] = value
                self.told(self.balanz((BALANZ_HEADER, [self.ROW, bad])))

    def test_dates_as_numbers_and_other_names_for_the_dollar(self):
        row = list(self.ROW)
        row[3], row[5], row[9] = 46027, "U$S", 1
        trade = self.balanz((BALANZ_HEADER, [row])).closed_trades()[0]
        self.assertEqual((trade["bought"], round(trade["cost"], 2)), (date(2026, 1, 5), 10))

    # Rates and checks
    def test_a_day_with_an_impossible_rate_uses_the_one_before(self):
        rates = [{"fecha": "2026-03-02", "compra": 1000, "venta": 1010}, {"fecha": "2026-03-03", "compra": 800, "venta": 1200}]
        with mock.patch.object(market, "CACHE", self.folder / "m.json"), mock.patch.object(market, "_get", return_value=rates), \
             mock.patch.object(market, "_yahoo", return_value=({}, {}, {})):
            market.update({}, date(2026, 3, 1), held=set())
            self.assertEqual(market.read_cache()["raw"]["fx:mep"], {"2026-03-02": 1005})

    def checked(self, **rows):
        app.STORE.ledger, app.STORE.markets, app.STORE.portfolios = importers.load([self.ieb_file(D1, D3, **rows)]), {}, {}
        self.addCleanup(app.STORE.__init__)
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": RATES, "ba:MSFT": {D1: 1000}}}):
            return {c["name"].split(" of ")[0]: c for c in app.checks(app.STORE.ledger, "ccl", Portfolio(app.STORE.ledger, app.STORE.market("ccl")))}

    def test_checks_notice_what_does_not_match(self):
        good = {"moves": [move(D1, "COBW", 9, ars=30000), move(D1, "CPRA", 1, "MSFT CEDEAR", 10, 1000, -10100)],
                "units": [unit("MSFT CEDEAR", D1, "CPRA", 1, 10, 10)], "fees": [[D1, "CPRA", 1, "MSFT", 100, 10000]],
                "positions": [[D3, "CASH", "PESOS", 19900, 1, 19900, 19.9], [D3, None, "MSFT CEDEAR", 10, 1000, 10000, 10]]}
        self.assertEqual([n for n, c in self.checked(**good).items() if not c["ok"]], [])
        for name, change in {"Units held match IEB's statement": {"positions": [good["positions"][0], [D3, None, "MSFT CEDEAR", 11, 1000, 11000, 11]]},
                             "Cash matches IEB": {"positions": [[D3, "CASH", "PESOS", 15000, 1, 15000, 15], good["positions"][1]]},
                             "Units match IEB after every purchase and sale": {"units": [unit("MSFT CEDEAR", D1, "CPRA", 1, 10, 12)]},
                             "Every purchase and sale has its costs": {"fees": []}}.items():
            with self.subTest(name):
                found = self.checked(**{**good, **change})[name]
                self.assertEqual((found["ok"], found["vital"]), (False, True), found)


class Tickers(Case):
    def test_operations_cover_both_brokers_and_units_left(self):
        moved = balanz(10, "2026-01-05", "2026-02-05", 1000, 1500, out="Transferencia Externa / 9")
        sold = balanz(4, "2026-01-05", "2026-01-20", 1000, 1200)
        ieb = self.ieb_file("2026-02-01", "2026-03-10", deposits=[
            ["2026-02-05", "DETR", 7, None, "MSFT CEDEAR MICROSOFT", 10, 1500, 1000, 15000, 15]],
            units=[["MSFT CEDEAR MICROSOFT", "2026-02-05", "2026-02-05", "DETR", 7, None, 10, 1500, 10]],
            moves=[["2026-03-02", "2026-03-02", "VTAS", 9, "MSFT CEDEAR", 10, 2000, 20000, None, None]])
        files = [self.balanz_file(moved, sold), ieb]
        prices = {"MSFT": {"2026-01-05": 1000, "2026-01-20": 1200, "2026-02-05": 1500, "2026-03-02": 2000}}
        p = self.portfolio(files, {"2026-01-05": 1000, "2026-03-02": 1000}, prices)
        rows = app.operations(p, importers.load(files), "MSFT")
        self.assertEqual([(r["side"], r["broker"], round(r["qty"]), round(r["after"])) for r in rows],
                         [("Buy", "Balanz", 14, 14), ("Sell", "Balanz", 4, 10), ("Moved", "Balanz to IEB", 10, 10), ("Sell", "IEB", 10, 0)])
        self.assertAlmostEqual(rows[-1]["pnl"], 10)  # against the Balanz price
        listed = app.tickers(p, importers.load(files))
        self.assertEqual([(t["key"], t["buys"], t["sells"], round(t["held"])) for t in listed], [("MSFT", 1, 2, 0)])

    def test_long_chart_joins_the_us_price_and_hides_splits(self):
        days = [f"2026-03-{d:02}" for d in range(2, 14)]
        prices = {d: 30000 if d < "2026-03-09" else 10000 for d in days}  # 3 for 1 on the 9th
        file = self.ieb_file("2026-03-02", "2026-03-13", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30000, -300000, None, None]],
            units=[["SPY CEDEAR", "2026-03-10", "2026-03-10", "DIV", 8, None, 20, None, 30]])
        ledger = importers.load([file])
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": {d: 1000 for d in days}, "ba:SPY": prices}}):
            quotes = market.Market(ledger)
        long = {"us": {"2010-01-04": 300, **{d: 600 for d in days}}, "splits": []}
        with mock.patch.object(history, "_stored", return_value=(long, True)):
            chart = history.chart("SPY", ledger.assets["SPY"], quotes)
        self.assertEqual(chart["days"][0], date(2010, 1, 4))
        self.assertAlmostEqual(chart["price"][0], 5)
        self.assertTrue(all(abs(v - 10) < 1e-9 for v in chart["price"][1:]), chart["price"])

    def test_long_chart_ignores_a_us_company_with_the_same_symbol(self):
        days = [f"2026-03-{d:02}" for d in range(2, 14)]
        file = self.ieb_file("2026-03-02", "2026-03-13", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "SPY CEDEAR", 10, 30000, -300000, None, None]])
        ledger = importers.load([file])
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": {d: 1000 for d in days}, "ba:SPY": {d: 30000 for d in days}}}):
            quotes = market.Market(ledger)
        other = {"us": {"2010-01-04": 1, **{d: 5 + 3 * i for i, d in enumerate(days)}}, "splits": []}
        with mock.patch.object(history, "_stored", return_value=(other, True)):
            chart = history.chart("SPY", ledger.assets["SPY"], quotes)
        self.assertEqual(chart["days"][0], date(2026, 3, 2))

    def test_long_chart_has_both_indexes_but_not_a_fund_beside_its_own(self):
        days = [f"2026-03-{d:02}" for d in range(2, 14)]
        ledger = importers.load([self.ieb_file("2026-03-02", "2026-03-13", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", n, f"{k} CEDEAR", 10, 10000, -100000, None, None] for n, k in ((2, "KO"), (3, "SPY"), (4, "QQQ"))])])
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": {d: 1000 for d in days}, **{f"ba:{k}": {d: 10000 + i for i, d in enumerate(days)} for k in ("KO", "SPY", "QQQ")}}}):
            quotes = market.Market(ledger)
        saved = {"^GSPC": {"1975-01-02": 70, "2026-03-02": 7000}, "^NDX": {"1985-10-01": 112, "2026-03-02": 28000}}
        long = {"1975-01-02": 1, "1985-10-01": 4, **{d: 80 for d in days}}
        with mock.patch.object(history, "_stored", side_effect=lambda key, kind: ({"us": saved.get(key, long), "splits": []}, True)):
            charts = {k: history.chart(k, ledger.assets[k], quotes) for k in ("KO", "SPY", "QQQ")}
        self.assertEqual({k: list(c["indexes"]) for k, c in charts.items()}, {"KO": ["S&P 500", "Nasdaq 100"], "SPY": ["Nasdaq 100"], "QQQ": ["S&P 500"]})
        self.assertEqual(charts["KO"]["indexes"]["S&P 500"][:3], [70, 70, 7000])
        self.assertEqual(charts["KO"]["indexes"]["Nasdaq 100"][:3], [None, 112, 28000])  # it didn't exist in 1975


class RepeatedPrices(Case):
    def test_only_a_day_when_far_more_than_usual_repeat_counts(self):
        def market_of(size, still):
            return {f"T{n}": {"2026-03-02": 100 + n, "2026-03-03": 100 + n + (n >= still), "2026-03-04": 200 + n} for n in range(size)}
        marked = lambda size, still: len(market.repeated(market_of(size, still)))
        self.assertEqual([marked(180, n) for n in (24, 59, 60, 180)], [0, 0, 60, 180])  # a third of a whole market
        self.assertEqual([marked(5, n) for n in (1, 3, 4, 5)], [0, 0, 4, 5])
        self.assertEqual([marked(n, n) for n in (1, 2, 3)], [0, 0, 3])  # one or two can't tell
        self.assertEqual({d for _, d in market.repeated(market_of(180, 90))}, {"2026-03-03"})

    def test_the_other_sources_take_over_that_day(self):
        """Yahoo repeats the 3rd's prices on the 4th. data912 has KO's real one; the others follow the US share."""
        days, names = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05"], ("KO", "MSFT", "JPM")
        ledger = importers.load([self.ieb_file("2026-03-02", "2026-03-05", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", n, f"{k} CEDEAR", 10, 10000, -100000, None, None] for n, k in enumerate(names, 2)])])
        raw = {"fx:ccl": {d: 1000 for d in days}, "d912:KO": dict(zip(days, (10000, 10100, 10450, 10600)))}
        for k in names:
            raw[f"ba:{k}"], raw[f"us:{k}"] = dict(zip(days, (10000, 10100, 10100, 10600))), dict(zip(days, (100, 101, 104, 106)))
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            quotes = market.Market(ledger)
        price = lambda k: [round(quotes.prices[k].at(date.fromisoformat(d))) for d in days]
        self.assertEqual(price("KO"), [10000, 10100, 10450, 10600])
        self.assertEqual(price("MSFT"), [10000, 10100, 10400, 10600])
        self.assertEqual(raw["ba:KO"]["2026-03-04"], 10100)  # what was downloaded stays as it is


class Hindsight(Case):
    def sold(self, raw):
        """MSFT bought on the 2nd at $10 and sold on the 4th at $12."""
        file = self.ieb_file("2026-03-02", "2026-03-05", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "MSFT CEDEAR", 10, 10000, -100000, None, None],
            ["2026-03-04", "2026-03-04", "VTAS", 3, "MSFT CEDEAR", 10, 12000, 120000, None, None]])
        ledger = importers.load([file])
        days = [f"2026-03-{d:02}" for d in range(2, 11)]
        with mock.patch.object(market, "read_cache", return_value={"raw": {"fx:ccl": {d: 1000 for d in days}, **raw}}):
            p = Portfolio(ledger, market.Market(ledger))
        return p, p.with_hindsight(p.closed_trades())

    def test_a_split_after_the_sale_is_not_a_crash(self):
        # 2 for 1 on the 9th, which no broker file mentions, and a price that didn't really move
        prices = {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-06": 12000, "2026-03-09": 6000, "2026-03-10": 6000}
        _, (sale,) = self.sold({"ba:MSFT": prices, "split:ba:MSFT": {"2026-03-09": 2}})
        self.assertAlmostEqual(sale["worth"], 120)
        self.assertAlmostEqual(sale["saved"], 0)
        self.assertAlmostEqual(sale["units_now"], 20)

    def test_an_unlisted_ratio_change_gives_no_verdict(self):
        prices = {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-06": 12000, "2026-03-09": 6000, "2026-03-10": 6000}
        us = {"2026-03-02": 300, "2026-03-04": 360, "2026-03-10": 360}
        _, (sale,) = self.sold({"ba:MSFT": prices, "us:MSFT": us})
        self.assertIsNone(sale["worth"])
        self.assertIsNone(sale["saved"])

    def test_same_dollars_in_the_index_until_the_sale(self):
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-10": 12000},
                          "bench:SPY": {"2026-03-02": 500, "2026-03-04": 550, "2026-03-10": 5000}})
        self.assertAlmostEqual(p.in_the_index()["MSFT"], 10)  # 10% on $100; what came later doesn't count

    def test_never_selling_keeps_only_what_new_money_bought(self):
        """MSFT for $100, sold for $120, and $150 of KO two days later: $30 of it is new, a fifth of the units.
        MSFT splits after the sale. The money market fund the cash waited in isn't trading."""
        trade = lambda day, code, n, what, qty, pesos: [day, day, code, n, what, qty, abs(pesos) / qty, pesos, None, None]
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[trade("2026-03-02", "CPRA", 1, "MSFT CEDEAR", 10, -100000), trade("2026-03-04", "VTAS", 2, "MSFT CEDEAR", 10, 120000),
            trade("2026-03-06", "CPRA", 3, "KO CEDEAR", 15, -150000), ["2026-03-02", "2026-03-02", "COBW", 4, None, None, None, 200000, None, None]])
        ledger = importers.load([file])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "ba:MSFT": {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-06": 13000, "2026-03-09": 6500, "2026-03-10": 7000},
               "split:ba:MSFT": {"2026-03-09": 2}, "ba:KO": {"2026-03-02": 9000, "2026-03-06": 10000, "2026-03-10": 11000}}
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            p = Portfolio(ledger, market.Market(ledger))
        r = p.never_sold()
        self.assertAlmostEqual(r["made"], 20 + 15)
        self.assertAlmostEqual(r["kept"], (140 - 100) + 3)
        self.assertEqual([(h["asset"], round(h["units"], 6), round(h["paid"], 6)) for h in r["holdings"]], [("MSFT", 20, 100), ("KO", 3, 30)])
        since = p.never_sold(date(2026, 3, 4))  # it starts from what was held the day before
        self.assertAlmostEqual(since["made"], 20 + 15)
        self.assertAlmostEqual(since["kept"], (140 - 100) + 3)
        self.assertIsNone(p.never_sold(date(2026, 3, 5)))  # nothing sold since then

    def test_next_report_skips_the_days_gone_by(self):
        soon, later = (date.today() + timedelta(days=n) for n in (0, 90))
        p, _ = self.sold({"reports": {"MSFT": [["2020-01-29", "after"], [soon.isoformat(), "after"], [later.isoformat(), "around"]], "KO": [["2020-02-10", ""]]}})
        self.assertEqual(p.market.next_report("MSFT"), {"day": soon.isoformat(), "when": "after"})
        self.assertIsNone(p.market.next_report("KO"))
        self.assertIsNone(p.market.next_report("SPY"))

    def test_index_never_sold_takes_only_new_money(self):
        """$100 in, sold for $120, then $150 in: only $30 of it is new."""
        trade = lambda day, code, n, pesos: [day, day, code, n, "MSFT CEDEAR", 10, abs(pesos) / 10, pesos, None, None]
        file = self.ieb_file("2026-03-02", "2026-03-10", moves=[trade("2026-03-02", "CPRA", 1, -100000), trade("2026-03-04", "VTAS", 2, 120000), trade("2026-03-06", "CPRA", 3, -150000),
            ["2026-03-02", "2026-03-02", "COBW", 4, None, None, None, 200000, None, None]])
        ledger = importers.load([file])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "ba:MSFT": {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-06": 15000, "2026-03-10": 16000},
               "bench:SPY": {"2026-03-02": 500, "2026-03-04": 400, "2026-03-06": 500, "2026-03-10": 600}}
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            view = lambda **o: Portfolio(ledger, market.Market(ledger), **o).performance()
            r, shares_only = view(), view(scope="equity")
        self.assertAlmostEqual(r["benchmarks"]["S&P 500"]["kept"], 26)  # 0.26 shares at 600, for $130
        self.assertAlmostEqual(r["benchmarks"]["S&P 500"]["profit"], -10)
        self.assertAlmostEqual(r["profit"], 30)
        self.assertAlmostEqual(r["put_in"], 200)  # what was deposited: worth 230 now
        self.assertIsNone(shares_only["put_in"])

    def test_movers_add_up_to_the_day(self):
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 11000, "2026-03-03": 11500, "2026-03-04": 12500, "2026-03-10": 12500}})
        gains = p.performance()["gains"]
        self.assertEqual([round(g, 6) for g in gains[:3]], [10, 5, 5])  # bought at 10, closes at 11 and 11.5, sold at 12
        for day, gain in zip(p.days, gains):
            self.assertAlmostEqual(sum(m["gain"] for m in p.movers(day)), gain)
        self.assertAlmostEqual(p.movers(p.days[1])[0]["change"], 11.5 / 11 - 1)
        self.addCleanup(app.STORE.__init__)  # Overview opens with those of the last day, the same as selecting it in the calendar
        app.STORE.ledger, app.STORE.markets, app.STORE.portfolios = p.ledger, {"ccl": p.market}, {}
        with mock.patch.object(app.STORE, "files", return_value=[]):
            last = app.state({})["day"]
        self.assertEqual(last["movers"], app.day_detail({"day": last["date"].isoformat()})["movers"])
        self.assertAlmostEqual(sum(m["gain"] for m in last["movers"]), last["gain"])

    def test_us_share_move_skips_splits_and_days_without_a_quote(self):
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10000, "2026-03-04": 12000, "2026-03-10": 12000},
                          "us:MSFT": {"2026-03-02": 300, "2026-03-03": 306, "2026-03-05": 153}, "split:us:MSFT": {"2026-03-05": 2}})
        day = lambda n: p.movers(date(2026, 3, n))[0]["us"]
        self.assertAlmostEqual(day(3), 0.02)
        self.assertIsNone(day(4))  # closed in the US
        self.assertAlmostEqual(p.market.us_move("MSFT", date(2026, 3, 4), date(2026, 3, 5)), 0)

    def test_us_close_is_in_todays_shares_and_says_its_day(self):
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10000, "2026-03-10": 12000},
                          "us:MSFT": {"2026-03-02": 300, "2026-03-04": 310, "2026-03-05": 160}, "split:us:MSFT": {"2026-03-05": 2}})
        close = lambda n: p.market.us_close("MSFT", date(2026, 3, n))
        self.assertEqual(close(2), {"price": 150, "day": date(2026, 3, 2)})
        self.assertEqual(close(3), {"price": 150, "day": date(2026, 3, 2)})  # shut in the US
        self.assertEqual(close(5), {"price": 160, "day": date(2026, 3, 5)})
        self.assertIsNone(close(1))

    def test_us_share_at_the_moment_of_a_trade(self):
        hour = lambda n, first, last: (n * 3600, first, min(first, last), max(first, last), last)
        # The CEDEAR moves with the share all day, 100 pesos to the dollar; US hours start at half past
        local = [hour(11, 9900, 10000), hour(12, 10000, 10200), hour(13, 10200, 10400), hour(14, 10400, 10300)]
        us = [hour(11.5, 99, 101), hour(12.5, 101, 103), hour(13.5, 103, 105), hour(14.5, 104, 102)]
        found = moments.link(us, local)
        self.assertEqual([round(x, 4) for x in found], [0.01, 9900, 10400])
        self.assertAlmostEqual(moments.us_price(found, 10250), 102.5)
        self.assertIsNone(moments.us_price(found, 12000))  # never at that price that day
        self.assertIsNone(moments.link(us[:1], local))     # too few hours to tell
        self.assertIsNone(moments.us_price(None, 10250))

        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10000, "2026-03-10": 12000},
                          "us:MSFT": {"2026-03-02": 300, "2026-03-04": 310, "2026-03-05": 160}, "split:us:MSFT": {"2026-03-05": 2}})
        buy, sale = app.operations(p, p.ledger, "MSFT", {"2026-03-02": [0.029, 9800, 10100], "2026-03-04": None})
        self.assertAlmostEqual(buy["us"]["then"], 145)  # 290 dollars that day, 2 for 1 since
        self.assertEqual((buy["us"]["price"], sale["us"]["then"], sale["us"]["price"]), (150, None, 155))

    def test_average_cost_on_a_past_day(self):
        file = self.ieb_file("2026-03-02", "2026-03-12", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "MSFT CEDEAR", 10, 10000, -100000, None, None],
            ["2026-03-04", "2026-03-04", "CPRA", 3, "MSFT CEDEAR", 10, 20000, -200000, None, None],
            ["2026-03-06", "2026-03-06", "VTAS", 4, "MSFT CEDEAR", 10, 20000, 200000, None, None],
            ["2026-03-11", "2026-03-11", "VTAS", 5, "MSFT CEDEAR", 10, 20000, 200000, None, None]])
        p = self.portfolio([file], {"2026-03-02": 1000}, {"MSFT": {"2026-03-02": 10000, "2026-03-06": 20000}})
        rows = app.averages(p, "MSFT")
        self.assertEqual([(r["day"].day, round(r["units"]), r["average"] and round(r["average"], 6)) for r in rows],
                         [(2, 10, 10), (4, 20, 15), (6, 10, 20), (11, 0, None)])  # the oldest are sold first
        # Bought at 10, then 2 for 1 on the 9th: 5 in today's units, though 10 were held
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10000, "2026-03-09": 5000}, "split:ba:MSFT": {"2026-03-09": 2}})
        first = app.averages(p, "MSFT")[0]
        self.assertEqual((round(first["units"]), round(first["average"], 6)), (10, 5))

    def test_official_close_wins_even_if_another_source_fits_more_trades(self):
        p, _ = self.sold({"ba:MSFT": {"2026-03-02": 10100, "2026-03-03": 11000, "2026-03-10": 13000},
                          "d912:MSFT": {"2026-03-02": 10000, "2026-03-03": 11300, "2026-03-04": 12000, "2026-03-10": 13100}})
        price = lambda n: p.market.price_usd("MSFT", "ARS", date(2026, 3, n))
        self.assertAlmostEqual(price(3), 11)
        self.assertAlmostEqual(price(4), 12)  # only the other source has this day

    def test_last_close_is_used_before_its_daily_bar_exists(self):
        bar = lambda d: int(datetime(2026, 3, d, 14, 30, tzinfo=timezone.utc).timestamp())
        answer = {"chart": {"result": [{"timestamp": [bar(2), bar(3)], "indicators": {"quote": [{"close": [100, None]}], "adjclose": [{"adjclose": [99, None]}]},
                                        "meta": {"regularMarketPrice": 102, "regularMarketTime": bar(3) + 23400}}]}}
        with mock.patch.object(market, "_get", return_value=answer):
            prices, total, _ = market._yahoo("MSFT", date(2026, 3, 1))
        self.assertEqual(prices, {"2026-03-02": 100, "2026-03-03": 102})
        self.assertEqual(total, {"2026-03-02": 99, "2026-03-03": 102})

    def test_sold_stocks_keep_getting_prices_but_sold_bonds_do_not(self):
        asked = []
        old = {"since": "2026-01-01", "raw": {"split:ba:MSFT": {}, "split:us:MSFT": {}}, "stamps": {
            k: "2026-01-05T00:00:00+00:00" for k in ("ba:MSFT", "us:MSFT", "d912:MSFT", "d912:AL30")}}
        assets = {"MSFT": {"type": importers.CEDEAR}, "AL30": {"type": importers.BOND}}
        with mock.patch.object(market, "read_cache", return_value=old), mock.patch.object(market, "CACHE", self.folder / "m.json"), \
             mock.patch.object(market, "_get", return_value=[]), \
             mock.patch.object(market, "_yahoo", side_effect=lambda s, since: asked.append(s) or ({}, {}, {})), \
             mock.patch.object(market, "_data912", side_effect=lambda kind, s, since: asked.append(s) or {}):
            market.update(assets, date(2026, 2, 1), held=set())
        self.assertEqual(sorted(asked), ["MSFT", "MSFT", "MSFT.BA", "QQQ", "SPY"])


class Returns(Case):
    def test_gain_on_a_constant_holding(self):
        days = [date(2026, 1, 5) + timedelta(days=i) for i in range(60)]
        prices = {d.isoformat(): 1000 + 10 * i for i, d in enumerate(days)}
        file = self.balanz_file(balanz(10, days[0].isoformat(), days[-1].isoformat(), 1000, 1590))
        r = self.portfolio([file], {days[0].isoformat(): 1000}, {"MSFT": prices}).performance()
        self.assertAlmostEqual(r["twr"], 0.59, places=6)
        self.assertAlmostEqual(r["profit"], 5.9)
        self.assertIsNone(r["annualised"])  # two months say nothing about a year

    def test_cagr_is_the_return_per_year_for_you_and_the_index(self):
        first, last = date(2024, 1, 2), date(2026, 1, 2)
        ledger = importers.load([self.balanz_file(balanz(10, first.isoformat(), last.isoformat(), 1000, 1440))])
        raw = {"fx:ccl": {first.isoformat(): 1000}, "ba:MSFT": {first.isoformat(): 1000, last.isoformat(): 1440},
               "bench:SPY": {first.isoformat(): 500, last.isoformat(): 605}}
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            r = Portfolio(ledger, market.Market(ledger)).performance()
        self.assertAlmostEqual(r["annualised"], 0.2, places=3)  # 44% in two years
        self.assertAlmostEqual(r["benchmarks"]["S&P 500"]["annualised"], 0.1, places=3)  # 21%

    def test_closed_trades_count_everything_but_win_rate_leaves_out_cash_moves(self):
        row = lambda kind, held, cost, proceeds: {"type": kind, "bought": date(2025, 1, 1), "sold": date(2025, 1, 1 + held), "held_days": held, "cost": cost, "proceeds": proceeds, "pnl": proceeds - cost}
        stats = trade_stats([row("CEDEAR", 9, 100, 130), row("Bond", 5, 50, 40), row("Bond", 0, 700, 690), row("Fund", 9, 900, 901)])
        self.assertEqual((stats["sales"], stats["cost"], stats["proceeds"], stats["realised"]), (4, 1750, 1761, 11))
        self.assertEqual((stats["count"], stats["wins"], stats["win_rate"]), (2, 1, 0.5))
        self.assertIsNone(trade_stats([row("Fund", 9, 900, 901)])["win_rate"])

    def bond(self, *moves, units=(), positions=(), raw=None):
        """AL30 bought at IEB for 800 pesos each, with the dollar at 1000, and whatever comes next."""
        file = self.ieb_file("2026-03-02", "2026-03-31", positions=positions, units=units, moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 1, "AL30 BONO REP. ARGENTINA USD", 1000, 80000, -800000, None, None], *moves])
        ledger = importers.load([file])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "bench:SPY": {"2026-03-02": 1, "2026-03-20": 1}, **(raw or {})}
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            return ledger, Portfolio(ledger, market.Market(ledger))

    def test_bond_bought_at_ieb_follows_its_market_price(self):
        ledger, p = self.bond(raw={"d912:AL30": {"2026-03-02": 80500, "2026-03-20": 90000}})
        self.assertEqual(ledger.assets["AL30"]["type"], "Bond")
        self.assertAlmostEqual(p.total[-1], 900, places=6)
        self.assertEqual(ledger.warnings, [])

    def test_bond_without_history_uses_todays_price(self):
        _, p = self.bond(raw={"live:AL30": {"2026-03-20": 88000}})
        self.assertAlmostEqual(p.total[-1], 880, places=6)

    def test_statement_price_per_100_is_not_taken_for_one_unit(self):
        ledger, p = self.bond(positions=[["2026-03-20", None, "AL30 BONO REP. ARGENTINA USD", 1000, 85000, 850000, 850]])
        self.assertAlmostEqual(p.total[-1], 850, places=6)

    def test_coupon_with_a_code_never_seen_counts_as_income(self):
        pesos = ["2026-03-10", "2026-03-10", "RTA", 7, "AL30 BONO REP. ARGENTINA USD", 0, 0, 20000, None, None]
        ledger, p = self.bond(pesos)
        self.assertEqual([(i["asset"], round(i["usd"], 6), i["label"]) for i in p.income], [("AL30", 20, "Coupon")])
        self.assertEqual(len(ledger.warnings), 1)

    def test_coupon_paid_in_dollars_is_counted_once(self):
        dollars = ["DOLARUSA", "2026-03-10", "2026-03-10", "RTA", 7, "", 25, 0, 25]
        for moves in ([["2026-03-10", "2026-03-10", "RTA", 7, "AL30 BONO REP. ARGENTINA USD", 0, 0, None, 25, None]],
                      [["2026-03-10", "2026-03-10", "RTA", 7, "AL30 BONO REP. ARGENTINA USD", 0, 0, -1000, None, None]], []):
            ledger, p = self.bond(*moves, units=[dollars])
            self.assertAlmostEqual(sum(i["usd"] for i in p.income), 25, places=6)
            self.assertTrue(ledger.warnings)

    def test_bond_that_matures_is_sold_for_what_it_paid(self):
        ledger, p = self.bond(["2026-03-20", "2026-03-20", "VENC", 9, "AL30 BONO REP. ARGENTINA USD", 1000, 0, 1000000, None, None],
                              units=[["AL30 BONO REP. ARGENTINA USD", "2026-03-20", "2026-03-20", "VENC", 9, "", -1000, 0, 0]])
        self.assertEqual([(t["asset"], round(t["pnl"], 6)) for t in p.closed_trades()], [("AL30", 200)])
        self.assertEqual((p.lots, len(ledger.warnings)), ([], 1))

    def test_kinds_are_told_apart_by_ieb_names(self):
        ledger = importers.Ledger()
        kind = lambda name: ledger.assets[importers._ieb_asset(ledger, name, False)]["type"]
        self.assertEqual([kind(n) for n in ("S29E7 LETRA DEL TESORO", "YMCXO O.N. YPF CL. 18", "ZZZ1 CEDEAR ON HOLDING", "GGAL GRUPO FINANCIERO", "ZZZ2 ALGO NUEVO")],
                         ["Bond", "Bond", "CEDEAR", "Argentine stock", "Other"])

    def test_live_bond_price_is_found_in_any_list_and_never_on_a_weekend(self):
        lists = {"arg_bonds": [], "arg_notes": [{"symbol": "S29E7", "c": 108.9}], "arg_corp": []}
        with mock.patch.object(market, "_get", side_effect=lambda url: lists[url.rsplit("/", 1)[1]]):
            (day, price), = market._live("S29E7").items()
            self.assertEqual(market._live("NOPE"), {})
        self.assertEqual(price, 108.9)
        self.assertLess(date.fromisoformat(day).weekday(), 5)

    def test_xirr(self):
        self.assertAlmostEqual(xirr([(date(2025, 1, 1), -100), (date(2026, 1, 1), 110)]), 0.10, places=3)

    def test_us_break_even_is_where_the_holding_is_worth_its_cost(self):
        file = self.ieb_file("2026-03-02", "2026-03-04", moves=[
            ["2026-03-02", "2026-03-02", "CPRA", 2, "MSFT CEDEAR", 10, 12000, -120000, None, None],
            ["2026-03-02", "2026-03-02", "CPRA", 3, "GGAL", 10, 5000, -50000, None, None]])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "ba:MSFT": {"2026-03-02": 12000, "2026-03-04": 10000}, "us:MSFT": {"2026-03-02": 360, "2026-03-04": 300}}
        ledger = importers.load([file])
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            rows = {h["key"]: h for h in Portfolio(ledger, market.Market(ledger)).holdings()}
        self.assertEqual((rows["MSFT"]["us"]["price"], round(rows["MSFT"]["us"]["breakeven"], 6)), (300, 360))
        self.assertIsNone(rows["GGAL"]["us"])

    def test_a_day_without_quotes_does_not_depend_on_your_trades(self):
        # Bought 4% above the close: the day the local market is shut still follows the closes
        file = self.ieb_file("2026-03-02", "2026-03-06", moves=[["2026-03-02", "2026-03-02", "CPRA", 2, "MSFT CEDEAR", 10, 10400, -104000, None, None]])
        raw = {"fx:ccl": {"2026-03-02": 1000}, "ba:MSFT": {f"2026-03-{d:02}": 10000 for d in (2, 3, 4, 6)},
               "us:MSFT": {f"2026-03-{d:02}": 300 for d in (2, 3, 4, 5, 6)}}
        ledger = importers.load([file])
        with mock.patch.object(market, "read_cache", return_value={"raw": raw}):
            quotes = market.Market(ledger)
        self.assertAlmostEqual(quotes.price_usd("MSFT", "ARS", date(2026, 3, 5)), 10)

    def test_a_renamed_fund_is_one_fund(self):
        buy = lambda name: ["2026-03-02", "2026-03-02", "LSFW", 2, name, 100, 1000, -100, None, None]
        old = self.ieb_file("2026-03-01", "2026-03-04", name="old.xlsx", moves=[buy("Old name")],
                            positions=[["2026-03-04", "FONDOS COMUNES", "Old name", 100, 1000, 100, 0.1]])
        new = self.ieb_file("2026-03-01", "2026-03-10", name="new.xlsx", moves=[
            buy("New name"), ["2026-03-09", "2026-03-09", "LRFW", 3, "New name", -100, 1100, 110, None, None]])
        ledger = importers.load([new, old])
        self.assertEqual(list(ledger.assets), ["New name"])
        self.assertEqual([t.kind for t in ledger.txns], ["buy", "sell"])

    def converter(self, answer):
        """A stand-in for ieb-converter that gives this answer."""
        path = self.folder / "convert.py"
        path.write_text(answer, encoding="utf-8")
        return mock.patch.multiple(app, CONVERTER=path, IMPORTS=self.folder / "imports")

    def test_pdf_goes_through_the_converter(self):
        path, _ = self.ieb_file("2026-03-01", "2026-03-04")
        script = f"""import base64, json, sys
name = json.load(sys.stdin)["files"][0]["name"]
checks = [{{"name": "Cash", "ok": name != "bad.pdf", "detail": ""}}]
print(json.dumps({{"files": [{{"file": name, "checks": checks}}], "xlsx": base64.b64encode(open({str(path)!r}, "rb").read()).decode()}}))"""
        with self.converter(script):
            store = app.Store()
            self.assertIn("matches all", store.add("march.PDF", b"%PDF-1"))
            self.assertIn("already imported", store.add("march.PDF", b"%PDF-1"))
            self.assertIn("don't match: Cash", store.add("bad.pdf", b"%PDF-2"))
            self.assertEqual(sorted(store.label(p) for p in store.files()), ["bad.pdf", "march.PDF"])

    def test_pdf_problems_leave_nothing_behind(self):
        for script, message in (('print(\'{"files": [{"error": "Not a statement."}]}\')', "Not a statement"), ("import nothing_like_this", "run.bat")):
            with self.converter(script), mock.patch("sys.stderr"), self.assertRaisesRegex(importers.ImportProblem, message):
                app.Store().add("x.pdf", b"%PDF-1")
        self.assertFalse(list((self.folder / "imports").glob("*")))

    def test_the_real_converter_answers_the_tracker(self):
        with self.assertRaisesRegex(importers.ImportProblem, "Couldn't read this PDF"):
            app.convert_pdf("x.pdf", b"%PDF-1.4 not really")

    def test_unknown_workbook_is_refused(self):
        with self.assertRaises(importers.ImportProblem):
            importers.load([self.book("other.xlsx", {"Sheet": [["a"]]})])


if __name__ == "__main__":
    unittest.main()
