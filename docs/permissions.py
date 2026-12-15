"""
Who may publish, edit and own documents.

Org documents use the per-customer role flags (`docs_edit`, `docs_publish`)
on the document's own organization, the way the rest of the app reads them
(`accounts.permission_utils.has_perm_for_org`). Global KB articles belong to
no customer — their `organization` is only a placeholder — so they use the
KB flags (`kb_edit_articles`, `kb_publish_articles`) with the same reach the
global KB views already grant.
"""
from accounts.permission_utils import (can_act_on_record, has_perm_for_org, orgs_with_perm, user_has_org_perm,
                                       user_has_perm)

ORG_PERMS = {'edit': 'docs_edit', 'publish': 'docs_publish'}
KB_PERMS = {'edit': 'kb_edit_articles', 'publish': 'kb_publish_articles'}


def _django_staff_without_role(user):
    """Retired (117.3, v3.17.890): a Django `is_staff` account that is not
    User Type Staff no longer reaches every customer by default; it holds
    what its explicit grants (superuser, memberships) give. Always False;
    kept so callers need no change."""
    return False


def _kb_perm(user, perm):
    """Global KB reach: superusers, MSP staff whose global role grants it (or
    who have no global role), or MSP staff with a membership whose role
    grants it — the same reach `require_kb_perm` gives the global KB views.
    Customer users never reach the global KB (v3.17.625)."""
    if orgs_with_perm(user, perm) is None:
        return True
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    return user_has_perm(user, perm)


def _doc_perm(user, document, action):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if _django_staff_without_role(user):
        return True
    if document.is_global:
        return _kb_perm(user, KB_PERMS[action])
    # 117.41: on this document - a member limited to own / assigned records
    # keeps the capability on the documents that scope reaches.
    return can_act_on_record(user, document, ORG_PERMS[action])


def can_publish(user, document):
    """Publish, approve or reject `document`."""
    return _doc_perm(user, document, 'publish')


def can_edit(user, document):
    """Edit, restore a version of, or (un)archive `document`."""
    return _doc_perm(user, document, 'edit')


def can_publish_in_org(user, organization):
    """Publish a new org document in `organization` (uploads / imports)."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if _django_staff_without_role(user):
        return True
    # 117.41: a capability at the customer (the new document is the user's own).
    return user_has_org_perm(user, organization, 'docs_publish')


def eligible_owners(organization=None, *, include_org_members=True):
    """Users who may own a document: MSP staff, plus active members of the
    document's organization (none for a global KB article)."""
    from django.contrib.auth.models import User
    from django.db.models import Q

    from psa.visibility import msp_staff_q
    q = msp_staff_q()  # superusers and User Type Staff (117.44)
    if include_org_members and organization is not None:
        q |= Q(memberships__organization=organization, memberships__is_active=True)
    return User.objects.filter(is_active=True).filter(q).distinct().order_by('username')


def apply_publish_rules(document, user, *, requested_publish, was_live):
    """Decide a document's publish state after a create/edit form save.

    Returns a user-facing note when the requested state was not granted,
    otherwise None. Rules:
      * Templates are not reader-facing; untouched here.
      * `requires_approval`: every edit takes the document offline into a
        draft; it goes live only through submit-for-review -> approve.
      * With publish permission, the "Published" checkbox is honoured.
      * Without it: editing a live document keeps it live (docs_edit covers
        changing live content), anything else saves as a draft.
    """
    if document.is_template:
        return None
    if document.requires_approval:
        document.is_published = False
        if document.is_draft:
            return 'Saved. The document stays in the approval queue.'
        if requested_publish or was_live:
            return ('This document requires approval: your changes were saved '
                    'as a draft. Submit it for review to publish.')
        return None
    if can_publish(user, document):
        if requested_publish is not None:
            document.is_published = bool(requested_publish)
        if document.is_published:
            document.is_draft = False
        return None
    if was_live:
        document.is_published = True
        return None
    document.is_published = False
    if document.is_draft:
        # Already submitted; it stays in the approval queue.
        return None
    return ('Saved as a draft. You do not have permission to publish — '
            'submit it for review when it is ready.')


# ---------------------------------------------------------------------------
# Customer users and internal documentation
# ---------------------------------------------------------------------------
# Organizations are the MSP's customers. MSP technicians (psa.visibility
# .is_msp_staff) see every document their role reaches. Anyone else with a
# membership is a *customer user*, and gets the same rule as the customer
# portal and as tickets (v3.17.600): never internal-only documentation.
#
# For a customer user a document is visible when
#   * staff marked it "Visible in customer portal" (`is_client_visible`), or
#   * a customer-side user wrote it (`created_by` is not MSP staff) — their
#     own organization's content was never internal to the MSP;
# and never when it is a global KB article (the global KB is staff-only
# since v3.17.625; its rows carry a placeholder organization). Internal
# blocks inside a visible article are stripped (`body_html_for`).

def is_customer_user(user):
    from psa.visibility import is_msp_staff
    return not is_msp_staff(user)


def customer_document_q(prefix=''):
    """Q for documents a customer user may see (see above)."""
    from django.contrib.auth.models import User
    from django.db.models import Q
    from psa.visibility import msp_staff_q
    staff_ids = User.objects.filter(msp_staff_q()).values('pk')
    authored_by_customer = (Q(**{f'{prefix}created_by__isnull': False})
                            & ~Q(**{f'{prefix}created_by__in': staff_ids}))
    return ((Q(**{f'{prefix}is_client_visible': True}) | authored_by_customer)
            & Q(**{f'{prefix}is_global': False}))


INTERNAL_DOCS_FLAG = 'docs_view_internal'


def _internal_docs_orgs(user):
    """Customers where a customer user's role grants docs_view_internal
    (64.8): a set of organization ids, never "all". Off in every built-in
    role; an administrator grants it to a customer role on purpose."""
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, INTERNAL_DOCS_FLAG)
    return set(allowed or ())


def visible_documents(qs, user):
    """Narrow a Document queryset to what `user` may see as a reader. MSP
    staff are unchanged (their org / flag scoping is applied by the caller).
    A customer user holding docs_view_internal at a customer also sees that
    customer's internal documentation (never the global KB)."""
    if not is_customer_user(user):
        return qs
    from django.db.models import Q
    q = customer_document_q()
    internal = _internal_docs_orgs(user)
    if internal:
        q |= Q(organization_id__in=internal, is_global=False)
    return qs.filter(q)


def customer_may_see(user, document):
    """Single-row `visible_documents`."""
    if not is_customer_user(user):
        return True
    if document.is_global:
        return False
    if document.is_client_visible:
        return True
    if document.organization_id in _internal_docs_orgs(user):
        return True
    author = document.created_by
    if author is None:
        return False
    from psa.visibility import is_msp_staff
    return not is_msp_staff(author)


def body_html_for(user, document):
    """Rendered body for `user`: customers never get internal-only blocks."""
    if is_customer_user(user):
        if not document.is_global and document.organization_id in _internal_docs_orgs(user):
            return document.render_markdown()
        return document.render_for_client()
    return document.render_markdown()


def can_delete(user, document):
    """Delete `document`. Org documents need `docs_delete` in the document's
    own customer (before this release `@require_write` — any *_create flag —
    was the only gate, so Editors, whose role has docs_delete off, could
    delete). Global KB articles are deleted by superusers only, as on the
    global KB's own delete page."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if document.is_global:
        return False
    if _django_staff_without_role(user):
        return True
    return can_act_on_record(user, document, 'docs_delete')  # 117.41


def can_create_in_org(user, organization):
    """Create, upload or import a document (or template, diagram) in
    `organization`: `docs_create` there."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    # 117.41: a capability at the customer, whatever the grant's record scope.
    return user_has_org_perm(user, organization, 'docs_create')


def can_edit_in_org(user, organization, action='edit'):
    """`docs_edit` / `docs_delete` in `organization`, for rows without the
    publish life cycle (diagrams, templates)."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    return has_perm_for_org(user, organization, 'docs_delete' if action == 'delete' else 'docs_edit')


def can_edit_in_org_capability(user, organization, action='edit'):
    """117.41: `docs_edit` / `docs_delete` as a capability at the customer
    (any grant holding it there, whatever its record scope). Only for views
    that then check the record itself (`can_act_on_diagram`)."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    return user_has_org_perm(user, organization, 'docs_delete' if action == 'delete' else 'docs_edit')


def can_act_on_diagram(user, diagram, action='edit'):
    """117.41: edit / delete this diagram: org-wide docs_edit / docs_delete at
    its customer, or a grant limited to own / assigned records that reaches it
    (created by the user). Global and organization-less diagrams keep the
    org-wide rule."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    if diagram.organization_id is None:
        return False
    return can_act_on_record(user, diagram, 'docs_delete' if action == 'delete' else 'docs_edit')


def diagrams_in_reach(qs, user, organization):
    """117.4: the selected customer's diagrams the user's docs_view grant
    reaches (org-wide, or own records for a grant limited to them), the same
    answer as can_view_row on one diagram."""
    from accounts.permission_utils import filter_by_org_perm
    return filter_by_org_perm(qs.filter(organization=organization), user, 'docs_view')


def customer_authored(document):
    author = document.created_by
    if author is None:
        return False
    from psa.visibility import is_msp_staff
    return not is_msp_staff(author)


def may_see_full_source(user, document):
    """The raw body (editor, version history, diffs, full exports) includes
    internal-only blocks. Customer users get it only for documents a
    customer-side user wrote; for MSP-written articles they get the
    stripped, rendered copy."""
    if not is_customer_user(user):
        return True
    return not document.is_global and customer_authored(document)


def body_source_for(user, document):
    """What the API returns as `body`: the raw source, or for a customer
    user reading an MSP-written article the rendered customer copy (HTML,
    internal-only blocks removed)."""
    if may_see_full_source(user, document):
        return document.body
    return document.render_for_client()
