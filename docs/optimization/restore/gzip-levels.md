# gzip level of backup archives (roadmap 59.21)

Measured 2026-12-22 with `scripts/bench/gzip_levels.py` on the 59.13 restore drill's source install (scale500 tier,
SQLite): the 308 MB database file and the 2,048 MB of synthetic uploads (1,742 files of random bytes, which do not
compress, like pictures, PDFs, archives and Office files). Same stream as the archive writer (tarfile into gzip, 1 MiB
buffer, counting sink, nothing written). Machine: the 40-CPU QEMU VM of the drill, Python 3.12.3, one core (gzip is
single-threaded). Raw numbers: [gzip-levels.json](gzip-levels.json).

| Input | Level | Seconds | Output |
|---|---:|---:|---:|
| database (308.0 MB) | 9 (before 59.21) | 15.4 | 52.2 MB |
| database | 6 | 7.4 | 52.7 MB |
| database | 3 | 3.9 | 59.1 MB |
| database | 1 | 3.7 | 62.1 MB |
| database | 0 (stored) | 1.6 | 308.1 MB |
| uploads (2,048.0 MB, incompressible) | 9 (before 59.21) | 68.6 | 2,049.0 MB |
| uploads | 6 | 68.2 | 2,049.0 MB |
| uploads | 3 | 68.1 | 2,049.1 MB |
| uploads | 1 | 66.5 | 2,049.1 MB |
| uploads | 0 (stored) | 11.3 | 2,051.4 MB |

Load average 1.3 to 2.5 during this run. A first run under heavy load from parallel test suites (load average up to
37) gave the same picture with noisier times (uploads 71 to 111 s at levels 1 to 9).

What the numbers say:

- On already-compressed uploads every deflate level costs the same, about 30 MB/s, and saves nothing: deflate
  searches for matches it does not find. Storing them (level 0, still gzip) runs at about 180 MB/s.
- On the database, level 9 takes twice as long as level 6 for 1% less output; levels 1 to 3 are faster again but
  give 12 to 18% larger output.

Chosen (59.21): **level 6 for members that compress, stored for members that do not.** Each member of 256 KB or more
is sampled (64 KB from the start and 64 KB from the middle); if level 1 shrinks the sample by less than 5%, the member
is stored. Smaller members are always compressed. On these inputs: about 7.4 + 11.3 = 19 s instead of 84 s, and
2,104 MB instead of 2,101 MB.

Format: the level can change only between gzip members, so an archive is now several gzip members back to back
(RFC 1952 section 2.2), still one `.tar.gz` for gzip(1), GNU tar, Python's gzip module and tarfile's `r:gz` / `r:*`,
which is what earlier versions read with (tested in `core/tests/test_backup_single_pass.py`
ArchiveCompatibilityTests). The new single-pass reader also reads archives from earlier versions (one member at
level 9).
