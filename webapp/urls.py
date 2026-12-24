from django.urls import path
from . import setup_views as views
from . import inspection_views as inspection
from . import history_views as history

urlpatterns = [
    path("", views.setup, name="setup"),
    path("inspection/", inspection.inspection_page, name="inspection"),
    path("inspection/start/", inspection.start, name="inspection-start"),
    path("inspection/<uuid:session_id>/prepare/", inspection.prepare, name="inspection-prepare"),
    path("inspection/<uuid:session_id>/images/<uuid:image_id>/remove/", inspection.remove, name="inspection-remove"),
    path("inspection/<uuid:session_id>/batches/<uuid:batch_id>/submit/", inspection.submit, name="inspection-submit"),
    path("inspection/batches/<uuid:batch_id>/retry/", inspection.retry, name="inspection-retry"),
    path("inspection/batches/<uuid:batch_id>/status/", inspection.status, name="inspection-status"),
    path("inspection/images/<uuid:image_id>/crop/", inspection.image_file, name="inspection-image-file"),
    path("inspection/batches/<uuid:batch_id>/references/<uuid:ref_id>/crop/", inspection.reference_file, name="inspection-reference-file"),
    path("inspection-results/", inspection.results_page, name="inspection-results"),
    path("inspection-history/", history.history, name="inspection-history"),
    path("inspection-history/<uuid:project_id>/download/", history.download, name="project-export"),
    path("projects/create/", views.project_create, name="project-create"),
    path("projects/<uuid:pk>/reference-choice/", views.reference_choice, name="reference-choice"),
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
