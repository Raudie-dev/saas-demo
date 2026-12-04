from django.db import models
from apps.core.models import TimeStampedModel
from apps.business.models import Business
from apps.crm.models import Client, Supplier
from apps.pos.models import Sale

class Invoice(TimeStampedModel):
    STATUS_CHOICES = [
        ('DRAFT', 'Borrador'),
        ('ISSUED', 'Emitida / Pendiente'),
        ('PAID', 'Pagada'),
        ('PARTIAL', 'Pago Parcial'),
        ('CANCELLED', 'Anulada'),
        ('OVERDUE', 'Vencida'),
    ]

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="invoices")
    client = models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    sale = models.OneToOneField(Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoice")
    payment_plan = models.ForeignKey('invoicing.PaymentPlan', on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices", verbose_name="Plan de Cobro")
    installment = models.ForeignKey('invoicing.PaymentInstallment', on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices", verbose_name="Cuota Origen")
    quote = models.ForeignKey('invoicing.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices", verbose_name="Cotización Origen")
    payment_method = models.CharField(max_length=50, blank=True, null=True, verbose_name="Método de Pago")
    invoice_number = models.CharField(max_length=50, verbose_name="Número de Factura")
    issue_date = models.DateField(verbose_name="Fecha Emisión")
    due_date = models.DateField(verbose_name="Fecha Vencimiento")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ISSUED')
    
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    notes = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ['-issue_date']

    def __str__(self):
        return f"Factura #{self.invoice_number} - {self.client.full_name} (${self.total_amount})"

class InvoiceItem(TimeStampedModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")
    description = models.CharField(max_length=255)
    quantity = models.IntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total_price = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        return f"{self.description} x{self.quantity} (${self.total_price})"

class Quote(TimeStampedModel):
    STATUS_CHOICES = [
        ('DRAFT', 'Borrador'),
        ('SENT', 'Enviada al Cliente'),
        ('ACCEPTED', 'Aceptada'),
        ('REJECTED', 'Rechazada'),
    ]

    PRICING_TYPE_CHOICES = [
        ('FIXED', 'Precio Fijo'),
        ('HOURLY', 'Por Horas'),
        ('PERFORMANCE', 'Por Desempeño'),
        ('HYBRID', 'Mixto'),
    ]

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="quotes")
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="quotes")
    quote_number = models.CharField(max_length=50, verbose_name="Número de Presupuesto")
    date = models.DateField(verbose_name="Fecha")
    valid_until = models.DateField(verbose_name="Válido Hasta")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='SENT', verbose_name="Estado")
    pricing_type = models.CharField(max_length=20, choices=PRICING_TYPE_CHOICES, default='FIXED', verbose_name="Modalidad de Cobro")
    
    # Métricas para cotización por horas o desempeño
    estimated_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0.00, verbose_name="Horas Estimadas")
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Tarifa por Hora Base")
    performance_terms = models.TextField(blank=True, null=True, verbose_name="Criterios de Desempeño & Bonos de Éxito")

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Subtotal")
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Impuesto")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Total")
    notes = models.TextField(blank=True, null=True, verbose_name="Condiciones / Términos")
    converted_to_invoice = models.ForeignKey(Invoice, on_delete=models.SET_NULL, null=True, blank=True, related_name="from_quote", verbose_name="Factura Generada")

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = "Presupuesto / Cotización"
        verbose_name_plural = "Presupuestos / Cotizaciones"

    def __str__(self):
        return f"Presupuesto #{self.quote_number} - {self.client.full_name} (${self.total_amount})"

class QuoteItem(TimeStampedModel):
    ITEM_TYPE_CHOICES = [
        ('FIXED', 'Monto Fijo'),
        ('HOURLY', 'Por Horas'),
        ('PERFORMANCE', 'Por Desempeño'),
    ]

    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="items")
    item_type = models.CharField(max_length=20, choices=ITEM_TYPE_CHOICES, default='FIXED', verbose_name="Tipo de Ítem")
    description = models.CharField(max_length=255, verbose_name="Descripción / Entregable")
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1.00, verbose_name="Cantidad / Horas")
    unit_label = models.CharField(max_length=50, default="unid", verbose_name="Unidad (hrs, unid, mes, hito)")
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Precio Unitario / Tarifa Hora")
    total_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Total Línea")
    performance_kpi = models.CharField(max_length=255, blank=True, null=True, verbose_name="Meta de Desempeño / KPI")

    def __str__(self):
        return f"{self.description} ({self.quantity} {self.unit_label}) - ${self.total_price}"

class ExpenseCategory(TimeStampedModel):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="expense_categories")
    name = models.CharField(max_length=100, verbose_name="Nombre de Categoria de Gasto")

    def __str__(self):
        return self.name

class Expense(TimeStampedModel):
    STATUS_CHOICES = [
        ('PAID', 'Pagado'),
        ('PENDING', 'Pendiente de Pago'),
    ]

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="expenses")
    category = models.ForeignKey(ExpenseCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses")
    supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses")
    project = models.ForeignKey('projects.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses", verbose_name="Proyecto Vinculado")
    concept = models.CharField(max_length=200, verbose_name="Concepto del Gasto")
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto")
    issue_date = models.DateField(verbose_name="Fecha de Comprobante")
    due_date = models.DateField(blank=True, null=True, verbose_name="Vencimiento")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PAID')
    receipt_number = models.CharField(max_length=100, blank=True, null=True, verbose_name="Nº Comprobante / Factura")
    is_recurring = models.BooleanField(default=False, verbose_name="Gasto Recurrente Mensual")

    class Meta:
        ordering = ['-issue_date']

    def __str__(self):
        return f"Gasto: {self.concept} - ${self.amount} ({self.get_status_display()})"

class AccountReceivable(TimeStampedModel):
    STATUS_CHOICES = [
        ('PENDING', 'Pendiente'),
        ('PARTIAL', 'Abono Parcial'),
        ('PAID', 'Pagado / Liquidado'),
        ('CANCELLED', 'Anulado'),
    ]

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="accounts_receivable")
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="accounts_receivable")
    project = models.ForeignKey('projects.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name="credits", verbose_name="Proyecto Vinculado")
    invoice = models.ForeignKey(Invoice, on_delete=models.SET_NULL, null=True, blank=True)
    sale = models.ForeignKey(Sale, on_delete=models.SET_NULL, null=True, blank=True)
    concept = models.CharField(max_length=255, default="Crédito / Fiado", verbose_name="Concepto")
    amount_due = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto Total")
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Monto Abonado")
    due_date = models.DateField(verbose_name="Fecha Límite de Pago")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    notes = models.TextField(blank=True, null=True, verbose_name="Notas")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Crédito / Cuenta por Cobrar"
        verbose_name_plural = "Créditos / Cuentas por Cobrar"

    @property
    def balance(self):
        from decimal import Decimal
        return max(Decimal('0.00'), (self.amount_due or Decimal('0.00')) - (self.amount_paid or Decimal('0.00')))

    @property
    def is_overdue(self):
        from django.utils import timezone
        return self.status in ['PENDING', 'PARTIAL'] and self.due_date and self.due_date < timezone.now().date()

    def __str__(self):
        return f"Crédito: {self.client.full_name} - Pendiente: ${self.balance}"

class CreditNote(TimeStampedModel):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="credit_notes")
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="credit_notes")
    note_number = models.CharField(max_length=50)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField()

    def __str__(self):
        return f"Nota de Crédito #{self.note_number} para Factura #{self.invoice.invoice_number}"

class PaymentReceipt(TimeStampedModel):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="payment_receipts")
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="payment_receipts")
    receipt_number = models.CharField(max_length=50)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_method = models.CharField(max_length=50)
    date = models.DateField()

    def __str__(self):
        return f"Recibo de Pago #{self.receipt_number} - ${self.amount}"


class PaymentPlan(TimeStampedModel):
    STATUS_CHOICES = [
        ('ACTIVE', 'En Cobro / Activo'),
        ('COMPLETED', 'Completado / Liquidado'),
        ('CANCELLED', 'Cancelado'),
    ]

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="payment_plans")
    client = models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, blank=True, related_name="payment_plans", verbose_name="Cliente")
    quote = models.ForeignKey('invoicing.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name="payment_plans", verbose_name="Cotización Origen")
    project = models.ForeignKey('projects.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name="payment_plans", verbose_name="Proyecto Vinculado")
    
    title = models.CharField(max_length=200, verbose_name="Título o Concepto")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Monto Total")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ACTIVE', verbose_name="Estado del Plan")
    notes = models.TextField(blank=True, null=True, verbose_name="Condiciones o Notas de Cobro")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Plan de Cobro / Cuotas"
        verbose_name_plural = "Planes de Cobro / Cuotas"

    def __str__(self):
        client_name = self.client.full_name if self.client else "Cliente General"
        return f"{self.title} - {client_name} (${self.total_amount})"

    @property
    def amount_paid(self):
        from decimal import Decimal
        return sum((inst.amount_paid for inst in self.installments.all()), Decimal('0.00'))

    @property
    def balance_pending(self):
        from decimal import Decimal
        return max(Decimal('0.00'), self.total_amount - self.amount_paid)

    @property
    def progress_percent(self):
        if self.total_amount > 0:
            return min(100, int((self.amount_paid / self.total_amount) * 100))
        return 0

    @property
    def total_installments(self):
        return self.installments.count()

    @property
    def paid_installments(self):
        return self.installments.filter(status='PAID').count()

    def update_status(self):
        from decimal import Decimal
        if self.balance_pending <= Decimal('0.00') and self.total_amount > 0:
            self.status = 'COMPLETED'
        elif self.status != 'CANCELLED':
            self.status = 'ACTIVE'
        self.save(update_fields=['status'])


class PaymentInstallment(TimeStampedModel):
    STATUS_CHOICES = [
        ('PENDING', 'Pendiente'),
        ('PARTIAL', 'Cobro Parcial'),
        ('PAID', 'Cobrado / Liquidado'),
        ('OVERDUE', 'Vencido'),
        ('CANCELLED', 'Cancelado'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('Transferencia', 'Transferencia Bancaria'),
        ('Efectivo', 'Efectivo'),
        ('Tarjeta', 'Tarjeta de Débito / Crédito'),
        ('Zelle', 'Zelle / Pago Digital'),
        ('PagoMovil', 'Pago Móvil / QR'),
        ('Otro', 'Otro Método'),
    ]

    plan = models.ForeignKey(PaymentPlan, on_delete=models.CASCADE, related_name="installments", verbose_name="Plan de Cobro")
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="installments")
    client = models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, blank=True, related_name="installments")
    project = models.ForeignKey('projects.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name="installments")
    quote = models.ForeignKey('invoicing.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name="installments")
    
    installment_number = models.PositiveIntegerField(default=1, verbose_name="Nº de Cuota / Hito")
    concept = models.CharField(max_length=200, verbose_name="Concepto / Pauta de Entrega")
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto Programado")
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name="Monto Cobrado")
    
    due_date = models.DateField(verbose_name="Fecha Límite / Programada")
    paid_date = models.DateField(null=True, blank=True, verbose_name="Fecha de Cobro Real")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', verbose_name="Estado")
    
    payment_method = models.CharField(max_length=50, blank=True, null=True, verbose_name="Método de Pago")
    reference = models.CharField(max_length=100, blank=True, null=True, verbose_name="Nº Referencia / Comprobante")
    sale = models.ForeignKey(Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name="installment_payments", verbose_name="Venta Financiera Generada")
    invoice = models.ForeignKey(Invoice, on_delete=models.SET_NULL, null=True, blank=True, related_name="installments", verbose_name="Factura / Comprobante")
    notes = models.TextField(blank=True, null=True, verbose_name="Notas del Cobro")

    class Meta:
        ordering = ['due_date', 'installment_number']
        verbose_name = "Cuota / Cobro Planificado"
        verbose_name_plural = "Cuotas / Cobros Planificados"

    def __str__(self):
        return f"Cuota #{self.installment_number}: {self.concept} - ${self.amount} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        # Auto-corrección: evitar que un cobro duplicado guarde un monto pagado mayor al total de la cuota
        if self.amount > 0 and self.amount_paid > self.amount and self.status == 'PAID':
            self.amount_paid = self.amount
        super().save(*args, **kwargs)

    @property
    def balance(self):
        from decimal import Decimal
        return max(Decimal('0.00'), self.amount - self.amount_paid)

    @property
    def is_overdue(self):
        from django.utils import timezone
        if self.status in ['PENDING', 'PARTIAL'] and self.due_date and self.due_date < timezone.now().date():
            return True
        return False
