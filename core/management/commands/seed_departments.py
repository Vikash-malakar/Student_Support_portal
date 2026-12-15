from django.core.management.base import BaseCommand

from core.models import Department

DEPARTMENTS = [
    (
        "ACAD",
        "Academic & Faculty Support",
        "Academic Cell",
        "academic@cybrom.edu",
        "Dr. Anand Verma",
        24,
        "Queries related to lectures, faculty guidance, attendance credit, and course syllabus.",
    ),
    (
        "EXAM",
        "Examination & Evaluation Cell",
        "Exam Cell",
        "exam@cybrom.edu",
        "Prof. Rajesh Kulkarni",
        24,
        "Admit cards, semester marksheet discrepancies, revaluation, and backlog queries.",
    ),
    (
        "ACCT",
        "Accounts & Fee Section",
        "Accounts Office",
        "accounts@cybrom.edu",
        "Rajesh Mathur",
        48,
        "Tuition receipts, refund processing, scholarship adjustments, and no-dues clearance.",
    ),
    (
        "TNP",
        "Training & Placement Cell (T&P)",
        "T&P Cell",
        "placement@cybrom.edu",
        "Prof. Neha Sharma",
        24,
        "Campus placement drives, corporate interviews, internship NOCs, and skill workshops.",
    ),
    (
        "INFRA",
        "IT & Lab Infrastructure Cell",
        "IT & Labs",
        "infrastructure@cybrom.edu",
        "Vikas Sen",
        12,
        "Computer lab workstations, Wi-Fi access, cloud servers, development IDEs, and LMS portals.",
    ),
    (
        "HOSTEL",
        "Hostel & Campus Facilities",
        "Campus Living",
        "hostel@cybrom.edu",
        "Major (Retd.) B. S. Rawat",
        24,
        "Hostel allotment, mess food hygiene, library services, security, and transport buses.",
    ),
]


class Command(BaseCommand):
    help = "Create or populate starter departments with complete details"

    def handle(self, *args, **options):
        for code, name, short_name, email, head, sla, description in DEPARTMENTS:
            obj, created = Department.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "short_name": short_name,
                    "email": email,
                    "head": head,
                    "sla_hours": sla,
                    "description": description,
                },
            )
            if not created:
                updated_fields = []
                for field, value in [
                    ("email", email),
                    ("head", head),
                    ("description", description),
                    ("short_name", short_name),
                ]:
                    if not getattr(obj, field):
                        setattr(obj, field, value)
                        updated_fields.append(field)
                if updated_fields:
                    obj.save(update_fields=updated_fields)
            self.stdout.write(("Created " if created else "Exists ") + obj.name)
        self.stdout.write(self.style.SUCCESS("All departments seeded successfully."))
