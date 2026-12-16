from django.db import migrations

CATEGORIES = [
    ("Class participation", 3, False),
    ("Practical", 8, False),
    ("Project work", 8, False),
    ("Terminal exam", 6, True),
]

OLD_TO_CATEGORY = {
    "Attendance": "Class participation",
    "Learning participation": "Class participation",
    "Participation": "Class participation",
    "Behavioral Change": "Class participation",
    "Task performance": "Practical",
    "Accuracy of knowledge": "Practical",
    "Quality of materials": "Practical",
    "Discussion participation": "Practical",
    "Project Work": "Project work",
    "Time limit": "Project work",
    "Presentation": "Project work",
    "Question-answer": "Project work",
    "Documentation": "Project work",
    "Terminal exam": "Terminal exam",
    "Terminal Performance": "Terminal exam",
}


def to_four_categories(apps, schema_editor):
    Component = apps.get_model("core", "AssessmentComponent")
    Assessment = apps.get_model("core", "Assessment")

    category_objs = {}
    for name, max_marks, trajectory in CATEGORIES:
        obj, _ = Component.objects.update_or_create(
            name=name,
            defaults={
                "group": name,
                "cdc_max_marks": max_marks,
                "used_for_trajectory": trajectory,
            },
        )
        category_objs[name] = obj

    for old in list(Component.objects.all()):
        if old.name in category_objs:
            continue
        target_name = OLD_TO_CATEGORY.get(old.name, "Practical")
        Assessment.objects.filter(component=old).update(component=category_objs[target_name])
        old.delete()

    # Split weight = 100 evenly among items in each (class, subject, category).
    groups = (
        Assessment.objects.values_list("school_class_id", "subject_id", "component_id")
        .distinct()
    )
    for class_id, subject_id, comp_id in groups:
        items = list(
            Assessment.objects.filter(
                school_class_id=class_id,
                subject_id=subject_id,
                component_id=comp_id,
            ).order_by("date", "id")
        )
        n = len(items)
        if n == 0:
            continue
        base_weight = round(100.0 / n, 2)
        for idx, item in enumerate(items):
            if idx == n - 1:
                item.weight = round(100.0 - base_weight * (n - 1), 2)
            else:
                item.weight = base_weight
            item.save(update_fields=["weight"])


class Migration(migrations.Migration):
    dependencies = [("core", "0005_assessment_weight")]
    operations = [migrations.RunPython(to_four_categories, migrations.RunPython.noop)]
