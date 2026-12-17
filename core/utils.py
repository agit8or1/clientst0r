"""
Core utilities
"""
from django.db import models


def ancestor_org_ids(organization):
    """
    Phase 18 v2 (v3.17.252): return the set of organization IDs walking
    UPWARD from `organization` via `Organization.parent`. Includes self.
    Walks up to 5 levels deep. Used to find ancestors whose shared
    infrastructure should propagate down to the requesting org.
    """
    if organization is None:
        return set()
    seen = {organization.pk}
    node = organization.parent
    for _ in range(5):
        if node is None or node.pk in seen:
            break
        seen.add(node.pk)
        node = node.parent
    return seen


def ancestor_ids_of(organization):
    """The organization's own id and its ancestors' ids (a set), from an
    Organization or a bare primary key. Inside a request the parent map is
    the same request memo descendant_org_ids reads (no extra query once it
    is loaded); outside one, each level is read from the database. Used where
    a rule set at a parent customer must reach its subsidiaries (an explicit
    deny or deny override covers the customers below it)."""
    if organization is None:
        return set()
    pk = organization.pk if hasattr(organization, 'pk') else organization
    if pk is None:
        return set()
    children_of = _request_org_children()
    if children_of is not None:
        parent_of = {c: p for p, kids in children_of.items() for c in kids}
    else:
        parent_of = None
    seen = {pk}
    node = pk
    for _ in range(5):
        if parent_of is not None:
            parent = parent_of.get(node)
        else:
            from .models import Organization
            parent = Organization.objects.filter(pk=node).values_list('parent_id', flat=True).first()
        if parent is None or parent in seen:
            break
        seen.add(parent)
        node = parent
    return seen


def _org_children_map():
    from .models import Organization
    children = {}
    for pk, parent_id in Organization.objects.filter(parent_id__isnull=False).values_list('pk', 'parent_id'):
        children.setdefault(parent_id, []).append(pk)
    return children


def _request_org_children():
    """{parent id: [child ids]} for the current request, or None outside one."""
    from accounts import authz_cache
    if authz_cache.current_context() is None:
        return None
    return authz_cache.memo(('org_children',), _org_children_map)


def descendant_org_ids(organization):
    """
    Phase 18 (v3.17.240): return the set of organization IDs visible
    when scoping to `organization` — i.e. the org itself plus all
    descendants reachable via `Organization.parent`.

    Walks up to 5 levels deep (defense against accidental cycles) and
    breaks early once a level produces no new IDs. Returns a set so
    callers can use it in `__in=` filters.

    Lazy import on Organization to avoid a circular import at module
    load time (core.utils is imported very early in the boot sequence).
    """
    from .models import Organization
    if organization is None:
        return set()
    # Accepts an Organization or a bare primary key, so callers that already
    # hold an id (core.tenancy) do not have to re-fetch the row just to walk
    # the tree.
    root_pk = organization.pk if hasattr(organization, 'pk') else organization
    # Inside a request the whole parent -> children map is read once
    # (accounts.authz_cache's request memo, dropped by any Organization save
    # or delete) and the walk below runs over it; permission checks ask this
    # for every membership on every page. Outside a request each level is
    # read from the database as before.
    children_of = _request_org_children()
    seen = {root_pk}
    frontier = [root_pk]
    for _ in range(5):
        if children_of is not None:
            children = [pk for parent in frontier for pk in children_of.get(parent, ())]
        else:
            children = list(
                Organization.objects.filter(parent_id__in=frontier)
                                     .values_list('pk', flat=True)
            )
        new = [pk for pk in children if pk not in seen]
        if not new:
            break
        seen.update(new)
        frontier = new
    return seen


def descendant_org_ids_many(organization_ids):
    """The union of descendant_org_ids() over many roots (ids), read in at
    most five queries outside a request (one per tree level, for all roots
    together) and with none inside one (the request's parent -> children
    map). Audit 2026-12-16 (152.71): a technician's client scope of N
    customers used to walk the tree once per customer, N queries on every
    request (the organization middleware runs before the request memo)."""
    from .models import Organization
    roots = list(dict.fromkeys(organization_ids))
    if not roots:
        return set()
    children_of = _request_org_children()
    seen = set(roots)
    frontier = roots
    # Breadth first over all roots at once: a customer within five levels of
    # any root is reached within five levels, as the per-root walk finds it.
    for _ in range(5):
        if children_of is not None:
            children = [pk for parent in frontier for pk in children_of.get(parent, ())]
        else:
            children = list(Organization.objects.filter(parent_id__in=frontier).values_list('pk', flat=True))
        new = [pk for pk in children if pk not in seen]
        if not new:
            break
        seen.update(new)
        frontier = new
    return seen


class OrganizationQuerySet(models.QuerySet):
    """
    QuerySet that filters by organization automatically.
    """
    def for_organization(self, organization, *, include_descendants=True):
        """
        Filter rows to those owned by `organization`. When
        `include_descendants=True` (default, Phase 18), also include
        rows owned by any descendant via `Organization.parent`.

        Pass `include_descendants=False` for legacy strict scoping when
        a caller needs to address the org alone.
        """
        if include_descendants:
            ids = descendant_org_ids(organization)
            return self.filter(organization_id__in=ids)
        return self.filter(organization=organization)


class OrganizationManager(models.Manager):
    """
    Manager that provides organization filtering.
    """
    def get_queryset(self):
        return OrganizationQuerySet(self.model, using=self._db)

    def for_organization(self, organization, *, include_descendants=True):
        return self.get_queryset().for_organization(
            organization, include_descendants=include_descendants,
        )
