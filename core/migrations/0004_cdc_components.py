from django.db import migrations

CLASS_PART = "Class participation"
TERMINAL = "Terminal exam"
PRACTICAL = "Practical / project work"

# (name, group, CDC marks, used for the trend chart)
CDC = [
    ("Attendance", CLASS_PART, 1, False),
    ("Learning participation", CLASS_PART, 2, False),
    ("Terminal exam", TERMINAL, 6, True),
    ("Accuracy of knowledge", PRACTICAL, 2, False),
    ("Quality of materials", PRACTICAL, 2, False),
    ("Discussion participation", PRACTICAL, 2, False),
    ("Task performance", PRACTICAL, 2, False),
    ("Time limit", PRACTICAL, 2, False),
    ("Presentation", PRACTICAL, 2, False),
    ("Question-answer", PRACTICAL, 2, False),
    ("Documentation", PRACTICAL, 2, False),
]
OLD = ["Participation", "Project Work", "Behavioral Change"]


def to_cdc(apps, schema_editor):
    Component = apps.get_model("core", "AssessmentComponent")
    Assessment = apps.get_model("core", "Assessment")
    # The old "Terminal Performance" keeps its id, so existing assessments stay linked.
    Component.objects.filter(name="Terminal Performance").update(name="Terminal exam")
    for name, group, marks, trend in CDC:
        Component.objects.update_or_create(
            name=name, defaults={"group": group, "cdc_max_marks": marks, "used_for_trajectory": trend})
    # Old components that are not in the CDC scheme: delete if unused, otherwise keep with 0 marks.
    for name in OLD:
        old = Component.objects.filter(name=name).first()
        if old is None:
            continue
        if Assessment.objects.filter(component=old).exists():
            Component.objects.filter(pk=old.pk).update(cdc_max_marks=0, used_for_trajectory=False)
        else:
            old.delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0003_assessmentcomponent_group")]
    operations = [migrations.RunPython(to_cdc, migrations.RunPython.noop)]