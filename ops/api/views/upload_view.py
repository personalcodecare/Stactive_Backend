# ops/api/views/upload_view.py
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
import boto3
from botocore.exceptions import ClientError
import uuid
import os

from ops.models import Upload
from ops.models.uploads import UPLOAD_ROLE


class UploadViewSet(viewsets.ViewSet):
    """
    Upload-related endpoints for presigned URLs and confirmation.
    """
    permission_classes = [permissions.IsAuthenticated]


    @action(
        detail=False, 
        methods=["post"], 
        url_path="presign",
        permission_classes=[permissions.IsAuthenticated]
    )
    def batch_presign_upload(self, request):
        """
        POST /api/uploads/presign/
        
        Body (Batch):
        {
            "uploads": [
                {
                    "filename": "image1.jpg",
                    "content_type": "image/jpeg", 
                    "owner_type": "stack",
                    "owner_id": 123,
                    "role": "image"
                }
            ]
        }
        
        Body (Single file - for backward compatibility):
        {
            "filename": "image.jpg",
            "content_type": "image/jpeg", 
            "owner_type": "stack",
            "owner_id": 123,
            "role": "image"
        }
        
        Returns:
        {
            "uploads": [
                {
                    "upload_id": "uuid",
                    "bucket": "bucket-name",
                    "key": "path/to/file",
                    "region": "us-east-2",
                    "presigned_url": "https://s3.amazonaws.com/...",
                    "fields": {...},
                    "expires_in": 3600
                }
            ]
        }
        """
        # Check if this is a single file request (backward compatibility)
        if "uploads" not in request.data and "filename" in request.data:
            # Convert single file request to batch format
            uploads_data = [request.data]
        else:
            # Batch request
            uploads_data = request.data.get("uploads", [])
        
        if not uploads_data:
            return Response(
                {"detail": "uploads array is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if len(uploads_data) > 10:  # Limit batch size
            return Response(
                {"detail": "Maximum 10 files per batch"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        results = []
        errors = []
        
        for i, upload_data in enumerate(uploads_data):
            try:
                # Get request data
                filename = upload_data.get("filename")
                content_type = upload_data.get("content_type", "application/octet-stream")
                owner_type = upload_data.get("owner_type")
                owner_id = upload_data.get("owner_id")
                role = upload_data.get("role", "other")

                # Validate required fields
                if not all([filename, owner_type, owner_id]):
                    errors.append({
                        "index": i,
                        "error": "filename, owner_type, and owner_id are required"
                    })
                    continue

                # Validate owner_type and get ContentType
                try:
                    owner_ct = ContentType.objects.get(model=owner_type.lower())
                except ContentType.DoesNotExist:
                    errors.append({
                        "index": i,
                        "error": f"Invalid owner_type: {owner_type}"
                    })
                    continue

                # Validate role
                valid_roles = [choice[0] for choice in UPLOAD_ROLE]
                if role not in valid_roles:
                    errors.append({
                        "index": i,
                        "error": f"Invalid role. Must be one of: {valid_roles}"
                    })
                    continue

                # Check if owner object exists
                try:
                    owner_model = owner_ct.model_class()
                    owner_obj = owner_model.objects.get(id=owner_id)
                except owner_model.DoesNotExist:
                    errors.append({
                        "index": i,
                        "error": f"{owner_type} with id {owner_id} not found"
                    })
                    continue

                # Generate unique upload ID and S3 key
                upload_id = str(uuid.uuid4())
                
                # Get S3 settings
                bucket = getattr(settings, "AWS_STORAGE_BUCKET_NAME", None)
                region = getattr(settings, "AWS_S3_REGION_NAME", "us-east-2")
                
                if not bucket:
                    errors.append({
                        "index": i,
                        "error": "AWS_STORAGE_BUCKET_NAME not configured"
                    })
                    continue

                # Generate S3 key with structured path
                file_ext = os.path.splitext(filename)[1].lower()
                safe_filename = f"{upload_id}{file_ext}"
                key = f"uploads/{owner_type}/{owner_id}/{role}/{safe_filename}"

                # Create S3 client
                session = boto3.Session(region_name=region)
                s3_client = session.client('s3')

                # Generate presigned URL for PUT upload
                presigned_url = s3_client.generate_presigned_url(
                    'put_object',
                    Params={
                        'Bucket': bucket,
                        'Key': key,
                        'ContentType': content_type,
                    },
                    ExpiresIn=3600  # 1 hour
                )

                results.append({
                    "upload_id": upload_id,
                    "bucket": bucket,
                    "key": key,
                    "region": region,
                    "presigned_url": presigned_url,
                    "fields": {
                        "Content-Type": content_type,
                    },
                    "expires_in": 3600,
                    "original_data": upload_data  # Include original data for confirm step
                })
                
            except Exception as e:
                errors.append({
                    "index": i,
                    "error": f"Unexpected error: {str(e)}"
                })
        
        response_data = {
            "uploads": results,
            "errors": errors,
            "success_count": len(results),
            "error_count": len(errors)
        }
        
        # Return 207 Multi-Status if there are mixed results
        if errors and results:
            return Response(response_data, status=status.HTTP_207_MULTI_STATUS)
        elif errors:
            return Response(response_data, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response(response_data, status=status.HTTP_200_OK)


    @action(
        detail=False, 
        methods=["post"], 
        url_path="confirm",
        permission_classes=[permissions.IsAuthenticated]
    )
    def batch_confirm_upload(self, request):
        """
        POST /api/uploads/confirm/
        
        Body (Batch):
        {
            "uploads": [
                {
                    "upload_id": "uuid",
                    "bucket": "bucket-name", 
                    "key": "path/to/file",
                    "region": "us-east-2",
                    "owner_type": "stack",
                    "owner_id": 123,
                    "role": "image",
                    "filename": "image.jpg",
                    "content_type": "image/jpeg",
                    "size_bytes": 1024000
                }
            ]
        }
        
        Body (Single file - for backward compatibility):
        {
            "upload_id": "uuid",
            "bucket": "bucket-name", 
            "key": "path/to/file",
            "region": "us-east-2",
            "owner_type": "stack",
            "owner_id": 123,
            "role": "image",
            "filename": "image.jpg",
            "content_type": "image/jpeg",
            "size_bytes": 1024000
        }
        
        Returns:
        {
            "uploads": [
                {
                    "upload_id": 123,
                    "message": "Upload confirmed successfully"
                }
            ],
            "errors": [],
            "success_count": 1,
            "error_count": 0
        }
        """
        # Check if this is a single file request (backward compatibility)
        if "uploads" not in request.data and "upload_id" in request.data:
            # Convert single file request to batch format
            uploads_data = [request.data]
        else:
            # Batch request
            uploads_data = request.data.get("uploads", [])
        
        if not uploads_data:
            return Response(
                {"detail": "uploads array is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if len(uploads_data) > 10:  # Limit batch size
            return Response(
                {"detail": "Maximum 10 files per batch"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        results = []
        errors = []
        
        for i, upload_data in enumerate(uploads_data):
            try:
                # Get request data
                upload_id = upload_data.get("upload_id")
                bucket = upload_data.get("bucket")
                key = upload_data.get("key")
                region = upload_data.get("region")
                owner_type = upload_data.get("owner_type")
                owner_id = upload_data.get("owner_id")
                role = upload_data.get("role", "other")
                filename = upload_data.get("filename")
                content_type = upload_data.get("content_type", "application/octet-stream")
                size_bytes = upload_data.get("size_bytes")

                # Validate required fields
                required_fields = ["upload_id", "bucket", "key", "region", "owner_type", "owner_id", "filename"]
                missing_fields = [field for field in required_fields if not upload_data.get(field)]
                
                if missing_fields:
                    errors.append({
                        "index": i,
                        "error": f"Missing required fields: {missing_fields}"
                    })
                    continue

                # Validate owner_type and get ContentType
                try:
                    owner_ct = ContentType.objects.get(model=owner_type.lower())
                except ContentType.DoesNotExist:
                    errors.append({
                        "index": i,
                        "error": f"Invalid owner_type: {owner_type}"
                    })
                    continue

                # Validate role
                valid_roles = [choice[0] for choice in UPLOAD_ROLE]
                if role not in valid_roles:
                    errors.append({
                        "index": i,
                        "error": f"Invalid role. Must be one of: {valid_roles}"
                    })
                    continue

                # Check if owner object exists
                try:
                    owner_model = owner_ct.model_class()
                    owner_obj = owner_model.objects.get(id=owner_id)
                except owner_model.DoesNotExist:
                    errors.append({
                        "index": i,
                        "error": f"{owner_type} with id {owner_id} not found"
                    })
                    continue

                # Check if S3 object exists
                try:
                    session = boto3.Session(region_name=region)
                    s3_client = session.client('s3')
                    s3_client.head_object(Bucket=bucket, Key=key)
                except ClientError as e:
                    if e.response['Error']['Code'] == '404':
                        errors.append({
                            "index": i,
                            "error": "File not found in S3"
                        })
                        continue
                    else:
                        errors.append({
                            "index": i,
                            "error": f"S3 error: {str(e)}"
                        })
                        continue

                # Create Upload record
                with transaction.atomic():
                    upload = Upload.objects.create(
                        owner_ct=owner_ct,
                        owner_id=owner_id,
                        role=role,
                        bucket=bucket,
                        key=key,
                        region=region,
                        is_public=False,  # Default to private
                        original_filename=filename,
                        content_type=content_type,
                        size_bytes=size_bytes,
                    )

                    results.append({
                        "upload_id": upload.id,
                        "message": "Upload confirmed successfully",
                        "original_upload_id": upload_id
                    })
                    
            except Exception as e:
                errors.append({
                    "index": i,
                    "error": f"Failed to create upload record: {str(e)}"
                })
        
        response_data = {
            "uploads": results,
            "errors": errors,
            "success_count": len(results),
            "error_count": len(errors)
        }
        
        # Return 207 Multi-Status if there are mixed results
        if errors and results:
            return Response(response_data, status=status.HTTP_207_MULTI_STATUS)
        elif errors:
            return Response(response_data, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response(response_data, status=status.HTTP_201_CREATED)

    @action(
        detail=False,
        methods=["delete"],
        url_path="batch-delete",
        permission_classes=[permissions.IsAuthenticated]
    )
    def batch_delete(self, request):
        """
        DELETE /api/uploads/batch-delete/
        Body:
        {
            "uploads": [
                {"upload_id": 123},
                {"bucket": "my-bucket", "key": "uploads/stack/12/image/file.jpg"}
            ]
        }
        """
        uploads_data = request.data.get("uploads", [])
        if not uploads_data:
            return Response({"detail": "uploads array required"}, status=status.HTTP_400_BAD_REQUEST)

        results, errors = [], []

        for i, data in enumerate(uploads_data):
            try:
                upload_id = data.get("upload_id")
                bucket, key = data.get("bucket"), data.get("key")

                if upload_id:
                    upload = Upload.objects.get(id=upload_id)
                    bucket, key = upload.bucket, upload.key
                else:
                    upload = Upload.objects.filter(bucket=bucket, key=key).first()

                if not upload:
                    errors.append({"index": i, "error": "Upload not found"})
                    continue

                s3_client = boto3.client("s3", region_name=upload.region)
                s3_client.delete_object(Bucket=bucket, Key=key)
                upload.delete()
                results.append({"index": i, "message": f"Deleted {key}"})

            except Exception as e:
                errors.append({"index": i, "error": str(e)})

        return Response({
            "deleted": len(results),
            "failed": len(errors),
            "results": results,
            "errors": errors
        }, status=status.HTTP_200_OK if not errors else status.HTTP_207_MULTI_STATUS)

    @action(
        detail=False,
        methods=["post"],
        url_path="batch-replace",
        permission_classes=[permissions.IsAuthenticated]
    )
    def batch_replace(self, request):
        """
        POST /api/uploads/batch-replace/
        Body:
        {
            "uploads": [
                {"upload_id": 123, "filename": "new1.jpg", "content_type": "image/jpeg"},
                {"upload_id": 124, "filename": "new2.jpg", "content_type": "image/jpeg"}
            ]
        }
        """
        uploads_data = request.data.get("uploads", [])
        if not uploads_data:
            return Response({"detail": "uploads array required"}, status=status.HTTP_400_BAD_REQUEST)

        results, errors = [], []

        for i, data in enumerate(uploads_data):
            try:
                upload_id = data.get("upload_id")
                filename = data.get("filename")
                content_type = data.get("content_type", "application/octet-stream")

                if not upload_id or not filename:
                    errors.append({"index": i, "error": "upload_id and filename required"})
                    continue

                upload = Upload.objects.get(id=upload_id)
                bucket, region = upload.bucket, upload.region

                s3 = boto3.client("s3", region_name=region)
                s3.delete_object(Bucket=bucket, Key=upload.key)

                new_key = f"uploads/{upload.owner_ct.model}/{upload.owner_id}/{upload.role}/{uuid.uuid4()}{os.path.splitext(filename)[1]}"
                presigned_url = s3.generate_presigned_url(
                    "put_object",
                    Params={"Bucket": bucket, "Key": new_key, "ContentType": content_type},
                    ExpiresIn=3600,
                )

                upload.key = new_key
                upload.original_filename = filename
                upload.content_type = content_type
                upload.save()

                results.append({
                    "index": i,
                    "upload_id": upload_id,
                    "bucket": bucket,
                    "region": region,
                    "key": new_key,
                    "presigned_url": presigned_url,
                    "fields": {"Content-Type": content_type},
                    "expires_in": 3600,
                    "message": "Ready for new upload"
                })

            except Exception as e:
                errors.append({"index": i, "error": str(e)})

        return Response({
            "success_count": len(results),
            "error_count": len(errors),
            "uploads": results,
            "errors": errors
        }, status=status.HTTP_200_OK if not errors else status.HTTP_207_MULTI_STATUS)


