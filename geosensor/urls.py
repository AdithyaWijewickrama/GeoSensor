"""
URL configuration for geosensor project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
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
from django.urls import path, re_path
from geosensor.views import ingest_view, frontend_view, serve_dist_file

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', frontend_view, name='frontend'),
    path('api/live/ingest/', ingest_view, name='live_ingest'),
    path('api/v1/ingest', ingest_view, name='v1_ingest'),
    path('api/v1/ingest/', ingest_view, name='v1_ingest_slash'),
    re_path(r'^(?P<path>assets/.*)$', serve_dist_file, name='dist_assets'),
    re_path(r'^(?P<path>favicon\.svg)$', serve_dist_file, name='dist_favicon'),
    re_path(r'^(?P<path>[^/]+\.(?:svg|png|jpg|ico|json|txt|js|css))$', serve_dist_file, name='dist_root_files'),
]
