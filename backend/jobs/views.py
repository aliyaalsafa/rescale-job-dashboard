"""Translate HTTP requests to the shared job operations."""

from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .models import Job
from .pagination import job_page
from .serializers import (
    AdvanceJobInput,
    ChangeStatusInput,
    CreateJobInput,
    JobOutput,
    ListJobsInput,
)


def reject_query_params(request):
    # An expectation sent in the URL instead of the body must never be ignored.
    if request.query_params:
        raise ValidationError({"query": ["Only the job list accepts query parameters."]})


def validated_body(request, serializer_class):
    reject_query_params(request)
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class JobList(APIView):
    def get(self, request):
        # QueryDict.dict() would silently keep the last of two status filters.
        for key, values in request.query_params.lists():
            if len(values) != 1:
                raise ValidationError({key: ["Supply this parameter only once."]})
        query = ListJobsInput(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        return Response(job_page(**query.validated_data))

    def post(self, request):
        data = validated_body(request, CreateJobInput)
        job = services.create_job(data["name"])
        return Response(JobOutput(job).data, status=201)


class JobDetail(APIView):
    def get(self, request, job_id):
        reject_query_params(request)
        job = Job.objects.get(pk=job_id)
        return Response(JobOutput(job).data)

    def patch(self, request, job_id):
        data = validated_body(request, ChangeStatusInput)
        job = services.change_status(
            job_id, data["status"], expected_status=data.get("expected_status")
        )
        return Response(JobOutput(job).data)

    def delete(self, request, job_id):
        reject_query_params(request)
        if request.data != {}:
            raise ValidationError({"body": ["Delete accepts only the job ID in the URL."]})
        services.delete_job(job_id)
        return Response(status=204)


class AdvanceJob(APIView):
    def post(self, request, job_id):
        data = validated_body(request, AdvanceJobInput)
        job = services.advance_job(
            job_id, data["new_status"], expected_status=data["expected_status"]
        )
        return Response(JobOutput(job).data)
