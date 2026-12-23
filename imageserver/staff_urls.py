# images for signed-in users only. A museum turns this on in its project_urls.py, at an address of its own.
from django.urls import path
from imageserver import views

urlpatterns = [
    # ex: /staffimages/blobs/5dbc3c43-b765-4c10-9d5d/derivatives/Medium/content
    path('<path:image>', views.get_staff_image, name='get_staff_image')
]
