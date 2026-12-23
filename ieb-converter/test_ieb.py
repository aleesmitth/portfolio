import io
import unittest
from datetime import date
from decimal import Decimal as D

import openpyxl

import ieb_parser as p
import workbook


def statement(file, desde, hasta, movements, saldo_final):
    st = p.Statement(file=file, comitente="1", desde=desde, hasta=hasta)
    st.rows[p.DETALLE] = movements
    st.rows[p.SALDOS] = [[desde, "Saldo inicial", D(0), D(0), D(0), 0],
                         [hasta, "Saldo", saldo_final, D(0), D(0), len(movements)]]
    return st


def movement(day, number, pesos):
    return [day, day, "COBW", number, None, None, None, D(pesos), None, None]


class Numbers(unittest.TestCase):
    def test_ieb_format(self):
        self.assertEqual(p.to_number("1,234,567.00"), D("1234567.00"))
        self.assertEqual(p.to_number("4,321.50-"), D("-4321.50"))
        self.assertIsNone(p.to_number(" "))
        with self.assertRaises(ValueError):
            p.to_number("12 34")


class Checks(unittest.TestCase):
    def test_balance_mismatch_is_reported(self):
        day = date(2026, 1, 5)
        for saldo, expected in ((D(100), True), (D(90), False)):
            st = statement("a", date(2026, 1, 1), day, [movement(day, 1, 100)], saldo)
            p._reconcile(st, [])
            self.assertEqual(st.checks[0][1], expected)


class Merge(unittest.TestCase):
    def test_overlap_is_kept_once_and_gaps_are_reported(self):
        a = statement("a", date(2026, 1, 1), date(2026, 1, 31),
                      [movement(date(2026, 1, 5), 1, 100), movement(date(2026, 1, 20), 2, 50)], D(150))
        b = statement("b", date(2026, 1, 15), date(2026, 2, 15),
                      [movement(date(2026, 1, 20), 2, 50), movement(date(2026, 2, 3), 3, 10)], D(60))
        c = statement("c", date(2026, 3, 1), date(2026, 3, 31), [movement(date(2026, 3, 2), 4, 5)], D(5))
        rows, repeated, warnings = p.merge([c, b, a])
        self.assertEqual([r[3] for r in rows[p.DETALLE]], [1, 2, 3, 4])
        self.assertEqual(repeated, 1)
        self.assertEqual(len(warnings), 1)
        self.assertIn("16/02/2026 to 28/02/2026", warnings[0])


    def test_renamed_security_is_the_same_movement(self):
        day = date(2026, 1, 5)
        old, new = movement(day, 1, 100), movement(day, 1, 100)
        old[4], new[4] = "Old fund name", "New fund name"
        a = statement("a", date(2026, 1, 1), date(2026, 1, 31), [old], D(100))
        b = statement("b", date(2026, 1, 1), date(2026, 2, 28), [new], D(100))
        rows, _, _ = p.merge([b, a])
        self.assertEqual([r[4] for r in rows[p.DETALLE]], ["New fund name"])


class Excel(unittest.TestCase):
    def test_tracker_layout(self):
        day = date(2026, 1, 5)
        st = statement("a", day, day, [movement(day, 1, 100)], D(100))
        sheets, _, _ = workbook.build_sheets([st])
        wb = openpyxl.load_workbook(io.BytesIO(workbook.write_xlsx(sheets)))
        self.assertIn("IEB_INCREMENTOSDECREMENTOS_DE_L", wb.sheetnames)
        ws = wb["IEB_DETALLE_DE_MOVIMIENTOS"]
        self.assertEqual([c.value for c in ws[2]][2:8], ["COBW", 1, None, None, None, 100])
        self.assertEqual(ws["A2"].number_format, "dd/mm/yyyy")


if __name__ == "__main__":
    unittest.main()
