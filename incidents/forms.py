from django import forms

from accounts.models import SupportTeam
from .models import Incident, IncidentAttachment, IncidentComment, Service


class IncidentCreateForm(forms.ModelForm):
    service = forms.ModelChoiceField(
        queryset=Service.objects.filter(is_active=True).select_related("default_support_team"),
        required=False,
        empty_label="Select a service (auto-routes team)",
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    support_team = forms.ModelChoiceField(
        queryset=SupportTeam.objects.filter(is_active=True),
        required=False,
        empty_label="Auto-route based on service",
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Incident
        fields = ["title", "service", "priority", "support_team", "description"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "placeholder": "Brief summary of the issue"}),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 5,
                    "placeholder": "Describe what happened, affected users/systems, and any error messages.",
                }
            ),
            "priority": forms.Select(attrs={"class": "form-control"}),
        }


class IncidentEditForm(forms.ModelForm):
    service = forms.ModelChoiceField(
        queryset=Service.objects.filter(is_active=True),
        required=False,
        empty_label="Uncategorized",
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Incident
        fields = ["title", "service", "priority", "description"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "priority": forms.Select(attrs={"class": "form-control"}),
        }


class IncidentCommentForm(forms.ModelForm):
    class Meta:
        model = IncidentComment
        fields = ["body", "is_internal"]
        widgets = {
            "body": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": "Write an update or reply...",
                }
            ),
        }


class IncidentAttachmentForm(forms.ModelForm):
    class Meta:
        model = IncidentAttachment
        fields = ["file", "is_internal"]
        widgets = {
            "file": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }
