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
