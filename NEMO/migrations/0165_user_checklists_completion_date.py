import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("NEMO", "0164_facility_managers_can_review_requests"),
    ]

    operations = [
        # The through models use the existing many-to-many tables, so only the state needs to be updated
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="UserSafetyTraining",
                    fields=[
                        (
                            "id",
                            models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID"),
                        ),
                        (
                            "user",
                            models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL),
                        ),
                        (
                            "safety_training",
                            models.ForeignKey(
                                db_column="safetytraining_id",
                                on_delete=django.db.models.deletion.CASCADE,
                                to="NEMO.safetytraining",
                            ),
                        ),
                    ],
                    options={
                        "db_table": "NEMO_user_safety_trainings",
                        "ordering": ["safety_training__display_order", "safety_training__name"],
                        "unique_together": {("user", "safety_training")},
                    },
                ),
                migrations.CreateModel(
                    name="UserOnboardingPhase",
                    fields=[
                        (
                            "id",
                            models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID"),
                        ),
                        (
                            "user",
                            models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL),
                        ),
                        (
                            "onboarding_phase",
                            models.ForeignKey(
                                db_column="onboardingphase_id",
                                on_delete=django.db.models.deletion.CASCADE,
                                to="NEMO.onboardingphase",
                            ),
                        ),
                    ],
                    options={
                        "db_table": "NEMO_user_onboarding_phases",
                        "ordering": ["onboarding_phase__display_order", "onboarding_phase__name"],
                        "unique_together": {("user", "onboarding_phase")},
                    },
                ),
                migrations.AlterField(
                    model_name="user",
                    name="safety_trainings",
                    field=models.ManyToManyField(
                        blank=True, through="NEMO.UserSafetyTraining", to="NEMO.safetytraining"
                    ),
                ),
                migrations.AlterField(
                    model_name="user",
                    name="onboarding_phases",
                    field=models.ManyToManyField(
                        blank=True, through="NEMO.UserOnboardingPhase", to="NEMO.onboardingphase"
                    ),
                ),
            ],
        ),
        migrations.AddField(
            model_name="usersafetytraining",
            name="completion_date",
            field=models.DateField(blank=True, help_text="The date the user completed this safety training", null=True),
        ),
        migrations.AddField(
            model_name="useronboardingphase",
            name="completion_date",
            field=models.DateField(
                blank=True, help_text="The date the user completed this onboarding phase", null=True
            ),
        ),
    ]
