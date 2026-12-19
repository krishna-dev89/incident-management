from django import forms

from accounts.models import SupportTeam
from .models import Incident, IncidentComment


class IncidentCreateForm(forms.ModelForm):
    support_team = forms.ModelChoiceField(
        queryset=SupportTeam.objects.filter(is_active=True),
        required=False,
    )

    class Meta:
        model = Incident
        fields = ["title", "description", "priority", "support_team"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "priority": forms.Select(attrs={"class": "form-control"}),
            "support_team": forms.Select(attrs={"class": "form-control"}),
        }


class IncidentCommentForm(forms.ModelForm):
    class Meta:
        model = IncidentComment
        fields = ["body", "is_internal"]
        widgets = {
            "body": forms.Textarea(attrs={"class": "form-control", "rows": 4}),
        }
