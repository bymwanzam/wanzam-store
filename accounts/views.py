import re
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.contrib.auth import login
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import LoginView, PasswordChangeView, PasswordResetView
from django.core import signing
from django.utils.crypto import constant_time_compare
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme

from core.middleware import end_idle_session
from core.models import SiteSettings

from . import google, ratelimit as rl
from .forms import LoginForm, ProfileForm, ResetForm, SignUpForm
from .models import User


class ResetPasswordView(PasswordResetView):
    form_class = ResetForm
    template_name = "accounts/password_reset_form.html"
    email_template_name = "emails/password_reset.txt"
    html_email_template_name = "emails/password_reset.html"
    subject_template_name = "emails/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    @property
    def extra_email_context(self):
        # Read at send time so links always use the configured public address.
        return {"SITE_NAME": SiteSettings.name(), "SITE_URL": settings.SITE_URL}

    def form_valid(self, form):
        ip = rl.client_ip(self.request)
        if rl.is_blocked(rl.RESET_PER_IP, ip):
            form.add_error(None, f"Too many reset requests. Please wait {rl.RESET_PER_IP.minutes} minutes and try again.")
            return self.render_to_response(self.get_context_data(form=form), status=429)
        rl.hit(rl.RESET_PER_IP, ip)
        email = form.cleaned_data["email"]
        if rl.is_blocked(rl.RESET_PER_EMAIL, email):
            # Same response as normal so this can't reveal anything; just don't send more emails.
            return redirect(self.get_success_url())
        rl.hit(rl.RESET_PER_EMAIL, email)
        return super().form_valid(form)


class ChangePasswordView(PasswordChangeView):
    """Change password; accounts made with Google have none yet, so they set one without an old password."""
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("accounts:password_change_done")

    def get_form_class(self):
        return super().get_form_class() if self.request.user.has_usable_password() else SetPasswordForm

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["setting_first"] = not self.request.user.has_usable_password()
        return ctx


class SignInView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_invalid(self, form):
        response = super().form_invalid(form)
        if form.rate_limited:
            response.status_code = 429
        return response


def signup(request):
    if request.user.is_authenticated:
        return redirect("core:home")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, f"Welcome to Wanzam, {user.first_name}!")
        nxt = request.GET.get("next")
        if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
            return redirect(nxt)
        return redirect("core:home")
    return render(request, "accounts/signup.html", {"form": form})


@require_POST
def session_ping(request):
    """The page tells us the person is still active (typing, scrolling, "Stay signed in").
    Being a request, it refreshes the idle timer in IdleLogoutMiddleware, which also ends a session that ran out."""
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False}, status=401)
    return JsonResponse({"ok": True})


@require_POST
def idle_logout(request):
    """The page's idle timer ran out: sign out and leave a note for the sign-in page."""
    if request.user.is_authenticated:
        end_idle_session(request)
    return JsonResponse({"ok": True})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your details were saved.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form, **_overview(request.user)})


def _overview(user):
    """Figures for the account home page."""
    from django.db.models import Count, Q, Sum

    from orders.models import Order
    O = Order.Status
    orders = user.orders.all()
    counts = orders.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status__in=[O.PENDING, O.PROCESSING, O.SHIPPED])),
        to_pay=Count("id", filter=Q(payment_method=Order.PaymentMethod.ONLINE, payment_status__in=[
            Order.PaymentStatus.UNPAID, Order.PaymentStatus.FAILED]) & ~Q(status=O.CANCELLED)),
        delivered=Count("id", filter=Q(status=O.DELIVERED)),
    )
    spent = orders.exclude(status=O.CANCELLED).filter(
        Q(payment_status=Order.PaymentStatus.PAID) | Q(status=O.DELIVERED)
    ).aggregate(s=Sum("total"))["s"] or 0
    return {
        "recent_orders": orders.prefetch_related("items")[:5],
        "order_counts": counts,
        "spent": spent,
    }


def _safe_next(request, url):
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure()):
        return url
    return ""


def google_start(request):
    """Send the visitor to Google to choose an account."""
    if not google.configured():
        return redirect("accounts:login")
    if request.user.is_authenticated:
        return redirect("core:home")
    # Google returns to SITE_URL. Start on that same host (e.g. not www.) so the session holding
    # the state is the one the callback sees; otherwise the first try says the link has expired.
    site_host = urlsplit(settings.SITE_URL).netloc
    if site_host and request.get_host() != site_host:
        return redirect(settings.SITE_URL + request.get_full_path())
    app = request.GET.get("app", "")
    app = app if APP_SECRET_RE.fullmatch(app) else ""
    return redirect(google.start(request.session, _safe_next(request, request.GET.get("next", "")), app=app))


def google_callback(request):
    """Google sends the visitor back here. Sign in the matching account, or create one."""
    if not google.configured():
        return redirect("accounts:login")
    try:
        info = google.finish(request.session, state=request.GET.get("state", ""), code=request.GET.get("code", ""))
    except google.GoogleError as exc:
        messages.error(request, str(exc))
        return redirect("accounts:login")

    user = User.objects.filter(google_id=info["sub"]).first()
    created = False
    if user is None:
        user = User.objects.filter(email__iexact=info["email"]).first()
        if user is None:
            user = User.objects.create_user(email=info["email"], password=None,
                                            first_name=info["first_name"], last_name=info["last_name"])
            created = True
        elif user.google_id:  # this email's account is already linked to a different Google account
            messages.error(request, "That email's account is linked to another Google account. "
                                    "Sign in with your password instead.")
            return redirect("accounts:login")
        user.google_id = info["sub"]
        user.save(update_fields=["google_id"])
    if not user.is_active:
        messages.error(request, "This account has been switched off. Contact us if you think that's a mistake.")
        return redirect("accounts:login")

    if info["app"]:
        # Started from the Android app: this page is open in the phone's browser, not the app.
        # Hand the app a short-lived pass it can trade for a session (see app_login).
        token = signing.dumps({"u": user.pk, "a": info["app"], "l": _login_stamp(user),
                               "n": info["next"], "new": created}, salt=APP_LOGIN_SALT)
        deep_link = "blessmarket://auth?" + urlencode({"token": token})
        intent_link = ("intent://auth?" + urlencode({"token": token})
                       + "#Intent;scheme=blessmarket;package=" + APP_PACKAGE + ";end")
        return render(request, "accounts/app_return.html", {"deep_link": deep_link, "intent_link": intent_link})

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    if created:
        messages.success(request, f"Welcome to {SiteSettings.name()}, {user.first_name or user.email}!")
    return redirect(_safe_next(request, info["next"]) or "core:home")


# --- Google sign-in from the Android app ---
# The app opens /accounts/google/?app=<secret> in the phone's browser, which already holds the phone's
# Google accounts. After Google, the callback sends the browser back to the app with a signed pass;
# the app opens /accounts/app-login/?token=<pass>&n=<secret> in its own window to get the session.
# The pass only works with the secret the app kept to itself, for a few minutes, and only once
# (it names the user's last_login, which signing in changes).
APP_PACKAGE = "store.blessmarket.app"
APP_LOGIN_SALT = "accounts.app-login"
APP_LOGIN_MAX_AGE = 300
APP_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")


def _login_stamp(user):
    return user.last_login.isoformat() if user.last_login else ""


def app_login(request):
    """The Android app trades the pass from google_callback for a signed-in session."""
    try:
        data = signing.loads(request.GET.get("token", ""), salt=APP_LOGIN_SALT, max_age=APP_LOGIN_MAX_AGE)
    except signing.BadSignature:  # includes expired
        messages.error(request, "That sign-in has expired. Please try again.")
        return redirect("accounts:login")
    user = User.objects.filter(pk=data.get("u")).first()
    if (user is None or not constant_time_compare(str(data.get("a", "")), request.GET.get("n", ""))
            or data.get("l") != _login_stamp(user)):
        messages.error(request, "That sign-in link isn't valid any more. Please try again.")
        return redirect("accounts:login")
    if not user.is_active:
        messages.error(request, "This account has been switched off. Contact us if you think that's a mistake.")
        return redirect("accounts:login")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    if data.get("new"):
        messages.success(request, f"Welcome to {SiteSettings.name()}, {user.first_name or user.email}!")
    return redirect(_safe_next(request, data.get("n") or "") or "core:home")
