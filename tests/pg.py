"""Builds a fresh copy of the fixture database with the read-only role applied."""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = "postgresql://postgres@127.0.0.1:55432/"
RO_DSN = "postgresql://ace_tech_ro:test-only@127.0.0.1:55432/acetest"
RW_DSN = "postgresql://ace_tech_rw:test-only-rw@127.0.0.1:55432/acetest"


def psql(db, *args, sql=None):
    cmd = ["docker", "exec", "-i", "acetech-testpg", "psql", "-q", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", db, *args]
    return subprocess.run(cmd, input=sql, text=True, capture_output=True, check=True).stdout


def build():
    psql("postgres", sql="DROP DATABASE IF EXISTS acetest WITH (FORCE); CREATE DATABASE acetest;")
    for path, extra in (("tests/fixtures/portal.sql", []), ("deploy/readonly.sql", ["-v", "ro_password=test-only"]),
                        ("deploy/readwrite.sql", ["-v", "rw_password=test-only-rw"])):
        with open(os.path.join(ROOT, path)) as f:
            psql("acetest", *extra, sql=f.read())
