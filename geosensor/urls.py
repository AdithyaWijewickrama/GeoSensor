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
from geosensor import twin_views
from geosensor.views import ingest_view, frontend_view, serve_dist_file

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', frontend_view, name='frontend'),
    path('api/live/ingest/', ingest_view, name='live_ingest'),
    path('api/v1/ingest', ingest_view, name='v1_ingest'),
    path('api/v1/ingest/', ingest_view, name='v1_ingest_slash'),
    path('api/auth/config/', twin_views.auth_config_view, name='auth_config'),
    path('api/auth/google/', twin_views.auth_google_view, name='auth_google'),
    path('api/auth/logout/', twin_views.auth_logout_view, name='auth_logout'),
    path('api/twin/info/', twin_views.info_view, name='twin_info'),
    path('api/twin/library/', twin_views.library_view, name='twin_library'),
    path('api/twin/upload/', twin_views.upload_view, name='twin_upload'),
    path('api/twin/upload/delete/', twin_views.delete_upload_view, name='twin_upload_delete'),
    path('api/sensors/', twin_views.sensors_view, name='sensors'),
    path('api/sensors/add/', twin_views.add_virtual_view, name='sensor_add'),
    path('api/sensors/<slug:slot>/state/', twin_views.state_view, name='sensor_state'),
    path('api/sensors/<slug:slot>/claim/', twin_views.claim_view, name='sensor_claim'),
    path('api/sensors/<slug:slot>/release/', twin_views.release_view, name='sensor_release'),
    path('api/sensors/<slug:slot>/remove/', twin_views.remove_view, name='sensor_remove'),
    path('api/sensors/<slug:slot>/config/', twin_views.config_view, name='sensor_config'),
    path('api/sensors/<slug:slot>/start/', twin_views.start_view, name='sensor_start'),
    path('api/sensors/<slug:slot>/stop/', twin_views.stop_view, name='sensor_stop'),
    path('api/sensors/<slug:slot>/pause/', twin_views.pause_view, name='sensor_pause'),
    path('api/sensors/<slug:slot>/seek/', twin_views.seek_view, name='sensor_seek'),
    path('api/sensors/<slug:slot>/trigger/', twin_views.trigger_view, name='sensor_trigger'),
    path('api/sensors/<slug:slot>/test-link/', twin_views.test_link_view, name='sensor_test_link'),
    re_path(r'^(?P<path>assets/.*)$', serve_dist_file, name='dist_assets'),
    re_path(r'^(?P<path>favicon\.svg)$', serve_dist_file, name='dist_favicon'),
    re_path(r'^(?P<path>[^/]+\.(?:svg|png|jpg|ico|json|txt|js|css))$', serve_dist_file, name='dist_root_files'),
]
