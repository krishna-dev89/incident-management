from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Role, User


class SignUpForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ("username", "email")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.role = Role.END_USER
        if commit:
            user.save()
        return user
