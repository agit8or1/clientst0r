"""
Setup passwordless sudo for package scanner.
This allows the web interface to update apt cache automatically.
"""
from django.core.management.base import BaseCommand
from pathlib import Path
import os
import re
import subprocess
import tempfile


class Command(BaseCommand):
    help = 'Configure passwordless sudo for OS Package Scanner'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('Setting up Package Scanner sudo permissions'))
        self.stdout.write('=' * 70)

        # Get current user
        username = os.getenv('USER', 'administrator')
        # The name goes into a sudoers line: refuse anything but a plain account name.
        if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', username or ''):
            self.stdout.write(self.style.ERROR(f'Refusing unusual user name {username!r}.'))
            return

        # Create sudoers file content
        sudoers_content = f"""# Clientst0r - OS Package Scanner
# Allow web user to update apt cache for security scanning
{username} ALL=(ALL) NOPASSWD: /usr/bin/apt-get update
{username} ALL=(ALL) NOPASSWD: /usr/bin/apt-get upgrade -y
{username} ALL=(ALL) NOPASSWD: /usr/bin/apt-get dist-upgrade -y
"""

        # Sudoers file path
        sudoers_file = Path('/etc/sudoers.d/clientst0r-package-scanner')

        self.stdout.write('')
        self.stdout.write('Creating sudoers configuration:')
        self.stdout.write(f'  File: {sudoers_file}')
        self.stdout.write('')
        self.stdout.write('Configuration:')
        self.stdout.write(sudoers_content)
        self.stdout.write('')

        # Write to a private temporary file first. Never a fixed name in the
        # shared /tmp: another local account could pre-create or swap it
        # between the syntax check and the copy into /etc/sudoers.d.
        private_dir = tempfile.mkdtemp(prefix='clientst0r-sudoers-')  # mode 0700
        temp_file = Path(private_dir) / 'package-scanner'
        fd = os.open(temp_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(sudoers_content)

        try:
            # Validate syntax
            self.stdout.write('Validating sudoers syntax...')
            result = subprocess.run(
                ['visudo', '-c', '-f', str(temp_file)],
                capture_output=True,
                text=True
            )

            if result.returncode != 0:
                self.stdout.write(self.style.ERROR(f'Invalid sudoers syntax: {result.stderr}'))
                temp_file.unlink()
                return

            self.stdout.write(self.style.SUCCESS('✓ Syntax valid'))

            # Move to sudoers.d
            self.stdout.write('')
            self.stdout.write('Installing sudoers file...')
            result = subprocess.run(
                ['sudo', 'cp', str(temp_file), str(sudoers_file)],
                capture_output=True,
                text=True
            )

            if result.returncode != 0:
                self.stdout.write(self.style.ERROR(f'Failed to install: {result.stderr}'))
                temp_file.unlink()
                return

            # Set permissions
            subprocess.run(['sudo', 'chmod', '0440', str(sudoers_file)])
            subprocess.run(['sudo', 'chown', 'root:root', str(sudoers_file)])

            # Clean up temp file
            temp_file.unlink()

            self.stdout.write(self.style.SUCCESS('✓ Sudoers file installed'))
            self.stdout.write('')
            self.stdout.write(self.style.SUCCESS('✓ Package Scanner sudo permissions configured!'))
            self.stdout.write('')
            self.stdout.write('The web interface can now automatically:')
            self.stdout.write('  • Update apt cache before scanning')
            self.stdout.write('  • Install security updates')
            self.stdout.write('  • Perform system upgrades')
            self.stdout.write('')
            self.stdout.write('Test it by running:')
            self.stdout.write('  sudo -n apt-get update')

        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error: {e}'))
        finally:
            if temp_file.exists():
                temp_file.unlink()
            os.rmdir(private_dir)
