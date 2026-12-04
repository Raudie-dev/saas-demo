import datetime
import csv
import json
from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.utils import timezone
from django.db import transaction
from apps.business.models import Business, StaffMember, PaymentMethodConfig
from apps.pos.models import CashRegister, CashMovement, Sale, SaleItem, SalePayment
from apps.crm.models import Client
from apps.agenda.models import Service, Appointment
from apps.inventory.models import Product, StockMovement
from apps.commissions.models import CommissionRecord
from apps.core.utils import parse_decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from apps.business.models import Business, StaffMember

@login_required
@ensure_csrf_cookie
def pos_terminal_view(request):
    business = getattr(request, 'current_business', None) or request.user.business
    current_branch = getattr(request, 'current_branch', None)
    if not business:
        return redirect('onboarding')

    if not request.user.has_module_access('pos') or not request.user.has_perm_flag('can_charge_pos'):
        messages.error(request, "No tienes permiso para operar ventas ni cobrar en el punto de venta (POS).")
        return redirect('dashboard')
    
    # Load enabled payment methods for business (ensure defaults if none)
    payment_methods = list(PaymentMethodConfig.objects.filter(business=business, is_enabled=True))
    if not payment_methods:
        defaults = ["Efectivo", "Tarjeta", "Transferencia", "MercadoPago QR"]
        for d in defaults:
            PaymentMethodConfig.objects.get_or_create(business=business, name=d, defaults={'is_enabled': True})
        payment_methods = list(PaymentMethodConfig.objects.filter(business=business, is_enabled=True))

    register_qs = CashRegister.objects.filter(business=business, status='OPEN')
    if current_branch:
        register_qs = register_qs.filter(branch=current_branch)
    active_register = register_qs.first()
    
    clients = Client.objects.filter(business=business)
    staff_members = StaffMember.objects.filter(business=business, is_active=True)
    if current_branch:
        from django.db.models import Q
        staff_in_branch = staff_members.filter(Q(branch=current_branch) | Q(branches=current_branch)).distinct()
        if staff_in_branch.exists():
            staff_members = staff_in_branch

    services = Service.objects.filter(business=business, is_active=True)
    products = Product.objects.filter(business=business, is_active=True, stock__gt=0)
    if current_branch:
        prod_in_branch = products.filter(branch=current_branch)
        if prod_in_branch.exists():
            products = prod_in_branch

    pending_appointments = Appointment.objects.filter(business=business, status='CONFIRMED')
    
    appointment_id = request.GET.get('appointment_id', '')
    appointment = None
    selected_client_id = request.GET.get('client_id', '')
    selected_service_id = request.GET.get('service_id', '')
    selected_staff_id = request.GET.get('staff_id', '')

    if appointment_id:
        appointment = Appointment.objects.filter(id=appointment_id, business=business).first()
        if appointment:
            selected_client_id = str(appointment.client_id)
            selected_service_id = str(appointment.service_id)
            selected_staff_id = str(appointment.staff_id)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'close_register' and active_register:
            active_register.status = 'CLOSED'
            active_register.closed_at = timezone.now()
            completed_sales = list(active_register.sales.filter(status='COMPLETED').prefetch_related('payments'))
            def _get_cash(s):
                p_list = list(s.payments.all())
                if p_list:
                    return sum(p.amount for p in p_list if 'efectivo' in p.payment_method.lower())
                return s.total_amount if s.payment_method == 'Efectivo' else Decimal('0.00')
            cash_sales = sum(_get_cash(s) for s in completed_sales)
            active_register.final_amount_system = active_register.initial_amount + cash_sales
            active_register.final_amount_cash = active_register.initial_amount + cash_sales
            active_register.save()
            messages.success(request, "¡Caja cerrada correctamente!")
            return redirect('pos_terminal')

        if action == 'open_register' and not active_register:
            initial = parse_decimal(request.POST.get('initial_amount', request.POST.get('initial_register_amount')), '0.00')
            default_user = request.user if (request.user and request.user.is_authenticated) else (business.users.first() if business else None)
            active_register = CashRegister.objects.create(
                business=business,
                branch=current_branch,
                opened_by=default_user,
                initial_amount=initial,
                status='OPEN'
            )
            messages.success(request, f"¡Caja abierta correctamente con fondo inicial de {business.currency}{initial}!")
            return redirect('pos_terminal')

        client_id = request.POST.get('client_id')
        staff_id = request.POST.get('staff_id')
        post_app_id = request.POST.get('appointment_id')
        payment_method = request.POST.get('payment_method', 'Efectivo')
        is_split_payment = request.POST.get('is_split_payment') == 'true'
        tip_amount = parse_decimal(request.POST.get('tip_amount'), '0.00')
        discount_amount = parse_decimal(request.POST.get('discount_amount'), '0.00')

        # 1. Parse services to process: list of tuples (Service, quantity)
        services_to_process = []
        services_json = request.POST.get('services_data')
        if services_json:
            try:
                s_list = json.loads(services_json)
                for item in s_list:
                    s_id = item.get('id')
                    qty = max(1, int(item.get('quantity', 1)))
                    srv = Service.objects.filter(id=s_id, business=business).first()
                    if srv:
                        services_to_process.append((srv, qty))
            except Exception:
                pass

        if not services_to_process:
            srv_ids = request.POST.getlist('service_ids')
            if not srv_ids and request.POST.get('service_id'):
                srv_ids = [request.POST.get('service_id')]
            for s_id in srv_ids:
                srv = Service.objects.filter(id=s_id, business=business).first()
                if srv:
                    services_to_process.append((srv, 1))

        # 2. Parse products to process: list of tuples (Product, quantity)
        products_to_process = []
        products_json = request.POST.get('products_data')
        if products_json:
            try:
                p_list = json.loads(products_json)
                for item in p_list:
                    p_id = item.get('id')
                    qty = max(1, int(item.get('quantity', 1)))
                    prod = Product.objects.filter(id=p_id, business=business).first()
                    if prod:
                        products_to_process.append((prod, qty))
            except Exception:
                pass

        if not products_to_process:
            prod_ids = request.POST.getlist('product_ids')
            prod_qtys = request.POST.getlist('product_quantities')
            if not prod_ids and request.POST.get('product_id'):
                prod_ids = [request.POST.get('product_id')]
                prod_qtys = [1]
            for idx, p_id in enumerate(prod_ids):
                prod = Product.objects.filter(id=p_id, business=business).first()
                if prod:
                    qty = 1
                    if idx < len(prod_qtys):
                        try:
                            qty = max(1, int(prod_qtys[idx]))
                        except (ValueError, TypeError):
                            qty = 1
                    products_to_process.append((prod, qty))

        # 3. Fallback if processing an appointment checkout without explicit items
        if post_app_id and not services_to_process and not products_to_process:
            app_obj = Appointment.objects.filter(id=post_app_id, business=business).first()
            if app_obj:
                if app_obj.appointment_services.exists():
                    for app_srv in app_obj.appointment_services.all():
                        services_to_process.append((app_srv.service, app_srv.quantity))
                elif app_obj.service:
                    services_to_process.append((app_obj.service, 1))
                if not client_id and app_obj.client_id:
                    client_id = str(app_obj.client_id)
                if not staff_id and app_obj.staff_id:
                    staff_id = str(app_obj.staff_id)

        if not services_to_process and not products_to_process:
            messages.error(request, "Debes seleccionar al menos un Servicio o un Producto para procesar la venta.")
            return redirect('pos_terminal')
        
        client = Client.objects.filter(id=client_id, business=business).first() if client_id else None
        staff = StaffMember.objects.filter(id=staff_id, business=business).first() if staff_id else None
        
        with transaction.atomic():
            # Auto-open cash register if none is active with requested initial amount
            if not active_register:
                initial_amt = parse_decimal(request.POST.get('initial_register_amount', request.POST.get('initial_amount')), '0.00')
                default_user = request.user if (request.user and request.user.is_authenticated) else (business.users.first() if business else None)
                active_register = CashRegister.objects.create(
                    business=business,
                    branch=current_branch,
                    opened_by=default_user,
                    initial_amount=initial_amt,
                    status='OPEN'
                )

            subtotal = Decimal('0.00')
            app_instance = None
            if post_app_id:
                app_instance = Appointment.objects.filter(id=post_app_id, business=business).first()

            is_credit_sale = (not is_split_payment) and (payment_method.strip().lower() in ['crédito / fiado', 'credito / fiado', 'crédito', 'credito', 'fiado'])
            if is_credit_sale and not client:
                messages.error(request, "Para registrar una venta a Crédito / Fiado debes seleccionar un cliente.")
                return redirect('pos_terminal')

            sale = Sale.objects.create(
                business=business,
                branch=current_branch,
                cash_register=active_register,
                client=client,
                staff=staff,
                appointment=app_instance if (app_instance and not hasattr(app_instance, 'sale')) else None,
                payment_method=payment_method,
                tip_amount=tip_amount,
                discount_amount=discount_amount,
                status='CREDIT' if is_credit_sale else 'COMPLETED'
            )
            
            # Process services
            for srv, qty in services_to_process:
                line_price = srv.price * Decimal(str(qty))
                subtotal += line_price
                SaleItem.objects.create(
                    sale=sale,
                    item_type='SERVICE',
                    service=srv,
                    unit_price=srv.price,
                    quantity=qty,
                    total_price=line_price
                )
                if staff:
                    comm_rate = srv.commission_rate if srv.commission_rate > 0 else staff.commission_rate
                    if comm_rate > 0:
                        comm_amt = (line_price * (comm_rate / Decimal('100.00')))
                        CommissionRecord.objects.create(
                            business=business,
                            staff=staff,
                            sale=sale,
                            amount=comm_amt,
                            concept=f"Comisión Servicio: {srv.name}" + (f" (x{qty})" if qty > 1 else "")
                        )
                        
            # Process products
            for prod, qty in products_to_process:
                line_price = prod.sale_price * Decimal(str(qty))
                subtotal += line_price
                SaleItem.objects.create(
                    sale=sale,
                    item_type='PRODUCT',
                    product=prod,
                    unit_price=prod.sale_price,
                    quantity=qty,
                    total_price=line_price
                )
                old_stock = prod.stock
                prod.stock = max(0, prod.stock - qty)
                prod.save(update_fields=['stock'])
                StockMovement.objects.create(
                    product=prod,
                    movement_type='SALE',
                    quantity=qty,
                    previous_stock=old_stock,
                    new_stock=prod.stock,
                    notes=f"Venta POS #{str(sale.id)[:8]}"
                )

            total = max(Decimal('0.00'), (subtotal - discount_amount) + tip_amount)
            sale.subtotal = subtotal
            sale.total_amount = total

            # Process payment lines (Single vs Split)
            created_payments = []
            if is_split_payment:
                for pm in payment_methods:
                    amt_str = request.POST.get(f'payment_amount_{pm.id}', '0')
                    amt = parse_decimal(amt_str, '0.00')
                    if amt > 0:
                        sp = SalePayment.objects.create(sale=sale, payment_method=pm.name, amount=amt)
                        created_payments.append(sp)

            if not created_payments:
                sp = SalePayment.objects.create(sale=sale, payment_method=payment_method, amount=total)
                created_payments.append(sp)
                sale.payment_method = payment_method
            else:
                if len(created_payments) == 1:
                    sale.payment_method = created_payments[0].payment_method
                else:
                    sale.payment_method = "Múltiple (" + ", ".join([f"{p.payment_method}: {business.currency}{p.amount:.2f}" for p in created_payments]) + ")"

            sale.save()
            
            if is_credit_sale and client:
                from apps.invoicing.models import AccountReceivable
                due_date_str = request.POST.get('credit_due_date') or ''
                due_date_val = due_date_str if due_date_str else (timezone.now().date() + timezone.timedelta(days=15))
                AccountReceivable.objects.create(
                    business=business,
                    client=client,
                    sale=sale,
                    concept=f"Venta POS a Crédito #{str(sale.id)[:8]}",
                    amount_due=total,
                    amount_paid=Decimal('0.00'),
                    due_date=due_date_val,
                    status='PENDING',
                    notes=f"Venta POS #{str(sale.id)[:8]} registrada a crédito / fiado.",
                )
            elif client:
                client.recalculate_total_spent()

                # Otorgar Puntos de Fidelización
                from apps.marketing.models import LoyaltyProgram, LoyaltyCard
                loyalty_program = LoyaltyProgram.objects.filter(business=business, is_active=True).first()
                if loyalty_program:
                    points_earned = int(total * loyalty_program.points_per_currency)
                    if points_earned > 0:
                        card, _ = LoyaltyCard.objects.get_or_create(program=loyalty_program, client=client)
                        card.points += points_earned
                        card.save(update_fields=['points'])

            if post_app_id:
                app_obj = Appointment.objects.filter(id=post_app_id, business=business).first()
                if app_obj:
                    app_obj.status = 'COMPLETED'
                    app_obj.save(update_fields=['status'])

            if not is_credit_sale:
                # Record cash movement in cash register
                CashMovement.objects.create(
                    cash_register=active_register,
                    movement_type='INCOME',
                    amount=total,
                    concept=f"Venta POS #{str(sale.id)[:8]} ({sale.payment_method})"
                )
                messages.success(request, f"¡Venta #{str(sale.id)[:8]} registrada correctamente por {business.currency}{total}!")
            else:
                messages.success(request, f"¡Crédito / Fiado #{str(sale.id)[:8]} registrado para {client.full_name} por {business.currency}{total}!")

            if client:
                request.session['completed_sale_client_id'] = str(client.id)
                request.session['completed_sale_client_name'] = client.full_name
                first_srv = services_to_process[0][0] if services_to_process else None
                request.session['completed_sale_service_id'] = str(first_srv.id) if first_srv else ''
                request.session['completed_sale_staff_id'] = str(staff.id) if staff else ''

        return redirect('pos_terminal')

    completed_rebook_client = None
    if 'completed_sale_client_id' in request.session:
        completed_rebook_client = {
            'client_id': request.session.pop('completed_sale_client_id'),
            'client_name': request.session.pop('completed_sale_client_name', 'Cliente'),
            'service_id': request.session.pop('completed_sale_service_id', ''),
            'staff_id': request.session.pop('completed_sale_staff_id', ''),
        }

    if active_register:
        completed_sales = list(active_register.sales.filter(status='COMPLETED').prefetch_related('payments'))
        active_register.sales_count = len(completed_sales)
        active_register.total_sales = sum(s.total_amount for s in completed_sales)
        
        def _get_cash(s):
            p_list = list(s.payments.all())
            if p_list:
                return sum(p.amount for p in p_list if 'efectivo' in p.payment_method.lower())
            return s.total_amount if s.payment_method == 'Efectivo' else Decimal('0.00')

        active_register.cash_total = sum(_get_cash(s) for s in completed_sales)
        active_register.expected_cash = active_register.initial_amount + active_register.cash_total

    sales_qs = Sale.objects.filter(business=business)
    if current_branch:
        sales_qs = sales_qs.filter(branch=current_branch)
    recent_sales = sales_qs.select_related('client', 'staff', 'cash_register', 'branch').prefetch_related('items', 'items__service', 'items__product', 'payments')[:15]

    return render(request, 'pos/terminal.html', {
        'business': business,
        'current_branch': current_branch,
        'active_register': active_register,
        'payment_methods': payment_methods,
        'clients': clients,
        'staff_members': staff_members,
        'services': services,
        'products': products,
        'pending_appointments': pending_appointments,
        'appointment': appointment,
        'selected_client_id': selected_client_id,
        'selected_service_id': selected_service_id,
        'selected_staff_id': selected_staff_id,
        'completed_rebook_client': completed_rebook_client,
        'recent_sales': recent_sales,
    })

@login_required
@ensure_csrf_cookie
def cash_register_view(request):
    business = getattr(request, 'current_business', None) or request.user.business
    current_branch = getattr(request, 'current_branch', None)
    if not business:
        return redirect('onboarding')

    if not request.user.has_module_access('pos') or not request.user.has_perm_flag('can_charge_pos'):
        messages.error(request, "No tienes permiso para operar ni gestionar la caja de cobro.")
        return redirect('dashboard')

    register_qs = CashRegister.objects.filter(business=business)
    if current_branch:
        register_qs = register_qs.filter(branch=current_branch)
    registers = list(register_qs.order_by('-opened_at'))
    active_register = next((r for r in registers if r.status == 'OPEN'), None)
    
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'open':
            initial = parse_decimal(request.POST.get('initial_amount'), '0.00')
            CashRegister.objects.create(
                business=business,
                branch=current_branch,
                opened_by=request.user if (request.user and request.user.is_authenticated) else (business.users.first() if business else None),
                initial_amount=initial,
                status='OPEN'
            )
            messages.success(request, f"¡Caja abierta correctamente con monto inicial {business.currency}{initial}!")
        elif action == 'close' and active_register:
            active_register.status = 'CLOSED'
            active_register.closed_at = timezone.now()
            # Calculate final amounts for close record
            completed_sales = list(active_register.sales.filter(status='COMPLETED').prefetch_related('payments'))
            def _get_cash(s):
                p_list = list(s.payments.all())
                if p_list:
                    return sum(p.amount for p in p_list if 'efectivo' in p.payment_method.lower())
                return s.total_amount if s.payment_method == 'Efectivo' else Decimal('0.00')
            cash_sales = sum(_get_cash(s) for s in completed_sales)
            active_register.final_amount_system = active_register.initial_amount + cash_sales
            active_register.final_amount_cash = active_register.initial_amount + cash_sales
            active_register.save()
            messages.success(request, "¡Caja cerrada correctamente!")
        return redirect('cash_register')

    # Filter by specific register if requested in GET
    filter_register_id = request.GET.get('register_id', '')
    selected_filter_register = None
    if filter_register_id:
        selected_filter_register = next((r for r in registers if str(r.id) == filter_register_id), None)

    # Compute summary metrics and attach pre-fetched sales list for each cash register shift
    for reg in registers:
        reg_sales = list(reg.sales.filter(status='COMPLETED').select_related('client', 'staff').prefetch_related('items', 'items__service', 'items__product', 'payments'))
        reg.sales_list = reg_sales
        reg.total_sales = sum(s.total_amount for s in reg_sales)
        reg.sales_count = len(reg_sales)
        
        cash_t = Decimal('0.00')
        card_t = Decimal('0.00')
        qr_t = Decimal('0.00')
        transfer_t = Decimal('0.00')

        for s in reg_sales:
            pm_list = list(s.payments.all())
            if pm_list:
                for p in pm_list:
                    name_l = p.payment_method.lower()
                    if 'efectivo' in name_l:
                        cash_t += p.amount
                    elif 'tarjeta' in name_l or 'card' in name_l or 'débito' in name_l or 'crédito' in name_l:
                        card_t += p.amount
                    elif 'qr' in name_l or 'mercado' in name_l:
                        qr_t += p.amount
                    elif 'transfer' in name_l:
                        transfer_t += p.amount
                    else:
                        cash_t += p.amount
            else:
                pm = s.payment_method
                if pm == 'Efectivo':
                    cash_t += s.total_amount
                elif pm == 'Tarjeta':
                    card_t += s.total_amount
                elif 'QR' in pm or 'Mercado' in pm:
                    qr_t += s.total_amount
                elif pm == 'Transferencia':
                    transfer_t += s.total_amount

        reg.cash_total = cash_t
        reg.card_total = card_t
        reg.qr_total = qr_t
        reg.transfer_total = transfer_t
        reg.expected_cash = reg.initial_amount + reg.cash_total

    sales_query = Sale.objects.filter(business=business)
    if selected_filter_register:
        sales_query = sales_query.filter(cash_register=selected_filter_register)

    recent_sales = sales_query.select_related('client', 'staff', 'cash_register').prefetch_related('items', 'items__service', 'items__product').order_by('-created_at')

    from django.core.paginator import Paginator
    reg_paginator = Paginator(registers, 10)
    registers_page_obj = reg_paginator.get_page(request.GET.get('reg_page', 1))

    sales_paginator = Paginator(recent_sales, 10)
    sales_page_obj = sales_paginator.get_page(request.GET.get('sales_page', 1))

    return render(request, 'pos/cash_register.html', {
        'business': business,
        'registers': registers_page_obj,
        'registers_page_obj': registers_page_obj,
        'active_register': active_register,
        'recent_sales': sales_page_obj,
        'sales_page_obj': sales_page_obj,
        'filter_register_id': filter_register_id,
        'selected_filter_register': selected_filter_register,
    })

@login_required
@ensure_csrf_cookie
def api_quick_create_client_view(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    business = getattr(request, 'current_business', None) or request.user.business
    if not business:
        return JsonResponse({'success': False, 'error': 'Negocio no encontrado'}, status=400)
    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    phone_prefix = request.POST.get('phone_prefix', '+54').strip()
    phone_number = request.POST.get('phone_number', '').strip() or request.POST.get('phone', '').strip()
    email = request.POST.get('email', '').strip()
    tax_id = request.POST.get('tax_id', '').strip()

    if not first_name:
        return JsonResponse({'success': False, 'error': 'El nombre del cliente es obligatorio.'}, status=400)

    if phone_number.startswith('+'):
        phone = phone_number
    else:
        clean_num = ''.join(filter(str.isdigit, phone_number))
        phone = f"{phone_prefix}{clean_num}" if clean_num else "Sin teléfono"

    try:
        # Prevenir duplicados por envíos dobles o concurrencia inmediata (ventana de 10 segundos)
        recent_threshold = timezone.now() - datetime.timedelta(seconds=10)
        recent_clients = Client.objects.filter(
            business=business,
            first_name__iexact=first_name,
            last_name__iexact=last_name,
            created_at__gte=recent_threshold
        )
        if phone != "Sin teléfono":
            recent_clients = recent_clients.filter(phone=phone)
        existing_client = recent_clients.first()

        if existing_client:
            return JsonResponse({
                'success': True,
                'client_id': str(existing_client.id),
                'full_name': existing_client.full_name,
                'phone': existing_client.phone or '',
                'tax_id': existing_client.tax_id or '',
            })

        client = Client.objects.create(
            business=business,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            email=email if email else None,
            tax_id=tax_id if tax_id else None,
            status='ACTIVE'
        )
        return JsonResponse({
            'success': True,
            'client_id': str(client.id),
            'full_name': client.full_name,
            'phone': client.phone or '',
            'tax_id': client.tax_id or '',
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

@login_required
def export_sales_excel(request):
    business = getattr(request, 'current_business', None) or request.user.business
    if not business:
        return redirect('onboarding')
    sales = Sale.objects.filter(business=business, status='COMPLETED').select_related('client', 'staff', 'cash_register').prefetch_related('items')
    
    filter_reg_id = request.GET.get('register_id')
    if filter_reg_id:
        sales = sales.filter(cash_register_id=filter_reg_id)
        
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    filename = f"reporte_ventas_{timezone.now().strftime('%Y%m%d')}.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    
    writer = csv.writer(response)
    writer.writerow(['REPORTE DE VENTAS POS', business.name if business else ''])
    writer.writerow(['Fecha de Generación', timezone.now().strftime('%d/%m/%Y %H:%M hs')])
    writer.writerow([])
    writer.writerow(['ID Venta', 'Fecha / Hora', 'Turno Caja ID', 'Cliente', 'Profesional', 'Ítems / Detalle', 'Método Pago', 'Total'])
    
    for s in sales:
        client_name = s.client.full_name if s.client else 'Cliente Mostrador'
        staff_name = s.staff.full_name if s.staff else '-'
        reg_id = f"#{str(s.cash_register.id)[:8]}" if s.cash_register else '-'
        items_str = ", ".join([f"{item.item_name} ({item.quantity})" for item in s.items.all()]) or 'Cobro de servicio'
        writer.writerow([
            f"#{str(s.id)[:8]}",
            s.created_at.strftime('%d/%m/%Y %H:%M'),
            reg_id,
            client_name,
            staff_name,
            items_str,
            s.payment_method,
            f"{business.currency}{s.total_amount:.2f}"
        ])
        
    return response

@login_required
def export_sales_pdf(request):
    business = getattr(request, 'current_business', None) or request.user.business
    if not business:
        return redirect('onboarding')
    sales = Sale.objects.filter(business=business, status='COMPLETED').select_related('client', 'staff', 'cash_register').prefetch_related('items')[:100]
    
    filter_reg_id = request.GET.get('register_id')
    selected_reg = None
    if filter_reg_id:
        sales = sales.filter(cash_register_id=filter_reg_id)
        selected_reg = CashRegister.objects.filter(id=filter_reg_id, business=business).first()
        
    total_sales = sum(s.total_amount for s in sales)

    return render(request, 'analytics/pdf_report.html', {
        'business': business,
        'report_title': f"Reporte de Ventas POS {'(Turno #' + str(selected_reg.id)[:8] + ')' if selected_reg else ''}",
        'generated_at': timezone.now(),
        'total_sales': total_sales,
        'total_expenses': Decimal('0.00'),
        'net_profit': total_sales,
        'recent_sales': sales,
    })


