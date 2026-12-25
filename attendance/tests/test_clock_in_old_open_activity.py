"""
Regression tests for horilla/horilla-hr#1487: an old check in that was never
checked out must not silently block every later check in from the browser.
"""

from datetime import date, datetime, time, timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from attendance.models import Attendance, AttendanceActivity, AttendanceGeneralSetting
from base.models import EmployeeShiftDay
from horilla.testkit import make_company, make_employee, make_user


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class ClockInWithOldOpenActivityTests(TestCase):
    def setUp(self):
        for name in (
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        ):
            EmployeeShiftDay.objects.get_or_create(day=name)
        self.today = date.today()
        company = make_company("Old Open Co")
        AttendanceGeneralSetting.objects.update_or_create(
            company_id=company, defaults={"enable_check_in": True}
        )
        user = make_user("oldopen", password="test-pass-123")
        self.employee = make_employee(
            company=company, email="oldopen@test.horilla", user=user
        )
        self.client.force_login(user)
        session = self.client.session
        session["selected_company"] = str(company.id)
        session.save()

    def _activity(self, days_ago, clock_out=None, attendance_clock_out=None):
        day = self.today - timedelta(days=days_ago)
        shift_day = EmployeeShiftDay.objects.get(day=day.strftime("%A").lower())
        Attendance.objects.create(
            employee_id=self.employee,
            attendance_date=day,
            attendance_day=shift_day,
            attendance_clock_in=time(9),
            attendance_clock_in_date=day,
            attendance_clock_out=attendance_clock_out,
            attendance_clock_out_date=day if attendance_clock_out else None,
            minimum_hour="08:00",
        )
        return AttendanceActivity.objects.create(
            employee_id=self.employee,
            attendance_date=day,
            clock_in_date=day,
            shift_day=shift_day,
            clock_in=time(9),
            in_datetime=timezone.make_aware(datetime.combine(day, time(9))),
            clock_out=clock_out,
            clock_out_date=day if clock_out else None,
        )

    def _punch(self, name):
        response = self.client.post(reverse(name), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)

    def _today(self, **filters):
        return AttendanceActivity.objects.filter(
            employee_id=self.employee, attendance_date=self.today, **filters
        ).count()

    def test_old_open_activity_does_not_block_check_in(self):
        old = self._activity(20)
        self._punch("clock-in")
        self.assertEqual(self._today(), 1)
        old.refresh_from_db()
        self.assertIsNone(old.clock_out)

    def test_corrected_attendance_with_open_activity_does_not_block_check_in(self):
        self._activity(20, attendance_clock_out=time(18))
        self._punch("clock-in")
        self.assertEqual(self._today(), 1)

    def test_yesterday_left_open_does_not_block_a_second_check_in_today(self):
        self._activity(1)
        self._activity(0, clock_out=time(9, 1))
        self._punch("clock-in")
        self.assertEqual(self._today(), 2)

    def test_check_out_closes_today_and_leaves_the_old_activity(self):
        old = self._activity(20)
        self._punch("clock-in")
        self._punch("clock-out")
        self.assertEqual(self._today(clock_out__isnull=False), 1)
        old.refresh_from_db()
        self.assertIsNone(old.clock_out)

    def test_double_click_records_one_check_in(self):
        self._punch("clock-in")
        self._punch("clock-in")
        self.assertEqual(self._today(), 1)

    def test_overnight_session_from_yesterday_is_not_opened_twice(self):
        self._activity(1)
        self._punch("clock-in")
        self.assertEqual(AttendanceActivity.objects.count(), 1)
