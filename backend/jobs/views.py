"""Translate HTTP requests to the shared job operations."""

from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from . import queries, services
from .models import Job
from .pagination import job_page
from .serializers import (
    ActivityInput,
    ActivityOutput,
    AdvanceJobInput,
    ChangeStatusInput,
    CreateJobInput,
    JobOutput,
    ListJobsInput,
    SummaryOutput,
)


def reject_query_params(request):
    # An expectation sent in the URL instead of the body must never be ignored.
    if request.query_params:
        raise ValidationError({"query": ["This endpoint accepts no query parameters."]})


def validated_query(request, serializer_class):
    # QueryDict.dict() alone would silently keep the last of two values.
    for key, values in request.query_params.lists():
        if len(values) != 1:
            raise ValidationError({key: ["Supply this parameter only once."]})
    query = serializer_class(data=request.query_params.dict())
    query.is_valid(raise_exception=True)
    return query.validated_data


def validated_body(request, serializer_class):
    reject_query_params(request)
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class JobList(APIView):
    def get(self, request):
        params = validated_query(request, ListJobsInput)
        return Response(job_page(**params))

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


class JobSummary(APIView):
    def get(self, request):
        reject_query_params(request)
        return Response(SummaryOutput(queries.job_summary()).data)


class JobActivity(APIView):
    def get(self, request):
        params = validated_query(request, ActivityInput)
        report = queries.job_activity(params["hours"])
        return Response(ActivityOutput(report).data)
