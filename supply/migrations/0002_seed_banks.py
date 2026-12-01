from django.db import migrations

# (name, short name, Islamic bank?)
BANKS = [
    ("Islami Bank Bangladesh PLC", "IBBL", True),
    ("Al-Arafah Islami Bank PLC", "AIBL", True),
    ("BRAC Bank PLC", "BRAC", False),
    ("IFIC Bank PLC", "IFIC", False),
    ("Sonali Bank PLC", "Sonali", False),
    ("Janata Bank PLC", "Janata", False),
    ("Agrani Bank PLC", "Agrani", False),
    ("Rupali Bank PLC", "Rupali", False),
    ("Bangladesh Krishi Bank", "BKB", False),
    ("BASIC Bank", "BASIC", False),
    ("Dutch-Bangla Bank PLC", "DBBL", False),
    ("The City Bank PLC", "City", False),
    ("Eastern Bank PLC", "EBL", False),
    ("Prime Bank PLC", "Prime", False),
    ("Mutual Trust Bank PLC", "MTB", False),
    ("Standard Chartered Bank Bangladesh", "SCB", False),
    ("HSBC Bangladesh", "HSBC", False),
    ("Social Islami Bank PLC", "SIBL", True),
    ("EXIM Bank PLC", "EXIM", True),
    ("First Security Islami Bank PLC", "FSIBL", True),
    ("Shahjalal Islami Bank PLC", "SJIBL", True),
    ("Union Bank PLC", "Union", True),
    ("Southeast Bank PLC", "SEBL", False),
    ("United Commercial Bank PLC", "UCB", False),
    ("Pubali Bank PLC", "Pubali", False),
    ("Bank Asia PLC", "Bank Asia", False),
    ("Trust Bank PLC", "TBL", False),
    ("NCC Bank PLC", "NCC", False),
    ("Jamuna Bank PLC", "Jamuna", False),
    ("One Bank PLC", "One", False),
    ("Uttara Bank PLC", "Uttara", False),
    ("Premier Bank PLC", "Premier", False),
    ("Mercantile Bank PLC", "MBL", False),
    ("National Bank PLC", "NBL", False),
    ("Dhaka Bank PLC", "Dhaka", False),
]


def add_banks(apps, schema_editor):
    Bank = apps.get_model("supply", "Bank")
    for name, short, islamic in BANKS:
        Bank.objects.get_or_create(name=name, defaults={"short_name": short, "is_islamic": islamic})


def remove_banks(apps, schema_editor):
    apps.get_model("supply", "Bank").objects.filter(accounts__isnull=True, name__in=[b[0] for b in BANKS]).delete()


class Migration(migrations.Migration):
    dependencies = [("supply", "0001_initial")]
    operations = [migrations.RunPython(add_banks, remove_banks)]
