"""Links between pages of a paginated list.

Page 1 lives at the bare path. A link to `?page=1` makes Google crawl a second copy of
the first page, so `page_href` leaves the page parameter off for page 1.
"""

from urllib.parse import urlencode

from django import template

register = template.Library()

KEPT_PARAMS = ("q", "per_page")


@register.simple_tag(takes_context=True)
def page_href(context, number):
    """The URL for page `number` of the current list, with the search and page-size kept."""
    request = context.get("request")
    params = {}
    if int(number) > 1:
        params["page"] = number
    if request is not None:
        for key in KEPT_PARAMS:
            value = request.GET.get(key)
            if value:
                params[key] = value
    path = request.path if request is not None else ""
    if params:
        return f"{path}?{urlencode(params)}"
    return path or "?"
