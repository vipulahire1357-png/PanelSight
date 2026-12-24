from django.urls import path
from . import setup_views as views

urlpatterns = [
    path("", views.setup, name="setup"),
    path("projects/create/", views.project_create, name="project-create"),
    path("projects/<uuid:pk>/archive/", views.project_archive, name="project-archive"),
    path("verticals/create/", views.vertical_create, name="vertical-create"),
    path("verticals/<uuid:pk>/prepare/", views.image_prepare, name="image-prepare"),
    path("verticals/<uuid:pk>/images/<uuid:ref_id>/remove/", views.image_remove, name="image-remove"),
    path("verticals/<uuid:pk>/generate/", views.generate, name="generate"),
    path("verticals/<uuid:pk>/jobs/<uuid:job_id>/retry/", views.retry, name="retry"),
    path("verticals/<uuid:pk>/detail/", views.vertical_detail, name="vertical-detail"),
    path("jobs/<uuid:pk>/status/", views.job_status, name="job-status"),
    path("images/<uuid:pk>/<str:kind>/", views.image_file, name="image-file"),
]

