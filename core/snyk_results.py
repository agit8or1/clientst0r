"""Read what `snyk ... --json` answered (roadmap 157.13).

Each scan type has its own list of findings: `vulnerabilities` (dependencies, container),
`infrastructureAsCodeIssues` (iac; a list of documents for several files) and SARIF `runs` (code). Only exit codes
0 (nothing found) and 1 (something found) mean that a scan finished. A scan that failed, or whose answer can't be
read, raises `ScanFailed`: it must never look like a clean result.
"""
from __future__ import annotations

import json

SEVERITIES = ('critical', 'high', 'medium', 'low')
SARIF_LEVELS = {'error': 'high', 'warning': 'medium', 'note': 'low'}
CLI_FAILED = 'Snyk could not finish the scan. Details are in the server log.'
NOTHING_TO_SCAN = 'Snyk found nothing it can scan for this scan type.'
UNREADABLE = 'Snyk answered in a form this version cannot read. Run the scan on the server to see the result.'


class ScanFailed(Exception):
    """The scan has no usable result. The message is fixed text, safe to show."""


def _at(value, *path):
    """The value under these keys, or None when one of them is missing."""
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _sarif_finding(result, titles):
    rule = result.get('ruleId') or ''
    places = result.get('locations') or [{}]
    path = _at(places[0], 'physicalLocation', 'artifactLocation', 'uri') or ''
    line = _at(places[0], 'physicalLocation', 'region', 'startLine') or 0
    return {'id': f'{rule}:{path}:{line}', 'title': titles.get(rule) or _at(result, 'message', 'text') or rule,
            'severity': SARIF_LEVELS.get(result.get('level'), 'medium'), 'packageName': path}


def _sarif_findings(run):
    rules = _at(run, 'tool', 'driver', 'rules') or []
    titles = {rule.get('id'): _at(rule, 'shortDescription', 'text') for rule in rules}
    return [_sarif_finding(result, titles) for result in run.get('results') or []]


def _iac_findings(document):
    path = document.get('targetFile') or ''
    for issue in document['infrastructureAsCodeIssues'] or []:
        yield {**issue, 'id': f'{issue.get("id")}:{path}:{issue.get("lineNumber") or 0}', 'packageName': path}


def _document_findings(document):
    """The findings of one answer document, or None when it holds no known list."""
    if isinstance(document.get('vulnerabilities'), list):
        # A container scan lists the applications inside the image next to its system packages.
        applications = document.get('applications') or []
        return document['vulnerabilities'] + [v for app in applications for v in app.get('vulnerabilities') or []]
    if 'infrastructureAsCodeIssues' in document:
        return list(_iac_findings(document))
    if isinstance(document.get('runs'), list):
        return [finding for run in document['runs'] for finding in _sarif_findings(run)]
    return None


def _parse(stdout):
    """The answer and the findings of all its documents."""
    try:
        answer = json.loads(stdout)
        parts = [_document_findings(document) for document in (answer if isinstance(answer, list) else [answer])]
    except (ValueError, TypeError, AttributeError, IndexError) as exc:
        raise ScanFailed(UNREADABLE) from exc
    if not parts or None in parts:
        raise ScanFailed(UNREADABLE)
    return answer, [finding for part in parts for finding in part]


def read(returncode, stdout) -> dict:
    """The answer with every finding under `vulnerabilities`, or ScanFailed."""
    if returncode == 3:
        raise ScanFailed(NOTHING_TO_SCAN)
    if returncode not in (0, 1):
        raise ScanFailed(CLI_FAILED)
    answer, findings = _parse(stdout)
    if returncode == 1 and not findings:
        raise ScanFailed(UNREADABLE)
    return {**(answer if isinstance(answer, dict) else {}), 'vulnerabilities': findings}


def severity_counts(findings) -> dict:
    counts = dict.fromkeys(SEVERITIES, 0)
    for finding in findings:
        severity = str(finding.get('severity', '')).lower()
        if severity in counts:
            counts[severity] += 1
    return counts
