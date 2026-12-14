"""Carry-forward of unpaid leave approved after the previous payslip was generated."""

import json
from datetime import date
from unittest.mock import patch

from django.test import TestCase

from horilla.testkit import make_company, make_employee
from horilla.testkit.factories import make_payslip
from payroll.methods.methods import (
    PAYROLL_CALC_VERSION,
    apply_previous_period_leave_adjustment,
    get_previous_period_leave_adjustment,
)

COMPUTE = "payroll.methods.methods.compute_salary_on_period"


class PreviousPeriodLeaveAdjustmentTests(TestCase):
    def setUp(self):
        company = make_company("Adjustment Co")
        self.employee = make_employee(company=company, email="adjust@test.horilla")
        self.current_start = date(2024, 2, 1)

    def _previous_payslip(self, **pay_head_data):
        payslip = make_payslip(
            employee=self.employee,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
        )
        payslip.pay_head_data = {"calc_version": PAYROLL_CALC_VERSION, **pay_head_data}
        payslip.save()
        return payslip

    def test_no_previous_payslip(self):
        self.assertIsNone(
            get_previous_period_leave_adjustment(self.employee, self.current_start)
        )

    @patch(COMPUTE)
    def test_payslip_from_before_the_upgrade_is_skipped(self, compute):
        # v1 payslips carry no attendance_summary_used key; recomputing them
        # with v2's calculation would charge the difference as unpaid leave.
        payslip = self._previous_payslip(loss_of_pay=0, unpaid_days=0)
        payslip.pay_head_data = {"loss_of_pay": 0, "unpaid_days": 0}
        payslip.save()
        self.assertIsNone(
            get_previous_period_leave_adjustment(self.employee, self.current_start)
        )
        compute.assert_not_called()

    @patch(COMPUTE, return_value={"loss_of_pay": 1500.0, "unpaid_days": 1.5})
    def test_late_unpaid_leave_is_charged(self, compute):
        self._previous_payslip(
            loss_of_pay=500.0, unpaid_days=0.5, attendance_summary_used=False
        )
        adjustment = get_previous_period_leave_adjustment(
            self.employee, self.current_start
        )
        self.assertEqual(
            adjustment,
            {"title": "Leave Adjustment (Jan 2024) - 1.0 day(s)", "amount": 1000.0},
        )
        self.assertIsNone(compute.call_args.kwargs["month_summary"])

    @patch(COMPUTE, return_value={"loss_of_pay": 500.0, "unpaid_days": 0.5})
    def test_no_change_means_no_adjustment(self, compute):
        self._previous_payslip(
            loss_of_pay=500.0, unpaid_days=0.5, attendance_summary_used=False
        )
        self.assertIsNone(
            get_previous_period_leave_adjustment(self.employee, self.current_start)
        )

    @patch(COMPUTE, return_value={"loss_of_pay": 0.0, "unpaid_days": 0})
    def test_refund_is_not_issued(self, compute):
        self._previous_payslip(
            loss_of_pay=500.0, unpaid_days=0.5, attendance_summary_used=False
        )
        self.assertIsNone(
            get_previous_period_leave_adjustment(self.employee, self.current_start)
        )

    @patch(COMPUTE, return_value={"loss_of_pay": 800.0, "unpaid_days": 2})
    def test_bulk_payslip_is_recomputed_with_the_attendance_summary(self, compute):
        self._previous_payslip(
            loss_of_pay=400.0, unpaid_days=1, attendance_summary_used=True
        )
        row = {"employee": self.employee, "absent": 1, "unpaid_leave": 1}
        with patch(
            "attendance.views.summary.build_monthly_summary",
            return_value=([row], 22, {}),
        ) as summary:
            adjustment = get_previous_period_leave_adjustment(
                self.employee, self.current_start
            )
        summary.assert_called_once()
        self.assertIs(compute.call_args.kwargs["month_summary"], row)
        self.assertEqual(adjustment["amount"], 400.0)

    @patch(COMPUTE, return_value={"loss_of_pay": 800.0, "unpaid_days": 2})
    def test_payslip_from_before_horilla_2_5_is_not_recomputed(self, compute):
        # Made with calc_version 2 on Horilla 2.1.8. 2.5.0's attendance summary
        # counts short hours and missing punches differently, and that
        # difference must not be charged as late leave.
        self._previous_payslip(
            loss_of_pay=400.0,
            unpaid_days=1,
            attendance_summary_used=True,
            calc_version=2,
        )
        self.assertIsNone(
            get_previous_period_leave_adjustment(self.employee, self.current_start)
        )
        compute.assert_not_called()

    @patch(COMPUTE, return_value={"loss_of_pay": 12000.0, "unpaid_days": 31})
    def test_unresolved_conflicts_skip_the_adjustment(self, compute):
        # Until the conflicts are resolved the recalculation counts every day
        # as unpaid, which would charge the whole month.
        self._previous_payslip(
            loss_of_pay=0.0, unpaid_days=0, attendance_summary_used=True
        )
        row = {"employee": self.employee, "absent": 0, "unresolved_conflicts": 2}
        with patch(
            "attendance.views.summary.build_monthly_summary",
            return_value=([row], 22, {}),
        ):
            self.assertIsNone(
                get_previous_period_leave_adjustment(self.employee, self.current_start)
            )
        compute.assert_not_called()


class LeaveAdjustmentAcrossFormulaChangeTests(TestCase):
    """
    The adjustment compares unpaid days, so a formula change is never charged.
    A payslip made with an older calculation is not recomputed at all, and a
    current one is charged at the rate it stored.
    """

    def setUp(self):
        company = make_company("Formula Co")
        self.employee = make_employee(company=company, email="formula@test.horilla")
        self.current_start = date(2026, 11, 1)

    def _previous(self, **pay_head_data):
        payslip = make_payslip(
            employee=self.employee,
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 31),
        )
        payslip.pay_head_data = {"attendance_summary_used": False, **pay_head_data}
        payslip.save()
        return payslip

    def _adjustment(self):
        return get_previous_period_leave_adjustment(self.employee, self.current_start)

    @patch(
        COMPUTE,
        return_value={"loss_of_pay": 1200.0, "unpaid_days": 1, "daily_rate": 1200.0},
    )
    def test_old_formula_without_late_leave_is_not_charged(self, _compute):
        # Old summary formula: salary / 31. Same day count today -> nothing.
        self._previous(loss_of_pay=36500 / 31, unpaid_days=1)
        self.assertIsNone(self._adjustment())

    @patch(
        COMPUTE,
        return_value={"loss_of_pay": 2400.0, "unpaid_days": 2, "daily_rate": 1200.0},
    )
    def test_late_day_on_old_payslip_is_not_charged(self, compute):
        # Old fallback formula (salary / 30): never recomputed.
        self._previous(loss_of_pay=36500 / 30, unpaid_days=1)
        self.assertIsNone(self._adjustment())
        compute.assert_not_called()

    @patch(
        COMPUTE,
        return_value={"loss_of_pay": 1200.0, "unpaid_days": 1, "daily_rate": 1200.0},
    )
    def test_payslip_without_a_stored_rate_uses_todays_rate(self, _compute):
        self._previous(loss_of_pay=0, unpaid_days=0, calc_version=PAYROLL_CALC_VERSION)
        self.assertEqual(self._adjustment()["amount"], 1200.0)

    @patch(
        COMPUTE,
        return_value={"loss_of_pay": 2400.0, "unpaid_days": 2, "daily_rate": 1200.0},
    )
    def test_new_payslip_uses_its_stored_rate(self, _compute):
        self._previous(
            loss_of_pay=1000.0,
            unpaid_days=1,
            calc_version=PAYROLL_CALC_VERSION,
            daily_rate=1000.0,
        )
        self.assertEqual(self._adjustment()["amount"], 1000.0)

    @patch(
        COMPUTE,
        return_value={
            "loss_of_pay": 600.0,
            "unpaid_days": 0,
            "daily_rate": 1200.0,
            "custom_leave_breakdown": [
                {"leave_type": "Half paid", "days": 1, "percentage": 50.0}
            ],
        },
    )
    def test_late_partial_pay_leave_is_charged_its_unpaid_share(self, _compute):
        self._previous(
            loss_of_pay=0,
            unpaid_days=0,
            calc_version=PAYROLL_CALC_VERSION,
            daily_rate=1200.0,
        )
        self.assertEqual(
            self._adjustment(),
            {"title": "Leave Adjustment (Oct 2026) - 0.5 day(s)", "amount": 600.0},
        )


class ApplyPreviousPeriodLeaveAdjustmentTests(TestCase):
    def _payslip_dict(self, net_pay=900.0, uncovered=0.0):
        pay_data = {
            "post_tax_deductions": [],
            "total_deductions": 100.0,
            "deduction_before_cap": 100.0 + uncovered,
            "uncovered_deduction": uncovered,
            "net_pay": net_pay,
        }
        return {
            "json_data": json.dumps(pay_data),
            "post_tax_deductions": [],
            "total_deductions": 100.0,
            "deduction_before_cap": 100.0 + uncovered,
            "uncovered_deduction": uncovered,
            "net_pay": net_pay,
        }

    @patch(
        "payroll.methods.methods.get_previous_period_leave_adjustment",
        return_value={"title": "Leave Adjustment (Jan 2024)", "amount": 500.0},
    )
    def test_adjustment_larger_than_net_pay_is_capped(self, _adjustment):
        # Net pay stays at 0 and what could not be taken is recorded, the way
        # payroll_calculation records its own shortfall.
        payslip = self._payslip_dict(net_pay=200.0)
        apply_previous_period_leave_adjustment(None, date(2024, 2, 1), payslip)

        stored = json.loads(payslip["json_data"])
        self.assertEqual(stored["net_pay"], 0.0)
        self.assertEqual(stored["total_deductions"], 300.0)
        self.assertEqual(stored["uncovered_deduction"], 300.0)
        self.assertEqual(stored["deduction_before_cap"], 600.0)
        self.assertEqual(payslip["net_pay"], 0.0)
        self.assertEqual(payslip["uncovered_deduction"], 300.0)
        self.assertEqual(payslip["deduction_before_cap"], 600.0)

    @patch(
        "payroll.methods.methods.get_previous_period_leave_adjustment",
        return_value={"title": "Leave Adjustment (Jan 2024)", "amount": 50.0},
    )
    def test_adjustment_on_a_payslip_already_floored_at_zero(self, _adjustment):
        payslip = self._payslip_dict(net_pay=0.0, uncovered=25.0)
        apply_previous_period_leave_adjustment(None, date(2024, 2, 1), payslip)

        stored = json.loads(payslip["json_data"])
        self.assertEqual(stored["net_pay"], 0.0)
        self.assertEqual(stored["total_deductions"], 100.0)
        self.assertEqual(stored["uncovered_deduction"], 75.0)
        self.assertEqual(stored["deduction_before_cap"], 175.0)

    @patch(
        "payroll.methods.methods.get_previous_period_leave_adjustment",
        return_value={"title": "Leave Adjustment (Jan 2024)", "amount": 50.0},
    )
    def test_adjustment_is_added_as_a_post_tax_deduction(self, _adjustment):
        payslip = self._payslip_dict()
        apply_previous_period_leave_adjustment(None, date(2024, 2, 1), payslip)

        stored = json.loads(payslip["json_data"])
        self.assertEqual(
            stored["post_tax_deductions"],
            [{"title": "Leave Adjustment (Jan 2024)", "amount": 50.0}],
        )
        self.assertEqual(stored["total_deductions"], 150.0)
        self.assertEqual(stored["deduction_before_cap"], 150.0)
        self.assertEqual(stored["uncovered_deduction"], 0.0)
        self.assertEqual(stored["net_pay"], 850.0)
        self.assertEqual(payslip["total_deductions"], 150.0)
        self.assertEqual(payslip["net_pay"], 850.0)
        self.assertEqual(len(payslip["post_tax_deductions"]), 1)

    @patch(
        "payroll.methods.methods.get_previous_period_leave_adjustment",
        return_value=None,
    )
    def test_nothing_changes_without_an_adjustment(self, _adjustment):
        payslip = self._payslip_dict()
        before = dict(payslip)
        apply_previous_period_leave_adjustment(None, date(2024, 2, 1), payslip)
        self.assertEqual(payslip, before)
