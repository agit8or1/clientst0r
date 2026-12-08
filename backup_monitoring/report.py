"""Per-customer protection and restore-verification report (74.12).

`protection_report(org)` is the one source: the CSV and PDF downloads, the
compliance evidence pack (74.6) and service reviews (89.2) all read it.
Data age is part of every row; stale data is never reported as protected.
"""
import csv
import io

from django.utils import timezone

from .coverage import LABEL, counts, overview_rows
from .health import restore_test_summary
from .models import BackupAlert, BackupAlertPolicy, RestoreTest

COLUMNS = [('customer', 'Customer'), ('device', 'Device'), ('provider', 'Provider'), ('group', 'Provider account'),
           ('coverage', 'Coverage'), ('last_success', 'Last successful backup (UTC)'), ('rpo_hours', 'RPO (h)'),
           ('replication', 'Replication'), ('verification', 'Integrity check'), ('restore', 'Restore verification'),
           ('data_age', 'Data age'), ('open_alerts', 'Open alerts')]


def protection_report(org, now=None):
    from core.models import Organization
    now = now or timezone.now()
    rows = overview_rows(Organization.objects.filter(pk=org.pk), now=now)
    policy = BackupAlertPolicy.for_org(org)
    tests = list(RestoreTest.objects.filter(organization=org).select_related('system', 'verified_by')[:200])
    flat = [{
        'customer': r['customer_name'], 'device': r['device'], 'provider': r['provider'] or '—',
        'group': r['group'], 'coverage': LABEL[r['state']], 'state': r['state'],
        'last_success': r['last_success'].strftime('%Y-%m-%d %H:%M') if r['last_success'] else '',
        'rpo_hours': r['rpo_hours'] or '', 'replication': r['replication']['label'],
        'verification': r['verification']['label'], 'restore': r['restore']['label'],
        'data_age': r['data_age'], 'open_alerts': len(r['alerts']),
    } for r in rows]
    c = counts(rows)
    assessed = sum(v for k, v in c.items() if k != 'not_required')
    return {
        'organization': org, 'generated_at': now, 'rows': flat, 'counts': c,
        'protected_pct': round(100.0 * c['verified'] / assessed, 1) if assessed else None,
        'restore': restore_test_summary(tests, policy, now),
        'restore_tests': [{'date': t.tested_on.isoformat(), 'system': t.label, 'result': t.get_result_display(),
                           'verified_by': t.verified_by_name or (str(t.verified_by) if t.verified_by else ''),
                           'notes': t.notes[:300]} for t in tests],
        'open_alerts': BackupAlert.objects.filter(organization=org, status__in=['open', 'acknowledged']).count(),
        'note': ('Coverage compares the asset inventory with what every backup provider reports. "Unknown" means '
                 'no confirmed match or no current data, not "unprotected". Backup success, replication, '
                 'integrity checks and restore tests are reported separately.'),
    }


def as_csv(report):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([f"Backup protection report: {report['organization'].name}",
                f"generated {report['generated_at']:%Y-%m-%d %H:%M} UTC"])
    w.writerow([label for _, label in COLUMNS])
    for r in report['rows']:
        w.writerow([_safe(r[k]) for k, _ in COLUMNS])
    w.writerow([])
    w.writerow(['Restore tests'])
    w.writerow(['Date', 'System', 'Result', 'Verified by', 'Notes'])
    for t in report['restore_tests']:
        w.writerow([_safe(t[k]) for k in ('date', 'system', 'result', 'verified_by', 'notes')])
    return buf.getvalue()


def _safe(value):
    """No spreadsheet formula injection from provider-supplied names."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def as_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Backup protection report - {report['organization'].name}")
    styles = getSampleStyleSheet()
    small = styles['BodyText'].clone('small', fontSize=7.5, leading=9)
    story = [Paragraph(escape(f"Backup protection report: {report['organization'].name}"), styles['Title']),
             Paragraph(escape(f"Generated {report['generated_at']:%Y-%m-%d %H:%M} UTC. {report['note']}"),
                       styles['BodyText']), Spacer(1, 4 * mm)]
    c = report['counts']
    summary = ', '.join(f'{LABEL[k]}: {v}' for k, v in c.items())
    pct = report['protected_pct']
    story.append(Paragraph(escape(f"{summary}. Verified protected: {pct if pct is not None else '—'}%. "
                                  f"Restore verification: {report['restore']['label']}. "
                                  f"Open backup alerts: {report['open_alerts']}."), styles['BodyText']))
    story.append(Spacer(1, 4 * mm))
    keys = ['device', 'provider', 'coverage', 'last_success', 'rpo_hours', 'replication', 'verification', 'restore',
            'data_age', 'open_alerts']
    head = [dict(COLUMNS)[k] for k in keys]
    data = [[Paragraph(escape(h), small) for h in head]]
    for r in report['rows']:
        data.append([Paragraph(escape(str(r[k])), small) for k in keys])
    table = Table(data, repeatRows=1, colWidths=[45 * mm, 30 * mm, 25 * mm, 28 * mm, 13 * mm, 30 * mm, 26 * mm,
                                                  28 * mm, 18 * mm, 13 * mm])
    table.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
                               ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e9ecef')),
                               ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
    story.append(table)
    if report['restore_tests']:
        story += [Spacer(1, 6 * mm), Paragraph('Restore tests', styles['Heading2'])]
        data = [[Paragraph(h, small) for h in ('Date', 'System', 'Result', 'Verified by', 'Notes')]]
        for t in report['restore_tests'][:100]:
            data.append([Paragraph(escape(str(t[k])), small)
                         for k in ('date', 'system', 'result', 'verified_by', 'notes')])
        t = Table(data, repeatRows=1, colWidths=[22 * mm, 55 * mm, 20 * mm, 40 * mm, 130 * mm])
        t.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
                               ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e9ecef'))]))
        story.append(t)
    doc.build(story)
    return buf.getvalue()


def evidence_summary(org):
    """Short coverage section for the compliance evidence pack (74.6)."""
    rep = protection_report(org)
    return {'coverage_counts': rep['counts'], 'protected_pct': rep['protected_pct'],
            'coverage_rows': [{k: r[k] for k in ('device', 'provider', 'coverage', 'last_success', 'restore',
                                                 'replication', 'verification', 'data_age')} for r in rep['rows']]}
