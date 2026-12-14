from django.core.exceptions import SuspiciousOperation
from django.utils.cache import add_never_cache_headers


def refuse_null_characters(get_response):
    """PostgreSQL cannot store or search the character NUL, and nobody types it:
    answer "bad request" (400) instead of failing in the middle of a query."""

    def middleware(request):
        values = [request.path_info]
        for data in (request.GET, request.POST):
            for _, texts in data.lists():
                values.extend(texts)
        if any("\x00" in value for value in values):
            raise SuspiciousOperation("NUL character in the request")
        return get_response(request)

    return middleware


def private_pages(get_response):
    """Keep signed-in pages out of caches, so that the browser's Back button
    cannot show a balance after signing out."""

    def middleware(request):
        response = get_response(request)
        if request.user.is_authenticated and not response.has_header("Cache-Control"):
            add_never_cache_headers(response)
        return response

    return middleware
