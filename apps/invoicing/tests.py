from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone

from apps.business.models import Business
from apps.crm.models import Client
from apps.invoicing.models import AccountReceivable, PaymentInstallment, PaymentPlan
from apps.invoicing.services import create_invoice_for_installment, register_credit_payment
from apps.pos.models import Sale
from apps.projects.models import Project


class ProjectFinanceAndCreditTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(
            name="Agencia Demo",
            currency="$",
            onboarding_completed=True,
        )
        self.client_obj = Client.objects.create(
            business=self.business,
            first_name="Ana",
            last_name="Pérez",
            phone="+5491112345678",
        )
        self.project = Project.objects.create(
            business=self.business,
            client=self.client_obj,
            name="Rediseño Web",
            budget=Decimal("500.00"),
        )

    def test_project_payment_updates_client_total_spent(self):
        sale = Sale.objects.create(
            business=self.business,
            client=self.client_obj,
            total_amount=Decimal("300.00"),
            subtotal=Decimal("300.00"),
            status="COMPLETED",
            payment_method="Transferencia",
        )
        plan = PaymentPlan.objects.create(
            business=self.business,
            client=self.client_obj,
            project=self.project,
            title="Cobro Rediseño Web",
            total_amount=Decimal("300.00"),
            status="COMPLETED",
        )
        inst = PaymentInstallment.objects.create(
            plan=plan,
            business=self.business,
            client=self.client_obj,
            project=self.project,
            installment_number=1,
            concept="Anticipo",
            amount=Decimal("300.00"),
            amount_paid=Decimal("300.00"),
            due_date=timezone.now().date(),
            paid_date=timezone.now().date(),
            status="PAID",
            sale=sale,
        )
        create_invoice_for_installment(inst, Decimal("300.00"))

        self.client_obj.refresh_from_db()
        self.assertEqual(self.client_obj.total_spent, Decimal("300.00"))
        self.assertEqual(self.project.total_collected, Decimal("300.00"))
        self.assertEqual(self.project.total_pending, Decimal("0.00"))

    def test_credit_fiado_partial_and_full_payment(self):
        credit = AccountReceivable.objects.create(
            business=self.business,
            client=self.client_obj,
            project=self.project,
            concept="Saldo pendiente proyecto",
            amount_due=Decimal("200.00"),
            amount_paid=Decimal("0.00"),
            due_date=timezone.now().date() + timedelta(days=15),
            status="PENDING",
        )
        # Unpaid credit should NOT count in client.total_spent, only in pending
        self.assertEqual(self.client_obj.recalculate_total_spent(), Decimal("0.00"))
        self.assertEqual(self.client_obj.credit_pending_total, Decimal("200.00"))
        self.assertEqual(self.project.total_pending, Decimal("200.00"))

        # Abono parcial de 80.00
        register_credit_payment(credit, Decimal("80.00"), payment_method="Efectivo")
        credit.refresh_from_db()
        self.client_obj.refresh_from_db()

        self.assertEqual(credit.status, "PARTIAL")
        self.assertEqual(credit.balance, Decimal("120.00"))
        self.assertEqual(self.client_obj.total_spent, Decimal("80.00"))
        self.assertEqual(self.project.total_collected, Decimal("80.00"))
        self.assertEqual(self.project.total_pending, Decimal("120.00"))

        # Liquidación restante de 120.00
        register_credit_payment(credit, Decimal("120.00"), payment_method="Transferencia")
        credit.refresh_from_db()
        self.client_obj.refresh_from_db()

        self.assertEqual(credit.status, "PAID")
        self.assertEqual(credit.balance, Decimal("0.00"))
        self.assertEqual(self.client_obj.total_spent, Decimal("200.00"))
        self.assertEqual(self.client_obj.credit_pending_total, Decimal("0.00"))
