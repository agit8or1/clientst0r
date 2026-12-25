"""Print only validated, non-secret location metadata from a failed Gitleaks report.

Never print the match, secret, description, commit message, email, raw path or raw JSON.
The original scanner exit status remains blocking independently of this diagnostic.
"""
import hashlib
import json
import re
import sys
from pathlib import Path


def metadata(report):
    if not isinstance(report, list):
        raise ValueError('expected a list of findings')
    lines = [f'Gitleaks findings: {len(report)}']
    for finding in report:
        if not isinstance(finding, dict):
            lines.append('Finding metadata incomplete')
            continue
        commit, rule, path, line = (finding.get(key) for key in ('Commit', 'RuleID', 'File', 'StartLine'))
        if not (isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}', commit)
                and isinstance(rule, str) and re.fullmatch(r'[a-z0-9-]{1,100}', rule)
                and isinstance(path, str) and path
                and type(line) is int and 0 < line <= 2**31 - 1):
            lines.append('Finding metadata incomplete')
            continue
        path_digest = hashlib.sha256(path.encode('utf-8', errors='surrogatepass')).hexdigest()
        lines.append(f'commit={commit} rule={rule} line={line} path_sha256={path_digest}')
    return lines


def main(report_path):
    try:
        lines = metadata(json.loads(Path(report_path).read_text(encoding='utf-8')))
    except (OSError, UnicodeError, ValueError):
        print('Gitleaks location metadata unavailable; scan remains failed')
        return 1
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
