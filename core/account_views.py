"""Account views: teacher sign-up and user profile."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import SignUpForm


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = SignUpForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Account created. An administrator must approve it before you can log in.")
            return redirect("login")
    else:
        form = SignUpForm()
    return render(request, "registration/signup.html", {"form": form})


@login_required
def profile(request):
    """Show the logged-in user's name, email, and role."""
    user = request.user
    if user.is_superuser:
        role = "Administrator"
    elif hasattr(user, "teacher"):
        role = "Teacher"
    else:
        role = "User"

    full_name = user.get_full_name() or (
        user.teacher.full_name if hasattr(user, "teacher") else user.get_username()
    )
    return render(request, "core/profile.html", {
        "full_name": full_name,
        "email": user.email or user.get_username(),
        "role": role,
    })
