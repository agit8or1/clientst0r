"""The cases of check_db_tls.sh: the driver and the command line tools, each with the options the application uses."""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MySQLdb  # noqa: E402

from config.db_tls import ca_file, driver_options, option_file_lines  # noqa: E402

TLS, PLAIN = 3317, 3318
LOGIN = {'host': '127.0.0.1', 'user': 'root', 'password': 'dev-root'}


def driver(ca, port):
    try:
        con = MySQLdb.connect(port=port, **LOGIN, **driver_options(ca))
    except MySQLdb.MySQLError as e:
        return False, str(e)
    cur = con.cursor()
    cur.execute("SHOW STATUS LIKE 'Ssl_cipher'")
    cipher = cur.fetchone()[1]
    con.close()
    return bool(cipher), cipher or 'NOT ENCRYPTED'


def tool(name, ca, port):
    with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
        lines = ['[client]', *(f'{k}={v}' for k, v in LOGIN.items()), f'port={port}', 'protocol=tcp']
        f.write('\n'.join(lines + option_file_lines(ca, True)) + '\n')
        f.flush()
        args = ['mysql', '--no-data'] if 'dump' in name else ['-N', '-e', "SHOW STATUS LIKE 'Ssl_cipher'"]
        r = subprocess.run([name, f'--defaults-extra-file={f.name}', *args], capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or r.stdout).strip().splitlines()[0][:110]


def main(folder, case):
    env = {'DB_TLS': 'verify', 'DB_HOST': '127.0.0.1'}
    right, other = (ca_file({**env, 'DB_TLS_CA': f'{folder}/{n}.pem'}) for n in ('ca', 'other'))
    cases = [('right CA', right, TLS, True), ('wrong CA', other, TLS, False), ('server without TLS', right, PLAIN, False)]
    if case == 'wrong-name':
        cases = [('certificate for another name', right, TLS, False)]
    bad = 0
    print('driver library', MySQLdb.get_client_info())
    for label, ca, port, expected in cases:
        for who, run in (('driver', driver), ('mariadb', lambda *a: tool('mariadb', *a)),
                         ('mariadb-dump', lambda *a: tool('mariadb-dump', *a))):
            ok, detail = run(ca, port)
            bad += ok != expected
            print('PASS' if ok == expected else 'FAIL', f'{who}: {label}:', 'connected' if ok else 'refused', '|', detail)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
