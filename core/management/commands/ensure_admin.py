import os
import re
import secrets

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from core.models import ALL_PERMISSIONS_TRUE, User


class Command(BaseCommand):
    help = (
        "Create (or restore) the hardcoded primary superuser "
        "(defaults to vikashmalakar312@gmail.com)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset-password",
            action="store_true",
            help="Also set the existing admin's password to ADMIN_PASSWORD.",
        )

    def handle(self, *args, **options):
        email = (
            os.getenv("ADMIN_EMAIL", "").strip().lower()
            or getattr(settings, "HARDCODED_SUPERUSER_EMAIL", "vikashmalakar312@gmail.com")
        )
        name = (
            os.getenv("ADMIN_NAME", "").strip()
            or getattr(settings, "HARDCODED_SUPERUSER_NAME", "Vikash Malakar")
        )
        password = os.getenv("ADMIN_PASSWORD", "")

        try:
            validate_email(email)
        except ValidationError:
            raise CommandError("ADMIN_EMAIL is not a valid email address.")

        user = User.objects.filter(email__iexact=email).first()
        created = user is None

        if created:
            username = re.sub(r"[^\w.@+-]", "", email.split("@")[0])[:140] or "admin"
            if User.objects.filter(username=username).exists():
                username = f"{username}_{secrets.token_hex(3)}"
            first_name, _, last_name = name.partition(" ")
            user = User(
                username=username,
                email=email,
                first_name=first_name,
                last_name=last_name.strip(),
            )

        if created or options["reset_password"]:
            if not password:
                raise CommandError(
                    "Set ADMIN_PASSWORD (10+ strong characters) in .env before running ensure_admin."
                )
            try:
                validate_password(password, user=user)
            except ValidationError as error:
                raise CommandError("ADMIN_PASSWORD is weak: " + " ".join(error.messages))
            user.set_password(password)

        user.role = "ADMIN"
        user.department = None
        user.is_staff = True
        user.is_superuser = True
        user.is_active = True
        user.permissions = dict(ALL_PERMISSIONS_TRUE)
        user.save()

        action = "created" if created else "updated"
        self.stdout.write(self.style.SUCCESS(f"Primary Superuser {action}: {email}"))
