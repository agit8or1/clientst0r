"""
GraphQL middleware for Clientst0r.

Every query and mutation resolver already requires a signed-in user
(``graphql_jwt.decorators.login_required``); introspection is answered by
graphql-core itself, so without this middleware an anonymous visitor could
read the whole schema. Wired in ``settings.GRAPHENE['MIDDLEWARE']``
(owner decision 2026-12-19, 153.53 C-53).
"""

from graphql import GraphQLError

INTROSPECTION_FIELDS = frozenset({'__schema', '__type'})


class AuthenticationMiddleware:
    """Anonymous requests may not introspect the schema (allowed with DEBUG,
    where GraphiQL needs it)."""

    def resolve(self, next, root, info, **kwargs):
        # Only top-level fields: nested fields belong to a query that already passed.
        if info.path.prev is None and info.field_name in INTROSPECTION_FIELDS:
            user = getattr(info.context, 'user', None)
            if user is None or not user.is_authenticated:
                from django.conf import settings
                if not settings.DEBUG:
                    raise GraphQLError('Introspection requires sign-in')
        return next(root, info, **kwargs)
