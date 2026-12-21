"""Documentation, roadmap and status JSON, about, consultation, health, privacy, beta onboarding and install pages.

core.views.pages: moved verbatim from core/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.core.cache import cache
from django.utils import timezone
from config.version import get_version, get_full_version
from ..models import ConsultRequest
from .common import is_superuser


@login_required
def documentation(request):
    """
    Platform documentation page.
    """
    from core.security_features import grouped
    return render(request, 'core/documentation.html', {
        'version': get_version(),
        'security_groups': grouped(),
    })


# Raw HTML the roadmap uses on purpose: phase anchors and folded history.
# Every other tag in the prose ("<style> blocks", "<customer>") is text: as
# raw HTML a <style> turned the rest of the page into stylesheet text.
_ROADMAP_TAGS = ('a', 'details', 'summary')


def escape_raw_html(text):
    """Escape '<' that starts a tag other than _ROADMAP_TAGS or a comment,
    outside code (Markdown escapes code itself)."""
    import re
    tag = re.compile(r'<(?!!--|/?(?:%s)\b)(?=/?[A-Za-z])' % '|'.join(_ROADMAP_TAGS))
    parts = re.split(r'(```.*?```|`[^`\n]*`)', text, flags=re.S)
    return ''.join(p if i % 2 else tag.sub('&lt;', p) for i, p in enumerate(parts))


@login_required
def roadmap(request):
    """
    Public roadmap page rendered from `docs/ROADMAP.md`. No login required —
    same as /core/about/. Markdown is rendered server-side so the file
    stays the single source of truth (also visible on GitHub at /docs/ROADMAP.md).

    v3.17.319: phase H2 headings get `data-phase-status` attributes
    (`shipped` / `complete` / `in-progress` / `planned`) so the page
    template can visually distinguish them — green badges + muted
    colors for shipped/complete, an in-progress badge, etc. Plus a
    "Hide shipped phases" toggle in the page UI so users can focus on
    what's left.
    """
    import re as _re
    from pathlib import Path
    from django.conf import settings
    from markdown import markdown
    base = getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent.parent)
    path = Path(base) / 'docs' / 'ROADMAP.md'
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        raw = '# Roadmap\n\nThe roadmap file could not be loaded.'
    html = markdown(escape_raw_html(raw), extensions=['extra', 'tables', 'sane_lists', 'toc'])
    # Remote badge images (the GitHub release badge) are shown as their text:
    # the page loads nothing from other hosts, and the Content Security
    # Policy allows images from this server only (117.74).
    def _badge_text(match):
        alt = _re.search(r'\balt="([^"]*)"', match.group(0))
        return alt.group(1) if alt else ''  # already HTML-escaped by markdown
    html = _re.sub(r'<img\b[^>]*\bsrc="https?://[^"]*"[^>]*>', _badge_text, html)

    # Tag each Phase H2 with its status so CSS can style + so the
    # toggle JS can hide shipped ones.
    def _classify(match):
        h2_open, content, h2_close = match.group(1), match.group(2), match.group(3)
        # Look at the whole H2 inner text for status hints
        text = _re.sub(r'<[^>]+>', '', content).lower()
        status = 'planned'
        if '[wont-do]' in text or '[won\'t do]' in text or '[out-of-scope]' in text:
            status = 'wont-do'
        elif '[complete]' in text or '— complete' in text:
            status = 'complete'
        elif 'shipped' in text:  # `[shipped — vN.N.N]` or `**— shipped**`
            status = 'shipped'
        elif '[in progress]' in text or '[in-progress]' in text:
            status = 'in-progress'
        # Only tag if this looks like a Phase heading
        if 'phase ' not in text:
            return match.group(0)
        # Inject the data attribute + a status badge span before the
        # status bracket so screen readers + visual users get the same
        # signal.
        badge_map = {
            'shipped':     '<span class="phase-badge phase-shipped">Shipped</span>',
            'complete':    '<span class="phase-badge phase-complete">Complete</span>',
            'in-progress': '<span class="phase-badge phase-inprogress">In progress</span>',
            'planned':     '<span class="phase-badge phase-planned">Planned</span>',
            'wont-do':     '<span class="phase-badge phase-wontdo">Won’t do</span>',
        }
        badge = badge_map[status]
        new_open = h2_open.replace(
            '<h2',
            f'<h2 data-phase-status="{status}"',
            1,
        )
        return f'{new_open}{badge}{content}{h2_close}'

    html = _re.sub(
        r'(<h2[^>]*>)(.*?)(</h2>)',
        _classify,
        html,
        flags=_re.DOTALL,
    )

    return render(request, 'core/roadmap.html', {
        'roadmap_html': html,
        'roadmap_source_url': 'https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP.md',
        'dev_status': _dev_status_view(raw),
    })


def _dev_status_view(raw):
    """Development status (core/roadmap_stats.py) shaped for the template: bar segments with percentage widths."""
    from ..roadmap_stats import dashboard_module, dev_status
    st = dev_status(raw)
    if not st:
        return None
    labels = [(c['key'], c['label']) for c in st['categories']]

    def segments(summary):
        total = summary['total']
        return [{'key': k, 'label': label, 'count': summary['counts'][k],
                 'width': f"{summary['counts'][k] * 100 / total:.3f}" if total else '0'}
                for k, label in labels]

    return {
        'overall': st['overall'],
        'segments': segments(st['overall']),
        'areas': [dict(a, segments=segments(a)) for a in st['areas']],
        'reference_version': st['reference_version'],
        'recent_releases': dashboard_module().RECENT_RELEASES,
        'features': st.get('features'),
    }


def roadmap_status_json(request):
    """
    Polling-friendly JSON view of roadmap phase status, parsed from
    `docs/ROADMAP.md`. Lets external dashboards / status pages /
    customer portals refresh themselves without scraping HTML.

    Convention (CLAUDE.md): each top-level phase header looks like:
        ## Phase N — Title **(SIZE)** [STATUS]
    where STATUS is one of `complete` / `in progress` / `shipped`
    (with optional version e.g. `[shipped — v3.17.NNN]` or
    `**— shipped**`). Sub-bullets carry per-item status via
    `*(shipped vN.N.N)*` or `*(planned)*` annotations.

    Response shape:
      {
        "generated_at": "2026-04-30T...",
        "current_version": "3.17.NNN",
        "phases": [
          {"number": 1, "title": "...", "status": "complete",
           "size": "M · foundation", "version": null},
          ...
        ]
      }
    """
    import re
    from pathlib import Path
    from django.conf import settings
    from django.http import JsonResponse

    base = getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent.parent)
    path = Path(base) / 'docs' / 'ROADMAP.md'
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        return JsonResponse(
            {'error': 'roadmap not found', 'phases': []}, status=503
        )

    # Match `## Phase N — Title  **(SIZE)** [optional status]`
    # Handles `[complete]`, `[in progress]`, `[shipped — v3.17.NNN]`,
    # and inline `**— shipped**` / `**— complete**` markers.
    phase_re = re.compile(
        r'^##\s+Phase\s+(?P<num>\d+(?:\.\d+)?)'
        r'\s*[—\-]\s*(?P<title>.+?)'
        r'(?:\s*\*\*\((?P<size>[^)]+)\)\*\*)?'
        r'(?:\s*\*\*[—\-]\s*(?P<inline_status>shipped|complete)\*\*)?'
        r'(?:\s*\[(?P<bracket_status>[^\]]+)\])?'
        r'\s*$',
        re.MULTILINE,
    )
    version_re = re.compile(r'v(\d+\.\d+\.\d+)')

    phases = []
    for m in phase_re.finditer(raw):
        bracket = (m.group('bracket_status') or '').strip().lower()
        inline = (m.group('inline_status') or '').strip().lower()
        # Normalize status into one of: complete / shipped / in_progress / planned / wont_do
        status = 'planned'
        if 'wont-do' in bracket or "won't do" in bracket or 'out-of-scope' in bracket:
            status = 'wont_do'
        elif 'complete' in bracket or inline == 'complete':
            status = 'complete'
        elif 'shipped' in bracket or inline == 'shipped':
            status = 'shipped'
        elif 'in progress' in bracket or 'in-progress' in bracket:
            status = 'in_progress'

        # Pull a version number out of the bracket if present
        v = version_re.search(bracket) if bracket else None
        version = v.group(1) if v else None

        try:
            phase_num = float(m.group('num')) if '.' in m.group('num') else int(m.group('num'))
        except (ValueError, TypeError):
            phase_num = m.group('num')

        phases.append({
            'number': phase_num,
            'title': m.group('title').strip(),
            'size': (m.group('size') or '').strip() or None,
            'status': status,
            'version': version,
        })

    # Current installed version
    try:
        from config.version import VERSION as current_version
    except Exception:
        current_version = None

    # Additive: the development status from scripts/roadmap_dashboard.py, also published as
    # docs/dev-status.json. Per-phase category / areas / activity are merged into the phase rows by number.
    from ..roadmap_stats import dev_status as _dev_status
    st = _dev_status(raw)
    if st:
        by_num = {r['number']: r for r in st['phases']}
        for p in phases:
            row = by_num.get(str(p['number']))
            if row:
                p.update({'category': row['category'], 'areas': row['areas'], 'activity': row['activity']})
        dev = {k: st[k] for k in ('overall', 'areas', 'categories', 'method', 'reference_version')}
        if st.get('features'):
            dev['features'] = st['features']
    else:
        dev = None

    return JsonResponse({
        'dev_status': dev,
        'generated_at': timezone.now().isoformat(),
        'current_version': current_version,
        'roadmap_source_url': 'https://github.com/agit8or1/clientst0r/blob/main/docs/ROADMAP.md',
        'phase_count': len(phases),
        'shipped_count': sum(1 for p in phases if p['status'] in ('shipped', 'complete')),
        'phases': phases,
    })


def about(request):
    """
    About page with version and system information.
    Fast-loading with minimal database queries.
    """
    from assets.models import Vendor, EquipmentModel

    # Get equipment catalog statistics (cached for 1 hour - fast DB query)
    stats_cache_key = 'about_page_equipment_stats'
    equipment_stats = cache.get(stats_cache_key)
    if equipment_stats is None:
        equipment_stats = {
            'vendor_count': Vendor.objects.filter(is_active=True).count(),
            'model_count': EquipmentModel.objects.filter(is_active=True).count(),
        }
        cache.set(stats_cache_key, equipment_stats, 3600)  # Cache for 1 hour

    # Security scan and dependencies moved to System Status page for performance
    # These operations are slow (pip-audit takes 1-2 seconds) and not critical for About page

    from core.security_features import grouped
    two_factor_enabled = False
    if request.user.is_authenticated:
        from django_otp import user_has_device
        two_factor_enabled = user_has_device(request.user)
    return render(request, 'core/about.html', {
        'version': get_version(),
        'full_version': get_full_version(),
        'equipment_stats': equipment_stats,
        'security_groups': grouped(),
        'two_factor_enabled': two_factor_enabled,
    })


def free_consult(request):
    """Free consultation request form (public — no login required)."""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip()
        company = request.POST.get('company', '').strip()
        phone = request.POST.get('phone', '').strip()
        areas = request.POST.getlist('areas')
        description = request.POST.get('description', '').strip()
        best_time = request.POST.get('best_time', '').strip()
        heard_from = request.POST.get('heard_from', '').strip()

        if not name or not email:
            messages.error(request, 'Name and email are required.')
        else:
            # Validate areas against allowed choices
            valid_keys = {k for k, _ in ConsultRequest.AREA_CHOICES}
            areas = [a for a in areas if a in valid_keys]
            ConsultRequest.objects.create(
                name=name,
                email=email,
                company=company,
                phone=phone,
                areas_of_interest=','.join(areas),
                description=description,
                best_time=best_time,
                heard_from=heard_from,
            )
            return render(request, 'core/consult_thanks.html', {'name': name})

    return render(request, 'core/consult.html', {
        'area_choices': ConsultRequest.AREA_CHOICES,
        # Re-check the boxes the visitor ticked when the form comes back with an error.
        'selected_areas': request.POST.getlist('areas') if request.method == 'POST' else [],
    })


def health(request):
    """
    v3.17.490 — minimal health endpoint at GET /health/.

    Returns 200 + JSON {ok: true, version: 'X.Y.Z'} as soon as Django
    can serve a request. Used by the Dockerfile HEALTHCHECK, load
    balancers, and uptime monitors. Anonymous-accessible by design;
    leaks no sensitive data beyond the version string (which is also
    in /core/roadmap.json and About → Settings).

    Why no DB ping: the Django process being up but the DB being down
    is a real failure mode worth distinguishing from "container alive,
    DB unreachable." Add a separate /health/db/ if you need that.
    """
    from django.http import JsonResponse
    from config.version import VERSION
    return JsonResponse({'ok': True, 'version': VERSION}, status=200)


def _database_answers():
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
        return True
    except Exception:
        return False


def health_ready(request):
    """GET /health/ready/: can this host serve requests right now (59.12).

    For a load balancer in front of two or more application hosts: 200 when
    this process reaches the database, 503 when it does not, so the balancer
    takes the host out instead of sending sign-ins to it. /health/ stays the
    liveness answer (the process is up) and never touches the database.
    Anonymous by design; it reveals only the version and whether the database
    answered, never the error."""
    from django.http import JsonResponse
    from config.version import VERSION
    db_ok = _database_answers()
    return JsonResponse({'ok': db_ok, 'version': VERSION, 'database': 'ok' if db_ok else 'unavailable'},
                        status=200 if db_ok else 503)


def privacy_policy(request):
    """
    Public privacy policy page rendered from `docs/PRIVACY_POLICY.md`.
    Anonymous-accessible so Play Console reviewers and tester users can
    reach it without an account. Single source of truth is the markdown
    file; this view renders it server-side.
    """
    from pathlib import Path
    from django.conf import settings
    from markdown import markdown
    base = getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent.parent)
    path = Path(base) / 'docs' / 'PRIVACY_POLICY.md'
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        raw = '# Privacy Policy\n\nThe privacy policy file could not be loaded.'
    html = markdown(raw, extensions=['extra', 'tables', 'sane_lists'])
    return render(request, 'core/privacy_policy.html', {'policy_html': html})


def beta_onboarding(request):
    """
    v3.17.481 — Public beta-onboarding page rendered from
    `docs/BETA_ONBOARDING.md`. Anonymous-accessible so Play Store users
    who follow the opt-in URL can read install instructions, known
    limitations, and how to file feedback without logging in.
    """
    from pathlib import Path
    from django.conf import settings
    from markdown import markdown
    base = getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent.parent)
    path = Path(base) / 'docs' / 'BETA_ONBOARDING.md'
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        raw = '# Mobile beta\n\nThe onboarding page could not be loaded.'
    html = markdown(raw, extensions=['extra', 'tables', 'sane_lists'])
    return render(request, 'core/beta_onboarding.html', {'page_html': html})


@login_required
@user_passes_test(is_superuser)
def consult_requests(request):
    """Superuser view — list all consult form submissions."""
    requests_qs = ConsultRequest.objects.all()
    if request.method == 'POST' and 'mark_read' in request.POST:
        req_id = request.POST.get('mark_read')
        ConsultRequest.objects.filter(id=req_id).update(is_read=True)
        return redirect('core:consult_requests')
    return render(request, 'core/consult_requests.html', {
        'consult_requests': requests_qs,
        'unread_count': requests_qs.filter(is_read=False).count(),
    })


def install_app(request):
    """
    Public install/add-to-home-screen page. No login required so it can be
    shared with staff via a link or QR code.
    """
    import qrcode, io
    from django.http import HttpResponse

    # Serve the QR code as PNG when ?qr=1
    if request.GET.get('qr') == '1':
        base = f"{request.scheme}://{request.get_host()}"
        qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
        qr.add_data(base)
        qr.make(fit=True)
        img = qr.make_image(fill_color='black', back_color='white')
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return HttpResponse(buf.getvalue(), content_type='image/png')

    site_url = f"{request.scheme}://{request.get_host()}"
    return render(request, 'core/install_app.html', {
        'site_url': site_url,
        'version': get_version(),
    })
