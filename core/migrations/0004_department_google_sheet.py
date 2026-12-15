from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_permissions_and_statuses"),
    ]

    operations = [
        migrations.AddField(
            model_name="department",
            name="google_sheet_id",
            field=models.CharField(
                blank=True,
                max_length=120,
                help_text=(
                    "Google Sheet ID (or the full sheet URL, either is accepted when saving) "
                    "that every new complaint for this department is also mirrored into."
                ),
            ),
        ),
    ]
