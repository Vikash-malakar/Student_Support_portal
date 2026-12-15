from django.db import migrations, models

import core.models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_admin_fixes"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="allowed_departments",
            field=models.ManyToManyField(
                blank=True, related_name="permitted_staff", to="core.department"
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="permissions",
            field=models.JSONField(
                blank=True, default=core.models.default_permissions_dict
            ),
        ),
        migrations.AlterField(
            model_name="complaint",
            name="status",
            field=models.CharField(
                choices=[
                    ("PENDING", "Pending"),
                    ("IN_REVIEW", "In Review"),
                    ("IN_PROGRESS", "In Progress"),
                    ("REPLIED", "Replied"),
                    ("RESOLVED", "Resolved"),
                    ("REOPENED", "Reopened"),
                    ("OVERDUE", "Overdue"),
                    ("REJECTED", "Rejected"),
                    ("CLOSED", "Closed"),
                ],
                default="PENDING",
                max_length=15,
            ),
        ),
        migrations.AlterModelOptions(
            name="reply",
            options={"ordering": ["created_at"], "verbose_name_plural": "replies"},
        ),
    ]
