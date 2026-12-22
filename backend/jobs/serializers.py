"""Input serializers accept only public fields. Writes stay in services.py."""

from rest_framework import serializers

from .models import Job, Status


class JobOutput(serializers.ModelSerializer):
    # All five fields live on Job. Serializing a page never loads its history.
    class Meta:
        model = Job
        fields = ("id", "name", "current_status", "created_at", "updated_at")
        read_only_fields = fields


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        # DRF normally ignores extra fields. A misspelled expected_status
        # would silently turn a conditional PATCH into an unconditional one.
        if isinstance(data, dict):
            unknown = data.keys() - self.fields.keys()
            if unknown:
                raise serializers.ValidationError({key: ["Unknown field."] for key in unknown})
        return super().to_internal_value(data)


class CreateJobInput(StrictInput):
    name = serializers.CharField(max_length=255)

    def validate_name(self, value):
        # CharField also accepts numbers and converts them to strings.
        if not isinstance(self.initial_data["name"], str):
            raise serializers.ValidationError("Supply a text name.")
        return value


class ChangeStatusInput(StrictInput):
    status = serializers.ChoiceField(choices=Status.choices)
    expected_status = serializers.ChoiceField(choices=Status.choices, required=False)


class AdvanceJobInput(StrictInput):
    new_status = serializers.ChoiceField(choices=Status.choices)
    expected_status = serializers.ChoiceField(choices=Status.choices)


class ListJobsInput(StrictInput):
    status = serializers.ChoiceField(choices=Status.choices, required=False)
    limit = serializers.IntegerField(min_value=1, max_value=100, default=25)
    cursor = serializers.CharField(required=False, max_length=512, trim_whitespace=False)


class ActivityInput(StrictInput):
    # Query parameters arrive as strings. Reject decimal forms like "24.0".
    hours = serializers.CharField(default="24", max_length=3, trim_whitespace=False)

    def validate_hours(self, value):
        if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 168:
            raise serializers.ValidationError("Supply a whole number of hours from 1 to 168.")
        return int(value)


class SummaryOutput(serializers.Serializer):
    as_of = serializers.DateTimeField()
    total_jobs = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())


class RecentFailureOutput(serializers.Serializer):
    job_id = serializers.IntegerField()
    name = serializers.CharField()
    last_failed_at = serializers.DateTimeField()
    current_status = serializers.CharField()


class ActivityOutput(serializers.Serializer):
    window_start = serializers.DateTimeField()
    window_end = serializers.DateTimeField()
    events = serializers.DictField(child=serializers.IntegerField())
    distinct_jobs_failed = serializers.IntegerField()
    recent_failures = RecentFailureOutput(many=True)
    recent_failures_truncated = serializers.BooleanField()
