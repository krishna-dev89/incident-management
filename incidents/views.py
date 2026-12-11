from django.shortcuts import render

from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from accounts.models import Role
from .models import Incident, Priority, Status


@login_required
def incident_list(request):
    
  
