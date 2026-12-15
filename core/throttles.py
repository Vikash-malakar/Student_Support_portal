from collections.abc import Mapping

from rest_framework.throttling import SimpleRateThrottle

from .services import digest


def submitted_email(request):
    data = request.data
    if not isinstance(data, Mapping):
        return ""
    return str(data.get("email", "")).strip().lower()


class IPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class OTPSendIPThrottle(IPThrottle):
    scope = "otp_send_ip"


class OTPSendEmailThrottle(SimpleRateThrottle):
    """Stops one inbox from being flooded with OTP mails."""

    scope = "otp_send_email"

    def get_cache_key(self, request, view):
        email = submitted_email(request)
        if not email:
            return None
        return self.cache_format % {"scope": self.scope, "ident": digest(email)}


class OTPVerifyThrottle(IPThrottle):
    scope = "otp_verify"


class LoginIPThrottle(IPThrottle):
    scope = "login_ip"


class LoginAccountThrottle(SimpleRateThrottle):
    scope = "login"

    def get_cache_key(self, request, view):
        ident = f"{self.get_ident(request)}|{submitted_email(request)}"
        return self.cache_format % {"scope": self.scope, "ident": digest(ident)}
