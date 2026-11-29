"""
URL configuration for help_lifeplus project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.apps import apps
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static


urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('members/', include('members.urls')),
    path('savings/', include('savings.urls')),
    path('loans/', include('loans.urls')),
    path('audit/', include('audit.urls')),
    path('mono/', include('mono.urls')),
    path('herald/', include('herald.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.HELP_LIFEPLUS_ENABLED and apps.is_installed('apps.hlp_ledgers'):
    urlpatterns += [
        path('help-lifeplus/', include('apps.hlp_ledgers.urls')),
        path('help-lifeplus/reports/', include('apps.hlp_reports.urls')),
        path('api/v1/help-lifeplus/', include('apps.hlp_api.urls')),
    ]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
