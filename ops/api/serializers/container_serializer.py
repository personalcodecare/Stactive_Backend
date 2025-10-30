# ops/api/serializers/container_serializer.py
from rest_framework import serializers
from ops.models import Container  # assumes ops/models/container.py exists

class ContainerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Container
        fields = "__all__"   # keep generic; narrow later if you prefer
        read_only_fields = ["id"]
