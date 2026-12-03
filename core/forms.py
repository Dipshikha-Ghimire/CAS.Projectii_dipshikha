from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm

from .models import Score, Teacher


class EmailAuthenticationForm(AuthenticationForm):
    username = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"autocomplete": "email", "class": "field"}),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "class": "field"}),
    )

    def clean(self):
        email = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")
        if email:
            user_model = get_user_model()
            matches = list(user_model._default_manager.filter(email__iexact=email)[:2])
            if len(matches) == 1:
                user = matches[0]
                self.cleaned_data["username"] = getattr(user, user_model.USERNAME_FIELD)
                # A correct password on an account that is not approved yet gets a clear message.
                if password and not user.is_active and user.check_password(password):
                    raise forms.ValidationError(
                        "Your account is waiting for administrator approval.", code="pending")
        return super().clean()


class SignUpForm(forms.Form):
    first_name = forms.CharField(max_length=60, label="First name", error_messages={
        "required": "Please enter your first name."})
    last_name = forms.CharField(max_length=60, label="Last name", error_messages={
        "required": "Please enter your last name."})
    email = forms.EmailField(max_length=150, label="Email", error_messages={
        "required": "Please enter your email address.",
        "invalid": "Enter a valid email address, for example name@school.edu.np."})
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput, error_messages={
        "required": "Please choose a password."})
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput, error_messages={
        "required": "Please type the password again."})

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model()._default_manager.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Try logging in.")
        return email

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two passwords do not match.")
        return cleaned

    def save(self):
        """Create an inactive teacher account. An administrator approves it in the admin panel."""
        data = self.cleaned_data
        user = get_user_model()._default_manager.create_user(
            username=data["email"], email=data["email"], password=data["password1"],
            first_name=data["first_name"], last_name=data["last_name"], is_active=False)
        Teacher.objects.create(user=user, full_name=f"{data['first_name']} {data['last_name']}".strip())
        return user


class ScoreEntryForm(forms.Form):
    def __init__(self, *args, assessment, enrollments, **kwargs):
        super().__init__(*args, **kwargs)
        self.assessment = assessment
        self.student_fields = {}
        existing_scores = {
            score.student_id: score for score in Score.objects.filter(assessment=assessment)
        }
        for enrollment in enrollments:
            student = enrollment.student
            field_name = f"marks_{student.pk}"
            score = existing_scores.get(student.pk)
            self.fields[field_name] = forms.DecimalField(
                label=student.full_name,
                required=False,
                min_value=0,
                max_value=Decimal(str(assessment.max_marks)),
                max_digits=8,
                decimal_places=2,
                initial=score.marks_obtained if score else None,
                widget=forms.NumberInput(attrs={
                    "class": "mark-input",
                    "min": "0",
                    "max": str(assessment.max_marks),
                    "step": "0.5",
                }),
            )
            self.student_fields[student.pk] = field_name

    def clean(self):
        cleaned_data = super().clean()
        if not any(cleaned_data.get(name) is not None for name in self.student_fields.values()):
            raise forms.ValidationError("Enter marks for at least one student.")
        return cleaned_data