"""System status and maintenance pages.

core.settings_views.system: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.db import connection
from django.conf import settings as django_settings
from django.utils import timezone
import platform
import sys
import os
import shutil
import psutil
import django
from datetime import timedelta
from .common import is_superuser, logger


def _database_tls(cursor):
    """What this connection really uses, asked from the server, not from the setting."""
    cursor.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
    row = cursor.fetchone()
    if not (row and row[1]):
        return 'Not encrypted'
    checked = connection.settings_dict['OPTIONS'].get('ssl_mode') == 'VERIFY_IDENTITY'
    return 'Encrypted, server certificate checked' if checked else 'Encrypted, server certificate not checked'


@login_required
@user_passes_test(is_superuser)
def system_status(request):
    """System status and health check page."""
    from config.version import get_full_version
    from core.models import ScheduledTask

    # System information
    system_info = {
        'os': platform.system(),
        'os_version': platform.release(),
        'platform': platform.platform(),
        'python_version': sys.version.split()[0],
        'django_version': django.get_version(),
        'clientst0r_version': get_full_version(),
        'hostname': platform.node(),
    }

    # Database information
    db_info = {'connected': False, 'engine': 'unknown', 'version': 'unknown', 'size_mb': 0}
    try:
        db_engine = connection.settings_dict['ENGINE']
        db_info['engine'] = db_engine.split('.')[-1]

        # Test connection with simple query
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            # If we got here without exception, connection works
            db_info['connected'] = True

            # Get database version based on engine
            if 'mysql' in db_engine:
                cursor.execute("SELECT VERSION()")
                db_info['version'] = cursor.fetchone()[0]

                # Get database size for MySQL
                cursor.execute("SELECT SUM(data_length + index_length) / 1024 / 1024 AS size_mb FROM information_schema.tables WHERE table_schema = DATABASE()")
                size_result = cursor.fetchone()
                db_info['size_mb'] = round(size_result[0], 2) if size_result[0] else 0
                db_info['tls'] = _database_tls(cursor)
            elif 'postgresql' in db_engine:
                cursor.execute("SELECT version()")
                db_info['version'] = cursor.fetchone()[0].split(',')[0]

                # Get database size for PostgreSQL
                cursor.execute("SELECT pg_database_size(current_database()) / 1024.0 / 1024.0")
                db_info['size_mb'] = round(cursor.fetchone()[0], 2)
            elif 'sqlite' in db_engine:
                cursor.execute("SELECT sqlite_version()")
                db_info['version'] = f"SQLite {cursor.fetchone()[0]}"

                # Get database size for SQLite
                db_path = connection.settings_dict['NAME']
                if os.path.exists(db_path):
                    db_info['size_mb'] = round(os.path.getsize(db_path) / 1024 / 1024, 2)
                else:
                    db_info['size_mb'] = 0
            else:
                db_info['version'] = 'Unknown'
                db_info['size_mb'] = 0
    except Exception as e:
        db_info['connected'] = False
        db_info['error'] = str(e)

    # Debug logging
    logger.info(f"DATABASE STATUS CHECK: connected={db_info.get('connected')}, type={type(db_info.get('connected'))}, dict={db_info}")

    # Disk space
    disk_usage = {}
    try:
        usage = shutil.disk_usage('/')
        disk_usage['total_gb'] = round(usage.total / (1024**3), 2)
        disk_usage['used_gb'] = round(usage.used / (1024**3), 2)
        disk_usage['free_gb'] = round(usage.free / (1024**3), 2)
        disk_usage['percent'] = round((usage.used / usage.total) * 100, 1)
    except Exception as e:
        disk_usage['error'] = str(e)

    # Memory information
    memory_info = {}
    try:
        mem = psutil.virtual_memory()
        memory_info['total_gb'] = round(mem.total / (1024**3), 2)
        memory_info['available_gb'] = round(mem.available / (1024**3), 2)
        memory_info['used_gb'] = round(mem.used / (1024**3), 2)
        memory_info['percent'] = mem.percent
    except Exception as e:
        memory_info['error'] = str(e)

    # CPU information
    cpu_info = {}
    try:
        cpu_info['count'] = psutil.cpu_count()
        cpu_info['percent'] = psutil.cpu_percent(interval=1)
        load_avg = os.getloadavg() if hasattr(os, 'getloadavg') else (0, 0, 0)
        cpu_info['load_1'] = round(load_avg[0], 2)
        cpu_info['load_5'] = round(load_avg[1], 2)
        cpu_info['load_15'] = round(load_avg[2], 2)
    except Exception as e:
        cpu_info['error'] = str(e)

    # Upload directory status
    upload_info = {}
    try:
        upload_root = getattr(django_settings, 'UPLOAD_ROOT', '/var/lib/itdocs/uploads')
        if os.path.exists(upload_root):
            usage = shutil.disk_usage(upload_root)
            upload_info['path'] = upload_root
            upload_info['exists'] = True
            upload_info['writable'] = os.access(upload_root, os.W_OK)
            upload_info['size_mb'] = round(sum(f.stat().st_size for f in os.scandir(upload_root) if f.is_file()) / (1024**2), 2)
        else:
            upload_info['exists'] = False
            upload_info['path'] = upload_root
    except Exception as e:
        upload_info['error'] = str(e)

    # Scheduled tasks status: the state comes from each task's recorded
    # runs (core.component_health.task_state), never from "enabled".
    from core import component_health
    now = timezone.now()
    tasks_status = []
    for task in ScheduledTask.objects.all():
        state, detail = component_health.task_state(task, now)
        label, tone = component_health.STATE_LABELS[state]
        tasks_status.append({
            'name': task.get_task_type_display(),
            'enabled': task.enabled,
            'last_run': task.last_run_at,
            'next_run': task.next_run_at,
            'status': task.last_status,
            'state': state,
            'state_label': label,
            'state_tone': tone,
            'state_detail': detail,
        })

    # Components: a state only from evidence (a check made now or a recorded
    # result inside its freshness window); see core.component_health.
    components = component_health.collect(db_info, now)

    # Calculate projected capacity
    capacity = {}
    try:
        from core.models import Organization
        from django.contrib.auth import get_user_model
        from vault.models import Password
        from assets.models import Asset
        from docs.models import Document

        User = get_user_model()

        # Current usage counts
        capacity['organizations'] = Organization.objects.count()
        capacity['users'] = User.objects.count()
        capacity['passwords'] = Password.objects.count()
        capacity['assets'] = Asset.objects.count()
        capacity['documents'] = Document.objects.count()

        # Resource-based capacity estimates
        # These are conservative estimates based on typical usage patterns

        # Memory-based capacity (assume 50MB per active user session)
        if memory_info.get('available_gb'):
            capacity['estimated_concurrent_users'] = int(memory_info['available_gb'] * 1024 / 50)
        else:
            capacity['estimated_concurrent_users'] = 0

        # Database size-based capacity (warn at 80% of typical limits)
        if db_info.get('size_mb'):
            db_size_gb = db_info['size_mb'] / 1024
            # SQLite: warn at 140GB (max 2TB theoretical)
            # MySQL/PostgreSQL: warn at 800GB (typical deployment)
            if 'sqlite' in db_info.get('engine', ''):
                max_recommended_gb = 140
            else:
                max_recommended_gb = 800

            capacity['db_size_gb'] = round(db_size_gb, 2)
            capacity['db_max_recommended_gb'] = max_recommended_gb
            capacity['db_percent_used'] = round((db_size_gb / max_recommended_gb) * 100, 1)
        else:
            capacity['db_size_gb'] = 0
            capacity['db_percent_used'] = 0

        # CPU-based capacity (estimate users per core)
        if cpu_info.get('count'):
            # Assume 10 concurrent users per CPU core at normal load
            users_per_core = 10
            capacity['estimated_users_per_core'] = users_per_core
            capacity['max_recommended_users'] = cpu_info['count'] * users_per_core

        # Disk space-based capacity
        if disk_usage.get('free_gb'):
            # Estimate file uploads: average 100MB per organization
            capacity['estimated_orgs_disk_capacity'] = int(disk_usage['free_gb'] * 1024 / 100)

        # Overall capacity score (0-100)
        # Weight different factors
        scores = []

        # CPU score (load average vs cores)
        if cpu_info.get('load_5') is not None and cpu_info.get('count'):
            cpu_score = max(0, 100 - (cpu_info['load_5'] / cpu_info['count'] * 50))
            scores.append(('cpu', cpu_score))

        # Memory score
        if memory_info.get('percent') is not None:
            memory_score = 100 - memory_info['percent']
            scores.append(('memory', memory_score))

        # Disk score
        if disk_usage.get('percent') is not None:
            disk_score = 100 - disk_usage['percent']
            scores.append(('disk', disk_score))

        # Database score
        if capacity.get('db_percent_used') is not None:
            db_score = 100 - capacity['db_percent_used']
            scores.append(('database', db_score))

        # Calculate weighted average
        if scores:
            total_score = sum(score for _, score in scores)
            capacity['overall_score'] = round(total_score / len(scores), 1)
            capacity['score_breakdown'] = scores

            # Capacity status
            if capacity['overall_score'] >= 70:
                capacity['status'] = 'healthy'
                capacity['status_text'] = 'System has ample capacity'
            elif capacity['overall_score'] >= 50:
                capacity['status'] = 'moderate'
                capacity['status_text'] = 'System capacity is adequate'
            elif capacity['overall_score'] >= 30:
                capacity['status'] = 'limited'
                capacity['status_text'] = 'System capacity is limited'
            else:
                capacity['status'] = 'critical'
                capacity['status_text'] = 'System capacity is critical'
        else:
            capacity['overall_score'] = 0
            capacity['status'] = 'unknown'
            capacity['status_text'] = 'Unable to calculate capacity'

    except Exception as e:
        capacity['error'] = str(e)

    # Final debug log before rendering
    logger.info(f"RENDERING TEMPLATE: db_info['connected']={db_info.get('connected')}")

    # Force boolean conversion and add as separate variable for template debugging
    db_connected = bool(db_info.get('connected', False))
    logger.info(f"DB CONNECTED BOOL: {db_connected}, type={type(db_connected)}")

    return render(request, 'core/system_status.html', {
        'system_info': system_info,
        'db_info': db_info,
        'db_connected': db_connected,  # Add explicit boolean
        'disk_usage': disk_usage,
        'memory_info': memory_info,
        'cpu_info': cpu_info,
        'upload_info': upload_info,
        'tasks_status': tasks_status,
        'components': components,
        'capacity': capacity,
        'current_tab': 'system_status',
    })


# Bounds for Maintenance → Clean Up Audit Logs (entries older than N days).
AUDIT_PURGE_MIN_DAYS = 30
AUDIT_PURGE_MAX_DAYS = 3650


@login_required
@user_passes_test(is_superuser)
def maintenance(request):
    """System maintenance page - database cleanup, cache management, etc."""
    from audit.models import AuditLog
    from core.models import Organization
    from django.contrib.auth.models import User
    from django.contrib.sessions.models import Session

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'clear_expired_sessions':
            # Clear expired sessions
            Session.objects.filter(expire_date__lt=timezone.now()).delete()
            messages.success(request, 'Expired sessions cleared successfully.')

        elif action == 'cleanup_audit_logs':
            # Clean up audit logs older than specified days. The age comes
            # from the POST, so it is bounded here, not just by the form's
            # choices: 0 or a negative number would erase the whole trail
            # (v3.17.660).
            try:
                days = int(request.POST.get('days', 90))
            except (TypeError, ValueError):
                days = None
            if days is None or not AUDIT_PURGE_MIN_DAYS <= days <= AUDIT_PURGE_MAX_DAYS:
                messages.error(request, f'Audit logs can only be cleaned up when older than '
                                        f'{AUDIT_PURGE_MIN_DAYS} to {AUDIT_PURGE_MAX_DAYS} days. Nothing was deleted.')
                return redirect('core:maintenance')
            # Deleting audit entries is a protected change (94.2): this only
            # requests it. A different approver re-authenticates and approves
            # it under Settings -> Security -> Technician Access, and the
            # clean-up then runs through the tamper-evident chain (SR-07):
            # archived first, only the start of the chain, never while the
            # chain does not verify.
            from tech_access import services as access_services
            try:
                change = access_services.propose_audit_prune(request.user, days, request)
            except ValueError as e:
                messages.error(request, str(e))
                return redirect('core:maintenance')
            messages.warning(request, f'Clean-up request #{change.pk} created; nothing is deleted yet. Confirm it '
                                      'with your password under Settings → Security → Technician Access, then a '
                                      'different administrator approves it there.')

        elif action == 'optimize_database':
            # Optimize database tables
            try:
                db_vendor = connection.vendor
                with connection.cursor() as cursor:
                    # Get table names based on database type
                    if db_vendor in ('mysql', 'mariadb'):
                        cursor.execute("SHOW TABLES")
                        tables = [row[0] for row in cursor.fetchall()]
                        # Optimize each table with validation
                        for table in tables:
                            # FIX: Validate table name is alphanumeric + underscore only
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"OPTIMIZE TABLE {quoted_table}")
                        messages.success(request, f'Optimized {len(tables)} database tables successfully.')
                    elif db_vendor == 'sqlite':
                        # SQLite uses VACUUM for optimization
                        cursor.execute("VACUUM")
                        messages.success(request, 'Database optimized successfully (VACUUM completed).')
                    elif db_vendor == 'postgresql':
                        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                        tables = [row[0] for row in cursor.fetchall()]
                        # PostgreSQL VACUUM with validation
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"VACUUM {quoted_table}")
                        messages.success(request, f'Optimized {len(tables)} database tables successfully.')
                    else:
                        messages.warning(request, f'Database optimization not supported for {db_vendor}.')
            except Exception as e:
                messages.error(request, f'Database optimization failed: {e}')

        elif action == 'vacuum_database':
            # Analyze tables for query optimization
            try:
                db_vendor = connection.vendor
                with connection.cursor() as cursor:
                    # Get table names and analyze based on database type
                    if db_vendor in ('mysql', 'mariadb'):
                        cursor.execute("SHOW TABLES")
                        tables = [row[0] for row in cursor.fetchall()]
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE TABLE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    elif db_vendor == 'sqlite':
                        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                        tables = [row[0] for row in cursor.fetchall()]
                        # SQLite ANALYZE with validation
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    elif db_vendor == 'postgresql':
                        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                        tables = [row[0] for row in cursor.fetchall()]
                        for table in tables:
                            # FIX: Validate table name
                            if not table.replace('_', '').isalnum():
                                continue
                            quoted_table = connection.ops.quote_name(table)
                            cursor.execute(f"ANALYZE {quoted_table}")
                        messages.success(request, f'Analyzed {len(tables)} database tables successfully.')
                    else:
                        messages.warning(request, f'Database analysis not supported for {db_vendor}.')
            except Exception as e:
                messages.error(request, f'Database analysis failed: {e}')

        return redirect('core:maintenance')

    # Gather statistics
    stats = {
        'total_users': User.objects.count(),
        'active_users': User.objects.filter(is_active=True).count(),
        'total_orgs': Organization.objects.count(),
        'active_orgs': Organization.objects.filter(is_active=True).count(),
        'audit_logs_count': AuditLog.objects.count(),
        'audit_logs_30d': AuditLog.objects.filter(timestamp__gte=timezone.now() - timedelta(days=30)).count(),
        'audit_logs_90d': AuditLog.objects.filter(timestamp__gte=timezone.now() - timedelta(days=90)).count(),
        'audit_logs_older_90d': AuditLog.objects.filter(timestamp__lt=timezone.now() - timedelta(days=90)).count(),
        'active_sessions': Session.objects.filter(expire_date__gte=timezone.now()).count(),
        'expired_sessions': Session.objects.filter(expire_date__lt=timezone.now()).count(),
    }

    # Database table sizes
    table_sizes = []
    try:
        db_engine = connection.settings_dict['ENGINE']

        if 'mysql' in db_engine:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT table_name,
                           ROUND((data_length + index_length) / 1024 / 1024, 2) AS size_mb,
                           table_rows
                    FROM information_schema.tables
                    WHERE table_schema = DATABASE()
                    ORDER BY (data_length + index_length) DESC
                    LIMIT 20
                """)
                for row in cursor.fetchall():
                    table_sizes.append({
                        'name': row[0],
                        'size_mb': row[1],
                        'rows': row[2],
                    })
        elif 'postgresql' in db_engine:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT tablename,
                           ROUND(pg_total_relation_size(schemaname||'.'||tablename) / 1024.0 / 1024.0, 2) AS size_mb,
                           NULL as rows
                    FROM pg_tables
                    WHERE schemaname = 'public'
                    ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
                    LIMIT 20
                """)
                for row in cursor.fetchall():
                    table_sizes.append({
                        'name': row[0],
                        'size_mb': row[1],
                        'rows': row[2],
                    })
        elif 'sqlite' in db_engine:
            # For SQLite, get list of tables and their row counts
            with connection.cursor() as cursor:
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                tables = cursor.fetchall()

                for table_row in tables:
                    table_name = table_row[0]
                    # Skip SQLite system tables
                    if table_name.startswith('sqlite_'):
                        continue

                    try:
                        # FIX: Use quote_name for SQL injection protection
                        quoted_table = connection.ops.quote_name(table_name)
                        cursor.execute(f"SELECT COUNT(*) FROM {quoted_table}")
                        row_count = cursor.fetchone()[0]
                        table_sizes.append({
                            'name': table_name,
                            'size_mb': None,  # SQLite doesn't provide per-table sizes easily
                            'rows': row_count,
                        })
                    except Exception:
                        continue

                # Sort by row count
                table_sizes.sort(key=lambda x: x['rows'] or 0, reverse=True)
                table_sizes = table_sizes[:20]
    except Exception as e:
        messages.warning(request, f'Could not fetch table sizes: {e}')

    from tech_access.services import pending_audit_prune
    return render(request, 'core/maintenance.html', {
        'pending_audit_prune': pending_audit_prune(),
        'stats': stats,
        'table_sizes': table_sizes,
        'current_tab': 'maintenance',
    })
