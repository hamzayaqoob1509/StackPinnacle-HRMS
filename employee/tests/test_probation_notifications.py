"""Probation notices: wording, sender and one notice per run."""

from datetime import date, timedelta

from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase

from employee.models import ProbationNotification
from employee.scheduler import notify_probation_milestones, probation_message
from horilla.testkit import make_company, make_employee, make_user
from notifications.models import Notification
from notifications.signals import notify


class ProbationMessageTests(SimpleTestCase):
    def message(self, today):
        return probation_message("Ann Lee", "probation period", date(2024, 3, 20), today)

    def test_wording_follows_the_days_left(self):
        for today, expected in (
            (date(2024, 3, 10), "ends in 10 days, on 20 Mar 2024."),
            (date(2024, 3, 19), "ends tomorrow (20 Mar 2024)."),
            (date(2024, 3, 20), "ends today (20 Mar 2024)."),
            (date(2024, 3, 23), "ended on 20 Mar 2024."),
        ):
            with self.subTest(today=today):
                self.assertIn(expected, self.message(today))


class ProbationNoticeTests(TestCase):
    def setUp(self):
        self.admin = make_user("root", is_superuser=True)
        self.employee = make_employee(
            company=make_company("Probation Co"), email="probation@test.horilla"
        )

    def set_end(self, end):
        work_info = self.employee.employee_work_info
        work_info.probation_end_date = end
        work_info.save()

    def notices(self):
        return Notification.objects.filter(
            recipient=self.admin, verb__contains="probation period"
        )

    def test_sent_once_by_the_system(self):
        self.set_end(date.today() - timedelta(days=3))
        notify_probation_milestones()
        notify_probation_milestones()
        self.assertEqual(self.notices().count(), 1)
        self.assertEqual(self.notices().get().sender_name, "System")
        # The end-date and overdue milestones were both due; one notice covers them.
        self.assertEqual(
            set(ProbationNotification.objects.values_list("milestone", flat=True)),
            {"t-0", "t+3"},
        )

    def test_a_new_end_date_starts_again(self):
        self.set_end(date.today())
        notify_probation_milestones()
        self.set_end(date.today() + timedelta(days=10))
        notify_probation_milestones()
        self.assertEqual(self.notices().count(), 2)


class SenderNameTests(TestCase):
    def setUp(self):
        self.admin = make_user("root", is_superuser=True)
        self.employee = make_employee(
            company=make_company("Sender Co"),
            email="sender@test.horilla",
            first_name="Ann",
            last_name="Lee",
        )

    def send(self, actor, **extra):
        notify.send(
            actor, recipient=self.admin, verb="Hello", redirect="/", **extra
        )
        return Notification.objects.filter(recipient=self.admin).first()

    def test_sender_names(self):
        for actor, extra, expected in (
            (self.employee, {}, "Ann Lee"),
            (self.employee.employee_user_id, {}, "Ann Lee"),
            (self.employee.employee_user_id, {"label": "System"}, "System"),
            (make_user("Horilla Bot"), {}, "System"),
        ):
            with self.subTest(actor=str(actor), extra=extra):
                notification = self.send(actor, **extra)
                self.assertEqual(notification.sender_name, expected)
                html = render_to_string(
                    "notification/notification_items.html",
                    {"notifications": [notification]},
                )
                self.assertIn(f"ago by {expected}", html)
                self.assertNotIn("Anonymous", html)
