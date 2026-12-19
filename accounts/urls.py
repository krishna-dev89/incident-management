from django.urls import path

from . import views

urlpatterns = [
    path("signup/", views.signup, name="signup"),
    path("login/", views.ServiceDeskLoginView.as_view(), name="login"),
    path("logout/", views.ServiceDeskLogoutView.as_view(), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("email/confirm/<uidb64>/<token>/", views.confirm_email_change, name="confirm_email_change"),
    path("activation/sent/", views.activation_sent, name="activation_sent"),
    path("activation/resend/", views.resend_activation, name="resend_activation"),
    path("activate/<uidb64>/<token>/", views.activate_account, name="activate_account"),
    path("password_change/", views.ServiceDeskPasswordChangeView.as_view(), name="password_change"),
    path("password_change/done/", views.ServiceDeskPasswordChangeDoneView.as_view(), name="password_change_done"),
    path("password_reset/", views.ServiceDeskPasswordResetView.as_view(), name="password_reset"),
    path("password_reset/done/", views.ServiceDeskPasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "reset/<uidb64>/<token>/",
        views.ServiceDeskPasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path("reset/done/", views.ServiceDeskPasswordResetCompleteView.as_view(), name="password_reset_complete"),
]
