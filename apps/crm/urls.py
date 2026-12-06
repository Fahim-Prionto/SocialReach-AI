"""CRM URL configuration."""
from django.urls import path
from apps.crm import views

urlpatterns = [
    # ---- Overview ----
    path('', views.crm_overview, name='crm_overview'),

    # ---- CRM Settings ----
    path('settings/', views.crm_settings_view, name='crm_settings'),

    # ---- Customers ----
    path('customers/', views.customer_list, name='crm_customer_list'),
    path('customers/add/', views.customer_create, name='crm_customer_create'),
    path('customers/<int:pk>/', views.customer_detail, name='crm_customer_detail'),
    path('customers/<int:pk>/edit/', views.customer_edit, name='crm_customer_edit'),
    path('customers/<int:pk>/delete/', views.customer_delete, name='crm_customer_delete'),
    path('customers/<int:pk>/toggle-status/', views.customer_toggle_status, name='crm_customer_toggle'),
    path('customers/<int:pk>/add-note/', views.customer_add_note, name='crm_customer_add_note'),
    path('customers/<int:pk>/log-activity/', views.customer_log_activity, name='crm_customer_log_activity'),
    path('customers/<int:pk>/upload-doc/', views.customer_upload_doc, name='crm_customer_upload_doc'),
    path('customers/<int:customer_pk>/documents/<int:doc_pk>/download/', views.customer_document_download, name='crm_customer_document_download'),
    path('customers/export/', views.customer_export_csv, name='crm_customer_export'),

    # ---- Leads ----
    path('leads/', views.lead_list, name='crm_lead_list'),
    path('leads/kanban/', views.lead_kanban, name='crm_lead_kanban'),
    path('leads/add/', views.lead_create, name='crm_lead_create'),
    path('leads/<int:pk>/', views.lead_detail, name='crm_lead_detail'),
    path('leads/<int:pk>/edit/', views.lead_edit, name='crm_lead_edit'),
    path('leads/<int:pk>/delete/', views.lead_delete, name='crm_lead_delete'),
    path('leads/<int:pk>/convert/', views.lead_convert, name='crm_lead_convert'),
    path('leads/<int:pk>/log-activity/', views.lead_log_activity, name='crm_lead_log_activity'),
    path('leads/update-stage/', views.lead_update_stage, name='crm_lead_update_stage'),  # AJAX
    path('leads/export/', views.lead_export_csv, name='crm_lead_export'),

    # ---- Pipeline Stages ----
    path('pipeline/stages/', views.pipeline_stage_list, name='crm_pipeline_stages'),
    path('pipeline/stages/add/', views.pipeline_stage_create, name='crm_pipeline_stage_create'),
    path('pipeline/stages/<int:pk>/edit/', views.pipeline_stage_edit, name='crm_pipeline_stage_edit'),
    path('pipeline/stages/<int:pk>/delete/', views.pipeline_stage_delete, name='crm_pipeline_stage_delete'),

    # ---- Products & Services ----
    path('products/', views.product_list, name='crm_product_list'),
    path('products/add/', views.product_create, name='crm_product_create'),
    path('products/<int:pk>/edit/', views.product_edit, name='crm_product_edit'),
    path('products/<int:pk>/delete/', views.product_delete, name='crm_product_delete'),
    path('products/<int:pk>/toggle/', views.product_toggle_status, name='crm_product_toggle'),
    path('products/export/', views.product_export_csv, name='crm_product_export'),

    # ---- Sales ----
    path('sales/', views.sale_list, name='crm_sale_list'),
    path('sales/add/', views.sale_create, name='crm_sale_create'),
    path('sales/<int:pk>/', views.sale_detail, name='crm_sale_detail'),
    path('sales/<int:pk>/edit/', views.sale_edit, name='crm_sale_edit'),
    path('sales/<int:pk>/record-payment/', views.sale_record_payment, name='crm_sale_record_payment'),
    path('payments/<int:pk>/reverse/', views.payment_reverse, name='crm_payment_reverse'),
    path('sales/<int:pk>/update-status/', views.sale_update_status, name='crm_sale_update_status'),
    path('sales/export/', views.sale_export_csv, name='crm_sale_export'),

    # ---- Quotations ----
    path('quotations/', views.quotation_list, name='crm_quotation_list'),
    path('quotations/add/', views.quotation_create, name='crm_quotation_create'),
    path('quotations/<int:pk>/', views.quotation_detail, name='crm_quotation_detail'),
    path('quotations/<int:pk>/edit/', views.quotation_edit, name='crm_quotation_edit'),
    path('quotations/<int:pk>/update-status/', views.quotation_update_status, name='crm_quotation_update_status'),
    path('quotations/<int:pk>/convert-to-sale/', views.quotation_convert_to_sale, name='crm_quotation_convert'),
    path('quotations/<int:pk>/convert/', views.quotation_convert_to_sale, name='crm_quotation_convert_alias'),
    path('quotations/<int:pk>/pdf/', views.quotation_pdf, name='crm_quotation_pdf'),

    # ---- Invoices ----
    path('invoices/', views.invoice_list, name='crm_invoice_list'),
    path('invoices/add/', views.invoice_create, name='crm_invoice_create'),
    path('invoices/<int:pk>/', views.invoice_detail, name='crm_invoice_detail'),
    path('invoices/<int:pk>/record-payment/', views.invoice_record_payment, name='crm_invoice_record_payment'),
    path('invoices/<int:pk>/pdf/', views.invoice_pdf, name='crm_invoice_pdf'),
    path('invoices/<int:pk>/cancel/', views.invoice_cancel, name='crm_invoice_cancel'),

    # ---- Follow-ups ----
    path('followups/', views.followup_list, name='crm_followup_list'),
    path('followups/add/', views.followup_create, name='crm_followup_create'),
    path('followups/<int:pk>/edit/', views.followup_edit, name='crm_followup_edit'),
    path('followups/<int:pk>/complete/', views.followup_complete, name='crm_followup_complete'),
    path('followups/<int:pk>/cancel/', views.followup_cancel, name='crm_followup_cancel'),

    # ---- Employees ----
    path('employees/', views.employee_list, name='crm_employee_list'),
    path('employees/<int:user_id>/', views.employee_detail, name='crm_employee_detail'),

    # ---- Sales Targets ----
    path('targets/', views.sales_target_list, name='crm_target_list'),
    path('targets/add/', views.sales_target_create, name='crm_target_create'),
    path('targets/<int:pk>/edit/', views.sales_target_edit, name='crm_target_edit'),
    path('targets/<int:pk>/delete/', views.sales_target_delete, name='crm_target_delete'),

    # ---- Commission ----
    path('commissions/', views.commission_list, name='crm_commission_list'),
    path('commissions/rules/', views.commission_rule_list, name='crm_commission_rules'),
    path('commissions/rules/add/', views.commission_rule_create, name='crm_commission_rule_create'),
    path('commissions/rules/<int:pk>/edit/', views.commission_rule_edit, name='crm_commission_rule_edit'),
    path('commissions/<int:pk>/approve/', views.commission_approve, name='crm_commission_approve'),

    # ---- Reports ----
    path('reports/', views.crm_reports, name='crm_reports'),
    path('reports/sales/', views.report_sales, name='crm_report_sales'),
    path('reports/leads/', views.report_leads, name='crm_report_leads'),
    path('reports/customers/', views.report_customers, name='crm_report_customers'),
    path('reports/employees/', views.report_employees, name='crm_report_employees'),
    path('reports/payments/', views.report_payments, name='crm_report_payments'),

    # ---- Lead Sources (settings) ----
    path('lead-sources/', views.lead_source_list, name='crm_lead_sources'),
    path('lead-sources/add/', views.lead_source_create, name='crm_lead_source_create'),
    path('lead-sources/<int:pk>/edit/', views.lead_source_edit, name='crm_lead_source_edit'),
    path('lead-sources/<int:pk>/delete/', views.lead_source_delete, name='crm_lead_source_delete'),
]
