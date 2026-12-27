"""Log file handlers used by settings.LOGGING (no Django imports here: the
logging configuration is applied before the apps are loaded)."""
import logging
import os
import stat

PRIVATE_MODE = 0o640


class PrivateFileHandler(logging.FileHandler):
    """A FileHandler whose file other local accounts cannot read.

    A new file is created 0640. An existing one (created 0644 or 0664 by
    earlier versions) loses the extra permissions the next time it is opened,
    when this process owns it; a stricter mode is kept.
    """

    def _open(self):
        stream = open(self.baseFilename, self.mode, encoding=self.encoding, errors=self.errors,  # noqa: SIM115 - logging closes it
                      opener=lambda path, flags: os.open(path, flags, PRIVATE_MODE))
        try:
            mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
            if mode & ~PRIVATE_MODE:
                os.fchmod(stream.fileno(), mode & PRIVATE_MODE)
        except OSError:
            pass  # owned by another account: logging must still start
        return stream
