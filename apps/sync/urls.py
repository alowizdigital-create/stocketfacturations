from django.urls import path

from . import views

app_name = "sync"

urlpatterns = [
    path("ping/", views.PingView.as_view(), name="ping"),
    path("activate/", views.activate_device, name="activate"),
    path("app/latest/", views.app_latest, name="app_latest"),
    path("app/restart/", views.app_restart, name="app_restart"),

    path("push/clients/", views.PushClientsView.as_view(), name="push_clients"),
    path("push/stock-movements/", views.PushStockMovementsView.as_view(), name="push_stock_movements"),
    path("push/invoices/", views.PushInvoicesView.as_view(), name="push_invoices"),
    path("push/payments/", views.PushPaymentsView.as_view(), name="push_payments"),
    path("push/sale-transactions/", views.PushSaleTransactionsView.as_view(), name="push_sale_transactions"),
    path("push/catalog/categories/", views.PushCategoriesView.as_view(), name="push_categories"),
    path("push/catalog/units/", views.PushUnitsView.as_view(), name="push_units"),
    path("push/catalog/products/", views.PushProductsView.as_view(), name="push_products"),
    path(
        "push/products/<uuid:product_id>/image/",
        views.PushProductImageView.as_view(),
        name="push_product_image",
    ),
    path("push/cash-sessions/", views.PushCashSessionsView.as_view(), name="push_cash_sessions"),
    path("push/cash-movements/", views.PushCashMovementsView.as_view(), name="push_cash_movements"),

    path("pull/tenants/boutique/", views.PullBoutiqueView.as_view(), name="pull_boutique"),
    path("pull/accounts/users/", views.PullUsersView.as_view(), name="pull_users"),
    path("pull/tenants/memberships/", views.PullMembershipsView.as_view(), name="pull_memberships"),
    path("pull/tenants/exchange-rates/", views.PullExchangeRatesView.as_view(), name="pull_exchange_rates"),
    path("pull/sales/clients/", views.PullClientsView.as_view(), name="pull_clients"),
    path("pull/sales/tax-rates/", views.PullTaxRatesView.as_view(), name="pull_tax_rates"),
    path("pull/sales/invoices/", views.PullInvoicesView.as_view(), name="pull_invoices"),
    path("pull/sales/sales/", views.PullSalesView.as_view(), name="pull_sales"),
    path("pull/catalog/categories/", views.PullCategoriesView.as_view(), name="pull_categories"),
    path("pull/catalog/units/", views.PullUnitsView.as_view(), name="pull_units"),
    path("pull/catalog/products/", views.PullProductsView.as_view(), name="pull_products"),
    path(
        "pull/catalog/product-boutique-prices/",
        views.PullProductBoutiquePricesView.as_view(),
        name="pull_product_boutique_prices",
    ),
    path("pull/stock/levels/", views.PullStockLevelsView.as_view(), name="pull_stock_levels"),
    path("pull/cashier/sessions/", views.PullCashSessionsView.as_view(), name="pull_cash_sessions"),
    path("pull/cashier/movements/", views.PullCashMovementsView.as_view(), name="pull_cash_movements"),
]
