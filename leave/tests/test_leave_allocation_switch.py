"""Leave allocation requests can be turned off for one company."""

from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from employee.models import EmployeeWorkInformation
from horilla.horilla_middlewares import set_selected_company
from horilla.testkit import make_company, make_employee, make_user
from leave.methods import leave_allocation_enabled_for
from leave.models import (
    AvailableLeave,
    LeaveAllocationRequest,
    LeaveAllocationSetting,
    LeaveGeneralSetting,
    LeaveType,
)

HX = {"HTTP_HX_REQUEST": "true"}
PAGE = "leave-allocation-request-view"


@override_settings(SECURE_SSL_REDIRECT=False)
class LeaveAllocationSwitchTests(TestCase):
    def setUp(self):
        self.off = make_company("Off Co")
        self.on = make_company("On Co")
        self.lead_user = make_user("switch_lead")
        self.lead = make_employee(
            company=self.off, email="switch_lead@test.horilla", user=self.lead_user
        )
        self.staff_user = make_user("switch_staff")
        self.staff = make_employee(
            company=self.off, email="switch_staff@test.horilla", user=self.staff_user
        )
        EmployeeWorkInformation.objects.filter(employee_id=self.staff).update(
            reporting_manager_id=self.lead
        )
        self.other_user = make_user("switch_other")
        self.other = make_employee(
            company=self.on, email="switch_other@test.horilla", user=self.other_user
        )
        self.admin = make_user("switch_admin", is_superuser=True)
        make_employee(
            company=self.off, email="switch_admin@test.horilla", user=self.admin
        )
        self.leave_type = LeaveType.objects.create(name="Annual", payment="paid")
        self.pending = LeaveAllocationRequest.objects.create(
            employee_id=self.staff,
            leave_type_id=self.leave_type,
            requested_days=5,
            description="meant as a leave request",
        )

    def tearDown(self):
        set_selected_company(None)

    def turn_off(self, company="off"):
        LeaveAllocationSetting.objects.create(
            company_id=self.off if company == "off" else company, enabled=False
        )

    def select(self, company):
        session = self.client.session
        session["selected_company"] = "all" if company == "all" else str(company.pk)
        session.save()

    def create(self, employee):
        return self.client.post(
            reverse("leave-allocation-request-create"),
            {
                "leave_type_id": self.leave_type.pk,
                "employee_id": employee.pk,
                "requested_days": "3",
                "description": "probe",
            },
            **HX,
        )

    def approve(self):
        self.client.get(
            reverse("leave-allocation-request-approve", args=[self.pending.pk])
        )
        self.pending.refresh_from_db()
        return self.pending.status

    def menu_has_link(self):
        return reverse(PAGE) in self.client.get(
            reverse("user-request-view")
        ).content.decode()

    # default
    def test_everything_works_without_a_setting(self):
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(reverse(PAGE)).status_code, 200)
        self.assertTrue(self.menu_has_link())
        self.create(self.staff)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 2)
        self.client.force_login(self.lead_user)
        self.assertEqual(self.approve(), "approved")

    # off
    def test_employee_cannot_see_or_create_requests(self):
        self.turn_off()
        self.client.force_login(self.staff_user)
        # From the same page, as after a company switch: must not loop.
        self.assertRedirects(
            self.client.get(
                reverse(PAGE), HTTP_REFERER="http://testserver" + reverse(PAGE)
            ),
            reverse("user-request-view"),
        )
        self.assertFalse(self.menu_has_link())
        self.create(self.staff)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 1)

    def test_lead_cannot_approve_or_bulk_allocate(self):
        self.turn_off()
        self.client.force_login(self.lead_user)
        self.assertEqual(self.approve(), "requested")
        self.client.post(
            reverse("leave-allocation-request-bulk-create"),
            {
                "leave_type_id": self.leave_type.pk,
                "employee_id": [self.staff.pk],
                "requested_days": "5",
                "description": "probe",
                "is_approved": "on",
            },
            **HX,
        )
        self.assertEqual(AvailableLeave.objects.count(), 0)

    def test_the_other_company_keeps_it(self):
        self.turn_off()
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse(PAGE)).status_code, 200)
        self.assertTrue(self.menu_has_link())
        self.create(self.other)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 2)

    def test_all_companies_view_still_refuses_the_company_that_is_off(self):
        self.turn_off()
        self.client.force_login(self.admin)
        self.select("all")
        self.assertEqual(self.client.get(reverse(PAGE)).status_code, 200)
        self.assertEqual(self.approve(), "requested")
        self.create(self.staff)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 1)
        self.create(self.other)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 2)

    def test_dashboard_card_and_default_row(self):
        self.client.force_login(self.admin)
        self.select(self.off)
        card = "Pending Allocation Requests"
        self.assertContains(self.client.get(reverse("leave-dashboard")), card)
        self.turn_off(None)
        self.assertNotContains(self.client.get(reverse("leave-dashboard")), card)

    # API
    def test_api_is_refused(self):
        self.turn_off()
        # A real token: resolving it is what scopes the request to the company.
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.staff_user)}"
        )
        self.assertEqual(
            client.get("/api/leave/user-allocation-request/").status_code, 403
        )
        # A superuser is not scoped, so the employee's company has to decide.
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.admin)}"
        )
        response = client.put(f"/api/leave/allocation-approve/{self.pending.pk}/")
        self.assertEqual(response.status_code, 400)
        response = client.post(
            "/api/leave/allocation-request/",
            {
                "leave_type_id": self.leave_type.pk,
                "employee_id": self.staff.pk,
                "requested_days": 3,
                "description": "probe",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LeaveAllocationRequest.objects.count(), 1)
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, "requested")

    # settings
    def test_toggle_changes_only_the_selected_company(self):
        self.client.force_login(self.admin)
        self.select(self.off)
        url = reverse("enable-leave-allocation")
        self.assertContains(
            self.client.get(reverse("leave-rules-view")), "Leave Allocation Requests"
        )
        self.client.post(url, {}, **HX)
        self.assertFalse(leave_allocation_enabled_for(self.off.pk))
        self.assertTrue(leave_allocation_enabled_for(self.on.pk))
        self.assertFalse(LeaveGeneralSetting.objects.exists())
        self.client.post(url, {"leave_allocation": "on"}, **HX)
        self.assertTrue(leave_allocation_enabled_for(self.off.pk))
        self.assertEqual(LeaveAllocationSetting._base_manager.count(), 1)

    def test_all_companies_toggle_is_the_default(self):
        LeaveAllocationSetting.objects.create(company_id=self.on, enabled=True)
        self.client.force_login(self.admin)
        self.select("all")
        self.client.post(reverse("enable-leave-allocation"), {}, **HX)
        self.assertFalse(leave_allocation_enabled_for(self.off.pk))
        self.assertTrue(leave_allocation_enabled_for(self.on.pk))

    def test_toggle_needs_permission(self):
        self.client.force_login(self.staff_user)
        self.client.post(reverse("enable-leave-allocation"), {}, **HX)
        self.assertEqual(LeaveAllocationSetting._base_manager.count(), 0)
