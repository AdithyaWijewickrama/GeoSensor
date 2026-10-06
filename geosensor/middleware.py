"""Lets the Hugging Face Space page show the app in its iframe, and no other site."""
from django.conf import settings


class FrameAncestorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        allowed = ' '.join(getattr(settings, 'FRAME_ANCESTORS', []))
        response['Content-Security-Policy'] = f"frame-ancestors 'self' {allowed}".strip()
        return response
