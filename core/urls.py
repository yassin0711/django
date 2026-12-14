from django.urls import path
from core import (
    budgets, contacts, credit_card, insights, notifications, payment_request, support,
    transaction, transfer, views,
)

app_name = "core"

urlpatterns = [
    path("", views.index, name="index"),
    path("about/", views.about, name="about"),
    path("help/", views.help_page, name="help"),

    # Notifications
    path("notifications/", notifications.notification_list, name="notifications"),
    path("notifications/read-all/", notifications.mark_all_read, name="notifications-read"),
    path("notifications/delete-read/", notifications.delete_read, name="notifications-delete-read"),
    path("notifications/<int:pk>/", notifications.open_notification, name="notification-open"),
    path("notifications/<int:pk>/delete/", notifications.delete_notification, name="notification-delete"),

    # Contacts
    path("contacts/", contacts.contact_list, name="contacts"),
    path("contacts/new/", contacts.new_contact, name="new-contact"),
    path("contacts/<int:pk>/edit/", contacts.edit_contact, name="edit-contact"),
    path("contacts/<int:pk>/delete/", contacts.delete_contact, name="delete-contact"),

    # Budgets
    path("budgets/", budgets.budget_list, name="budgets"),
    path("budgets/new/", budgets.new_budget, name="new-budget"),
    path("budgets/<int:pk>/edit/", budgets.edit_budget, name="edit-budget"),
    path("budgets/<int:pk>/delete/", budgets.delete_budget, name="delete-budget"),

    # Messages to the team
    path("support/", support.message_list, name="support"),
    path("support/new/", support.new_message, name="new-support"),
    path("support/<int:pk>/edit/", support.edit_message, name="edit-support"),
    path("support/<int:pk>/delete/", support.delete_message, name="delete-support"),

    # Statistics
    path("insights/", insights.insights, name="insights"),
    
    # Money Transfers
    path("search-account/", transfer.search_users_by_account_number, name="search-account"),
    path("amount-transfer/<account_number>/", transfer.amount_transfer, name="amount-transfer"),
    path("amount-transfer-process/<account_number>/", transfer.amount_transfer_process, name="amount-transfer-process"),
    path("transfer-confirmation/<account_number>/<transaction_id>/", transfer.transfer_confirmation, name="transfer-confirmation"),
    path("transfer-process/<account_number>/<transaction_id>/", transfer.transfer_process, name="transfer-process"),
    path("transfer-completed/<account_number>/<transaction_id>/", transfer.transfer_completed, name="transfer-completed"),

    path("cancel-transfer/<transaction_id>/", transaction.cancel_transfer, name="cancel-transfer"),

    # Simulated deposit (demo mode)
    path("add-money/", transaction.deposit, name="deposit"),

    # Transactions
    path("transactions/statement.csv", transaction.statement, name="statement"),
    path("transactions/", transaction.transaction_list, name="transactions"),
    path("transaction-detail/<transaction_id>", transaction.transaction_detail, name="transaction-detail"),
    
    # Paymennt Requests
    path("request-search-users/", payment_request.search_users_request, name="request-search-users"),
    path("amount-request/<account_number>/", payment_request.amount_request, name="amount-request"),
    path("amount-request-process/<account_number>/", payment_request.amount_request_process, name="amount-request-process"),
    path("amount-request-confirmation/<account_number>/<transaction_id>/", payment_request.amount_request_confirmation, name="amount-request-confirmation"),
    path("amount-request-dispatch/<account_number>/<transaction_id>/", payment_request.amount_request_dispatch, name="amount-request-dispatch"),
    path("amount-request-completed/<account_number>/<transaction_id>/", payment_request.amount_request_completed, name="amount-request-completed"),
    
    # Payment Request Settlement 
    path("settlement-confirmation/<account_number>/<transaction_id>/", payment_request.settlement_confirmation, name="settlement-confirmation"),
    path("settlement-processing/<account_number>/<transaction_id>/", payment_request.settlement_processing, name="settlement-processing"),
    path("settlement-completed/<account_number>/<transaction_id>/", payment_request.settlement_completed, name="settlement-completed"),

    # Delete Payment Request 
    path("cancel-payment-request/<transaction_id>/", payment_request.cancel_payment_request, name="cancel-payment-request"),
    path("decline-payment-request/<transaction_id>/", payment_request.decline_payment_request, name="decline-payment-request"),

    # Cards
    path("cards/", credit_card.card_list, name="cards"),
    path("cards/new/", credit_card.new_card, name="new-card"),
    path("card-operation/<reference>/", credit_card.operation_detail, name="card-operation"),
    path("card-operation/<reference>/refund/", credit_card.refund, name="refund"),
    path("card/<card_id>/edit/", credit_card.edit_card, name="edit-card"),
    path("card/<card_id>/block/", credit_card.block_card, name="block-card"),
    path("card/<card_id>/pay/", credit_card.pay, name="card-pay"),
    path("card/<card_id>/", credit_card.card_detail, name="card-details"),
    path("fund-card/<card_id>/", credit_card.fund_card, name="fund-card"),  
    path("withdraw-from-card/<card_id>/", credit_card.withdraw_from_card, name="withdraw-from-card"),      
    path("remove-card/<card_id>/", credit_card.remove_card, name="remove-card"),    
]
