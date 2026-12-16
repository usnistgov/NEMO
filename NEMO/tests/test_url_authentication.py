from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.shortcuts import resolve_url
from django.test import RequestFactory, TestCase
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView


def _pattern_arguments(pattern):
    converters = getattr(pattern, "converters", {})
    groups = pattern.regex.groups
    named_groups = pattern.regex.groupindex
    values = {}
    for name, converter in converters.items():
        values[name] = 1 if converter.__class__.__name__ == "IntConverter" else ("json" if name == "format" else "1")
    for name in named_groups:
        values.setdefault(name, "json" if name == "format" else "1")
    return values, groups - len(named_groups), bool(named_groups)


def _walk_url_patterns(
    patterns, prefix="", inherited_kwargs=None, inherited_defaults=None, groups=0, has_named_groups=False
):
    inherited_kwargs = inherited_kwargs or {}
    inherited_defaults = inherited_defaults or {}
    for pattern in patterns:
        arguments, pattern_groups, pattern_has_named_groups = _pattern_arguments(pattern.pattern)
        kwargs = {**inherited_kwargs, **arguments}
        defaults = {
            **inherited_defaults,
            **getattr(pattern, "default_kwargs", getattr(pattern, "default_args", {})),
        }
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            yield from _walk_url_patterns(
                pattern.url_patterns,
                route,
                kwargs,
                defaults,
                groups + pattern_groups,
                has_named_groups or pattern_has_named_groups,
            )
        elif isinstance(pattern, URLPattern):
            kwargs.update(defaults)
            args = () if has_named_groups or pattern_has_named_groups else (1,) * (groups + pattern_groups)
            yield route, pattern.callback, args, kwargs


def _is_drf_view(callback):
    view_class = getattr(callback, "cls", None)
    return view_class is not None and issubclass(view_class, APIView)


def _is_exempt_from_authentication_check(callback):
    if _is_drf_view(callback):
        return AllowAny in getattr(callback.cls, "permission_classes", [])
    return getattr(callback, "login_required", True) is False


class URLAuthenticationTests(TestCase):
    methods = ("GET", "POST", "PUT", "PATCH", "DELETE")

    def setUp(self):
        self.factory = RequestFactory()
        self.login_urls = {resolve_url(settings.LOGIN_URL)}
        try:
            self.login_urls.add(reverse("admin:login"))
        except Exception:
            pass

    def _is_rejected(self, response):
        if response.status_code in (401, 403):
            return True
        if response.status_code == 302:
            return urlparse(response.url).path in self.login_urls
        return False

    def test_every_url_rejects_anonymous_requests_or_is_marked_public(self):
        failures = []
        for route, callback, args, kwargs in _walk_url_patterns(get_resolver().url_patterns):
            if _is_exempt_from_authentication_check(callback):
                continue

            route_failures = []
            rejected = False
            for method in self.methods:
                request = self.factory.generic(
                    method, "/authentication-test/", data="", content_type="application/json"
                )
                request.user = AnonymousUser()
                request.session = {}
                request._dont_enforce_csrf_checks = True
                try:
                    response = callback(request, *args, **kwargs)
                except PermissionDenied:
                    rejected = True
                    continue
                except Exception as error:
                    route_failures.append(f"{method}: {type(error).__name__}: {error}")
                    continue

                if self._is_rejected(response):
                    rejected = True
                elif response.status_code != 405:
                    route_failures.append(f"{method}: returned {response.status_code}")

            if not rejected:
                route_failures.append("no method rejected the anonymous request")
            if route_failures:
                failures.append(f"{route}: " + "; ".join(route_failures))

        self.assertFalse(failures, "URLs that do not reject anonymous requests:\n" + "\n".join(failures))
