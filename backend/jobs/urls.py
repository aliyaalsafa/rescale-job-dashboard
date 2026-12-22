"""Each URL selects its own write policy. No request field can change it."""

from django.urls import path

from .views import AdvanceJob, JobDetail, JobList

urlpatterns = [
    path("", JobList.as_view(), name="job-list"),
    path("<int:job_id>/", JobDetail.as_view(), name="job-detail"),
    path("<int:job_id>/advance/", AdvanceJob.as_view(), name="job-advance"),
]
